"""Two regional writers and a central consumer, using independent DB sessions."""

from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from contract import KST, business_key, eligible, topic_for, validate

REGIONS = {"001": "seoul", "002": "daejeon"}


def connect():
    return psycopg.connect(
        host="db", dbname="rehearsal", user="postgres", connect_timeout=3,
        autocommit=True, row_factory=dict_row,
        options="-c timezone=Asia/Seoul -c lock_timeout=3000 -c statement_timeout=5000",
    )


def initialize(db):
    with db.transaction():
        for name in (*REGIONS.values(), "central"):
            db.execute(f"CREATE SCHEMA {name}")
            db.execute(f"SET LOCAL search_path TO {name}")
            file = "central" if name == "central" else "regional"
            db.execute(Path(f"sql/{file}.sql").read_text())


def regional(db, tenant):
    # Fixed allowlist, never a schema name taken directly from a record.
    db.execute(f"SET LOCAL search_path TO {REGIONS[tenant]}")


def prepare(db, event):
    with db.transaction():
        regional(db, event["tenantId"])
        db.execute("INSERT INTO rental (rental_id) VALUES (%s)", (event["payload"]["rentalId"],))


def enqueue(db, event):
    tenant, p = event["tenantId"], event["payload"]
    topic, key = topic_for(tenant), p["rentalId"]
    validate(topic, key, event)
    db.execute("""
        INSERT INTO outbox_event (event_id, event_type, schema_version, topic, message_key,
                                 tenant_id, payload, occurred_at, status, attempt_count, next_attempt_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'PENDING',0,now())
    """, (event["eventId"], event["eventType"], event["schemaVersion"], topic, key,
          tenant, Jsonb(p), event["occurredAt"]))


def finish(db, event):
    """The caller owns the transaction so the test can observe it before commit."""
    p = event["payload"]
    regional(db, event["tenantId"])
    if not db.execute("""
        UPDATE rental SET ended_at=%s WHERE rental_id=%s AND ended_at IS NULL
        RETURNING rental_id
    """, (p["endedAt"], p["rentalId"])).fetchone():
        raise ValueError("rental not open")
    db.execute("INSERT INTO rental_end_record VALUES (%s,%s,%s)",
               (p["rentalId"], event["eventId"], p["endedAt"]))
    enqueue(db, event)


def snapshot(db, event, original=None):
    """Read the first return and this relay attempt in the same SQL snapshot."""
    original = original or event
    key, tenant = event["payload"]["rentalId"], event["tenantId"]
    with db.transaction():
        regional(db, tenant)
        row = db.execute("""
            SELECT r.ended_at AS rental_end, h.ended_at AS history_end,
                   h.event_id::text AS history_id, h.rental_id,
                   f.event_id::text AS first_id, f.message_key AS first_key,
                   f.tenant_id AS first_tenant, f.payload AS first_payload,
                   o.event_id::text AS current_id, o.message_key, o.tenant_id, o.payload,
                   o.status, o.attempt_count AS attempts, o.sent_at, o.next_attempt_at
            FROM rental r
            LEFT JOIN rental_end_record h USING (rental_id)
            LEFT JOIN outbox_event f ON f.event_id=h.event_id
            LEFT JOIN outbox_event o ON o.event_id=%s
            WHERE r.rental_id=%s
        """, (event["eventId"], key)).fetchone()
    if not row:
        raise ValueError("missing rental")
    state = {k: row[k] for k in ("status", "attempts", "sent_at", "next_attempt_at")}
    state.update(history=int(row["history_id"] is not None), ended=row["rental_end"] is not None,
                 events=int(row["current_id"] is not None))
    if not any((state["history"], state["ended"], state["events"])):
        return state  # before commit or after rollback
    first = original["payload"]
    if not (row["history_id"] == row["first_id"] == original["eventId"]
            and row["current_id"] == event["eventId"]
            and row["rental_id"] == row["first_key"] == row["message_key"] == first["rentalId"] == key
            and row["tenant_id"] == row["first_tenant"] == original["tenantId"] == tenant
            and row["first_payload"] == first and not first["isCorrection"]
            and row["payload"] == event["payload"]
            and row["rental_end"] == row["history_end"] == datetime.fromisoformat(first["endedAt"])):
        raise ValueError("inconsistent rental, first history or Outbox")
    state["link"] = dict(firstEventId=row["history_id"], eventId=row["current_id"],
                         rentalId=row["rental_id"], messageKey=row["message_key"],
                         tenantId=row["tenant_id"], firstEndedAt=row["history_end"].isoformat(),
                         endedAt=row["payload"]["endedAt"], matched=True,
                         role="initial" if row["history_id"] == row["current_id"] else "following")
    return state


def claim(db, tenant):
    regional(db, tenant)
    return db.execute("""
        SELECT * FROM outbox_event o
        WHERE status='PENDING' AND next_attempt_at <= now()
          AND NOT EXISTS (
              SELECT 1 FROM outbox_event prior
              WHERE prior.status='PENDING' AND prior.topic=o.topic
                AND prior.message_key=o.message_key AND prior.event_id < o.event_id)
        ORDER BY next_attempt_at, event_id LIMIT 1 FOR UPDATE SKIP LOCKED
    """).fetchone()


def envelope(row):
    event = dict(eventId=str(row["event_id"]), eventType=row["event_type"],
                 schemaVersion=row["schema_version"], tenantId=row["tenant_id"],
                 occurredAt=row["occurred_at"].astimezone(KST).isoformat(), payload=row["payload"])
    validate(row["topic"], row["message_key"], event)
    return event


def sent(db, row):
    db.execute("""
        UPDATE outbox_event SET status='SENT', attempt_count=attempt_count+1,
            next_attempt_at=NULL, sent_at=clock_timestamp() WHERE event_id=%s
    """, (row["event_id"],))


def failed(db, row, *, temporary):
    """Return the DB scheduling instant. The caller must confirm the commit."""
    if db.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("publication failure requires an active transaction")
    attempt = row["attempt_count"] + 1
    terminal = attempt > 10 and not temporary
    delay = (1, 5, 30, 300)[min(attempt - 1, 3)]
    result = db.execute("""
        WITH failure AS MATERIALIZED (SELECT clock_timestamp() AS failed_at)
        UPDATE outbox_event AS o SET attempt_count=%s, status=%s,
            next_attempt_at=f.failed_at+make_interval(secs => %s)
        FROM failure AS f
        WHERE o.event_id=%s AND o.attempt_count=%s AND o.status='PENDING'
        RETURNING o.event_id, o.attempt_count, o.status, f.failed_at, o.next_attempt_at
    """, (attempt, "FAILED" if terminal else "PENDING",
          None if terminal else delay, row["event_id"], row["attempt_count"])).fetchone()
    if not result or result["event_id"] != row["event_id"] or result["attempt_count"] != attempt:
        raise ValueError("wrong Outbox failure candidate")
    return result


def consume(db, topic, key, event):
    """Serialize the first return and correction in the caller's DB transaction."""
    if db.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("rental decision requires an active transaction")
    validate(topic, key, event)
    _, rental, correction = business_key(event)
    eid, p = event["eventId"], event["payload"]
    args = dict(rental=rental, eid=eid, reason=p["endReason"], correction=correction,
                user=p["userId"], tenant=event["tenantId"])
    created = db.execute("""
        INSERT INTO central.rental_earn
            (rental_id,user_id,tenant_id,first_received_at,first_event_id,first_end_reason,
             correction_received_at,correction_event_id,is_correction_applied)
        VALUES (%(rental)s,%(user)s,%(tenant)s,
                CASE WHEN NOT %(correction)s THEN now() END,
                CASE WHEN NOT %(correction)s THEN %(eid)s::uuid END,
                CASE WHEN NOT %(correction)s THEN %(reason)s::text END,
                CASE WHEN %(correction)s THEN now() END,
                CASE WHEN %(correction)s THEN %(eid)s::uuid END,%(correction)s)
        ON CONFLICT (rental_id) DO NOTHING RETURNING rental_id
    """, args).fetchone()
    row = db.execute("""
        SELECT * FROM central.rental_earn WHERE rental_id=%(rental)s FOR UPDATE
    """, args).fetchone()
    if str(row["user_id"]) != p["userId"] or row["tenant_id"] != event["tenantId"]:
        raise ValueError("rental owner or region changed")
    if not created:
        if not correction:
            if row["first_received_at"]:
                return "duplicate-business"
            db.execute("""
                UPDATE central.rental_earn SET first_received_at=now(), first_event_id=%(eid)s,
                    first_end_reason=%(reason)s WHERE rental_id=%(rental)s
            """, args)
            return "history-only"
        if row["correction_received_at"]:
            return "duplicate-business"
        credited = db.execute("SELECT 1 FROM central.ledger WHERE rental_id=%s", (rental,)).fetchone()
        reconsider = not credited and row["first_end_reason"] == "THEFT_CONVERTED"
        db.execute("""
            UPDATE central.rental_earn SET correction_received_at=now(),
                correction_event_id=%(eid)s, is_correction_applied=%(reconsider)s
            WHERE rental_id=%(rental)s
        """, dict(args, reconsider=reconsider))
        if not reconsider:
            return "already-credited" if credited else "not-correctable"
    if not eligible(p):
        return "ineligible"
    db.execute("INSERT INTO central.ledger VALUES (%(rental)s,%(eid)s,%(user)s,%(tenant)s)", args)
    db.execute("""
        INSERT INTO central.balance VALUES (%s,1)
        ON CONFLICT (user_id) DO UPDATE SET increments=central.balance.increments+1
    """, (p["userId"],))
    return "credited"


def results(db, event):
    p = event["payload"]
    return db.execute("""
        SELECT e.first_event_id::text AS "firstId", e.first_end_reason AS "firstReason",
               e.correction_event_id::text AS "correctionId",
               coalesce(e.is_correction_applied,false) AS "correctionApplied",
               (l.rental_id IS NOT NULL)::int AS credits, l.event_id::text AS "creditedEvent",
               coalesce(b.increments,0) AS increments
        FROM (SELECT %(rental)s::text AS rental_id) r
        LEFT JOIN central.rental_earn e USING (rental_id)
        LEFT JOIN central.ledger l USING (rental_id)
        LEFT JOIN central.balance b ON b.user_id=%(user)s
    """, dict(rental=p["rentalId"], user=p["userId"])).fetchone()
