"""Offline Tenant ↔ infrastructure event contracts. No Kafka connection or ACL writes."""

import argparse
import re
from dataclasses import dataclass
from datetime import datetime

from catalog import require
from policy import canonical, encode


@dataclass(frozen=True)
class Topic:
    fields: tuple[str, ...]
    duplicates: str
    enums: tuple[tuple[str, tuple[str, ...]], ...] = ()
    reference: str | None = None
    proposal: str | None = None


JOB = ("tenantId", "jobId")
WORK = JOB + ("jobType",)
JOB_TYPES = ("jobType", ("DEPLOY", "TEARDOWN"))
OUTCOME = ("result", "failureReason", "checkedAt")
ROUTES = ("tenantId", "endAppliedNo", "verifyRound")
TOPICS = {
    "central.tenant.deployment-requested": Topic(
        WORK, "동일 작업은 한 번만 실행. 중단·철거 이력 우선", (JOB_TYPES,), "EV-TNT-06"),
    "central.tenant.deployment-cancel-requested": Topic(
        JOB + ("requestedAt",), "같은 요청은 최초 중단 결과 보존 제안. 별도 요청은 새 eventId 사용",
        proposal="EV-TNT-07"),
    "central.tenant.deployment-result-resend-requested": Topic(
        WORK + ("requestedAt",), "기록된 철거 결과만 재전송. 철거 재실행 금지",
        (("jobType", ("TEARDOWN",)),), proposal="EV-TNT-08"),
    "central.infra.deployment-result": Topic(
        WORK + OUTCOME, "대기 중인 동일 지자체·작업·종류에 한 번만 반영",
        (JOB_TYPES, ("result", ("COMPLETED", "FAILED"))), "EV-INF-01"),
    "central.infra.deployment-recovered": Topic(
        JOB + ("recoveredAt",), "기존 실패 작업별로 기록. 재배포에는 새 작업 번호 사용",
        proposal="EV-INF-02"),
    "central.infra.deployment-cancel-result": Topic(
        JOB + ("requestEventId",) + OUTCOME, "원 중단 요청의 eventId와 작업을 대조해 한 번만 반영",
        (("result", ("CANCELLED", "ALREADY_COMPLETED", "ALREADY_FAILED", "CANCEL_FAILED")),),
        proposal="EV-INF-03"),
    "central.infra.gateway-routes-verified": Topic(
        ROUTES + ("gatewayResults", "evidenceId", "verifiedAt"), "무효화된 증빙의 재수용 금지",
        proposal="EV-INF-04"),
    "central.infra.gateway-routes-invalidated": Topic(
        ROUTES + ("evidenceId", "reason", "invalidatedAt"), "해당 증빙만 무효화. 선도착 이력 유지",
        (("reason", ("CONFIG_CHANGED", "ROLLBACK", "POD_REPLACED")),), proposal="EV-INF-05"),
}
REQUEST, CANCEL, RESEND, RESULT, RECOVERED, CANCEL_RESULT, VERIFIED, INVALIDATED = TOPICS


def _check_numbers():
    """A proposed number must not shadow an assigned number or another proposal."""
    seen = set()
    for name, rule in TOPICS.items():
        require((rule.reference is None) != (rule.proposal is None), "ambiguous event number status")
        number = rule.reference if rule.reference is not None else rule.proposal
        sender = {"central.tenant": "TNT", "central.infra": "INF"}.get(name.rpartition(".")[0])
        require(sender and type(number) is str and re.fullmatch(f"EV-{sender}-[0-9]{{2}}", number),
                "event number does not match publisher")
        require(number not in seen, "duplicate event number")
        seen.add(number)


def access_contract():
    """Review-only topic rights. No identities, group grants or enabled principal."""
    _check_numbers()
    topics = {}
    for name, rule in TOPICS.items():
        producer = name.split(".")[1]
        consumer = "infra" if producer == "tenant" else "tenant"
        topics[name] = dict(producer=producer, consumer=consumer, key="tenantId",
                            operations={producer: ["Write"], consumer: ["Read"]},
                            reference=rule.reference, proposal=rule.proposal, required=list(rule.fields),
                            enums={field: list(values) for field, values in rule.enums},
                            duplicates=rule.duplicates)
    return dict(enabled=False, protocol="SASL_SSL", mechanism="SCRAM-SHA-512",
                principals={s: dict(account=None, consumerGroup=None) for s in ("tenant", "infra")},
                topics=topics)


def validate_access(candidate):
    require(canonical(candidate) == canonical(access_contract()), "unapproved Kafka access contract")


def topic_table():
    contract = access_contract()
    lines = ["| 번호와 상태 | 토픽 | 발신 Write | 수신 Read | 키 | 필수 payload | 허용값 | 중복 처리 | 운영 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, row in contract["topics"].items():
        label = f"확정 {row['reference']}" if row["reference"] else f"제안 {row['proposal']}"
        enums = " / ".join(f"{field} " + ", ".join(options) for field, options in row["enums"].items())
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


def check_tenant_id(value):
    require(type(value) is str and re.fullmatch("[0-9]{3}", value) and value != "000",
            "invalid tenant number")


def check_payload(topic_name, payload):
    require(type(topic_name) is str and topic_name in TOPICS, "unapproved topic")
    rule = TOPICS[topic_name]
    require(type(payload) is dict and set(payload) == set(rule.fields), "unexpected payload fields")
    check_tenant_id(payload["tenantId"])
    for field, choices in rule.enums:
        require(type(payload[field]) is str and payload[field] in choices, "unexpected " + field)
    for field, value in payload.items():
        if field.endswith("At"):
            check_time(value)
        elif field == "jobId":
            check_job_id(value)
        elif field == "evidenceId":
            require(type(value) is str and value.isprintable() and re.fullmatch(r"\S+", value),
                    "invalid evidence id")
        elif field == "requestEventId":
            _event_id(value)
        elif field in ("endAppliedNo", "verifyRound"):
            require(type(value) is int and 0 < value < 2**53, "invalid revision")
        elif field == "gatewayResults":
            from tenant_checks import check_results
            check_results(value)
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
    """Only offline rehearsals may substitute a proposal for an assigned event type."""
    require(type(topic) is str and topic in TOPICS, "unapproved topic")
    _check_numbers()
    return TOPICS[topic].reference or TOPICS[topic].proposal


def validate_event(topic: str, key: str, event: dict) -> None:
    require(type(event) is dict and set(event) == {
        "eventId", "eventType", "schemaVersion", "occurredAt", "tenantId", "payload"
    }, "unexpected event envelope")
    _event_id(event["eventId"])
    check_time(event["occurredAt"])
    check_tenant_id(key)
    check_tenant_id(event["tenantId"])
    check_payload(topic, event["payload"])
    require(event["tenantId"] == key == event["payload"]["tenantId"], "tenant mismatch")
    require(event["eventType"] == simulation_type(topic), "event type mismatch")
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
