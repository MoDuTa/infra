"""Persistent Chromium probe. Only the parent may replace the disposable services."""

import json
import sys
from contextlib import redirect_stdout
from urllib.parse import urlsplit

import browser
from fixtures import CHANGED, MARKERS, check_rows, require


MIGRATIONS = {
    "central_account": ("0.1 1 202612221431 202612221523 202612221614 202612231010 202612231128 "
                        "202612231501 202612280957 202612281432 202612281550 202612282219 "
                        "202612290921 202612290935 202612291032").split(),
    "central_tenant": "0.1 1 202612231010 202612241104 202612280958 202612281034 202612281409".split(),
}
VERSIONS = {schema: versions[-1] for schema, versions in MIGRATIONS.items()}


def _versions(db):
    versions = {}
    for schema, expected in MIGRATIONS.items():
        rows = db.execute(f"SELECT version, success FROM {schema}.flyway_schema_history "
                          "ORDER BY installed_rank").fetchall()
        require([v for v, ok in rows] == expected and all(ok is True for v, ok in rows),
                "Flyway mismatch")
        versions[schema] = rows[-1][0]
    return versions


def _counts(db, expected):
    counts = db.execute("""
        SELECT (SELECT count(*) FROM central_tenant.tenant),
               (SELECT count(*) FROM central_tenant.infrastructure_job),
               (SELECT count(*) FROM central_account.account),
               (SELECT count(*) FROM central_account.tenant_followup)
    """).fetchone()
    require(counts == (expected,) * 4, "unexpected row count")


def _snapshot(db, accounts, changed=False):
    _counts(db, len(MARKERS))
    rows = db.execute("""
        SELECT t.tenant_id, t.tenant_name, t.official_code, a.role_code, a.status, a.account_id
        FROM central_tenant.tenant t
        JOIN central_account.account a USING (tenant_id)
        JOIN central_account.tenant_followup f USING (tenant_id)
        JOIN central_tenant.infrastructure_job j USING (tenant_id)
        WHERE t.operation_status='ACTIVE' AND f.is_ready_confirmed
          AND t.current_deployment_job_id=j.job_id AND j.job_type='DEPLOY' AND j.status='COMPLETED'
          AND a.login_id='city' || t.tenant_id
        ORDER BY t.tenant_id
    """).fetchall()
    require({row[0]: row[5] for row in rows} == accounts, "seeded account mismatch")
    snapshot = [list(row[:5]) for row in rows]
    check_rows(snapshot, "admin", changed)
    return snapshot


def _seed(auth):
    with auth.psycopg.connect(auth.DB_DSN) as db:
        require(db.info.host == "127.0.0.1" and db.info.dbname == "moduta", "not the probe database")
        versions = _versions(db)
        _counts(db, 0)
        require(db.execute("SELECT count(*) FROM central_account.login_session").fetchone() == (0,),
                "unexpected login session")
    accounts = auth.seed()
    with auth.psycopg.connect(auth.DB_DSN) as db:
        for tenant, (name, code) in MARKERS.items():
            updated = db.execute("""
                UPDATE central_tenant.tenant SET tenant_name=%s, official_code=%s
                WHERE tenant_id=%s AND tenant_name=%s AND official_code=%s
            """, (name, code, tenant, auth.CITIES[tenant], tenant.zfill(10)))
            require(updated.rowcount == 1, "unexpected tenant seed")
        baseline = _snapshot(db, accounts)
    return accounts, baseline, versions


def _change(auth, accounts):
    with auth.psycopg.connect(auth.DB_DSN) as db:
        updated = db.execute("""
            UPDATE central_tenant.tenant SET tenant_name=%s
            WHERE tenant_id='001' AND tenant_name=%s AND official_code=%s
        """, (CHANGED, *MARKERS["001"]))
        require(updated.rowcount == 1, "Seoul change missing")
    with auth.psycopg.connect(auth.DB_DSN) as db:
        return _snapshot(db, accounts, changed=True)


def _previous(page):
    # No cookie capture or replay. Reload the ordinary tab after service replacement.
    page.reload()
    page.get_by_label("관리자 ID").wait_for()
    require(urlsplit(page.url).path == "/login", "login redirect missing")
    browser._view(page, None, detail=False)
    require(not page.get_by_text(CHANGED, exact=False).count(), "changed marker still present")
    page.close()
    return True


def _open(engine, auth, tenant):
    page = engine.new_page()
    page.set_default_timeout(15000)
    page.add_init_script(browser.monitor_script())
    browser._login(auth, page, tenant)
    browser._detail(page, auth.WEB, tenant)
    return page


def cycles(engine, auth):
    previous = None
    for index in range(4):
        phase = "order"
        try:
            require(sys.stdin.readline() == f"{index}\n", "unexpected generation")
            with redirect_stdout(None):
                phase = "ready"
                auth.ready()
                phase = "flyway-seed"
                accounts, baseline, versions = _seed(auth)
                phase = "previous-tab"
                prior = _previous(previous) if index else None
                phase = "browser"
                rows = browser.exercise(engine, auth) if index == 0 else []
                api = []
                previous = None
                for tenant in MARKERS:
                    phase = "ownTenant-" + tenant
                    page = _open(engine, auth, tenant)
                    api.append(tenant)
                    if index < 3 and tenant == "002":
                        previous = page
                    else:
                        auth.logout(page)
                        page.close()
                phase = "change"
                changed = _change(auth, accounts) if index < 3 else None
            result = dict(baseline=baseline, changed=changed, versions=versions, api=api,
                          priorLoggedOut=prior, browser=rows)
            print("RESULT " + json.dumps(result, ensure_ascii=False), flush=True)
        except browser.HistoryError as exc:
            print("HISTORY " + json.dumps([str(exc), exc.history], ensure_ascii=False), flush=True)
            raise SystemExit(1) from None
        except Exception as exc:
            # Only exercise() emits a sanitized, stage-specific diagnostic.
            reason = str(exc) if phase == "browser" and type(exc) is ValueError else type(exc).__name__
            print(f"ERROR generation-{index} {phase} {reason}", flush=True)
            raise SystemExit(1) from None


if __name__ == "__main__":
    try:
        sys.path.insert(0, "/test")
        import verify as auth
        with auth.sync_playwright() as playwright:
            chromium = playwright.chromium.launch()
            try:
                cycles(chromium, auth)
            finally:
                chromium.close()
    except Exception:
        print("ERROR browser-probe", flush=True)
        raise SystemExit(1) from None
