"""Rent API §4.3 and a synthetic, two-region return for the local rehearsal."""

import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import UUID


KST = timezone(timedelta(hours=9))
TENANTS = ("001", "002")
REASONS = ("RETURNED", "ADMIN_RETURN", "THEFT_CONVERTED", "THEFT_REPORTED", "ADMIN_CLOSED")
_lock = Lock()
_last_ms = -1
_sequence = 0


def new_id() -> str:
    """UUIDv7 for fixtures, ordered even when two Outbox inserts share a millisecond."""
    global _last_ms, _sequence
    with _lock:
        now = time.time_ns() // 1_000_000
        if now > _last_ms:
            _last_ms, _sequence = now, secrets.randbits(12)
        else:
            _sequence += 1
            if _sequence == 4096:
                _last_ms += 1
                _sequence = 0
        high = (_last_ms << 16) | 0x7000 | _sequence
        return str(UUID(int=(high << 64) | (2 << 62) | secrets.randbits(62)))


def topic_for(tenant: str) -> str:
    if tenant not in TENANTS:
        raise ValueError("unsupported tenantId")
    return f"{tenant}.rental.ride-ended"


def sample(tenant="001") -> dict:
    topic_for(tenant)
    now = datetime.now(KST).replace(microsecond=0)
    started = now - timedelta(minutes=20)
    payload = {
        "rentalId": f"{tenant}-{new_id()}",
        "userId": new_id(),
        "bikeNo": f"{tenant}-000123",
        "startedAt": started.isoformat(),
        "rentStationId": f"{tenant}-{new_id()}",
        "dueAt": (started + timedelta(hours=1)).isoformat(),
        "endedAt": (now - timedelta(seconds=5)).isoformat(),
        "returnStationId": f"{tenant}-{new_id()}",
        "endReason": "RETURNED",
        "isLateReturn": False,
        "isNoCharge": False,
        "isCorrection": False,
    }
    return {
        "eventId": new_id(), "eventType": "EV-RNT-03", "schemaVersion": 1,
        "occurredAt": now.isoformat(), "tenantId": tenant, "payload": payload,
    }


def theft_pair(late=False):
    """A delayed terminal report corrects a conversion recorded after the due time."""
    event = sample()
    p = event["payload"]
    now = datetime.fromisoformat(event["occurredAt"])
    start = now - timedelta(hours=26)
    due = start + timedelta(hours=1)
    p.update(startedAt=start.isoformat(), dueAt=due.isoformat(),
             endedAt=(due + timedelta(hours=24)).isoformat(), isLateReturn=True,
             endReason="THEFT_CONVERTED", returnStationId=None)
    # The lock happened before conversion, but its evidence reached Rental later.
    lock = start + timedelta(minutes=75 if late else 20)
    corrected = dict(p, endedAt=lock.isoformat(), endReason="RETURNED", isCorrection=True,
                     isLateReturn=late, returnStationId=f"001-{new_id()}")
    return dict(event, occurredAt=p["endedAt"]), dict(event, eventId=new_id(), payload=corrected)


class RegionMismatch(ValueError):
    """The source topic and envelope disagree, independent of delivery attempts."""


def _uuid7(value, field, prefix=""):
    if not isinstance(value, str) or not value.startswith(prefix):
        raise ValueError(field)
    suffix = value[len(prefix):]
    identifier = UUID(suffix)
    if identifier.version != 7 or str(identifier) != suffix:
        raise ValueError(field)


def _timestamp(value):
    pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?\+09:00"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("expected ISO 8601 timestamp in KST")
    return datetime.fromisoformat(value)


def business_key(event: dict) -> tuple:
    """Keep fee revisions and return corrections in separate domains (True == 1)."""
    kind = event.get("eventType")
    payload = event.get("payload")
    if not isinstance(payload, dict) or not isinstance(payload.get("rentalId"), str):
        raise ValueError("missing rentalId")
    if kind == "EV-RNT-03" and type(payload.get("isCorrection")) is bool:
        return kind, payload["rentalId"], payload["isCorrection"]
    if kind == "EV-RNT-02" and type(payload.get("feeRevision")) is int and payload["feeRevision"] >= 1:
        return kind, payload["rentalId"], payload["feeRevision"]
    raise ValueError("invalid business key")


def validate(topic: str, key: str, event: dict) -> None:
    """Check known fields without discarding compatible envelope or payload additions."""
    if not isinstance(event, dict) or event.get("eventType") != "EV-RNT-03":
        raise ValueError("expected EV-RNT-03")
    if type(event.get("schemaVersion")) is not int or event["schemaVersion"] != 1:
        raise ValueError("unsupported schemaVersion")
    tenant = event.get("tenantId")
    if topic != topic_for(tenant):
        raise RegionMismatch("topic and tenantId differ")
    _uuid7(event.get("eventId"), "eventId")
    occurred = _timestamp(event.get("occurredAt"))
    _, rental_id, correction = business_key(event)
    if rental_id != key:
        raise ValueError("message key and rentalId differ")
    p = event["payload"]
    _uuid7(p.get("userId"), "userId")
    _uuid7(rental_id, "rentalId", tenant + "-")
    _uuid7(p.get("rentStationId"), "rentStationId", tenant + "-")
    bike = p.get("bikeNo")
    if not isinstance(bike, str) or not re.fullmatch(tenant + r"-(?!000000)[0-9]{6}", bike):
        raise ValueError("bikeNo")
    for field in ("isLateReturn", "isNoCharge"):
        if type(p.get(field)) is not bool:
            raise ValueError(field)
    reason = p.get("endReason")
    if reason not in REASONS or (correction and reason != "RETURNED"):
        raise ValueError("endReason or correction")
    if reason in ("RETURNED", "ADMIN_RETURN"):
        _uuid7(p.get("returnStationId"), "returnStationId", tenant + "-")
    elif p.get("returnStationId") is not None:
        raise ValueError("unexpected returnStationId")
    started, due, ended = (_timestamp(p.get(f)) for f in ("startedAt", "dueAt", "endedAt"))
    if not (started <= ended <= occurred and started < due):
        raise ValueError("inconsistent rental timestamps")
    # The grace period belongs to Rental. Passing dueAt alone does not prove lateness.
    if reason == "THEFT_CONVERTED" and (ended <= due or not p["isLateReturn"]):
        raise ValueError("conversion must be overdue")
    if p["isLateReturn"] and ended <= due:
        raise ValueError("inconsistent isLateReturn")


def eligible(payload: dict) -> bool:
    """Only the basic F-MIL-06 conditions for an already validated return."""
    duration = _timestamp(payload["endedAt"]) - _timestamp(payload["startedAt"])
    return (payload["endReason"] == "RETURNED" and not payload["isLateReturn"]
            and duration >= timedelta(minutes=5))
