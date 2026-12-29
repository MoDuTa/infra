"""An ordered rehearsal on a fresh cluster. All observations come from Kafka and SQL."""

import json
import sys
from contextlib import ExitStack
from datetime import datetime

import psycopg
from confluent_kafka import KafkaError, KafkaException, OFFSET_INVALID

import broker
import races
import store
from contract import RegionMismatch, new_id, sample, theft_pair, topic_for, validate


def check(condition, detail):
    if not condition:
        raise AssertionError(detail)


def connect():
    try:
        return store.connect()
    except psycopg.OperationalError:
        raise ConnectionError("waiting for PostgreSQL") from None


def another(event, **changes):
    return dict(event, eventId=new_id(), payload=dict(event["payload"], **changes))


class InterruptedWrite(Exception):
    """Cut the transaction after a real broker ACK or before a consumer DB commit."""


class Probe:
    def __init__(self, report, stack):
        self.report = report
        self.db = stack.enter_context(broker.ready(connect))
        self.other = stack.enter_context(connect())
        version = self.db.execute("SHOW server_version").fetchone()["server_version"]
        check(version.split()[0] == "16.16", "PostgreSQL version")
        report["postgres"] = version
        store.initialize(self.db)
        report["topics"] = broker.create_topics()
        self.writer = broker.producer()
        self.reader = None
        self.committed = {}
        self.originals = {}
        stack.callback(self.stop)

    def stop(self):
        if self.reader:
            self.reader.close()
            self.reader = None

    def trace(self, event):
        return self.case["events"].setdefault(event["eventId"], {
            "event": event, "eventId": event["eventId"], "tenantId": event["tenantId"],
            "eventType": event["eventType"], "expectedTopic": topic_for(event["tenantId"]),
            "rentalId": event["payload"]["rentalId"],
            "isCorrection": event["payload"]["isCorrection"], "outbox": [],
            "publish": [], "receipts": [],
        })

    def snapshot(self, db, event):
        return store.snapshot(db, event, self.originals.get(event["eventId"]))

    def observe(self, event):
        state = self.snapshot(self.other, event)
        self.trace(event)["outbox"].append(state)
        return state

    def observe_failure(self, event, result, publication):
        # RETURNING alone is not proof of commit. Read the row from a second session.
        state = self.snapshot(self.other, event)
        eid, count = str(result["event_id"]), result["attempt_count"]
        check(eid == event["eventId"] and count == state["attempts"]
              and result["status"] == state["status"]
              and result["next_attempt_at"] == state["next_attempt_at"],
              f"uncommitted or mismatched failure {eid} attempt={count}")
        state["failure"] = dict(eventId=eid, attempt=count, failed_at=result["failed_at"])
        trace = self.trace(event)
        trace["publish"].append(publication)
        trace["outbox"].append(state)
        return state

    def save(self, event, *, following=None):
        store.prepare(self.db, event)
        with self.db.transaction():
            store.finish(self.db, event)
            if following:
                store.enqueue(self.db, following)
                self.originals[following["eventId"]] = event
            visible = store.snapshot(self.db, event)
            hidden = store.snapshot(self.other, event)
            check(visible["history"] == visible["events"] == 1 and
                  hidden["history"] == hidden["events"] == 0, "uncommitted visibility")
            self.trace(event)["beforeCommit"] = dict(writer=visible, observer=hidden)
            with self.other.transaction():
                check(store.claim(self.other, event["tenantId"]) is None, "dirty Outbox read")
        for item in (event, following):
            if item:
                state = self.observe(item)
                check(state["ended"] and state["history"] == state["events"] == 1, "missing history")
                check(state["status"] == "PENDING" and state["attempts"] == 0 and
                      state["sent_at"] is None, "initial Outbox state")

    def publish(self, event, *, lose_ack=False, partition=-1):
        tenant = event["tenantId"]
        attempt = {}
        self.trace(event)["publish"].append(attempt)
        try:
            with self.db.transaction():
                row = store.claim(self.db, tenant)
                check(row and store.envelope(row) == event, "wrong relay order or envelope")
                check(row["sent_at"] is None, "sent before broker ACK")
                ack = broker.send(self.writer, row["topic"], row["message_key"],
                                  store.envelope(row), partition=partition)
                attempt["ack"] = ack
                attempt["statusAtAck"] = self.snapshot(self.db, event)["status"]
                check(attempt["statusAtAck"] == "PENDING", "premature SENT")
                if lose_ack:
                    raise InterruptedWrite
                store.sent(self.db, row)
        except InterruptedWrite:
            attempt["transaction"] = "rolled-back"
            after = self.observe(event)
            check(after["status"] == "PENDING" and after["sent_at"] is None
                  and after["attempts"] == row["attempt_count"], "lost ACK was persisted")
        else:
            attempt["transaction"] = "committed"
            after = self.observe(event)
            check(after["status"] == "SENT" and after["sent_at"] and not after["next_attempt_at"]
                  and after["attempts"] == row["attempt_count"] + 1, "missing SENT")
        return ack

    def receive(self, event, ack, outcome, *, first=False, fault=None):
        if not self.reader:
            self.reader = broker.Reader()
            new_session = True
        else:
            new_session = False
        msg = self.reader.read(first=first)
        pos = broker.location(msg)
        data = json.loads(msg.value())
        key = msg.key().decode()
        check(dict(pos, messageKey=key, eventId=data["eventId"]) == ack
              and data == event and key == event["payload"]["rentalId"],
              "record differs from the acknowledged Outbox event")
        if new_session:
            starts = self.reader.starts
            check(len(starts) == 6 and all(
                row["committed"] == self.committed.get(tp, OFFSET_INVALID)
                for tp, row in starts.items()), "committed positions changed on assignment")
            if not first:
                check(self.committed, "restart without prior commits")
                self.case.setdefault("resumed", []).append(list(starts.values()))
        if first:
            starts = list(self.reader.starts.values())
            self.report["startup"] = starts
            check(len(starts) == 6 and all(s["committed"] == OFFSET_INVALID and
                  s["observed"] == s["low"] for s in starts), "initial positions")
            check(sum(s["high"] - s["low"] for s in starts) == 1, "prepublished record count")
        before = self.reader.committed(msg)
        tp = msg.topic(), msg.partition()
        check(before == self.committed.get(tp, OFFSET_INVALID)
              and msg.offset() == self.committed.get(tp, self.reader.starts[tp]["low"]),
              "unexpected group position")
        receipt = dict(**pos, messageKey=key, eventId=data["eventId"], tenantId=data["tenantId"],
                       group=broker.GROUP,
                       committedBefore=before, before=store.results(self.other, event))
        self.trace(event)["receipts"].append(receipt)
        try:
            with self.db.transaction():
                decision = store.consume(self.db, msg.topic(), key, data)
                if fault == "before-db":
                    pending = store.results(self.db, event)
                    receipt["uncommitted"] = pending
                    check(decision == "credited" and pending["credits"] == pending["increments"] == 1
                          and pending["firstId"] == pending["creditedEvent"] == event["eventId"]
                          and store.results(self.other, event) == receipt["before"],
                          "consumer writes not isolated")
                    raise InterruptedWrite
        except InterruptedWrite:
            decision = "rolled-back"
        except RegionMismatch:
            if fault not in ("dlt-failure", "dlt-gap", "dlt"):
                raise
            validate(topic_for(data["tenantId"]), key, data)
            target = broker.dead_letter(msg.topic())
            client = broker.producer(unavailable=True) if fault == "dlt-failure" else self.writer
            try:
                delivery = broker.send(client, target, key, data, partition=msg.partition())
            except KafkaException as exc:
                if fault != "dlt-failure" or exc.args[0].code() != KafkaError._MSG_TIMED_OUT:
                    raise
                receipt["dlt"] = dict(topic=target, failure=exc.args[0].name())
                decision = "dlt-failed"
            else:
                observed = broker.inspect_dead_letter(delivery)
                check(observed["event"] == data, "DLT payload changed")
                receipt["dlt"] = dict(ack=delivery, observed=observed)
                decision = "dead-lettered"
        receipt["decision"] = decision
        receipt["after"] = store.results(self.other, event)
        receipt["afterDbOffset"] = self.reader.committed(msg)
        check(receipt["afterDbOffset"] == before, "offset moved before explicit commit")
        check(decision == outcome, f"expected {outcome}, got {decision}")
        if fault in ("before-db", "dlt-failure", "dlt-gap", "dlt"):
            check(receipt["after"] == receipt["before"] and not receipt["after"]["credits"],
                  "failed consumer left committed data")
            receipt["transaction"] = "rolled-back"
        else:
            slot = "correctionId" if data["payload"]["isCorrection"] else "firstId"
            expected = receipt["before"][slot] or data["eventId"]
            check(receipt["after"][slot] == expected, "missing or overwritten rental decision")
            receipt["transaction"] = "committed"
        # DLT records are terminal only after an acknowledged, verified delivery.
        advance = fault is None or fault == "dlt"
        if advance:
            self.reader.commit(msg)
        after = self.reader.committed(msg)
        receipt["committedAfter"] = after
        check(after == (msg.offset() + 1 if advance else before), "incorrect offset commit")
        if advance:
            self.committed[tp] = after
        else:
            self.stop()
        return receipt

    def credit(self, event, count=1):
        state = store.results(self.other, event)
        check(state["credits"] == state["increments"] == count, "ledger/balance mismatch")

    def normal(self):
        event = sample()
        self.save(event)
        ack = self.publish(event)
        self.receive(event, ack, "credited", first=True)
        self.credit(event)

    def rollback(self, table):
        event = sample()
        store.prepare(self.db, event)
        try:
            with self.db.transaction():
                store.regional(self.db, event["tenantId"])
                # Both this test-only constraint and the attempted writes roll back.
                self.db.execute(f"ALTER TABLE {table} ADD CONSTRAINT reject_write CHECK (false) NOT VALID")
                store.finish(self.db, event)
        except psycopg.errors.CheckViolation as err:
            check(err.diag.constraint_name == "reject_write" and err.diag.table_name == table,
                  "unrelated constraint failure")
        else:
            raise AssertionError("expected a failed INSERT")
        after = self.observe(event)
        check(after["history"] == after["events"] == 0 and after["ended"] is False,
              "partial return survived rollback")
        self.trace(event)["rollback"] = table

    def duplicate_event(self):
        event = sample()
        self.save(event)
        ack = self.publish(event)
        self.receive(event, ack, "credited")
        duplicate = broker.send(self.writer, ack["topic"], event["payload"]["rentalId"], event)
        self.trace(event)["publish"].append({"ack": duplicate, "source": "duplicate-injection"})
        check(ack["partition"] == duplicate["partition"] and ack["offset"] < duplicate["offset"],
              "no physical duplicate")
        self.receive(event, duplicate, "duplicate-business")
        self.credit(event)

    def two_rows(self):
        event = sample()
        later = another(event, feeRevision=2)
        self.save(event, following=later)
        with self.db.transaction(), self.other.transaction():
            check(store.envelope(store.claim(self.db, "001")) == event, "head not locked")
            check(store.claim(self.other, "001") is None, "parallel claim or overtaking")
        first = self.publish(event)
        second = self.publish(later)
        check(first["partition"] == second["partition"] and first["offset"] < second["offset"],
              "same-key order violation")
        self.receive(event, first, "credited")
        self.receive(later, second, "duplicate-business")
        self.credit(later)

    def restart(self, fault):
        event = sample()
        self.save(event)
        ack = self.publish(event)
        before_db = fault == "before-db"
        original = self.receive(event, ack, "rolled-back" if before_db else "credited", fault=fault)
        self.credit(event, 0 if before_db else 1)
        replay = self.receive(event, ack, "credited" if before_db else "duplicate-business")
        check(original["committedBefore"] == replay["committedBefore"], "position lost on restart")
        self.credit(event)

    def regions(self):
        for tenant in ("001", "002"):
            event = sample(tenant)
            self.save(event)
            self.receive(event, self.publish(event), "credited")
            self.credit(event)
            row = self.other.execute("SELECT tenant_id FROM central.ledger WHERE rental_id=%s",
                                     (event["payload"]["rentalId"],)).fetchone()
            check(row["tenant_id"] == tenant, "mixed regions")

    def inject(self, event, source, *, topic=None, partition=-1):
        ack = broker.send(self.writer, topic or topic_for(event["tenantId"]),
                          event["payload"]["rentalId"], event, partition=partition)
        self.trace(event)["publish"].append(dict(ack=ack, source=source))
        return ack

    def incorrect_region(self):
        bad, good = sample("002"), sample()
        first = self.inject(bad, "wrong-topic-injection", topic=topic_for("001"))
        second = self.inject(good, "successor-injection", partition=first["partition"])
        check(first["topic"] == second["topic"] and first["partition"] == second["partition"]
              and first["offset"] + 1 == second["offset"], "not consecutive on one partition")
        self.receive(bad, first, "dlt-failed", fault="dlt-failure")
        # Restart after a DLT failure, then after losing the source commit following the ACK.
        lost = self.receive(bad, first, "dead-lettered", fault="dlt-gap")
        done = self.receive(bad, first, "dead-lettered", fault="dlt")
        check(lost["dlt"]["ack"]["offset"] + 1 == done["dlt"]["ack"]["offset"],
              "missing physical DLT duplicate")
        self.credit(bad, 0)
        final = self.receive(good, second, "credited")
        self.credit(good)
        self.credit(bad, 0)
        tp = broker.TopicPartition(second["topic"], second["partition"])
        high = self.reader.client.get_watermark_offsets(tp, timeout=5)[1]
        check(final["committedAfter"] == high, "blocked successor")
        self.case["high"] = high

    def correction(self, reason, *, late=False, repeat=False):
        if reason == "THEFT_CONVERTED":
            event, corrected = theft_pair(late)
        else:
            event = sample()
            corrected = another(event, isCorrection=True)
            event["payload"]["endReason"] = reason
            if reason not in ("RETURNED", "ADMIN_RETURN"):
                event["payload"]["returnStationId"] = None
        self.save(event, following=corrected)
        original_credit = reason == "RETURNED"
        self.receive(event, self.publish(event), "credited" if original_credit else "ineligible")
        self.credit(event, int(original_credit))
        expected = "already-credited" if original_credit else "not-correctable"
        if reason == "THEFT_CONVERTED":
            expected = "ineligible" if late else "credited"
        self.receive(corrected, self.publish(corrected), expected)
        count = int(original_credit or expected == "credited")
        self.credit(corrected, count)
        if repeat:
            # Even a later on-time correction must not reopen a completed zero-credit decision.
            new = another(corrected, endedAt=corrected["payload"]["dueAt"], isLateReturn=False)
            for item in (corrected, new):
                self.receive(item, self.inject(item, "duplicate-injection"), "duplicate-business")
                self.credit(item, count)

    def same_user(self):
        first, second = sample(), sample()
        second["payload"]["userId"] = first["payload"]["userId"]
        for count, item in enumerate((first, second), 1):
            self.save(item)
            result = self.receive(item, self.publish(item), "credited")["after"]
            check(result["credits"] == 1 and result["increments"] == count, "cross-rental credit")

    def linkage(self):
        event, other = sample(), sample()
        later = another(event)
        self.save(event, following=later)
        store.prepare(self.db, other)
        key, eid = event["payload"]["rentalId"], event["eventId"]
        foreign = other["payload"]["rentalId"]
        changes = {
            "history-id": ("UPDATE rental_end_record SET event_id=%s WHERE rental_id=%s", (new_id(), key)),
            "outbox-id": ("UPDATE outbox_event SET event_id=%s WHERE event_id=%s", (new_id(), eid)),
            "message-key": ("UPDATE outbox_event SET message_key=%s WHERE event_id=%s", (foreign, eid)),
            "payload-key": ("""UPDATE outbox_event SET payload=jsonb_set(payload,'{rentalId}',to_jsonb(%s::text))
                               WHERE event_id=%s""", (foreign, eid)),
            "tenant": ("UPDATE outbox_event SET tenant_id='002' WHERE event_id=%s", (eid,)),
            "history-time": ("""UPDATE rental_end_record SET ended_at=ended_at+interval '1 second'
                                WHERE rental_id=%s""", (key,)),
            "rental-time": ("UPDATE rental SET ended_at=NULL WHERE rental_id=%s", (key,)),
            "other-rental": ("UPDATE rental_end_record SET rental_id=%s WHERE rental_id=%s", (foreign, key)),
        }
        rejected = []
        for label, (sql, params) in changes.items():
            with self.db.transaction(force_rollback=True):
                store.regional(self.db, "001")
                check(self.db.execute(sql, params).rowcount == 1, "missing mutation target")
                for item in (event, later):
                    try:
                        self.snapshot(self.db, item)
                    except ValueError as exc:
                        check(str(exc) == "inconsistent rental, first history or Outbox", "wrong rejection")
                    else:
                        raise AssertionError(f"undetected {label}")
                rejected.append(label)
        self.case["rejected"] = rejected
        self.receive(event, self.publish(event), "credited")
        self.receive(later, self.publish(later), "duplicate-business")
        self.credit(event)

    def lost_ack(self):
        event = sample()
        self.save(event)
        first = self.publish(event, lose_ack=True)
        second = self.publish(event)
        check(first["offset"] < second["offset"], "expected both broker writes")
        self.receive(event, first, "credited")
        self.receive(event, second, "duplicate-business")
        self.credit(event)

    def correction_first(self):
        # Simulate an original arriving late after its correction on the delivery path.
        original, corrected = theft_pair()
        for event, expected in ((corrected, "credited"), (original, "history-only")):
            ack = self.inject(event, "order-injection")
            self.receive(event, ack, expected)
            self.credit(event)

    def retry(self):
        event = sample()
        later = another(event)
        self.save(event, following=later)
        with self.db.transaction():
            row = store.claim(self.db, "001")
            try:
                broker.send(broker.producer(unavailable=True), row["topic"], row["message_key"],
                            store.envelope(row))
            except KafkaException as exc:
                error = exc.args[0]
                check(error.code() == KafkaError._MSG_TIMED_OUT, "unexpected delivery failure")
                result = store.failed(self.db, row, temporary=True)
                # PostgreSQL now() stays fixed during this transaction.
                check(store.claim(self.db, "001") is None, "delayed predecessor bypassed")
            else:
                raise AssertionError("unexpected broker acknowledgement")
        after = self.observe_failure(event, result, dict(failure=error.name()))
        check(after["status"] == "PENDING" and not after["sent_at"] and after["attempts"] == 1
              and after["next_attempt_at"], "temporary failure marked sent")
        def due():
            with self.db.transaction():
                if not store.claim(self.db, "001"):
                    raise ConnectionError("waiting for retry")

        broker.ready(due, 5)
        self.receive(event, self.publish(event), "credited")
        self.receive(later, self.publish(later), "duplicate-business")
        self.credit(event)

    def exhausted(self):
        # Fast-forward only the failure counter, not the production retry intervals.
        for temporary in (True, False):
            event = sample()
            if not temporary:
                event["payload"]["probePadding"] = "x" * 1500
            self.save(event)
            with self.db.transaction():
                store.regional(self.db, "001")
                self.db.execute("UPDATE outbox_event SET attempt_count=10 WHERE event_id=%s",
                                (event["eventId"],))
                row = store.claim(self.db, "001")
                check(store.envelope(row) == event, "wrong failure candidate")
                client = broker.producer(unavailable=temporary, small_limit=not temporary)
                try:
                    broker.send(client, row["topic"], row["message_key"], store.envelope(row))
                except KafkaException as exc:
                    error = exc.args[0]
                    expected = KafkaError._MSG_TIMED_OUT if temporary else KafkaError.MSG_SIZE_TOO_LARGE
                    check(error.code() == expected, "unexpected exhausted delivery failure")
                    result = store.failed(self.db, row, temporary=error.code() == KafkaError._MSG_TIMED_OUT)
                else:
                    raise AssertionError("expected failed delivery at retry boundary")
            state = self.observe_failure(event, result, dict(failure=error.name()))
            self.trace(event)["injectedAttempts"] = row["attempt_count"]
            check(state["attempts"] == 11 and not state["sent_at"], "incorrect attempt count")
            if temporary:
                check(state["status"] == "PENDING" and state["next_attempt_at"], "gave up too early")
            else:
                check(state["status"] == "FAILED" and not state["next_attempt_at"], "not terminal")

    def run(self):
        # The SQL-only racing transactions are additional evidence, not Kafka deliveries.
        self.report["races"] = races.run()
        scenarios = [
            ("normal-prepublished", self.normal),
            ("history-rollback", lambda: self.rollback("rental_end_record")),
            ("outbox-rollback", lambda: self.rollback("outbox_event")),
            ("duplicate-event", self.duplicate_event),
            ("business-key-order-and-lock", self.two_rows),
            ("consumer-rollback", lambda: self.restart("before-db")),
            ("commit-gap", lambda: self.restart("after-db")),
            ("seoul-and-daejeon", self.regions),
            ("already-credited-correction", lambda: self.correction("RETURNED")),
            ("theft-correction", lambda: self.correction("THEFT_CONVERTED")),
            ("correction-before-original", self.correction_first),
            ("ack-before-sent-crash", self.lost_ack),
            ("delivery-timeout", self.retry),
            ("retry-limit", self.exhausted),
            ("wrong-region", self.incorrect_region),
            ("history-linkage", self.linkage),
            ("same-user-rentals", self.same_user),
            ("late-theft-correction", lambda: self.correction("THEFT_CONVERTED", late=True, repeat=True)),
            ("repeated-correction", lambda: self.correction("THEFT_CONVERTED", repeat=True)),
            ("admin-return-correction", lambda: self.correction("ADMIN_RETURN")),
            ("admin-closed-correction", lambda: self.correction("ADMIN_CLOSED")),
            ("reported-correction", lambda: self.correction("THEFT_REPORTED")),
        ]
        for name, exercise in scenarios:
            self.case = {"scenario": name, "events": {}, "success": False}
            self.report["cases"].append(self.case)
            exercise()
            self.case["sequence"] = list(self.case["events"])
            for trace in self.case["events"].values():
                if trace["receipts"]:
                    trace["topic"] = trace["receipts"][0]["topic"]
                    trace["messageKey"] = trace["receipts"][0]["messageKey"]
                trace["consumed"] = len(trace["receipts"])
                trace["applied"] = sum(r["after"]["credits"] - r["before"]["credits"]
                                       for r in trace["receipts"])
                trace["success"] = True
            self.case["success"] = True
            print(f"PASS {name}", file=sys.stderr)


if __name__ == "__main__":
    evidence = {"success": False, "cases": []}
    try:
        with ExitStack() as cleanup:
            Probe(evidence, cleanup).run()
        evidence["success"] = True
    finally:
        print(json.dumps(evidence, default=datetime.isoformat, indent=2))
