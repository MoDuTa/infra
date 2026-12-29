"""Recheck the offline reader with partial, stale and mismatched synthetic results."""

import unittest

import station
from evidence import ADMIN_VERSIONS, markdown, verify
from fixtures import BACKEND, WEB, AUTH, expected
from test_browser import reports


def fixture(mode="admin"):
    admin = mode == "admin"
    cycles = []
    for index in range(4):
        row = dict(db=str(index) * 64, index=index, baseline=expected(mode),
                   changed=expected(mode, True) if index < 3 else None,
                   versions=ADMIN_VERSIONS if admin else station.VERSIONS,
                   api=["001", "002"] if admin else station.API)
        if admin:
            row.update(priorLoggedOut=True if index else None, browser=reports() if not index else [])
        cycles.append(row)
    return dict(mode=mode, cleaned=True, error=None, project="td-" + "f" * 24,
                cycles=cycles, backend=BACKEND, web=WEB if admin else None, auth=AUTH if admin else None)


class Reconciliation(unittest.TestCase):
    def test_failed_run_has_no_inferred_browser_success(self):
        result = dict(fixture(), cycles=[], error="browser probe failed")
        table = markdown(result)
        self.assertEqual(table.count("미완료"), 4)
        self.assertNotIn("PASS", table)
        self.assertIn("browser probe failed", table)

    def test_unknown_fields_cannot_be_used_as_valid_evidence(self):
        result = fixture()
        with self.assertRaises(ValueError):
            verify(dict(result, unreviewed="extra"))
        result["cycles"][2]["unreviewed"] = "extra"
        with self.assertRaises(ValueError):
            verify(result)

    def test_database_must_be_replaced_three_times_in_order(self):
        for mode in ("station", "admin"):
            result = fixture(mode)
            verify(result)
            cycles = result["cycles"]
            for bad in [cycles[:-1], cycles[:3] + cycles[:1], list(reversed(cycles))]:
                with self.assertRaises(ValueError):
                    verify(dict(result, cycles=bad))

    def test_change_and_return_to_baseline_are_both_required(self):
        for i, field, values in ((1, "changed", expected("admin")),
                                 (2, "baseline", expected("admin", True)),
                                 (3, "baseline", expected("admin")[:1])):
            result = fixture()
            result["cycles"][i][field] = values
            with self.assertRaisesRegex(ValueError, "fixture"):
                verify(result)

    def test_no_success_after_incomplete_cleanup_or_failed_seed(self):
        for edits in (dict(error="partial seed"), dict(cleaned=False), dict(cleaned=1),
                      dict(backend=None), dict(web=None), dict(auth=None)):
            with self.assertRaises(ValueError):
                verify(dict(fixture(), **edits))

    def test_missing_api_or_old_tab_evidence(self):
        for field, value in (("priorLoggedOut", 1), ("api", ["001"]), ("versions", {})):
            result = fixture()
            result["cycles"][3][field] = value
            with self.assertRaises(ValueError):
                verify(result)
