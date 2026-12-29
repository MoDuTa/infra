"""Synthetic migration, fixture and reset checks. No database or auth client required."""

import io
import unittest
from unittest.mock import Mock, patch

import admin
import browser
from fixtures import expected


class AdminProbe(unittest.TestCase):
    def test_migration_history_cannot_skip_or_fail_intermediate_steps(self):
        account, tenant = [[(v, True) for v in versions] for versions in admin.MIGRATIONS.values()]
        db = Mock()
        db.execute.return_value.fetchall.side_effect = [account, tenant]
        self.assertEqual(admin._versions(db), admin.VERSIONS)
        for bad in (account[1:], [(account[0][0], False)] + account[1:]):
            db.execute.return_value.fetchall.side_effect = [bad, tenant]
            with self.assertRaisesRegex(ValueError, "Flyway"):
                admin._versions(db)

    def test_hidden_extra_row_and_partial_seed_are_rejected(self):
        db = Mock()
        for counts in ((2, 2, 3, 2), (2, 1, 2, 2)):
            db.execute.return_value.fetchone.return_value = counts
            with self.assertRaisesRegex(ValueError, "row count"):
                admin._counts(db, 2)

    def test_account_link_and_unchanged_daejeon(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = (2, 2, 2, 2)
        accounts = {"001": "a", "002": "b"}
        records = [row + [accounts[row[0]]] for row in expected("admin", True)]
        db.execute.return_value.fetchall.return_value = records
        self.assertEqual(admin._snapshot(db, accounts, True), expected("admin", True))
        with self.assertRaisesRegex(ValueError, "account"):
            admin._snapshot(db, {"001": "b", "002": "a"}, True)
        records[1][1] = records[0][1]
        with self.assertRaisesRegex(ValueError, "fixture"):
            admin._snapshot(db, accounts, True)

    def test_old_tab_requires_login_and_no_marker(self):
        page = Mock(url="http://127.0.0.1:3000/login?notice=expired")
        page.get_by_text.return_value.count.return_value = 0
        state = {**{key: [] for key in browser.STORES}, "seen": ["002"], "restored": False}
        page.evaluate.return_value = state
        with self.assertRaisesRegex(ValueError, "잔류"):
            admin._previous(page)
        state["seen"] = []
        page.url = "http://127.0.0.1:3000/seoul"
        with self.assertRaisesRegex(ValueError, "redirect"):
            admin._previous(page)

    def test_out_of_order_generation_stops_before_seeding(self):
        auth = Mock()
        with patch("sys.stdin", io.StringIO("1\n")), patch("sys.stdout", io.StringIO()) as output:
            with self.assertRaises(SystemExit):
                admin.cycles(None, auth)
        self.assertEqual(output.getvalue(), "ERROR generation-0 order ValueError\n")
        auth.seed.assert_not_called()

    def test_database_failure_does_not_emit_raw_details_or_success(self):
        auth = Mock()
        auth.psycopg.connect.side_effect = ConnectionError("unfiltered diagnostic")
        with patch("sys.stdin", io.StringIO("0\n")), patch("sys.stdout", io.StringIO()) as output:
            with self.assertRaises(SystemExit):
                admin.cycles(None, auth)
        self.assertEqual(output.getvalue(), "ERROR generation-0 flyway-seed ConnectionError\n")
        auth.seed.assert_not_called()
