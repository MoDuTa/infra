"""Live failure drill inside the unprivileged probe. Only the host controls Compose."""

import json
import sys
from contextlib import ExitStack
from datetime import datetime, timezone
from time import monotonic

from confluent_kafka import KafkaError, KafkaException, Producer

import broker
import recovery_kafka as kafka
import store
from contract import TENANTS, business_key, sample, theft_pair, topic_for
from evidence import NO_CREDIT, position, require
from integration import Probe, another
from recovery_check import PARTITIONS, metrics


def now():
    return datetime.now(timezone.utc).isoformat()


def control(command):
    print(json.dumps({"command": command}), flush=True)
    require(sys.stdin.readline() == "OK\n", f"host did not confirm {command}")


class Drill(Probe):
    def __init__(self, report, stack):
        super().__init__(report, stack)
        self.case = report
        self.events = report["events"]
        self.queued = {}
        self.clock = {}
        self.session = 0

    def begin(self, name):
        self.clock[name] = monotonic()
        self.report["faults"][name] = {"startedAt": now()}

    def recovering(self, name):
        self.report["faults"][name]["recoveryStartedAt"] = now()
        self.clock[name] = monotonic()

    def recovered(self, name):
        self.report["faults"][name].update(endedAt=now(), recoverySeconds=monotonic()-self.clock[name])

    def inventory(self):
        """Collect actual IDs in each schema and both sides of the credit, not just totals."""
        db = self.other
        regional = {}
        for tenant, schema in store.REGIONS.items():
            regional[tenant] = db.execute(f"""
                SELECT o.event_id::text AS id, o.message_key AS key, o.tenant_id AS tenant,
                       o.status, o.attempt_count AS attempts, h.event_id::text AS first
                FROM {schema}.outbox_event o
                JOIN {schema}.rental_end_record h ON h.rental_id=o.message_key
                ORDER BY o.event_id
            """).fetchall()
            counts = db.execute(f"""
                SELECT (SELECT count(*) FROM {schema}.outbox_event) AS events,
                       (SELECT count(*) FROM {schema}.rental) AS rentals,
                       (SELECT count(*) FROM {schema}.rental_end_record) AS histories
            """).fetchone()
            require(counts["events"] == len(regional[tenant]) and
                    counts["rentals"] == counts["histories"] == len({r["key"] for r in regional[tenant]}),
                    "regional history or Outbox orphan")
        ledger = db.execute("""
            SELECT rental_id AS key, tenant_id AS tenant, event_id::text AS id, user_id::text AS owner
            FROM central.ledger ORDER BY rental_id
        """).fetchall()
        balances = db.execute("SELECT user_id::text AS owner, increments FROM central.balance").fetchall()
        decisions = db.execute("""
            SELECT rental_id AS key, tenant_id AS tenant, user_id::text AS owner,
                   first_event_id::text AS first, correction_event_id::text AS correction
            FROM central.rental_earn ORDER BY rental_id
        """).fetchall()
        return dict(outbox=regional, ledger=ledger, decisions=decisions,
                    balances={r["owner"]: r["increments"] for r in balances})

    def point(self, name, *, offline=False):
        point = dict(phase=name, time=now(), db=self.inventory())
        if not offline:
            point["kafka"] = kafka.offsets(self.reader is not None)
        self.report["stages"].append(point)
        print(f"observed {name}: {len(point['db']['ledger'])} credits", file=sys.stderr)
        return point.get("kafka")

    def remember(self, event, part, role):
        self.trace(event).update(role=role, businessKey=list(business_key(event)), partition=part)

    def track(self, ack):
        key = position(ack)
        require(key not in self.queued, "duplicate physical position")
        self.queued[key] = ack

    def emit(self, event, part, role, *, following=None):
        self.save(event, following=following)
        self.remember(event, part, role)
        self.track(self.publish(event, partition=part))
        if following:
            self.remember(following, part, "correction" if following["payload"]["isCorrection"] else "new-id")
            self.track(self.publish(following, partition=part))

    def batch(self, role):
        for part in range(3):
            for tenant in TENANTS:
                self.emit(sample(tenant), part, role)

    def subscribe_empty(self):
        self.reader = broker.Reader()
        self.session = 1
        deadline = monotonic() + 35
        while not self.reader.starts:
            if monotonic() >= deadline:
                raise TimeoutError("initial assignment")
            record = self.reader.client.poll(0.5)
            if record is not None:
                require(record.error() and record.error().code() == KafkaError._PARTITION_EOF,
                        "expected a fresh subscription")
        require(self.reader.starts.keys() == PARTITIONS, "incomplete initial assignment")
        self.report["sessions"].append(list(self.reader.starts.values()))

    def read_one(self, *, reject=False):
        new_session = self.reader is None
        if new_session:
            self.reader = broker.Reader()
            self.session += 1
        msg = self.reader.read()
        if new_session:
            starts = self.reader.starts
            require(starts.keys() == PARTITIONS, "incomplete assignment")
            self.report["sessions"].append(list(starts.values()))
        loc = broker.location(msg)
        ack = self.queued[position(loc)]
        data, key = json.loads(msg.value()), msg.key().decode()
        trace = self.events[ack["eventId"]]
        require(data == trace["event"] and key == ack["messageKey"] == trace["rentalId"],
                "unexpected record or key")
        before = self.reader.committed(msg)
        result = store.results(self.other, data)
        with self.db.transaction():
            decision = store.consume(self.db, msg.topic(), key, data)
        after = store.results(self.other, data)
        require(self.reader.committed(msg) == before, "premature commit")
        failure = None
        if reject:
            failure = kafka.reject_commit(self.reader.client, msg)
        else:
            self.reader.commit(msg)
            self.queued.pop(position(loc))
        committed = self.reader.committed(msg)
        require(committed == (before if reject else msg.offset()+1), "incorrect committed position")
        trace["receipts"].append(dict(ack, session=self.session, before=result, after=after,
                                      committedBefore=before, committedAfter=committed,
                                      decision=decision, failure=failure))

    def drain(self, tenant=None):
        while any(tenant is None or tp[0] == topic_for(tenant) for tp in self.queued):
            self.read_one()

    def pause_region(self):
        parts = [p for p in self.reader.client.assignment() if p.topic == topic_for("001")]
        require(len(parts) == 3, "missing Seoul assignment")
        self.begin("seoul")
        self.reader.client.pause(parts)
        self.batch("pause")
        self.drain("002")
        self.point("seoul-paused")
        self.recovering("seoul")
        self.reader.client.resume(parts)
        self.drain()
        self.point("resumed")
        self.recovered("seoul")

    def uncertain(self):
        # The test observer sees the ACK, but the relay handles a lost response.
        event = sample()
        self.save(event)
        self.remember(event, 1, "lost-response")
        with self.db.transaction():
            row = store.claim(self.db, "001")
            require(store.envelope(row) == event, "wrong Outbox candidate")
            ack = broker.send(self.writer, row["topic"], row["message_key"], event, partition=1)
            self.track(ack)
            self.trace(event)["publish"].append(dict(observed=ack, failure="response-lost"))
            store.failed(self.db, row, temporary=True)
        self.observe(event)

        # The other relay receives the ACK and crashes before updating SENT.
        event = sample("002")
        self.save(event)
        self.remember(event, 1, "before-sent")
        self.track(self.publish(event, lose_ack=True, partition=1))

    def offline_write(self, tenant):
        # Other committed rows may be due; test visibility for this exact ID.
        event = sample(tenant)
        self.remember(event, 2, "offline")
        store.prepare(self.db, event)
        with self.db.transaction():
            store.finish(self.db, event)
            self.trace(event)["beforeCommit"] = dict(writer=self.snapshot(self.db, event),
                                                      observer=self.snapshot(self.other, event))
        self.observe(event)
        require(store.results(self.other, event) == NO_CREDIT, "credit during outage")

    def fail_publish(self, tenant):
        client = Producer({**broker.CONFIG, "enable.idempotence": True, "acks": "all",
                           "message.timeout.ms": 5000})
        def wait_for_both():
            with self.db.transaction():
                store.regional(self.db, tenant)
                due = self.db.execute("""
                    SELECT count(*) AS n FROM outbox_event
                    WHERE status='PENDING' AND next_attempt_at <= now()
                """).fetchone()
                if due["n"] != 2:
                    raise ConnectionError("waiting for both Outbox rows to become eligible")

        broker.ready(wait_for_both, 8)
        # One transaction fixes PostgreSQL now() while we visit the two distinct due rows.
        with self.db.transaction():
            for _ in range(2):
                row = store.claim(self.db, tenant)
                require(row is not None, "missing due row")
                event = store.envelope(row)
                trace = self.trace(event)
                require(trace["event"] == event, "outbox payload changed")
                try:
                    broker.send(client, row["topic"], row["message_key"], event,
                                partition=trace["partition"])
                except KafkaException as exc:
                    error = exc.args[0]
                    require(error.code() == KafkaError._MSG_TIMED_OUT, "unexpected failure")
                    trace["publish"].append(dict(failure=error.name()))
                    store.failed(self.db, row, temporary=True)
                else:
                    raise AssertionError("unexpected ACK while broker stopped")
            require(store.claim(self.db, tenant) is None, "retry delay bypassed")
        for trace in self.events.values():
            if trace["tenantId"] == tenant and trace["outbox"][-1]["status"] == "PENDING":
                self.observe(trace["event"])

    def retry(self):
        for tenant in TENANTS:
            for _ in range(2):
                def due():
                    with self.db.transaction():
                        row = store.claim(self.db, tenant)
                        if row is None:
                            raise ConnectionError("waiting for Outbox retry")
                        return store.envelope(row)

                event = broker.ready(due, 20)
                self.track(self.publish(event, partition=self.trace(event)["partition"]))

    def broker_failure(self):
        self.uncertain()
        before = self.point("before-stop")
        self.report["storageBefore"] = kafka.storage(before)
        self.begin("broker")
        control("stop")
        self.report["unavailable"] = kafka.connection_failure()
        for tenant in TENANTS:
            self.offline_write(tenant)
            self.fail_publish(tenant)
        self.point("offline", offline=True)
        self.recovering("broker")
        control("start")
        after = self.point("broker-ready")
        self.report["storageAfter"] = kafka.storage(after)
        require(self.report["storageBefore"] == self.report["storageAfter"], "lost retained data")
        self.writer = broker.producer()
        self.retry()
        self.point("republished")
        self.recovered("broker")

    def run(self, mode):
        self.subscribe_empty()
        self.batch("warmup")
        self.drain()
        self.point("normal")
        if mode != "broker":
            self.pause_region()
        if mode != "consumer":
            self.emit(sample("002"), 0, "commit-gap")
            self.read_one(reject=True)
        self.begin("group")
        self.stop()
        self.point("stopped")
        self.batch("backlog")
        self.point("backlog")
        if mode != "consumer":
            self.broker_failure()
        self.recovering("group")
        self.drain()
        self.point("drained")
        self.recovered("group")
        if mode != "consumer":
            event = sample("002")
            self.emit(event, 2, "original", following=another(event))
            first, corrected = theft_pair()
            self.emit(first, 0, "theft", following=corrected)
            self.drain()
            self.report["feeKeys"] = []
            for revision in (1, 2):
                # Fee revisions must not enter the return consumer.
                fee = dict(event, eventType="EV-RNT-02", payload=dict(
                    rentalId=event["payload"]["rentalId"], feeRevision=revision))
                self.report["feeKeys"].append(list(business_key(fee)))
                with self.db.transaction():
                    try:
                        store.consume(self.db, topic_for("002"), fee["payload"]["rentalId"], fee)
                    except ValueError as exc:
                        require(str(exc) == "expected EV-RNT-03", "wrong fee rejection")
                    else:
                        raise AssertionError("fee accepted as return")
        self.point("final")
        self.report["metrics"] = metrics(self.report)


if __name__ == "__main__":
    mode = sys.argv[1]
    report = dict(scenario=mode, events={}, stages=[], sessions=[], faults={}, success=False, error="")
    try:
        with ExitStack() as stack:
            Drill(report, stack).run(mode)
        report["success"] = True
    except Exception as exc:
        report["error"] = type(exc).__name__
        raise
    finally:
        print(json.dumps({"report": report}, default=datetime.isoformat), flush=True)
