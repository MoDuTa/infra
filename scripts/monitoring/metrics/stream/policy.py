"""The same PromQL is exercised at accelerated intervals. No alerts in self-only mode."""
from scrapes import RULES, REGIONS, backend, config, keep, restrict

AM = "prom/alertmanager:v0.35.1@sha256:4e3d029e69c7f61dd53a2b31a3dc427a2b81736cffca185c0854075e07969e36"
SCOPE = "environment,namespace,service,region"
GROUP = SCOPE+",kind,consumer_group"
TOPIC = GROUP+",topic"
REF = "https://github.com/MoDuTa/infra/blob/develop/docs/monitoring-kafka-outbox.md"
PENDING = "moduta_outbox_pending"
OLDEST = "moduta_outbox_oldest_pending_seconds"
FAILED = "moduta_outbox_failed_total"
MOVED = "moduta_event_moved_total"
HTTP = "http_server_requests_seconds_"


def prometheus(inventory, nodes=None, fixtures=None):
    cfg = config(nodes)
    jobs = cfg["scrape_configs"]
    env = "lab" if fixtures else "demo"
    names = [labels["topic"] for parent, labels, _ in inventory if labels["topic"] != parent]
    app = backend(names)
    jobs[0]["metric_relabel_configs"][0]["regex"] += "|prometheus_notifications_(errors_total|alertmanagers_discovered)"
    if fixtures:
        cfg["global"].update(scrape_interval="1s", scrape_timeout="900ms", evaluation_interval="1s")
        jobs.append(dict(job_name="backend", static_configs=fixtures,
                         metric_relabel_configs=app["metric_relabel_configs"]))
    elif nodes:
        app["relabel_configs"].append(dict(target_label="environment", replacement=env))
        jobs[2] = app
        state = jobs[3]["metric_relabel_configs"]
        state[0]["regex"] += "|kube_pod_container_status_last_terminated_reason"
        state[-1]["regex"] += "|reason"
    else:
        raise ValueError("explicit approved targets required")
    for name, port, regex, labels in [
            ("observer", 9404, "moduta_kafka_.+", "consumer_group|topic|partition|kind|reason"),
            ("alertmanager", 9093, "alertmanager_notifications_(failed_total|total)", "integration|reason")]:
        jobs.append(dict(job_name=name, static_configs=[dict(targets=[f"{name}:{port}"])],
                         metric_relabel_configs=[keep("__name__", regex), restrict(labels)]))
    for job in jobs:
        job.update(follow_redirects=False, honor_labels=False)
        job.setdefault("relabel_configs", []).append(dict(target_label="environment", replacement=env))
    cfg["alerting"] = dict(alertmanagers=[dict(static_configs=[dict(targets=["alertmanager:9093"])])])
    return cfg


def recording(lab=False):
    window = "30s" if lab else "5m"
    age = 8 if lab else 90
    fresh = f'(time() - moduta_kafka_sample_seconds < {age}) and (up{{job="observer"}} == 1)'
    # The first non-zero sample of a lazy counter is an observation, not a measured delta.
    # Keep it separate and do not replay it indefinitely after a scrape gap.
    lag = "moduta:partition_lag"
    complete = "(moduta_kafka_collection_success == 1) and moduta:observer_fresh"
    record = {
        "observer_fresh": fresh,
        "partition_lag": "moduta_kafka_lag and on(environment,job,instance) ("+complete+")",
        "pending": f"max by ({SCOPE}) ({PENDING})",
        "oldest_seconds": f"max by ({SCOPE}) ({OLDEST})",
        "failed": f"sum by ({SCOPE}) (increase({FAILED}[{window}]))",
        "moved": f"sum by ({SCOPE},topic,to) (increase({MOVED}[{window}]))",
        "first_seen": f"max by ({SCOPE},topic,to) (({MOVED} > 0) unless {MOVED} offset {window})",
        "requests": f"sum by ({SCOPE}) (increase({HTTP}count[5m]))",
        "errors": f'sum by ({SCOPE}) (increase({HTTP}count{{status=~"5.."}}[5m])) / (moduta:requests > 0)',
        "p95_seconds": f"histogram_quantile(0.95,sum by ({SCOPE},le) (rate({HTTP}bucket[5m])))",
    }
    for key, labels in [("group", GROUP), ("topic", TOPIC)]:
        for op in ("sum", "max"):
            record[f"{key}_lag_{op}"] = f"{op} by ({labels}) ({lag})"
    for resource, metric in [("cpu", "rate(node_cpu_usage_seconds_total[5m])"),
                             ("memory", "node_memory_working_set_bytes")]:
        record[resource+"_pressure"] = (f"max by (environment,node) ({metric}) / "
            f'(max by (environment,node) (kube_node_status_allocatable{{resource="{resource}"}}) > 0)')
    return [dict(record="moduta:"+k, expr=v) for k, v in record.items()]


def alerts(expected, lab=False):
    rows = []

    def add(name, expr, duration, summary, impact, action, severity="warning", team="infra", **extra):
        seconds = ("12s" if name.endswith("Down") or name == "SeriesMissing" else "3s") if lab else duration
        labels = dict(severity=severity, team=team, **extra)
        if team == "infra":
            if name != "OffsetUnknown":
                labels.setdefault("service", "monitoring")
            if name not in ("NotReady", "OffsetUnknown"):
                labels.setdefault("namespace", "monitoring")
                labels.setdefault("region", "platform")
        notes = dict(summary=summary, value='{{ printf "%.3g" $value }}', duration=seconds,
                     started="StartsAt (KST +09:00)", impact=impact, action=action, runbook_url=REF,
                     recovery="수집 정상 및 조건 해소 후 원장·처리 결과 대조. 데이터 소실은 복구 아님")
        rows.append({"alert": name, "expr": expr, "for": seconds, "labels": labels, "annotations": notes})

    for job in ["observer", "grafana", "alertmanager", "prometheus"] + ([] if lab else ["state", "resource"]):
        add(job.title()+"Down", f'up{{job="{job}"}} == 0 or absent(up{{job="{job}",environment="'
            + ("lab" if lab else "demo")+'"})', "2m", job+" 수집 실패", "관측 공백", "대상과 경로 확인",
            "critical", service=job)
    add("ObserverStale", 'up{job="observer"} == 1 unless moduta:observer_fresh', "2m",
        "관측 시각 만료", "지연 판정 불가", "수집 루프와 표본 한도 확인")
    add("KafkaUnavailable", "(moduta_kafka_broker_up == 0) and moduta:observer_fresh", "1m",
        "Kafka 연결 불가", "발행·소비 지연 가능", "브로커와 연결 경로 확인", "critical", service="kafka")
    add("OffsetUnknown", 'moduta_kafka_error{service!=""} and on(environment,job,instance) moduta:observer_fresh', "3m",
        "Kafka 관측 불완전", "전체 지연 판정 보류", "reason·ACL·보존 범위·소유 그룹 대조")
    add("MissingSnapshot", 'up{job="observer"} == 1 unless moduta_kafka_collection_success', "2m",
        "수집 결과 누락", "Kafka 관측 공백", "표본 한도와 수집기 버전 확인", service="observer")
    add("MetadataUnknown", 'moduta_kafka_error{service="",reason!="unreachable"} and on(environment,job,instance) '
        'moduta:observer_fresh', "2m", "메타데이터 오류", "판정 불가", "권한·접속·허용 범위 확인", service="kafka")
    add("PartitionMismatch", "moduta_kafka_partition_mismatch > 0", "2m", "파티션 수 불일치",
        "이동 실패 가능", "원본과 파생 토픽 메타데이터 대조", "critical", "backend")
    lag = "moduta:group_lag_sum"
    for name, threshold, level in [("Lag", 2 if lab else 100, "warning"),
                                   ("LagCritical", 5 if lab else 1000, "critical")]:
        add(name, f"{lag} >= {threshold}", "5m" if level == "warning" else "2m", "Kafka 소비 지연",
            "해당 그룹 처리 지연", "파티션·커밋·활성 회원 확인", level, "backend", incident="lag")
    add("LagGrowing", f"delta({lag}[5m]) > 0 and {lag} > 0", "5m", "소비 지연 증가",
        "처리율 부족", "유입과 처리 속도 대조", team="backend")
    add("ConsumerIdle", "moduta:partition_lag > 0 and "
        "(moduta_kafka_group_active == 0 or changes(moduta_kafka_committed[5m]) == 0)",
        "5m", "소비 진전 없음", "일부 이벤트 정체", "할당·중단·재시도 확인", team="backend")
    add("Skew", "moduta:topic_lag_max > 100 and moduta:topic_lag_max / "
        f"(avg by ({TOPIC}) (moduta:partition_lag) > 0) > 2", "5m", "특정 파티션 편중",
        "국소 지연", "파티션별 유입량 비교", team="backend")
    add("PendingGrowing", "delta(moduta:pending[5m]) > 0 and moduta:pending > 0", "5m",
        "발행 대기 증가", "후속 처리 지연", "Relay 처리율 확인", team="backend")
    add("PendingOld", "moduta:oldest_seconds > "+("4" if lab else "300"), "2m",
        "장기 미발행", "이벤트 전파 지연", "최장 대기와 브로커 상태 대조", "critical", "backend")
    add("PendingResidual", "min_over_time(moduta:pending[15m]) > 0 and moduta:pending > 0 "
        "and on(environment) ((moduta_kafka_broker_up == 1) "
        "and on(environment,job,instance) moduta:observer_fresh)", "15m", "연결 후 적체 지속",
        "미발행 잔존", "실제 Relay 재개 여부와 병목 확인", team="backend")
    add("Abandoned", "moduta:failed > 0", "1m", "발행 포기 증가", "반영 누락 가능",
        "FAILED 원장 확인", "critical", "backend")
    add("RetryBurst", 'moduta:moved{to="retry"} >= '+("2" if lab else "20"), "2m",
        "재시도 이동 급증", "반복 실패", "목적지·의존 서비스 확인", team="backend")
    add("DeadLetter", 'moduta:moved{to="dlt"} > 0 or moduta:first_seen{to="dlt"} > 0', "1m",
        "DLT 유입 또는 첫 관측", "처리 보류", "재처리 원장과 신규 여부 확인", "critical", "backend")
    add("BackendDown", 'up{job="backend"} == 0', "2m", "서비스 수집 실패",
        "API 관측 불가", "Ready 및 관리 경로 확인", team="backend")
    for ns, service, outbox in expected:
        match = f'environment="{"lab" if lab else "demo"}",namespace="{ns}",service="{service}",region="{REGIONS[ns]}"'
        series = ['up{job="backend",'+match+'}']
        if outbox:
            series += [m+"{"+match+"}" for m in (PENDING, OLDEST, FAILED)]
        add("SeriesMissing", f"max by ({SCOPE}) ("+" or ".join("absent("+m+")" for m in series)+")", "3m",
            "승인 대상 사라짐", "관측 불가", "발견 조건·계측 확인", team="backend", namespace=ns, service=service, region=REGIONS[ns])
        if outbox:
            add("OutboxIncomplete", 'up{job="backend",'+match+'} == 1 unless on(environment,namespace,service,region,pod) '
                '(moduta_outbox_pending and moduta_outbox_oldest_pending_seconds and moduta_outbox_failed_total)',
                "3m", "파드 단위 발행 지표 누락", "일부 표본 누락", "Pod별 계측과 수집 로그 확인", team="backend",
                namespace=ns, service=service, region=REGIONS[ns])
    for name, cond, message in [("High5xx", "moduta:errors > 0.05", "HTTP 5xx 비율 상승"),
                                ("SlowP95", "moduta:p95_seconds > 1", "P95 응답 지연")]:
        add(name, cond+" and moduta:requests >= 50", "5m", message, "서비스 품질 저하",
            "Gateway·하위 API와 추적 대조", team="backend")
    add("ReplicaShortage", "kube_deployment_spec_replicas > kube_deployment_status_replicas_available",
        "5m", "가용 복제본 부족", "처리량 감소", "롤아웃과 배치 확인", team="backend")
    add("NotReady", 'kube_pod_status_ready{condition="true"} == 0', "5m", "Pod 준비 실패",
        "트래픽 수신 제한", "프로브와 초기화 확인", service="workload")
    restarts = "increase(kube_pod_container_status_restarts_total[5m])"
    add("RestartBurst", restarts+" >= 3", "2m", "재시작 급증", "서비스 불안정",
        "종료 사유 확인", team="backend")
    add("OutOfMemory", 'kube_pod_container_status_last_terminated_reason{reason="OOMKilled"} == 1 '
        'and on(environment,namespace,pod,container) ('+restarts+" > 0)", "1m", "OOM 종료 징후",
        "처리 중단", "메모리 한도 확인", team="backend")
    for name, predicate in [("NodeNotReady", 'condition="Ready",status="true"} == 0'),
                            ("DiskPressure", 'condition="DiskPressure",status="true"} == 1')]:
        add(name, "kube_node_status_condition{"+predicate, "3m", "노드 상태 이상",
            "스케줄링 제한", "노드 조건 확인", "critical")
    for name in ("cpu", "memory"):
        add(name.title()+"Pressure", "moduta:"+name+"_pressure > 0.85", "10m",
            name+" 여유 부족", "처리 지연", "노드 사용량과 가용량 확인")
    add("StoragePressure", "prometheus_tsdb_storage_blocks_bytes > 400000000", "5m",
        "TSDB 블록 증가", "보관 위험", "WAL·head 별도 확인")
    add("NotificationPath", "prometheus_notifications_alertmanagers_discovered == 0 or "
        "increase(prometheus_notifications_errors_total[5m]) > 0", "2m",
        "Alertmanager 연결 이상", "통지 유실 가능", "독립 상태 확인", "critical")
    add("ReceiverFailure", "increase(alertmanager_notifications_failed_total[5m]) > 0", "1m",
        "수신 실패", "통지 지연", "경로 및 재시도 확인", "critical")
    return rows


def rules(expected, lab=False):
    return {"groups": RULES["groups"]+[dict(name="stream", rules=recording(lab)),
                                       dict(name="incidents", rules=alerts(expected, lab))]}
