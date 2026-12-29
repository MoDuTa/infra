"""Exercise the original Station fixtures in one freshly owned Compose generation."""

import json
import time

from fixtures import check_rows, expected, require


MIGRATIONS = [
    ["0.1", "V0_1__create_shedlock.sql", True],
    ["1", "V1__init.sql", True],
    ["202612230930", "V202612230930__add_tenant_reconciliation.sql", True],
    ["202612231010", "V202612231010__alter_shedlock_time_type.sql", True],
]
VERSIONS = {"r001_station": "202612230930", "r002_station": "202612230930"}
API = [f"STATION {tenant} {action} OK" for tenant in ("001", "002")
       for action in ("map", "search", "detail")]
REGIONS = {
    "001": dict(city="서울", id="001-0193d4e7-1da0-7fa4-a501-f4c7b1632001", lat="37.565",
                lon="126.985", district="11140", dong="1114052000"),
    "002": dict(city="대전", id="002-0193d4e7-1da0-7fa4-a501-f4c7b1632002", lat="36.355",
                lon="127.385", district="30170", dong="3017055000"),
}
SEEDED = ("station", "station_inventory", "admin_area", "tenant_snapshot", "beacon")
OTHER = ("station_change", "beacon_inspection", "import_job", "import_batch", "import_row",
         "import_attempt", "import_result", "deferred_event", "outbox_event", "idempotency_key")


def _sql(lab, statement, **values):
    args = ["psql", "-X", "-qAt", "-U", "postgres", "-d", "moduta", "-v", "ON_ERROR_STOP=1"]
    for key, value in values.items():
        args.extend(("-v", f"{key}={value}"))
    return lab.exec("db", *args, stdin=statement).strip()


def _version(lab, schema):
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        if _sql(lab, f"SELECT to_regclass('{schema}.flyway_schema_history') IS NOT NULL;") == "t":
            rows = json.loads(_sql(lab, f"""
                SELECT coalesce(json_agg(json_build_array(version, script, success)
                                        ORDER BY installed_rank), '[]')
                FROM {schema}.flyway_schema_history;
            """))
            require(rows == MIGRATIONS[:len(rows)] and all(r[2] is True for r in rows),
                    f"{schema} Flyway 이력 불일치")
            if len(rows) == len(MIGRATIONS):
                # Report the Station version separately from the later common ShedLock migration.
                return rows[-2][0]
        time.sleep(1)
    raise TimeoutError(f"{schema} Flyway 미완료")


def _counts(lab, schema, seeded):
    columns = ", ".join(f"(SELECT count(*) FROM {schema}.{table})" for table in SEEDED + OTHER)
    counts = json.loads(_sql(lab, f"SELECT json_build_array({columns});"))
    require(counts == [int(seeded)] * len(SEEDED) + [0] * len(OTHER)
            and all(type(n) is int for n in counts), f"{schema} 시험 행 수 불일치")


def _snapshot(lab, changed=False):
    rows = []
    for tenant, region in REGIONS.items():
        schema = f"r{tenant}_station"
        _counts(lab, schema, True)
        row = json.loads(_sql(lab, f"""
            SELECT json_build_array(left(s.station_id, 3), s.station_name, i.available_count)
            FROM {schema}.station s
            JOIN {schema}.station_inventory i USING (station_id)
            JOIN {schema}.beacon b USING (station_id)
            JOIN {schema}.admin_area a USING (district_code, admin_dong_code)
            CROSS JOIN {schema}.tenant_snapshot t
            WHERE s.station_id=:'id' AND b.beacon_id=:'tenant' || '-B001'
              AND a.district_code=:'district' AND a.admin_dong_code=:'dong' AND a.is_active
              AND t.region_name=:'city' AND t.info_change_no=1 AND s.status='OPERATING'
              AND s.latitude=:lat AND s.longitude=:lon AND i.stock_revision=:revision;
        """, **region, tenant=tenant, revision=2 if changed and tenant == "001" else 1) or "null")
        rows.append(row)
    check_rows(rows, "station", changed)
    return rows


def exercise(lab, index):
    require(type(index) is int and 0 <= index <= 3, "잘못된 회차")
    versions = {s: _version(lab, s) for s in VERSIONS}
    require(versions == VERSIONS, "Station 버전 불일치")
    seed = (lab.root / "tests/integration/seed.sql").read_text(encoding="utf-8")
    for schema in versions:
        _counts(lab, schema, False)
    for tenant, name, stock in expected("station"):
        _sql(lab, seed, schema=f"r{tenant}_station", tenant=tenant, name=name,
             stock=stock, **REGIONS[tenant])
        status = dict(tenantId=tenant, operationStatus="ACTIVE", flags={"isMapVisible": True},
                      appliedNo=3, latestChangeNo=3)
        written = lab.exec("redis", "redis-cli", "-e", "--raw", "SET", f"tenant:status:{tenant}",
                           json.dumps(status), "NX")
        require(written.strip() == "OK", "기존 지역 상태 잔류")
    baseline = _snapshot(lab)
    api = lab.exec("probe", "node", "probe.mjs").splitlines()
    require(api == API, "Station 조회 증빙 누락 또는 중복")
    changed = None
    if index < 3:
        updated = _sql(lab, """
            UPDATE r001_station.station_inventory
            SET available_count=1, stock_revision=2, stock_changed_at=now(), applied_at=now()
            WHERE station_id=:'id' AND available_count=4 AND stock_revision=1
            RETURNING station_id;
        """, id=REGIONS["001"]["id"])
        require(updated == REGIONS["001"]["id"], "서울 재고 변경 실패")
        changed = _snapshot(lab, changed=True)
    return dict(baseline=baseline, changed=changed, versions=versions, api=api)
