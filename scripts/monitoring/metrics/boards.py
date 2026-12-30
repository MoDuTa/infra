"""Produce reproducible Grafana classic dashboards. No example data sources."""
import json

UID = "moduta-prometheus"
SOURCE = {"type": "prometheus", "uid": UID}
FILTER = 'environment=~"$environment",namespace=~"$namespace",service=~"$service",region=~"$region",pod=~"$pod"'
ENV = 'environment=~"$environment"'
GROUP = "namespace,service,region"
HTTP = "http_server_requests_seconds_"


def ratio(numerator, denominator):
    return f"({numerator}) / (({denominator}) > 0)"


def traffic(group=GROUP, status=None, total=False):
    extra = f',status=~"{status}"' if status else ""
    fn, window = ("increase", "$__range") if total else ("rate", "5m")
    return f"sum by ({group}) ({fn}({HTTP}count{{{FILTER}{extra}}}[{window}]))"


def latency(q, group=GROUP):
    return (f"histogram_quantile({q}, sum by ({group},le) "
            f"(rate({HTTP}bucket{{{FILTER}}}[5m])))")


def gc_change(suffix):
    total = f"sum by ({GROUP}) (increase(jvm_gc_pause_seconds_{suffix}{{{FILTER}}}[5m]))"
    # Filter after aggregation so an invalid contributor cannot look like a partial total.
    return f"({total} >= 0) < +Inf"


def cpu(group):
    return f"sum by ({group}) (rate(container_cpu_usage_seconds_total{{{FILTER},container!=\"\"}}[5m]))"


def memory(group):
    return f"sum by ({group}) (container_memory_working_set_bytes{{{FILTER},container!=\"\"}})"


def board(key, title, panels):
    result = []
    for i, (label, expr, unit, note) in enumerate(panels):
        status = unit == "bool"
        small = i < 3
        legend = "{{namespace}} · {{service}}"
        if "by (node)" in expr or expr.startswith("kube_node"):
            legend = "{{node}}"
        elif "by (region)" in expr or "by (region," in expr:
            legend = "{{region}}"
        elif "by (namespace," in expr:
            if ",status)" in expr:
                legend += " · {{status}}"
        else:
            legend = "{{job}}" if "by (job)" in expr else label
        defaults = dict(unit="short" if status else unit, noValue="자료 없음", decimals=2,
                        color=dict(mode="palette-classic"))
        if small:
            defaults.update(color=dict(mode="fixed", fixedColor="text"))
        if unit in ("short", "bool"):
            defaults.update(decimals=0)
        if unit == "percentunit" and "요청 대비" not in label:
            defaults.update(min=0, max=1)
        if status:
            defaults.update(min=0, max=1, thresholds=dict(mode="absolute", steps=[
                dict(color="red", value=None), dict(color="green", value=1)]), color=dict(mode="thresholds"))
            if small:
                defaults.update(color=dict(mode="fixed", fixedColor="text"))
            defaults.update(mappings=[dict(type="value", options={
                "0": dict(text="실패", color="red"), "1": dict(text="정상", color="green")})])
        result.append(dict(id=i+1, title=label, description=note, type="stat" if small else "timeseries",
                           datasource=SOURCE,
                           gridPos=dict(x=(i % 3)*8 if small else ((i-3) % 2)*12,
                                        y=0 if small else 5+((i-3)//2)*8, w=8 if small else 12, h=5 if small else 8),
                           fieldConfig=dict(defaults=defaults, overrides=[]),
                           options=(dict(reduceOptions=dict(calcs=["lastNotNull"], values=False),
                                         colorMode="none" if not status else "value", graphMode="none") if small else
                                    dict(legend=dict(displayMode="table", placement="bottom", calcs=["lastNotNull"]),
                                         tooltip=dict(mode="multi"))),
                           targets=[dict(refId="A", expr=expr, legendFormat=legend, datasource=SOURCE,
                                         instant=small, range=not small)]))
    variables = [dict(name=name, label=text, type="query", datasource=SOURCE,
                      query=f"label_values({name})", refresh=2, multi=True, includeAll=True, allValue=".*",
                      current=dict(text="All", value="$__all"))
                 for name, text in zip(["environment", "namespace", "service", "region", "pod"],
                                       ["환경", "네임스페이스", "서비스", "지자체", "파드"])]
    return dict(uid="moduta-"+key, title="모두타 · "+title, schemaVersion=39, version=1, editable=False,
                timezone="Asia/Seoul", refresh="30s", time={"from": "now-30m", "to": "now"},
                tags=["moduta", key], panels=result, templating=dict(list=variables))


def dashboards():
    ready = f'kube_pod_status_ready{{{FILTER},condition="true"}}'
    failed = ratio(traffic(status="5.."), traffic())
    scope = "수집 대상별 최근 5분 기준. 미승인·미수집 또는 분모가 없으면 자료 없음."
    state = "상태 수집기 승인 후 표시. 노드·클러스터 값은 환경 필터만 적용."
    usage = "Kubelet 수집 승인 후 표시. 사용량은 CPU 코어 또는 작업 집합 바이트."
    web = "승인된 API 계측 기준. 히스토그램이 없으면 백분위수를 표시하지 않음."
    def requested(resource):
        return f'sum by ({GROUP}) (kube_pod_container_resource_requests{{{FILTER},resource="{resource}"}})'
    def remaining(resource):
        return (f'sum by (node) (kube_node_status_allocatable{{{ENV},resource="{resource}"}}) - '
                f'sum by (node) (kube_pod_container_resource_requests{{{ENV},resource="{resource}"}})')
    def jvm(metric):
        return f"sum by ({GROUP}) ({metric}{{{FILTER}}})"
    def change(metric):
        return f"sum by ({GROUP}) (increase({metric}{{{FILTER}}}[5m]))"
    boards = [
        board("overview", "플랫폼과 클러스터", [
            ("수집 성공 비율", f"avg(up{{{FILTER}}})", "percentunit", scope),
            ("준비된 워커", f'sum(kube_node_status_condition{{{ENV},condition="Ready",status="true"}})', "short", state),
            ("준비되지 않은 Pod", f"count({ready}) - sum({ready})", "short", state),
            ("서비스별 수집 상태", f"min by ({GROUP}) (up{{{FILTER}}})", "bool", scope),
            ("서비스별 5xx 비율", failed, "percentunit", scope),
            ("워커 수", f'count(kube_node_status_condition{{{ENV},condition="Ready",status="true"}})', "short", state),
            ("전체 Pod 수", f"count({ready})", "short", state),
            ("컨테이너 재시작 · 5분", change("kube_pod_container_status_restarts_total"), "short", state),
            ("사용 CPU", cpu(GROUP), "cores", usage),
            ("사용 메모리", memory(GROUP), "bytes", usage),
            ("요청 대비 CPU", ratio(cpu(GROUP), requested("cpu")), "percentunit", usage),
            ("요청 대비 메모리", ratio(memory(GROUP), requested("memory")), "percentunit", usage),
            ("워커별 CPU 잔여 추정", remaining("cpu"), "cores", "할당 가능량에서 관측한 일반 컨테이너 요청만 차감한 상한."),
            ("워커별 메모리 잔여 추정", remaining("memory"), "bytes", "미수집·초기화 컨테이너 제외. 스케줄링 승인에 사용 금지."),
            ("워커 CPU 사용", f'sum by (node) (rate(node_cpu_usage_seconds_total{{{ENV}}}[5m]))', "cores", usage),
            ("워커 메모리 사용", f'node_memory_working_set_bytes{{{ENV}}}', "bytes", usage),
            ("가용 복제본", f'kube_deployment_status_replicas_available{{{FILTER}}}', "short", state)]),
        board("api", "서비스 API 성능", [
            ("초당 요청", traffic(), "reqps", scope),
            ("조회 구간 요청 증가량", traffic(total=True), "short", "카운터 리셋을 보정한 구간 추정치."),
            ("수집 상태", f'min by ({GROUP}) (up{{{FILTER},job="backend"}})', "bool", scope),
            ("응답 코드별 초당 요청", traffic(GROUP+",status"), "reqps", scope),
            ("4xx 비율", ratio(traffic(status="4.."), traffic()), "percentunit", scope),
            ("서비스별 5xx 비율", failed, "percentunit", scope),
            *[(f"응답 시간 P{q}", latency(q/100), "s", web) for q in (50, 95, 99)]]),
        board("regions", "서울·대전 부하 비교", [
            ("지역별 초당 요청", traffic("region"), "reqps", scope),
            ("지역별 P95", latency(.95, "region"), "s", web),
            ("지역별 5xx 비율", ratio(traffic("region", "5.."), traffic("region")), "percentunit", scope),
            ("동시 부하 추이", traffic("region"), "reqps", "시간축을 맞춰 다른 지역의 영향과 함께 확인."),
            ("지역별 P99", latency(.99, "region"), "s", web),
            ("지역별 Pod", f"count by (region) ({ready})", "short", state),
            ("지역별 CPU", cpu("region"), "cores", usage),
            ("지역별 메모리", memory("region"), "bytes", usage),
            ("지역별 수집 실패 수", f'sum by (region) (1-up{{{FILTER},job="backend"}})', "short", scope)]),
        board("runtime", "수집기와 JVM", [
            ("Prometheus 수집", f'up{{{ENV},job="prometheus"}}', "bool", scope),
            ("Grafana 수집", f'up{{{ENV},job="grafana"}}', "bool", scope),
            ("Zipkin 수집 · 승인 대기", f'up{{{ENV},job="zipkin"}}', "bool", "기존 9411 정책 유지. 승인 전 자료 없음."),
            *[(label, f'sum by ({GROUP}) (jvm_memory_used_bytes{{{FILTER},area="{area}"}})', "bytes", scope)
              for label, area in [("힙", "heap"), ("힙 외 메모리", "nonheap")]],
            ("GC 횟수 · 5분", gc_change("count"), "short", scope),
            ("GC 누적 시간 · 5분", gc_change("sum"), "s", scope),
            ("활성 스레드", jvm("jvm_threads_live_threads"), "short", scope),
            ("프로세스 재기동", f'changes(process_start_time_seconds{{{FILTER},job="backend"}}[30m])', "short", "동일 시계열의 30분 내 변경. 교체는 별도 확인."),
            ("사용 중인 DB 연결", jvm("hikaricp_connections_active"), "short", scope),
            ("DB 연결 대기", jvm("hikaricp_connections_pending"), "short", scope),
            ("수집 소요 시간", f'max by (job) (scrape_duration_seconds{{{ENV}}})', "s", scope),
            ("활성 시계열", f'prometheus_tsdb_head_series{{{ENV}}}', "short", scope),
            ("저장 블록 크기", f'prometheus_tsdb_storage_blocks_bytes{{{ENV}}}', "bytes", "WAL 및 head 제외.")])]
    return {b["uid"]+".json": json.dumps(b, ensure_ascii=False, indent=2)+"\n" for b in boards}
