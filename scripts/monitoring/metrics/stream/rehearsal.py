"""Runs inside the isolated rehearsal network, never in the observer image."""
import json
import sys
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from confluent_kafka import KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic

import broker
from integration import connect
import store
from contract import sample
from collector import SUFFIXES

ROOT = broker.TOPICS[0]
RETRY = ROOT+"."+broker.GROUP+".retry-1000"
DLT = broker.dead_letter(ROOT)
TOTAL = Path("/tmp/total")
COUNTERS = Path("/tmp/counters")


def enqueue(db):
    event = sample("001")
    store.prepare(db, event)
    with db.transaction():
        store.finish(db, event)


def relay(db, partition=0, failure=None):
    with db.transaction():
        row = store.claim(db, "001")
        assert row
        producer = Producer({**broker.CONFIG, "message.timeout.ms": 2500}) if failure else broker.producer()
        try:
            if failure == "permanent":
                # Model the last non-retriable serialization failure after ten prior attempts.
                assert row["attempt_count"] == 10
                raise ValueError("synthetic rejection")
            broker.send(producer, ROOT, row["message_key"], store.envelope(row), partition=partition)
        except (ValueError, KafkaException) as exc:
            assert (failure == "temporary" and isinstance(exc, KafkaException)) or (
                    failure == "permanent" and isinstance(exc, ValueError))
            result = store.failed(db, row, temporary=failure == "temporary")
            assert result["status"] == ("PENDING" if failure == "temporary" else "FAILED")
            return
        assert not failure
        store.sent(db, row)


def consume(db, n):
    reader = broker.Reader()
    try:
        for _ in range(n):
            msg = reader.read()
            args = msg.topic(), msg.key().decode(), json.loads(msg.value())
            with db.transaction():
                assert store.consume(db, *args) == "credited"
            with db.transaction():
                assert store.consume(db, *args) == "duplicate-business"
            reader.commit(msg)
            assert reader.committed(msg) == msg.offset()+1
    finally:
        reader.close()
    count = int(TOTAL.read_text())+n
    for sql in ["count(*) from central.ledger", "sum(increments) from central.balance",
                "count(*) from seoul.outbox_event where status='SENT'"]:
        assert db.execute("select "+sql.replace(" from ", " as n from ")).fetchone()["n"] == count
    TOTAL.write_text(str(count))


def move(destination, count, fail=False):
    counts = json.loads(COUNTERS.read_text())
    producer = broker.producer(unavailable=fail)
    for _ in range(count):
        event = sample()
        try:
            broker.send(producer, destination, event["payload"]["rentalId"], event, partition=0)
        except KafkaException:
            assert fail
            return
        assert not fail
        counts[destination] = counts.get(destination, 0)+1
    temp = COUNTERS.with_suffix(".new")
    temp.write_text(json.dumps(counts))
    temp.replace(COUNTERS)


class Metrics(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        lines = []
        if self.path in ("/a", "/b"):
            with store.connect() as db:
                stats = db.execute("""
                    select count(*) as pending,
                           coalesce(extract(epoch from now()-min(created_at)),0) as age
                    from seoul.outbox_event where status='PENDING'
                """).fetchone()
            lines = [f'moduta_outbox_pending {stats["pending"]}',
                     f'moduta_outbox_oldest_pending_seconds {stats["age"]}',
                     'moduta_outbox_failed_total '+str(int(self.path == "/a" and Path("/tmp/failed").exists()))]
        elif self.path == "/central":
            for topic, n in json.loads(COUNTERS.read_text()).items():
                why = "dlt" if topic == DLT else "retry"
                lines.append(f'moduta_event_moved_total{{topic="{topic}",to="{why}"}} {n}')
        elif self.path == "/daejeon":
            lines = ["moduta_outbox_pending 0", "moduta_outbox_oldest_pending_seconds 0",
                     "moduta_outbox_failed_total 0"]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(("\n".join(lines)+"\n").encode())


def run(action):
    if action == "serve":
        HTTPServer(("", 8082), Metrics).serve_forever()
    with broker.ready(connect) as db:
        if action == "init":
            store.initialize(db)
            broker.create_topics()
            admin = AdminClient(broker.CONFIG)
            topics = [NewTopic(ROOT+"."+broker.GROUP+"."+suffix, 3, 1) for suffix in SUFFIXES[:-1]]
            for future in admin.create_topics(topics, request_timeout=15).values():
                future.result(20)
            TOTAL.write_text("0")
            COUNTERS.write_text("{}")
            for i in range(3):
                enqueue(db)
                relay(db, i)
            consume(db, 3)
        elif action == "publish":
            for _ in range(int(sys.argv[2])):
                enqueue(db)
                relay(db)
        elif action == "consume":
            consume(db, int(sys.argv[2]))
        elif action == "outage":
            enqueue(db)
            db.execute("update seoul.outbox_event set attempt_count=10 where status='PENDING'")
            relay(db, failure="temporary")
            assert db.execute("select count(*) as n from seoul.outbox_event "
                              "where status='PENDING' and attempt_count=11").fetchone()["n"] == 1
        elif action == "resume":
            # Advance the due time only in this disposable synthetic schema.
            db.execute("update seoul.outbox_event set next_attempt_at=now() where status='PENDING'")
            relay(db)
            consume(db, 1)
        elif action == "abandon":
            enqueue(db)
            db.execute("update seoul.outbox_event set attempt_count=10 where status='PENDING'")
            relay(db, failure="permanent")
            Path("/tmp/failed").touch()
        elif action == "retry":
            move(RETRY, int(sys.argv[2]))
        elif action == "dead":
            move(DLT, 1)
        elif action == "reject":
            move(DLT, 1, True)
        else:
            raise ValueError("unsupported rehearsal")


if __name__ == "__main__":
    try:
        run(sys.argv[1])
    except Exception as failure:
        print("rehearsal failed", sys.argv[1], type(failure).__name__, traceback.extract_tb(failure.__traceback__)[-1].lineno, file=sys.stderr, flush=True)
        raise SystemExit(1) from None
