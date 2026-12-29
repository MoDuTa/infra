"""Controlled Playwright events, with the real history, view and API validators."""

import json
import unittest
from copy import deepcopy
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import browser
import evidence
import run
from test_browser import payload, snapshot
from test_evidence import fixture

AUTH = SimpleNamespace(WEB="http://127.0.0.1:3000")
URL = AUTH.WEB + browser.DETAIL


class Reply:
    def __init__(self, kind="ok", tenant="002"):
        self.url = AUTH.WEB + browser.RUN
        self.request = Mock(url=self.url, method="POST", failure=None)
        self.request.post_data_json = dict(command="ownTenant", params={"tenantId": tenant})
        self.status = 503 if kind == "http" else 200
        self.headers = {"cache-control": "private, no-store"}
        self.body = payload(tenant)
        if kind == "mixed":
            self.body["data"]["extra"] = {"tenantId": "001"}
        if kind == "wrong":
            self.body["data"]["tenantId"] = "001"
        self.kind = kind
        self.reads = 0

    def json(self):
        self.reads += 1
        if self.kind == "unreadable":
            raise RuntimeError("Network.getResponseBody: No resource with given identifier found")
        if self.kind == "json":
            raise json.JSONDecodeError("bad", "sensitive", 0)
        return self.body


class Page:
    def __init__(self, back, restored=False):
        self.back = back
        self.restored = restored
        self.direct = Reply()
        self.forward = []
        self.listeners = {}
        self.url = AUTH.WEB + "/seoul"
        self.pending = []
        self.visits = []
        self.control = Mock()
        self.control.count.return_value = 0

    def on(self, event, callback):
        self.listeners.setdefault(event, []).append(callback)

    def remove_listener(self, event, callback):
        self.listeners[event].remove(callback)

    def emit(self, event, obj):
        for callback in self.listeners.get(event, []):
            callback(obj)

    def send(self, reply):
        self.emit("request", reply.request)
        self.emit("response", reply)
        self.emit("requestfinished", reply.request)

    def go_back(self):
        self.visits.append("back")
        self.url = URL
        for reply in self.back:
            self.send(reply)

    def go_forward(self):
        self.visits.append("forward")
        self.url = AUTH.WEB + "/seoul"
        for reply in self.forward:
            self.send(reply)

    def goto(self, url):
        self.visits.append("direct")
        self.url = url
        self.send(self.direct)

    def get_by_role(self, *args, **kwargs):
        return self.control

    get_by_text = get_by_role
    locator = get_by_role
    get_by_label = get_by_role

    def close(self):
        pass

    def evaluate(self, script):
        return dict(snapshot("002"), restored=self.restored and self.visits == ["back"])

    def wait_for_function(self, *args, **kwargs):
        pass

    def wait_for_timeout(self, _):
        self.pending.pop(0)()

    def history(self):
        return browser._history(self, Page([]), AUTH, URL)


class History(unittest.TestCase):
    def check_closed(self, page):
        self.assertFalse(any(page.listeners.values()))

    def reject(self, page, expected):
        with self.assertRaisesRegex(browser.HistoryError, expected) as error:
            page.history()
        self.check_closed(page)
        return error.exception.history

    def test_back_and_direct_have_independent_success(self):
        page = Page([Reply()])
        record = page.history()
        self.assertEqual(page.visits, ["back", "forward", "direct"])
        self.assertEqual((page.back[0].reads, page.direct.reads), (1, 1))
        history = record["history"]
        self.assertEqual(history["back"]["results"][0]["status"], "PASS")
        self.assertEqual(history["direct"]["results"][0]["api"], record["actualApi"])
        self.assertEqual(history["forward"]["noRequest"], "HOME")
        self.check_closed(page)

    def test_hidden_seoul_data_fails_before_clean_direct_entry(self):
        page = Page([Reply("mixed")])
        back = self.reject(page, "혼입")["back"]
        self.assertEqual((back["screen"], back["storage"]), ("PASS", "PASS"))
        self.assertEqual(page.visits, ["back"])
        self.assertEqual(page.direct.reads, 0)

    def test_all_replies_are_checked_including_first_middle_and_last(self):
        for bad in (None, 0, 1, 2):
            replies = [Reply("mixed" if i == bad else "ok") for i in range(3)]
            page = Page(replies)
            with self.subTest(bad=bad):
                if bad is None:
                    row = page.history()
                    self.assertEqual(row["history"]["back"]["responses"], 3)
                else:
                    details = self.reject(page, "혼입")["back"]["results"]
                    self.assertEqual(details[bad]["status"], "INVALID_RESPONSE")
                self.assertEqual([reply.reads for reply in replies], [1, 1, 1])

    def test_requests_and_out_of_order_replies_are_paired(self):
        first, second = Reply(), Reply("wrong")
        page = Page([])
        def navigate():
            page.url = URL
            for reply in (first, second):
                page.emit("request", reply.request)
            for reply in (second, first):
                page.emit("response", reply)
                page.emit("requestfinished", reply.request)
        page.go_back = navigate
        entries = self.reject(page, "#2 INVALID_RESPONSE")["back"]["results"]
        self.assertEqual([r["status"] for r in entries], ["PASS", "INVALID_RESPONSE"])

    def test_reply_after_render_is_drained_before_forward(self):
        page = Page([Reply()])
        late = Reply("mixed")
        page.wait_for_function = lambda *a, **kw: page.emit("request", late.request)
        page.pending.extend([lambda: page.emit("response", late),
                             lambda: page.emit("requestfinished", late.request)])
        self.assertEqual(self.reject(page, "혼입")["back"]["responses"], 2)
        self.assertFalse(page.pending)
        self.assertEqual(page.visits, ["back"])

    def test_foreign_request_with_correct_daejeon_response(self):
        reply = Reply()
        reply.request.post_data_json["params"]["tenantId"] = "001"
        self.reject(Page([reply]), "요청 소속")

    def test_new_call_during_final_storage_read_is_checked_before_leaving(self):
        page = Page([Reply()])
        late = Reply()
        original = page.evaluate
        reads = []

        def observe(script):
            reads.append(True)
            if len(reads) == 2:
                page.emit("request", late.request)
                page.pending.extend([lambda: page.emit("response", late),
                                     lambda: page.emit("requestfinished", late.request)])
            return original(script)

        page.evaluate = observe
        self.assertEqual(page.history()["history"]["back"]["responses"], 2)
        self.assertEqual(late.reads, 1)

    def test_late_storage_residue_overrides_initial_clean_observation(self):
        page = Page([Reply()])
        page.evaluate = Mock(side_effect=[snapshot("002"), dict(snapshot("002"), localStorage=["001"])])
        back = self.reject(page, "localStorage")["back"]
        self.assertEqual((back["screen"], back["storage"]), ("PASS", "FAIL"))

    def test_nested_tenant_fields_in_request_and_reply(self):
        reply = Reply()
        reply.body["data"]["extra"] = [{"sourceTenantId": "001"}]
        self.reject(Page([reply]), "혼입")
        other = Reply()
        other.request.post_data_json["query"] = {"tenantId": "001"}
        self.reject(Page([other]), "요청 소속")

    def test_wrong_tenant_in_successful_http_reply(self):
        self.reject(Page([Reply("wrong")]), "응답 소속")
        extra = Reply()
        extra.body["meta"] = {"tenantId": "001"}
        self.reject(Page([extra]), "혼입")

    def test_http_and_json_failures_are_distinct(self):
        self.reject(Page([Reply("http")]), "업무 응답 실패")
        self.reject(Page([Reply("json")]), "INVALID_JSON")

    def test_unavailable_devtools_body_fails_without_exposing_exception(self):
        page = Page([Reply("unreadable")])
        back = self.reject(page, "BODY_UNAVAILABLE")["back"]
        self.assertNotIn("Network.getResponseBody", json.dumps(back))
        self.assertEqual(page.direct.reads, 0)

    def test_failure_cancellation_or_missing_response_are_not_cache_hits(self):
        for event, reason, expected in (("requestfailed", "net::ERR_ABORTED", "CANCELLED"),
                                        ("requestfailed", "net::ERR_FAILED", "REQUEST_FAILED"),
                                        ("requestfinished", None, "MISSING_RESPONSE")):
            page = Page([], True)
            def send(reply):
                reply.request.failure = reason
                page.emit("request", reply.request)
                page.emit(event, reply.request)
            page.send = send
            page.back.append(Reply())
            with self.subTest(event=event, reason=reason):
                self.reject(page, expected)

    def test_never_finished_request_times_out(self):
        page = Page([Reply()])
        page.send = lambda reply: page.emit("request", reply.request)
        with patch.object(browser, "monotonic", side_effect=[0, 13]):
            self.reject(page, "PENDING")

    def test_persisted_document_without_request_has_no_api_pass(self):
        page = Page([], True)
        row = page.history()
        back = row["history"]["back"]
        self.assertTrue(row["bfcache"])
        self.assertEqual((back["requests"], back["responses"], back["results"]), (0, 0, []))
        self.assertEqual(back["noRequest"], "BFCACHE")
        self.assertEqual(page.direct.reads, 1)
        self.check_closed(page)

    def test_persisted_document_with_requests_still_checks_every_body(self):
        back = Page([Reply(), Reply()], True).history()["history"]["back"]
        self.assertTrue(back["persisted"])
        self.assertEqual(len(back["results"]), 2)
        self.reject(Page([Reply("mixed")], True), "혼입")

    def test_no_request_without_persisted_is_unconfirmed(self):
        back = self.reject(Page([]), "요청 미확인")["back"]
        self.assertEqual(back["noRequest"], "UNCONFIRMED")

    def test_unrelated_commands_urls_methods_and_previous_requests_are_excluded(self):
        wrong_url, wrong_command, wrong_method, old = [Reply("mixed") for _ in range(4)]
        wrong_url.url = wrong_url.request.url = wrong_url.url + "/other"
        wrong_command.request.post_data_json["command"] = "ownTenantHistory"
        wrong_method.request.method = "GET"
        page = Page([wrong_url, wrong_command, wrong_method, Reply()])
        page.wait_for_function = lambda *a, **kw: page.emit("response", old)
        self.assertEqual(page.history()["history"]["back"]["requests"], 1)
        self.assertTrue(all(not r.reads for r in (wrong_url, wrong_command, wrong_method, old)))

    def test_listener_error_reaches_main_and_is_sanitized(self):
        page = Page([Reply()])
        with patch.object(browser, "_own", side_effect=RuntimeError("private payload")):
            history = self.reject(page, "이벤트 수집 실패")
        self.assertEqual(history["back"]["listenerError"], "request")
        self.assertNotIn("private payload", json.dumps(history))

    def test_forward_is_independent_and_checks_any_own_tenant_call(self):
        page = Page([Reply()])
        page.forward = [Reply("mixed")]
        history = self.reject(page, "forward")
        self.assertEqual(history["back"]["responses"], 1)
        self.assertEqual(page.visits, ["back", "forward"])

    def test_direct_and_reload_do_not_stop_after_first_reply(self):
        page = Page([Reply()])
        page.reload = lambda: [page.send(r) for r in (Reply(), Reply("mixed"))]
        with self.assertRaisesRegex(browser.ObservationError, "혼입"):
            browser._detail(page, AUTH.WEB, "002", reload=True)
        self.check_closed(page)
        page.direct = Reply("wrong")
        self.assertEqual(self.reject(page, "direct")["back"]["requests"], 1)

    def test_screen_error_also_releases_all_listeners(self):
        page = Page([Reply()])
        page.control.wait_for.side_effect = TimeoutError()
        self.reject(page, "TimeoutError")


class HistoryEvidence(unittest.TestCase):
    def test_back_proof_cannot_be_replaced_by_direct_success(self):
        for bad in (None, {}, {"direct": {}}):
            report = fixture()
            report["cycles"][0]["browser"][2]["history"] = bad
            with self.assertRaises(ValueError):
                evidence.verify(report)

    def test_reject_tampered_counts_results_and_region(self):
        report = fixture()
        evidence.verify(report)
        row = report["cycles"][0]["browser"][2]
        for step in ("back", "direct"):
            for edits in (dict(requests=2), dict(responses=True), dict(results=[]),
                          dict(storage="FAIL"), dict(results=[dict(index=1, status="FAIL", api=row["actualApi"])]),
                          dict(results=[dict(index=1, status="PASS", api=row["actualApi"].replace("002", "001"))])):
                altered = deepcopy(report)
                altered["cycles"][0]["browser"][2]["history"][step].update(edits)
                with self.subTest(step=step, change=edits), self.assertRaises(ValueError):
                    evidence.verify(altered)

    def test_cache_evidence_requires_persisted_and_no_fabricated_pass(self):
        report = fixture()
        row = Page([], True).history()
        report["cycles"][0]["browser"][2] = row
        evidence.verify(report)
        back = row["history"]["back"]
        for edits in (dict(persisted=False), dict(noRequest=None), dict(results=[dict(status="PASS")])):
            altered = deepcopy(report)
            altered["cycles"][0]["browser"][2]["history"]["back"].update(edits)
            with self.assertRaises(ValueError):
                evidence.verify(altered)
        row["bfcache"] = back["persisted"] = False
        with self.assertRaises(ValueError):
            evidence.verify(report)

    def test_failure_is_preserved_through_probe_and_markdown(self):
        with self.assertRaises(browser.HistoryError) as failure:
            Page([Reply("unreadable")]).history()
        exc = failure.exception
        stream = "HISTORY " + json.dumps([str(exc), exc.history]) + "\n"
        process = SimpleNamespace(stdin=StringIO(), stdout=StringIO(stream))
        with patch.object(run.signal, "alarm"), self.assertRaises(browser.HistoryError) as parent:
            run.admin_cycle(process, 0)
        report = dict(fixture(), cycles=[], error=str(parent.exception), historyFailure=parent.exception.history)
        table = evidence.markdown(report)
        self.assertIn("BODY_UNAVAILABLE", table)
        self.assertIn("| 직접 진입 | 미실행", table)
        self.assertNotIn("getResponseBody", table)
        with self.assertRaises(ValueError):
            evidence.verify(report)
