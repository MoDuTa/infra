"""Synthetic observations only. These tests do not require Chromium or a server."""

import unittest
from copy import deepcopy

from browser import (SCENARIOS, STORES, _row, validate_api, validate_rows,
                     validate_view)
from fixtures import CHANGED, MARKERS


def payload(tenant):
    name, code = MARKERS[tenant]
    return dict(httpStatus=200, data=dict(tenantId=tenant, tenantName=name, officialCode=code))


def snapshot(tenant):
    return {**{key: [] for key in STORES}, "seen": [tenant], "restored": False}


def reports():
    result = []
    for case, (_, tenant) in SCENARIOS.items():
        response = validate_api(tenant, 200, "private, no-store", payload(tenant))
        call = dict(screen="PASS", storage="PASS", persisted=False, requests=1, responses=1,
                    results=[dict(index=1, status="PASS", api=response)], noRequest=None)
        history = dict(back=call, direct=deepcopy(call),
                       forward=dict(call, requests=0, responses=0, results=[], noRequest="HOME"))
        result.append(_row(case, response, bfcache=False if case == "C" else None, history=history,
                           delivery="cancelled" if case == "D" else None))
    return result


class TenantSwitch(unittest.TestCase):
    def test_changed_fixture_must_disappear_even_for_same_tenant(self):
        with self.assertRaisesRegex(ValueError, "변경 표식"):
            validate_api("001", 200, "private, no-store", dict(payload("001"), extra=CHANGED))
        with self.assertRaisesRegex(ValueError, "잔류"):
            validate_view("001", dict(snapshot("001"), indexedDB=["modified"]))

    def test_both_directions_allow_common_city_labels(self):
        for tenant in ("001", "002"):
            body = dict(payload(tenant), menu=["서울", "대전"])
            self.assertIn(tenant, validate_api(tenant, 200, "NO-STORE, private", body))
            self.assertFalse(validate_view(tenant, snapshot(tenant)))

    def test_mismatched_owner_or_missing_business_field(self):
        for key, value in (("tenantId", "001"), ("officialCode", None), ("tenantName", "")):
            body = payload("002")
            body["data"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_api("002", 200, "private, no-store", body)

    def test_expected_tenant_does_not_mask_mixed_response(self):
        for record in ({"label": MARKERS["002"][0]}, {"code": MARKERS["002"][1]}, {"tenantId": "002"}):
            body = payload("001")
            body["data"]["unexpected"] = [record]
            with self.assertRaisesRegex(ValueError, "혼입"):
                validate_api("001", 200, "private, no-store", body)

    def test_failure_at_either_http_layer(self):
        for status, wrapped in ((500, 200), (200, 403), (200, None)):
            with self.subTest(status=status, wrapped=wrapped), self.assertRaisesRegex(ValueError, "응답 실패"):
                validate_api("001", status, "private, no-store", dict(payload("001"), httpStatus=wrapped))

    def test_cache_header_must_disable_storage(self):
        for cache in ("", "private", "public, no-cache", "private, x-no-store"):
            with self.subTest(cache=cache), self.assertRaisesRegex(ValueError, "캐시"):
                validate_api("001", 200, cache, payload("001"))

    def test_loading_empty_and_mixed_views(self):
        for seen in (None, [], ["002"], ["002", "001"]):
            with self.subTest(seen=seen), self.assertRaises(ValueError):
                validate_view("001", dict(snapshot("001"), seen=seen))

    def test_unread_or_stale_storage(self):
        for source in STORES:
            for value in (None, ["001"]):
                with self.subTest(source=source, value=value), self.assertRaisesRegex(ValueError, source):
                    validate_view("002", dict(snapshot("002"), **{source: value}))

    def test_transient_exposure_on_history_restoration(self):
        state = dict(snapshot("002"), restored=True)
        self.assertTrue(validate_view("002", state))
        state["seen"].insert(0, "001")
        with self.assertRaisesRegex(ValueError, "잔류"):
            validate_view("002", state)

    def test_old_response_overwrites_current_view(self):
        validate_view("002", snapshot("002"))
        with self.assertRaisesRegex(ValueError, "잔류"):
            validate_view("002", snapshot("001"))

    def test_delayed_response_must_have_observed_outcome(self):
        rows = reports()
        for outcome in ("delivered", "cancelled"):
            rows[3]["delivery"] = outcome
            validate_rows(rows)
        for unknown in (None, "timeout", "not-run"):
            rows[3]["delivery"] = unknown
            with self.assertRaisesRegex(ValueError, "지연"):
                validate_rows(rows)

    def test_incomplete_or_relabelled_evidence(self):
        rows = reports()
        validate_rows(rows)
        for malformed in (rows[:-1], rows[::-1], rows[:3] + rows[:1]):
            with self.assertRaises(ValueError):
                validate_rows(malformed)
        for field, value in (("current", "001"), ("status", "SKIP"), ("actualScreen", ""),
                             ("actualApi", None), ("residue", 0), ("method", "MOCK"), ("checks", [])):
            altered = deepcopy(rows)
            altered[0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_rows(altered)
