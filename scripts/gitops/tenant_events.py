"""Offline Tenant ↔ infrastructure event contracts. No Kafka connection or ACL writes."""

import argparse
import re
from dataclasses import dataclass
from datetime import datetime

from catalog import require
from policy import canonical, check_tenant_id, encode
from tenant_handover import CENTRAL_OUTCOME, check_scope
from tenant_kafka import INFRA_SOURCES, TENANT_SOURCES, kafka_contract


@dataclass(frozen=True)
class Topic:
    reference: str
    fields: tuple[str, ...]
    duplicates: str
    enums: tuple[tuple[str, tuple[str, ...]], ...] = ()


JOB = ("tenantId", "jobId")
WORK = JOB + ("jobType",)
JOB_TYPES = ("jobType", ("DEPLOY", "TEARDOWN"))
OUTCOME = ("result", "failureReason", "checkedAt")
ROUTES = ("tenantId", "endAppliedNo", "verifyRound")
OBSERVATION = ROUTES + ("verificationType", "observationId", "deploymentEvidenceId", "evidenceId")
REQUEST, CANCEL, RESEND = TENANT_SOURCES
RESULT, RECOVERED, CANCEL_RESULT, VERIFIED, INVALIDATED = INFRA_SOURCES
TOPICS = {
    REQUEST: Topic(
        "EV-TNT-06", WORK, "동일 작업은 한 번만 실행. 중단·철거 이력 우선", (JOB_TYPES,)),
    CANCEL: Topic(
        "EV-TNT-07", JOB + ("requestedAt",), "같은 요청은 최초 중단 결과 보존. 별도 요청은 새 eventId 사용"),
    RESEND: Topic(
        "EV-TNT-08", WORK + ("requestedAt",), "기록된 철거 결과만 재전송. 철거 재실행 금지",
        (("jobType", ("TEARDOWN",)),)),
    RESULT: Topic(
        "EV-INF-01", WORK + OUTCOME, "대기 중인 동일 지자체·작업·종류에 한 번만 반영",
        (JOB_TYPES, ("result", ("COMPLETED", "FAILED")))),
    RECOVERED: Topic(
        "EV-INF-02", JOB + ("recoveredAt",), "실패 작업별 최초 유효 recoveredAt 유지. 재배포에는 새 작업 번호 사용"),
    CANCEL_RESULT: Topic(
        "EV-INF-03", JOB + ("requestEventId",) + OUTCOME, "원 중단 요청의 eventId와 작업을 대조해 한 번만 반영",
        (("result", ("CANCELLED", "ALREADY_COMPLETED", "ALREADY_FAILED", "CANCEL_FAILED")),)),
    VERIFIED: Topic(
        "EV-INF-04", OBSERVATION + ("gatewayResults", "verifiedAt"), "무효화된 증빙의 재수용 금지",
        (("verificationType", tuple(CENTRAL_OUTCOME)),)),
    INVALIDATED: Topic(
        "EV-INF-05", ROUTES + ("evidenceId", "reason", "invalidatedAt"), "해당 증빙만 무효화. 선도착 이력 유지",
        (("reason", ("CONFIG_CHANGED", "ROLLBACK", "POD_REPLACED", "HISTORY_ACCESS_CHANGED")),)),
}


def _check_numbers():
    """Check both the complete mapping and the publisher, including same-side swaps."""
    require(set(TOPICS) == set(TENANT_SOURCES + INFRA_SOURCES), "unexpected event inventory")
    for names, sender, prefix, first in ((TENANT_SOURCES, "tenant", "TNT", 6),
                                         (INFRA_SOURCES, "infra", "INF", 1)):
        for index, name in enumerate(names, first):
            require(name.startswith(f"central.{sender}.")
                    and TOPICS[name].reference == f"EV-{prefix}-{index:02d}",
                    "event number does not match topic and publisher")


def access_contract():
    """Review the eight event directions separately from broker and replay permissions."""
    _check_numbers()
    topics = {}
    for name, rule in TOPICS.items():
        producer = name.split(".")[1]
        consumer = "infra" if producer == "tenant" else "tenant"
        topics[name] = dict(producer=producer, consumer=consumer, key="tenantId",
                            operations={producer: ["Write"], consumer: ["Read"]},
                            reference=rule.reference, required=list(rule.fields),
                            enums={field: list(values) for field, values in rule.enums},
                            duplicates=rule.duplicates)
    return kafka_contract(topics)


def validate_access(candidate):
    require(canonical(candidate) == canonical(access_contract()), "unapproved Kafka access contract")


def topic_table():
    contract = access_contract()
    lines = ["| 번호와 상태 | 토픽 | 발신 Write | 수신 Read | 키 | 필수 payload | 허용값 | 중복 처리 | 운영 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, row in contract["topics"].items():
        label = f"확정 {row['reference']}"
        enums = " / ".join(f"{field} " + ", ".join(options) for field, options in row["enums"].items())
        if name == VERIFIED:
            enums = enums.replace("EXPIRED_ONLY", "EXPIRED_ONLY (로컬 모의)")
        lines.append("| " + " | ".join([label, f"`{name}`", row["producer"], row["consumer"], row["key"],
                                        ", ".join(row["required"]), enums or "없음", row["duplicates"],
                                        "활성" if contract["enabled"] else "비활성"]) + " |")
    return "\n".join(lines)


def check_time(value):
    require(type(value) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+09:00", value),
        "expected ISO 8601 timestamp with +09:00 offset")
    return datetime.fromisoformat(value)


def check_job_id(value):
    require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value), "invalid Tenant job id")


def _event_id(value):
    require(type(value) is str and re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", value),
        "expected lowercase UUIDv7 event id")


def check_payload(topic_name, payload):
    require(type(topic_name) is str and topic_name in TOPICS, "unapproved topic")
    rule = TOPICS[topic_name]
    require(type(payload) is dict and set(payload) == set(rule.fields), "unexpected payload fields")
    check_tenant_id(payload["tenantId"])
    for field, choices in rule.enums:
        require(type(payload[field]) is str and payload[field] in choices, "unexpected " + field)
    if topic_name == VERIFIED:
        check_scope(payload["verificationType"], payload["endAppliedNo"], payload["verifyRound"],
                    payload["deploymentEvidenceId"])
    for field, value in payload.items():
        if field.endswith("At"):
            check_time(value)
        elif field == "jobId":
            check_job_id(value)
        elif field in ("evidenceId", "observationId"):
            require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]+", value),
                    "invalid evidence id")
        elif field == "requestEventId":
            _event_id(value)
        elif field == "verifyRound" and value is None:
            # EV-INF-04 proves the exception via check_scope. A first-arriving
            # EV-INF-05 is a tombstone only, never proof of non-deployment.
            require(topic_name in (VERIFIED, INVALIDATED), "missing verification round")
        elif field in ("endAppliedNo", "verifyRound"):
            require(type(value) is int and 0 < value < 2**53, "invalid revision")
        elif field == "gatewayResults":
            from tenant_checks import check_results
            check_results(value, payload["verificationType"])
            confirmed = check_time(payload["verifiedAt"])
            require(all(check_time(row["checkedAt"]) <= confirmed for row in value),
                    "Gateway observation after confirmation")
        elif field == "failureReason":
            result = payload["result"]
            if result in ("FAILED", "CANCEL_FAILED") or (result == "ALREADY_FAILED" and value is not None):
                require(type(value) is str and value.strip(), "failure reason required")
            else:
                require(value is None, "failure reason on successful operation")


def simulation_type(topic):
    """Offline rehearsals accept the same assigned numbers as the agreed contract."""
    require(type(topic) is str and topic in TOPICS, "unapproved topic")
    _check_numbers()
    return TOPICS[topic].reference


def validate_event(topic: str, key: str, event: dict) -> None:
    require(type(event) is dict and set(event) == {
        "eventId", "eventType", "schemaVersion", "occurredAt", "tenantId", "payload"
    }, "unexpected event envelope")
    _event_id(event["eventId"])
    occurred = check_time(event["occurredAt"])
    check_tenant_id(key)
    check_tenant_id(event["tenantId"])
    check_payload(topic, event["payload"])
    require(event["tenantId"] == key == event["payload"]["tenantId"], "tenant mismatch")
    require(event["eventType"] == simulation_type(topic), "event type mismatch")
    if topic in (VERIFIED, INVALIDATED):
        effective = "verifiedAt" if topic == VERIFIED else "invalidatedAt"
        require(occurred >= check_time(event["payload"][effective]), "event precedes Gateway decision")
    require(type(event["schemaVersion"]) is int and event["schemaVersion"] == 1, "unsupported schema")
    require(event["eventId"] != event["payload"].get("requestEventId"), "request id reused as response")


def check_cancel_reply(key, request, reply):
    """Match both messages against the recorded cancellation before accepting a reply."""
    validate_event(CANCEL, key, request)
    validate_event(CANCEL_RESULT, key, reply)
    require(reply["payload"]["requestEventId"] == request["eventId"]
            and reply["payload"]["jobId"] == request["payload"]["jobId"],
            "unrelated cancellation result")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("view", choices=["candidate", "table"])
    args = parser.parse_args()
    access = access_contract()
    validate_access(access)
    print(topic_table() if args.view == "table" else encode(access).rstrip())
