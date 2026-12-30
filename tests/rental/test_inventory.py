import json
import unittest
from datetime import datetime, timedelta
from uuid import UUID
from unittest.mock import Mock, patch

import inventory as suite


class InventoryTest(unittest.TestCase):
    def setUp(self):
        output = patch("builtins.print")
        output.start()
        self.addCleanup(output.stop)
        self.lab = Mock()
        self.lab.exec.return_value = "\n".join(suite.API)

    def test_events(self):
        for seq, count in ((2, 4), (3, 5)):
            suite.publish(self.lab, seq, count)
            args, kwargs = self.lab.exec.call_args
            self.assertIn("001.rental.station-stock-changed", args)
            key, raw = kwargs["stdin"].split("|")
            event = json.loads(raw)
            self.assertEqual(key, suite.REGIONS["001"]["id"])
            self.assertEqual(event["payload"]["stationId"], key)
            self.assertEqual(event["tenantId"], "001")
            self.assertEqual(event["payload"]["stockSeq"], seq)
            self.assertEqual(event["payload"]["availableCount"], count)

    def test_envelope_and_kst(self):
        suite.publish(self.lab, 2, 4)
        event = json.loads(self.lab.exec.call_args.kwargs["stdin"].split("|", 1)[1])
        self.assertEqual(UUID(event["eventId"]).version, 7)
        self.assertEqual(event["eventType"], "EV-RNT-05")
        self.assertEqual(event["schemaVersion"], 1)
        self.assertIs(event["payload"]["isResend"], False)
        self.assertEqual(event["occurredAt"], event["payload"]["changedAt"])
        for stamp in (event["occurredAt"], event["payload"]["changedAt"]):
            self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?\+09:00$")
            self.assertEqual(datetime.fromisoformat(stamp).utcoffset(), timedelta(hours=9))

    def verify(self, rows, wrong_cache=False, phase="decrease"):
        status = suite.cache_value("001", 3, "ACTIVE")
        other = status if wrong_cache else suite.cache_value("002", 3, "ACTIVE")
        with patch.object(suite, "inventory", side_effect=rows), \
                patch.object(suite, "redis", side_effect=[json.dumps(status), json.dumps(other)]), \
                patch.object(suite.time, "sleep"):
            revision, count = (2, 4) if phase == "decrease" else (3, 5)
            suite.check(self.lab, phase, revision, count, status)

    def test_delayed_consumer(self):
        self.verify([[1, 5], [1, 5], [1, 5], [2, 4]])

    def test_delayed_restore(self):
        self.verify([[1, 5], [2, 4], [1, 5], [3, 5]], phase="restore")

    def test_late_expected_stock_is_rejected(self):
        with patch.object(suite.time, "monotonic", side_effect=[0, 59, 60.1]):
            with self.assertRaisesRegex(ValueError, "event timeout"):
                self.verify([[1, 5], [1, 5], [1, 5], [2, 4]])

    def test_pending_stock_times_out(self):
        with patch.object(suite.time, "monotonic", side_effect=[0, 60]):
            with self.assertRaisesRegex(ValueError, "event timeout"):
                self.verify([[1, 5], [1, 5]])

    def test_status_change_cannot_regress_even_temporarily(self):
        for phase in ("paused", "active"):
            with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, "unexpected Seoul"):
                self.verify([[1, 5], [2, 4], [1, 5], [3, 5]], phase=phase)

    def test_wrong_stock_or_sequence(self):
        for rows in ([[1, 4]], [[2, 5]], [[1, 5], [2, 5]], [[1, 5], [3, 4]]):
            with self.assertRaises(ValueError):
                self.verify(rows)

    def test_wrong_region_cache(self):
        with self.assertRaisesRegex(ValueError, "002 Redis"):
            self.verify([[1, 5], [2, 4]], True)

    def test_missing_api(self):
        self.lab.exec.return_value = ""
        with self.assertRaisesRegex(ValueError, "API evidence"):
            self.verify([[1, 5], [2, 4]])

    def test_foreign_row(self):
        with patch.object(suite, "_sql", return_value=json.dumps([[suite.REGIONS["002"]["id"], 1, 5]])):
            with self.assertRaises(ValueError):
                suite.inventory(self.lab, "001")
