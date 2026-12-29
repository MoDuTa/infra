"""L-36. Exercise the real admin workspace using the auth probe's normal UI helpers."""

import json
import traceback
from time import monotonic

from fixtures import CHANGED, MARKERS


DETAIL = "/seoul/preparation"  # Shared route. The logged-in profile selects the tenant.
RUN = "/internal/admin/run"
SCENARIOS = {"A": ("001", "002"), "B": ("002", "001"), "C": ("001", "002"), "D": ("001", "002")}
STORES = ("localStorage", "sessionStorage", "indexedDB", "cacheStorage")
CHECKS = {
    "A": ["서울 상세", "대전 상세", "새로고침"],
    "B": ["대전 상세", "서울 상세", "새로고침"],
    "C": ["이전 탭", "뒤로가기", "앞으로가기", "기존 업무 상세 URL 직접 진입"],
    "D": ["서울 새로고침 응답 보류", "대전 상세", "보류 해제 후 재대조"],
}


class ObservationError(ValueError):
    """Only fixed diagnostics or known synthetic field names."""


def require(value, reason):
    if not value:
        raise ObservationError(reason)


def _owners(value):
    if isinstance(value, dict):
        for key, nested in value.items():
            if key == "tenantId":
                yield nested
            else:
                yield from _owners(nested)
    elif isinstance(value, list):
        for item in value:
            yield from _owners(item)


def validate_api(tenant, status, cache, body):
    """Only allow known synthetic fields into the report, never the raw payload."""
    require(status == 200 and isinstance(body, dict) and body.get("httpStatus") == 200, "업무 응답 실패")
    require({"private", "no-store"} <= {part.strip().lower() for part in cache.split(",")}, "캐시 제어 누락")
    data = body.get("data")
    require(isinstance(data, dict) and data.get("tenantId") == tenant, "응답 소속 불일치")
    require(all(owner == tenant for owner in _owners(data)), "업무 응답에 이전 지역 소속 혼입")
    require((data.get("tenantName"), data.get("officialCode")) == MARKERS[tenant], "업무 기준값 불일치")
    encoded = json.dumps(body, ensure_ascii=False)
    require(CHANGED not in encoded, "초기화 전 변경 표식 잔류")
    for other, markers in MARKERS.items():
        if other != tenant:
            require(not any(value in encoded for value in markers), "업무 응답에 이전 지역 표식 혼입")
    return f'200 · ownTenant · {data["tenantId"]} · {data["officialCode"]} · private, no-store'


# Remember transient on-screen exposure, including when a history entry is restored.
# Only synthetic tenant IDs leave the browser. No cookie or store values are collected.
MONITOR = """
const markers = __MARKERS__;
const seen = new Set();
const matches = value => Object.keys(markers).filter(id => markers[id].some(v => value.includes(v)));
const scan = () => {
    if (document.body && !document.hidden) matches(document.body.innerText).forEach(id => seen.add(id));
};
new MutationObserver(scan).observe(document, {subtree:true, childList:true, characterData:true, attributes:true});
document.addEventListener("visibilitychange", scan);
let restored = false;
window.addEventListener("pageshow", event => {
    if (event.persisted) { restored = true; seen.clear(); }
    scan();
});
window.tenantObservation = async () => {
    scan();
    const hits = store => matches(JSON.stringify(Object.entries(store)));
    const indexed = new Set(), cached = new Set();
    for (const info of await indexedDB.databases()) {
        const db = await new Promise((resolve, reject) => {
            const request = indexedDB.open(info.name);
            request.onupgradeneeded = () => request.transaction.abort();
            request.onerror = () => reject();
            request.onsuccess = () => resolve(request.result);
        });
        try {
            for (const name of db.objectStoreNames) {
                const rows = db.transaction(name, "readonly").objectStore(name);
                const read = req => new Promise((resolve, reject) => {
                    req.onsuccess = () => resolve(req.result);
                    req.onerror = () => reject();
                });
                const values = await Promise.all([read(rows.getAllKeys()), read(rows.getAll())]);
                matches(JSON.stringify([info.name, name, values])).forEach(id => indexed.add(id));
            }
        } finally { db.close(); }
    }
    for (const name of await caches.keys()) {
        const cache = await caches.open(name);
        for (const key of await cache.keys()) {
            const response = await cache.match(key);
            matches(name + key.url + await response.text()).forEach(id => cached.add(id));
        }
    }
    return {localStorage:hits(localStorage), sessionStorage:hits(sessionStorage),
            indexedDB:[...indexed], cacheStorage:[...cached], seen:[...seen], restored};
};
"""


def monitor_script():
    markers = dict(MARKERS, modified=[CHANGED])
    return "(() => {" + MONITOR.replace("__MARKERS__", json.dumps(markers)) + "})();"


def validate_view(tenant, observed, detail=True):
    for source in (*STORES, "seen"):
        values = observed.get(source)
        require(isinstance(values, list), f"{source} 관측 누락")
        require(all(value == tenant for value in values), f"{source} 이전 지역 표식 잔류")
    if detail:
        require(tenant in observed["seen"], "신규 지역 업무 화면 미표시")
    require(type(observed.get("restored")) is bool, "이력 관측 누락")
    return observed["restored"]


def _view(page, tenant, detail=True):
    if detail:
        name, code = MARKERS[tenant]
        page.get_by_role("heading", name=f"{name} · {tenant}", exact=True).wait_for()
        page.get_by_text(code, exact=True).wait_for()
        require(not page.locator(".live [role=alert]:visible").count(), "업무 화면 오류")
    return validate_view(tenant, page.evaluate("() => window.tenantObservation()"), detail)


def _response(response, tenant):
    request = response.request
    require(request.method == "POST" and request.post_data_json.get("params") == {"tenantId": tenant},
            "업무 요청 소속 불일치")
    return validate_api(tenant, response.status, response.headers.get("cache-control", ""), response.json())


def _detail(page, url, tenant, reload=False):
    def own(response):
        return (response.url == url + RUN and response.request.method == "POST"
                and response.request.post_data_json.get("command") == "ownTenant")

    with page.expect_response(own) as result:
        if reload:
            page.reload()
        else:
            page.goto(url + DETAIL)
    api = _response(result.value, tenant)
    _view(page, tenant)
    return api


def _row(case, api, *, delivery=None, bfcache=None):
    old, tenant = SCENARIOS[case]
    name, code = MARKERS[tenant]
    return dict(id=case, previous=old, current=tenant, role="TENANT_GENERAL", screen=DETAIL,
                api="POST " + RUN + " · ownTenant", expected=f"{tenant} 상세만 표시",
                actualScreen=f"{name} · {tenant} · {code}", actualApi=api,
                residue=False, method="REAL", status="PASS", reason="", checks=CHECKS[case].copy(),
                delivery=delivery, bfcache=bfcache)


def validate_rows(rows):
    require(isinstance(rows, list) and len(rows) == len(SCENARIOS), "브라우저 증빙 누락")
    for case, row in zip(SCENARIOS, rows):
        tenant = SCENARIOS[case][1]
        api = f"200 · ownTenant · {tenant} · {MARKERS[tenant][1]} · private, no-store"
        require(isinstance(row, dict) and row.get("residue") is False, "화면 잔류 또는 증빙 누락")
        delivery = row.get("delivery") if case == "D" else None
        restored = row.get("bfcache") if case == "C" else None
        if case == "D":
            require(delivery in ("cancelled", "delivered"), "지연 응답 처리 결과 누락")
        if case == "C":
            require(type(restored) is bool, "이력 복귀 관측 누락")
        require(row == _row(case, api, delivery=delivery, bfcache=restored), f"{case} 전환 증빙 불일치")


def _login(auth, page, tenant):
    profile = auth.login(page, tenant)
    auth.session(page, profile, 200)
    _view(page, tenant, detail=False)


def _history(page, peer, auth, old_url):
    peer.get_by_label("관리자 ID").wait_for()
    _view(peer, "002", detail=False)
    peer.close()
    # Both logout and login replace the document. Revisit the Seoul entry
    # saved below the home page, then move forward to Daejeon's live home.
    page.go_back()
    require(page.url == old_url, "이전 상세 주소에 복귀하지 않음")
    restored = _view(page, "002")
    page.go_forward()
    page.get_by_role("link", name="모두타 지자체 002 운영 홈", exact=True).wait_for()
    _view(page, "002", detail=False)
    api = _detail(page, auth.WEB, "002")
    require(page.url == old_url, "기존 상세 주소 재진입 실패")
    return _row("C", api, bfcache=restored)


def _wait(page, condition, reason):
    deadline = monotonic() + 12
    while not condition():
        require(monotonic() < deadline, reason)
        page.wait_for_timeout(50)


def _delay(page, auth):
    """Hold one genuine BFF response. Routing starts only after the history tests."""
    pending = {}
    finished = []

    def hold(route):
        request = route.request
        if pending or request.post_data_json.get("command") != "ownTenant":
            route.continue_()
            return
        pending.update(route=route, response=route.fetch(timeout=10000))

    # Playwright wraps Python listeners. A bound list.append has no writable attributes.
    page.on("requestfinished", lambda request: finished.append(request))
    page.route(auth.WEB + RUN, hold)
    page.get_by_role("button", name="새로고침", exact=True).click()
    _wait(page, lambda: pending, "이전 지역 실제 응답 미관측")
    route, response = pending["route"], pending["response"]
    request = route.request
    require(request.post_data_json["params"] == {"tenantId": "001"}, "지연 대상 불일치")
    validate_api("001", response.status, response.headers.get("cache-control", ""), response.json())
    auth.logout(page)
    _login(auth, page, "002")
    api = _detail(page, auth.WEB, "002")
    if not request.failure:
        route.fulfill(response=response)
    _wait(page, lambda: request.failure or request in finished, "실제 응답 취소·전달 증빙 누락")
    if request.failure:
        require(request.failure == "net::ERR_ABORTED", "지연 중 예상하지 못한 전송 오류")
    page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done())))")
    _view(page, "002")
    return _row("D", api, delivery="cancelled" if request.failure else "delivered")


def exercise(browser, auth):
    """Use a single switch tab and preserve its complete history and storage."""
    context = browser.new_context()
    context.set_default_timeout(15000)
    context.add_init_script(monitor_script())
    errors = []
    context.on("page", lambda p: p.on("pageerror", lambda _: errors.append(True)))
    step = "A 서울 상세"
    try:
        page = context.new_page()
        _login(auth, page, "001")
        _detail(page, auth.WEB, "001")
        old_url = page.url
        peer = context.new_page()
        _detail(peer, auth.WEB, "001")
        page.bring_to_front()
        page.goto(auth.WEB + "/seoul")
        step = "A 대전 전환"
        auth.logout(page)
        _login(auth, page, "002")
        step = "C 탭·이력·직접 진입"
        history = _history(page, peer, auth, old_url)
        step = "A 대전 새로고침"
        forward = _row("A", _detail(page, auth.WEB, "002", reload=True))
        step = "B 서울 전환"
        auth.logout(page)
        _login(auth, page, "001")
        _detail(page, auth.WEB, "001")
        reverse = _row("B", _detail(page, auth.WEB, "001", reload=True))
        step = "D 서울 응답 지연"
        delayed = _delay(page, auth)
        auth.logout(page)
        require(not errors, "브라우저 예외 발생")
        rows = [forward, reverse, history, delayed]
        validate_rows(rows)
        return rows
    except Exception as exc:
        # Playwright exceptions may include form values, requests or rendered text.
        reason = str(exc) if isinstance(exc, ObservationError) else type(exc).__name__
        frames = [str(frame.lineno) for frame in traceback.extract_tb(exc.__traceback__)
                  if frame.filename == __file__]
        if frames:
            reason += " (browser.py " + "/".join(frames) + ")"
        raise ValueError(f"{step}: {reason}") from None
    finally:
        context.close()
