"""#33 phase 3: synthetic Rental inputs, real Station consumers and stores."""
import json
import signal
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tenant-data"))
from fixtures import require, expected
from isolation import Lab
from run import images, interrupt
from station import API, REGIONS, VERSIONS, _sql, _version

BACKEND = "4c748ca0e4369158c46dc1a59739fd2be0be652c"


def cache_value(tenant, revision, state):
    return dict(tenantId=tenant, operationStatus=state, flags={"isMapVisible": True},
                appliedNo=revision, latestChangeNo=revision)


def redis(lab, *args):
    return lab.exec("redis", "redis-cli", "-e", "--raw", *args).strip()


def set_status(lab, value, condition):
    key = "tenant:status:" + value["tenantId"]
    require(redis(lab, "SET", key, json.dumps(value), condition) == "OK", "Redis fixture mismatch")


def seed(lab):
    sql = (lab.root / "tests/integration/seed.sql").read_text(encoding="utf-8")
    for tenant, name, _ in expected("station"):
        region = REGIONS[tenant]
        schema = f"r{tenant}_station"
        require(_version(lab, schema) == VERSIONS[schema], "Station migration mismatch")
        _sql(lab, sql, schema=schema, tenant=tenant, name=name,
             stock=5, **region)
        set_status(lab, cache_value(tenant, 3, "ACTIVE"), "NX")


def publish(lab, seq, count):
    site = REGIONS["001"]["id"]
    timestamp = datetime.now(timezone(timedelta(hours=9))).isoformat()
    payload = dict(stationId=site, stockSeq=seq, availableCount=count, isResend=False,
                   changedAt=timestamp)
    event = dict(eventId=f"0193d4e7-1da0-7fa4-a501-f4c7b163{seq:04d}",
                 eventType="EV-RNT-05", schemaVersion=1, occurredAt=timestamp, tenantId="001", payload=payload)
    lab.exec("kafka", "/opt/kafka/bin/kafka-console-producer.sh",
             "--bootstrap-server", "kafka:9092", "--topic", "001.rental.station-stock-changed",
             "--property", "parse.key=true", "--property", "key.separator=|",
             stdin=site + "|" + json.dumps(event) + "\n")


def inventory(lab, tenant):
    schema = f"r{tenant}_station"
    raw = _sql(lab, f"""
        SELECT json_agg(json_build_array(station_id, stock_revision, available_count))
        FROM {schema}.station_inventory;
    """)
    rows = json.loads(raw or "null")
    require(rows and len(rows) == 1 and rows[0][0] == REGIONS[tenant]["id"],
            f"{tenant} unexpected station rows")
    return rows[0][1:]


def check(lab, phase, revision, count, seoul_status):
    print("Checking", phase, flush=True)
    deadline = time.monotonic() + 60
    previous = {"decrease": [1, 5], "restore": [2, 4]}.get(phase)
    while True:
        require(inventory(lab, "002") == [1, 5], "Daejeon stock or sequence changed")
        actual = inventory(lab, "001")
        remaining = deadline - time.monotonic()
        require(remaining > 0, "Station event timeout")
        if actual == [revision, count]:
            break
        require(previous is not None and actual == previous, "unexpected Seoul stock")
        time.sleep(min(1, remaining))
    for tenant, expected in [("001", seoul_status), ("002", cache_value("002", 3, "ACTIVE"))]:
        value = redis(lab, "GET", "tenant:status:" + tenant)
        require(value and json.loads(value) == expected, tenant + " Redis mismatch")
    lines = lab.exec("probe", "node", "probe.mjs", "--inventory", phase).splitlines()
    require(lines == API, "Station API evidence missing")
    print(f"Station {phase}: Seoul {count} (seq {revision}), Daejeon 5 (seq 1), "
          "DB + Redis + 6 HTTP checks OK", flush=True)


def exercise(lab):
    seed(lab)
    active = cache_value("001", 3, "ACTIVE")
    check(lab, "initial", 1, 5, active)
    for name, seq, count in [("decrease", 2, 4), ("restore", 3, 5)]:
        print("SYNTHETIC Rental EV-RNT-05", seq, count, flush=True)
        publish(lab, seq, count)
        check(lab, name, seq, count, active)
    for state, revision in [("PAUSED", 4), ("ACTIVE", 5)]:
        value = cache_value("001", revision, state)
        set_status(lab, value, "XX")
        check(lab, state.lower(), 3, 5, value)


def main():
    signal.signal(signal.SIGTERM, interrupt)
    with tempfile.TemporaryDirectory(prefix="rental-lab-") as tmp:
        lab = Lab(Path(tmp).resolve(), "station")
        try:
            images(lab, BACKEND)
            lab.start()
            lab.up("db", "redis", "kafka")
            lab.up("seoul", "daejeon")
            exercise(lab)
        finally:
            lab.close()
    print("Cleanup OK. NOT RUN: Rental approval, return, duplicate rental, cross-region return.")


if __name__ == "__main__":
    main()
