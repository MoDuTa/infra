"""Exercise the real services from a fixture-only Rental transaction."""
import json
import sys
import time
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError

from confluent_kafka import Consumer, KafkaException, TopicPartition

from validation import expected_ride, expected_totals, validate_alert

sys.path.insert(0, "/verify")
import broker
import store
from contract import sample, new_id

STATE = Path("/tmp/events.json")
GROUPS = ("mileage-central", "statistics-central", "rental-central")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def wait_for(name, check, seconds=120):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(1)
    raise TimeoutError(name)


def ready(host, port):
    def health():
        try:
            with urlopen(f"http://{host}:{port}/actuator/health/readiness", timeout=3) as r:
                return json.load(r)["status"] == "UP"
        except (URLError, OSError):
            return False
    wait_for(host, health, 180)
    print(host, "ready")


def seed(db, tenant):
    db.execute("SET LOCAL search_path TO central_mileage")
    db.execute("""
        INSERT INTO tenant_snapshot
        (tenant_id,current_status,is_earn_allowed,applied_no,applied_at,latest_change_no,verified_applied_no)
        VALUES (%s,'ACTIVE',true,1,now()-interval '1 day',1,1)
    """, (tenant,))
    db.execute("""
        INSERT INTO tenant_status_history (tenant_id,applied_no,status,is_earn_allowed,applied_at,source)
        VALUES (%s,1,'ACTIVE',true,now()-interval '1 day','EVENT')
    """, (tenant,))
    db.execute("""
        INSERT INTO tenant_month_budget (tenant_id,target_month,allocated,alloc_type,status)
        SELECT %s, date_trunc('month', d)::date,100000,'AUTO','NORMAL'
        FROM (VALUES(now()),(now()-interval '1 day')) x(d) GROUP BY 2
        ON CONFLICT DO NOTHING
    """, (tenant,))
    db.execute("""
        INSERT INTO tenant_policy (tenant_id,last_policy_seq,policy_id,model_version,forecast_at,
          valid_from,valid_to,station_count,received_at)
        VALUES (%s,1,%s,'v1',now()-interval '1 hour',now()-interval '1 hour',now()+interval '1 hour',2,now())
    """, (tenant, "policy-" + tenant))
    sites = {}
    for side in ("rent", "return"):
        site = tenant + "-" + new_id()
        sites[side + "StationId"] = site
        db.execute("""
            INSERT INTO station_target (tenant_id,station_id,policy_id,policy_seq,model_version,
              valid_from,valid_to,ai_rent_amount,ai_return_amount,rule_id,target_type,
              expected_rent,expected_return,decide_cause,decided_at)
            SELECT %s,%s,%s,1,'v1',now()-interval '1 hour',now()+interval '1 hour',
              %s,%s,rule_id,%s,%s,%s,'POLICY',now()-interval '1 hour' FROM payout_rule
            ORDER BY rule_seq DESC LIMIT 1
        """, (tenant, site, "policy-" + tenant, 200 if side == "rent" else 0,
              200 if side == "return" else 0, side.upper(), 200 if side == "rent" else 0,
              200 if side == "return" else 0))
    return sites


def commit(db, state, tenant):
    event = sample(tenant)
    event["payload"].update(state["sites"][tenant])
    store.prepare(db, event)
    with db.transaction():
        store.finish(db, event)
    require(store.snapshot(db, event)["status"] == "PENDING", "missing committed return")
    state["records"].append({"event": event})
    print("FIXTURE EV-RNT-03 PENDING", event["eventId"], event["payload"]["rentalId"])


def relay(db, record, offline=False):
    event = record["event"]
    with db.transaction():
        row = store.claim(db, event["tenantId"])
        require(row and store.envelope(row) == event, "Outbox mismatch")
        try:
            ack = broker.send(broker.producer(), row["topic"], row["message_key"], event)
        except KafkaException:
            if not offline:
                raise
            store.failed(db, row, temporary=True)
        else:
            require(not offline, "unexpected broker ACK")
            store.sent(db, row)
            record["ack"] = ack
    snapshot = store.snapshot(db, event)
    if offline:
        require(snapshot["status"] == "PENDING" and snapshot["attempts"] == 1, "retry not scheduled")
        print("Broker down: real publish failed, PENDING retained")
    else:
        require(snapshot["status"] == "SENT", "missing ACK")
        print("ACK", ack)


def consumer(group):
    return Consumer({**broker.CONFIG, "group.id": group, "enable.auto.commit": False,
                     "enable.auto.offset.store": False})


def verify_delivery(record, stopped=False):
    event, ack = record["event"], record["ack"]
    tp = TopicPartition(ack["topic"], ack["partition"], ack["offset"])
    reader = consumer("integration-observer")
    try:
        reader.assign([tp])
        msg = reader.poll(15)
        require(msg and not msg.error() and msg.offset() == tp.offset and
                msg.key().decode() == event["payload"]["rentalId"] and
                json.loads(msg.value()) == event, "record differs from outbox")
    finally:
        reader.close()
    for group in GROUPS:
        client = consumer(group)
        try:
            def caught_up():
                try:
                    committed = client.committed([tp], timeout=10)[0]
                    if committed.error:
                        raise KafkaException(committed.error)
                except KafkaException as exc:
                    # Metadata may be available before __consumer_offsets is loaded.
                    if not stopped and exc.args[0].name() in (
                        "NOT_COORDINATOR", "COORDINATOR_NOT_AVAILABLE", "COORDINATOR_LOAD_IN_PROGRESS",
                    ):
                        return False
                    raise
                return committed.offset > tp.offset
            if stopped and group == GROUPS[0]:
                require(not caught_up(), "stopped mileage advanced")
            else:
                wait_for(group + " offset", caught_up)
        finally:
            client.close()
    print("Kafka readback and group offsets", event["eventId"], "lag" if stopped else "OK")


def measure(db, records):
    for record in records:
        p = record["event"]["payload"]
        rid, uid = p["rentalId"], p["userId"]
        def value(query, key=rid):
            return next(iter(db.execute(query, (key,)).fetchone().values()))
        def rows(query):
            return [tuple(row.values()) for row in db.execute(query, (rid,))]
        ledger = rows("""SELECT earn_side, earned_delta, tenant_id, user_id
                         FROM central_mileage.mileage_ledger WHERE rental_id=%s ORDER BY earn_side""")
        balance = value("SELECT sum(earned_balance) FROM central_mileage.mileage_account WHERE user_id=%s", uid)
        stats = rows("SELECT tenant_id, is_counted FROM central_statistics.reflected_rental WHERE rental_id=%s")
        history = rows("SELECT tenant_id, user_id, ended_at IS NOT NULL FROM central_rental.ride_history WHERE ride_id=%s")
        alerts = value("""SELECT count(*) FROM central_mileage.outbox_event WHERE event_type='EV-MIL-02'
           AND payload->>'targetUserId'=%s AND payload->>'alertType'='MIL_EARNED'
           AND payload->'params'->>'totalPaid'='300' AND status='SENT'""", uid)
        observed = (ledger, balance, stats, history, alerts)
        if observed != expected_ride(record["event"]):
            return observed
    totals = {row["tenant_id"]: (row["rides"], row["points"]) for row in db.execute("""
        SELECT tenant_id, coalesce(sum(rides), 0) AS rides, coalesce(sum(points), 0) AS points
        FROM (
            SELECT tenant_id, rental_count AS rides, 0 AS points FROM central_statistics.usage_daily
            UNION ALL
            SELECT tenant_id, 0, paid_total FROM central_mileage.tenant_month_budget
        ) AS activity GROUP BY tenant_id HAVING sum(rides) <> 0 OR sum(points) <> 0
    """)}
    expected = expected_totals(r["event"] for r in records)
    if totals != expected:
        return {"actual": totals, "expected": expected}
    print("Tenant rides and points", totals)
    return None


def verify(db, records):
    verify_delivery(records[-1])
    deadline = time.monotonic() + 40
    while (diff := measure(db, records)) is not None:
        require(time.monotonic() < deadline, f"ledger/balance/statistics/history/alert mismatch: {diff}")
        time.sleep(1)
    print("REAL", len(records), "rides: 300P each, ledger, budget, statistics, history, alert Outbox OK")


def verify_alerts(db, records):
    sources = {r["event"]["payload"]["userId"]: r["event"] for r in records}
    rows = db.execute("""
        SELECT event_id::text AS id, topic, message_key, payload
        FROM central_mileage.outbox_event
        WHERE event_type='EV-MIL-02' AND payload->>'alertType'='MIL_EARNED'
    """).fetchall()
    require(len(rows) == len(records) and {r["message_key"] for r in rows} == set(sources),
            "missing or duplicate alert")
    pending = {r["id"]: r for r in rows}
    reader = consumer("integration-alert-observer")
    try:
        partitions = []
        for topic in {r["topic"] for r in rows}:
            meta = reader.list_topics(topic, timeout=10).topics[topic]
            require(not meta.error and meta.partitions, "alert topic unavailable")
            partitions.extend(TopicPartition(topic, i, 0) for i in meta.partitions)
        reader.assign(partitions)
        deadline = time.monotonic() + 30
        while pending:
            require(time.monotonic() < deadline, "missing alert in Kafka")
            msg = reader.poll(1)
            if msg is None:
                continue
            require(not msg.error(), "alert poll failed")
            event = json.loads(msg.value())
            if event["eventId"] in pending:
                row = pending.pop(event["eventId"])
                validate_alert(row, msg.topic(), msg.key().decode(), event, sources[row["message_key"]])
    finally:
        reader.close()
    print("EV-MIL-02 Kafka readback OK", len(rows))


def main(phase, db, state):
    records = state["records"]
    if phase == "init":
        store.initialize(db)
        broker.create_topics()
    elif phase == "baseline":
        for host, port in (("mileage", 8208), ("statistics", 8209), ("history", 8211)):
            ready(host, port)
        with db.transaction():
            state["sites"] = {t: seed(db, t) for t in ("001", "002")}
        commit(db, state, "001")
        relay(db, records[-1])
        verify(db, records)
        ack = records[-1]["ack"]
        repeat = broker.send(broker.producer(), ack["topic"], ack["messageKey"], records[-1]["event"],
                             partition=ack["partition"])
        require(repeat["offset"] > ack["offset"], "replay missing")
        records[-1]["ack"] = repeat
        verify(db, records)
        print("Duplicate OK")
    elif phase == "lag":
        commit(db, state, "002")
        relay(db, records[-1])
        verify_delivery(records[-1], stopped=True)
        require(not db.execute("SELECT 1 FROM central_mileage.rental_earn WHERE rental_id=%s",
                               (records[-1]["event"]["payload"]["rentalId"],)).fetchone(), "unexpected earn")
    elif phase == "catchup":
        ready("mileage", 8208)
        verify(db, records)
    elif phase == "outage":
        commit(db, state, "001")
        relay(db, records[-1], offline=True)
    elif phase == "recovery":
        broker.ready(lambda: broker.AdminClient(broker.CONFIG).list_topics(timeout=4))
        for record in records[:-1]:
            verify_delivery(record)
        relay(db, records[-1])
        verify(db, records)
        verify_alerts(db, records)
        print("Recovery OK")
    else:
        raise ValueError("phase")


if __name__ == "__main__":
    state = json.loads(STATE.read_text()) if STATE.exists() else {"records": []}
    with store.connect() as db:
        main(sys.argv[1], db, state)
    STATE.write_text(json.dumps(state))
