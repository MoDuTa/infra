import re
import secrets
import time
import uuid
from urllib.request import urlopen
from urllib.error import URLError

import psycopg
from argon2 import PasswordHasher
from playwright.sync_api import sync_playwright, expect

WEB = "http://127.0.0.1:3000"
API = "http://127.0.0.1:8080/api"
DB_DSN = "host=127.0.0.1 dbname=moduta user=postgres password=local"
PASSWORD = secrets.token_urlsafe(18) + "aA1!"
CITIES = {"001": "서울", "002": "대전"}


def ready():
    pending = {8201, 8202, 8080, 3000}
    for _ in range(90):
        for port in pending.copy():
            path = "/login" if port == 3000 else "/actuator/health/readiness"
            try:
                with urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as resp:
                    if resp.status == 200:
                        pending.remove(port)
                        print("Ready", port)
            except (URLError, TimeoutError, ConnectionError):
                pass
        if not pending:
            return
        time.sleep(2)
    raise RuntimeError(f"Not ready: {pending}")


def seed():
    accounts = {tenant: str(uuid.uuid4()) for tenant in CITIES}
    hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
    with psycopg.connect(DB_DSN) as db:
        for tenant, name in CITIES.items():
            db.execute("""
                INSERT INTO central_tenant.tenant
                (tenant_id,tenant_name,official_code,south_latitude,west_longitude,
                 north_latitude,east_longitude,operation_status,deployment_status,master_issuance_status)
                VALUES (%s,%s,%s,35,125,38,128,'REGISTERED','WAITING','NOT_ISSUED')
            """, (tenant, name, tenant.zfill(10)))
            db.execute("""
                INSERT INTO central_tenant.infrastructure_job
                (job_id,tenant_id,job_type,status,requested_at,checked_at)
                VALUES (%s,%s,'DEPLOY','COMPLETED',now(),now())
            """, (tenant, tenant))
            db.execute("""
                UPDATE central_tenant.tenant SET current_deployment_job_id=tenant_id,
                deployment_status='COMPLETED',master_issuance_status='ISSUED',operation_status='ACTIVE'
                WHERE tenant_id=%s
            """, (tenant,))
            db.execute("""
                INSERT INTO central_account.tenant_followup
                (tenant_id,applied_no,latest_no,is_ready_confirmed,service_opened_at)
                VALUES (%s,1,1,true,now())
            """, (tenant,))
            db.execute("""
                INSERT INTO central_account.account
                (account_id,role_code,tenant_id,login_id,status,password_hash)
                VALUES (%s,'TENANT_GENERAL',%s,%s,'ACTIVE',%s)
            """, (accounts[tenant], tenant, "city" + tenant, hasher.hash(PASSWORD)))
    print("Fixtures ready: 001, 002")
    return accounts


def status(response, expected, step, expected_code=None):
    if response.status != expected or expected_code is not None:
        try:
            code = response.json().get("code", "")
        except Exception:
            code = ""
        if response.status == expected and code == expected_code:
            return
        safe = code if isinstance(code, str) and re.fullmatch("[A-Z_0-9]{1,60}", code) else "-"
        wanted = f"{expected} {expected_code}" if expected_code else str(expected)
        raise RuntimeError(f"{step}: expected {wanted}, got {response.status} {safe}")


def login(page, tenant):
    page.goto(WEB + "/login")
    page.get_by_label("관리자 ID").fill("city" + tenant)
    page.get_by_label("비밀번호", exact=True).fill(PASSWORD)
    with page.expect_response(WEB + "/internal/admin/login") as result:
        page.get_by_role("button", name="로그인", exact=True).click()
    status(result.value, 200, "web login")
    # The login form navigates immediately. Check the rendered workspace and
    # public context identifier like admin-web's workspaceLogin helper.
    expect(page.get_by_role("link", name=f"모두타 지자체 {tenant} 운영 홈")).to_be_visible(timeout=20000)
    prefix = "moduta-admin-s-"
    contexts = [cookie["name"][len(prefix):] for cookie in page.context.cookies(WEB)
                if cookie["httpOnly"] and cookie["name"].startswith(prefix)]
    assert len(contexts) == 1
    return {"context": contexts[0], "tenantId": tenant}


def session(page, profile, expected):
    response = page.request.post(WEB + "/internal/admin/session",
                                 headers={"Origin": WEB, "X-Admin-Web": "1"},
                                 data={"context": profile["context"]})
    status(response, expected, "web session")
    if expected == 200:
        data = response.json()
        assert data["tenantId"] == profile["tenantId"]
        assert data["roleCode"] == "TENANT_GENERAL" and data["sessionType"] == "NORMAL"
    elif expected == 409:
        assert response.json()["code"] == "ADMIN_CONTEXT"


def logout(page):
    with page.expect_response(WEB + "/internal/admin/logout") as result:
        page.get_by_role("button", name="로그아웃", exact=True).click()
    assert result.value.ok
    expect(page.get_by_label("관리자 ID")).to_be_visible()


def check_session_count(account_id, expected):
    with psycopg.connect(DB_DSN) as db:
        count = db.execute(
            "SELECT count(*) FROM central_account.login_session WHERE account_id = %s",
            (account_id,),
        ).fetchone()[0]
    if count != expected:
        raise RuntimeError(f"INT-002: expected {expected} Account sessions, got {count}")


def web_checks(browser, account_id):
    first, second = browser.new_page(), browser.new_page()
    profile = login(first, "001")
    session(first, profile, 200)
    print("REAL INT-001 OK")
    check_session_count(account_id, 1)
    logout(first)
    session(first, profile, 401)
    check_session_count(account_id, 0)
    print("REAL INT-002 OK")
    previous = login(first, "001")
    current = login(second, "001")
    session(first, previous, 401)
    session(second, current, 200)
    print("REAL INT-003 OK")
    logout(second)
    switched = login(second, "002")
    session(second, switched, 200)
    expect(second.locator("body")).not_to_contain_text("지자체 001")
    session(second, current, 409)
    session(second, switched, 200)
    print("REAL INT-005 OK")


def api_checks(client):
    login_result = client.post(API + "/account/logins/admin",
                               headers={"CloudFront-Viewer-Address": "127.0.0.1:3000"},
                               data={"loginId": "city001", "password": PASSWORD})
    status(login_result, 200, "Gateway login")
    headers = {"Authorization": "Bearer " + login_result.json()["data"]["accessToken"]}
    own = client.get(API + "/admin/tenant/tenants/001", headers=headers)
    status(own, 200, "own tenant")
    assert own.json()["data"]["tenantId"] == "001"
    status(client.get(API + "/admin/tenant/tenants/002", headers=headers),
           403, "other tenant", "TNT_TENANT_SCOPE_DENIED")
    print("REAL INT-004 OK")
    status(client.get(API + "/central/tenant/tenants", headers=headers),
           403, "central role", "GWY_FORBIDDEN")
    print("REAL INT-006 OK")


if __name__ == "__main__":
    ready()
    accounts = seed()
    with sync_playwright() as pw:
        failed = False
        try:
            api_checks(pw.request.new_context())
        except Exception as exc:
            print("API failure:", str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
            failed = True
        browser = pw.chromium.launch()
        try:
            web_checks(browser, accounts["001"])
        finally:
            browser.close()
        if failed:
            raise SystemExit(1)
