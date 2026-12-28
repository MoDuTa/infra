"""Two regional writers and a central consumer, using independent DB sessions."""

from pathlib import Path

import psycopg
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


def snapshot(db, event):
    with db.transaction():
        regional(db, event["tenantId"])
        return db.execute("""
            SELECT (SELECT count(*) FROM rental_end_record WHERE rental_id=%(key)s) AS history,
                   (SELECT ended_at IS NOT NULL FROM rental WHERE rental_id=%(key)s) AS ended,
                   (SELECT count(*) FROM outbox_event WHERE event_id=%(id)s) AS events,
                   (SELECT status FROM outbox_event WHERE event_id=%(id)s) AS status,
                   (SELECT attempt_count FROM outbox_event WHERE event_id=%(id)s) AS attempts,
                   (SELECT sent_at FROM outbox_event WHERE event_id=%(id)s) AS sent_at,
                   (SELECT next_attempt_at FROM outbox_event WHERE event_id=%(id)s) AS next_attempt_at
        """, {"key": event["payload"]["rentalId"], "id": event["eventId"]}).fetchone()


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
    attempt = row["attempt_count"] + 1
    terminal = attempt > 10 and not temporary
    delay = (1, 5, 30, 300)[min(attempt - 1, 3)]
    db.execute("""
        UPDATE outbox_event SET attempt_count=%s, status=%s,
            next_attempt_at=clock_timestamp()+make_interval(secs => %s)
        WHERE event_id=%s
    """, (attempt, "FAILED" if terminal else "PENDING",
          None if terminal else delay, row["event_id"]))


def consume(db, topic, key, event):
    """Call inside a single transaction. Kafka offset storage is intentionally separate."""
    validate(topic, key, event)
    kind, rental, correction = business_key(event)
    eid, p = event["eventId"], event["payload"]
    if not db.execute("""
        INSERT INTO central.processed_event (event_id,event_type,processed_at) VALUES (%s,%s,now())
        ON CONFLICT (event_id) DO NOTHING RETURNING event_id
    """, (eid, kind)).fetchone():
        return "duplicate-event"
    if not db.execute("""
        INSERT INTO central.decision VALUES (%s,%s,%s)
        ON CONFLICT (rental_id, correction) DO NOTHING RETURNING event_id
    """, (rental, correction, eid)).fetchone():
        return "duplicate-business"
    if not correction and db.execute("""
        SELECT 1 FROM central.decision WHERE rental_id=%s AND correction
    """, (rental,)).fetchone():
        return "history-only"
    if not eligible(p):
        return "ineligible"
    if not db.execute("""
        INSERT INTO central.ledger VALUES (%s,%s,%s,%s)
        ON CONFLICT (rental_id) DO NOTHING RETURNING event_id
    """, (rental, eid, p["userId"], event["tenantId"])).fetchone():
        return "already-credited"
    db.execute("""
        INSERT INTO central.balance VALUES (%s,1)
        ON CONFLICT (user_id) DO UPDATE SET increments=central.balance.increments+1
    """, (p["userId"],))
    return "credited"


def results(db, event):
    p = event["payload"]
    return db.execute("""
        SELECT (SELECT count(*) FROM central.processed_event WHERE event_id=%(eid)s) AS processed,
               (SELECT count(*) FROM central.decision WHERE rental_id=%(rental)s) AS decisions,
               (SELECT count(*) FROM central.ledger WHERE event_id=%(eid)s) AS applied,
               (SELECT count(*) FROM central.ledger WHERE rental_id=%(rental)s) AS credits,
               coalesce((SELECT increments FROM central.balance WHERE user_id=%(user)s),0) AS increments
    """, dict(eid=event["eventId"], rental=p["rentalId"], user=p["userId"])).fetchone()
