"""Additional boards, sharing the reviewed dashboard style and datasource."""
import json
from boards import ENV, FILTER, board

S = FILTER.split(",pod=")[0]
G = S+',consumer_group=~"$consumer_group"'
T = G+',topic=~"$topic"'
P = T+',partition=~"$partition"'
BASE = "{{namespace}} · {{service}}"
GROUP = BASE+" · {{kind}} · {{consumer_group}}"
TOPIC = GROUP+" · {{topic}}"
PART = TOPIC+" · p{{partition}}"
NOTE = "30초 수집·갱신 제안, 로컬 1초 수집. 기본 30분. 누락은 정상이나 복구가 아님."


def views():
    def panel(title, expr, unit="short", legend=BASE, note=NOTE):
        return title, expr, unit, note, legend

    lag = "moduta:partition_lag{"+P+'}'
    alerts = 'ALERTS{'+S+',alertstate="firing"'
    counter = "5분 증가 추정, 로컬 시험 30초. 최초 관측은 별도 확인."
    stream = [
        panel("브로커 연결", 'moduta_kafka_broker_up{'+ENV+'} and moduta:observer_fresh', "bool", "Kafka"),
        panel("Kafka 수집기", 'up{job="observer",'+ENV+'}', "bool", "Observer"),
        panel("원본 그룹 총 지연", 'sum('+lag[:-1]+',kind="main"})', legend="선택 범위 · 건"),
        panel("그룹별 지연 · 합계", "moduta:group_lag_sum{"+G+"}", legend=GROUP),
        panel("그룹별 최대 지연", "moduta:group_lag_max{"+G+"}", legend=GROUP),
        panel("토픽별 지연 · 합계", "moduta:topic_lag_sum{"+T+"}", legend=TOPIC),
        panel("최대 지연 파티션", "topk(1,"+lag+")", legend=PART),
        panel("파티션별 지연", lag, legend=PART),
        panel("활성 그룹 · 1 연결 / 0 비어 있음", "min by (namespace,service,kind,consumer_group) "
              "(moduta_kafka_group_active{"+P+"})", legend=GROUP),
        panel("Outbox 발행 대기", "moduta:pending{"+S+"}"),
        panel("가장 오래된 발행 대기", "moduta:oldest_seconds{"+S+"}", "s"),
        panel("발행 포기 증가", "moduta:failed{"+S+"}", note=counter),
        panel("재시도 이동 증가", 'moduta:moved{'+S+',topic=~"$topic",to="retry"}', note=counter,
              legend=BASE+" · {{topic}}"),
        panel("DLT 유입 증가 · 잔여 미확인", 'moduta:moved{'+S+',topic=~"$topic",to="dlt"}',
              legend=BASE+" · {{topic}}", note=counter),
        panel("첫 이동 관측 · 신규 여부 대조", 'moduta:first_seen{'+S+',topic=~"$topic"}',
              legend=BASE+" · {{topic}}"),
        panel("파티션 수 불일치 · 1 이상", "moduta_kafka_partition_mismatch{"+T+"}", legend=TOPIC),
        panel("관측 오류 · 누락 사유", "moduta_kafka_error{"+P+"}", legend=PART+" · {{reason}}"),
        panel("마지막 완전 수집 이후", "time()-moduta_kafka_last_success_seconds{"+ENV+"}", "s", "경과"),
        panel("업무 대상 수집 · 파드", 'up{job="backend",'+FILTER+'}', "bool", BASE+" · {{pod}}"),
        *[panel(title, "moduta_kafka_"+name+"{"+P+"}", legend=PART) for title, name in
          [("로그 시작", "log_start"), ("로그 끝", "log_end"), ("커밋 위치", "committed")]]]
    incidents = [
        panel("발생 중", "count("+alerts+"})", legend="현재"),
        *[panel(key, "count("+alerts+',severity="'+key.lower()+'"})', legend=key) for key in ("Warning","Critical")],
        panel("현재 경보 · 담당", alerts+"}", legend=BASE+" · {{alertname}} · {{team}}"),
        panel("서비스 오류율", "moduta:errors{"+S+"}", "percentunit"),
        panel("응답 P95", "moduta:p95_seconds{"+S+"}", "s"),
        panel("Pod 준비 상태", 'kube_pod_status_ready{condition="true",'+FILTER+'}', "bool", "{{pod}}"),
        panel("재시작 증가 · 5분", "increase(kube_pod_container_status_restarts_total{"+FILTER+"}[5m])",
              legend="{{pod}} · {{container}}"),
        *[panel(title+" 압박", "moduta:"+name+"_pressure{"+ENV+"}", "percentunit","{{node}}")
          for title, name in [("CPU", "cpu"), ("메모리", "memory")]],
        panel("Kafka 처리 지연", "moduta:partition_lag{"+P+"}", legend=PART),
        panel("Outbox 최장 대기", "moduta:oldest_seconds{"+S+"}", "s"),
        panel("대상 수집 실패", "1-up{"+S+"}", legend="{{job}} · {{instance}}"),
        panel("알림 전달 실패 · 5분", "sum(increase(alertmanager_notifications_failed_total{"+ENV+"}[5m]))",
              legend="전달 실패"),
        panel("해제 후보 · 5분 전 대비 소멸", "("+alerts+"} offset 5m) unless "+alerts+"}",
              legend=BASE+" · {{alertname}}", note="수집·해제 통지와 대조. 영구 이력 아님.")]
    docs = {}
    for key, title, panels in [("stream", "Kafka와 Outbox", stream), ("incidents", "장애 현황과 복구", incidents)]:
        doc = board(key, title, [p[:4] for p in panels])
        variables = doc["templating"]["list"]
        for name, text in [("consumer_group","소비 그룹"), ("topic","토픽"), ("partition","파티션")]:
            variables.append(dict(variables[0], name=name, label=text, query=f"label_values({name})"))
        for item, spec in zip(doc["panels"], panels):
            item["targets"][0]["legendFormat"] = spec[4]
        docs[doc["uid"]+".json"] = json.dumps(doc, ensure_ascii=False, indent=2)+"\n"
    return docs
