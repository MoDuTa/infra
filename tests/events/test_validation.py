import unittest
from copy import deepcopy

from validation import expected_ride, expected_totals, validate_alert


class RideTest(unittest.TestCase):
    def setUp(self):
        self.source = dict(tenantId="001", payload=dict(userId="u", rentalId="r"))

    def test_tenant_totals(self):
        expected = expected_totals([self.source, dict(self.source, tenantId="002"), self.source])
        self.assertEqual(expected, {"001": (2, 600), "002": (1, 300)})
        self.assertNotEqual(expected, {"001": (1, 600), "002": (2, 300)})
        self.assertNotEqual(expected, {"001": (2, 300), "002": (1, 600)})

    def test_ride_fields(self):
        ledger = [("RENT", 200, "001", "u"), ("RETURN", 100, "001", "u")]
        expected = expected_ride(self.source)
        self.assertEqual(expected, (ledger, 300, [("001", True)], [("001", "u", True)], 1))
        self.assertNotEqual(expected[0], [("RENT", 100, "001", "u"), ("RETURN", 200, "001", "u")])
        self.assertNotEqual(expected[2], [("002", True)])
        self.assertNotEqual(expected[3], [("002", "u", True)])
        self.assertNotEqual(expected[3], [("001", "v", True)])


class AlertTest(unittest.TestCase):
    def setUp(self):
        self.source = dict(tenantId="001", payload=dict(userId="u", rentalId="r"))
        payload = dict(targetUserId="u", alertType="MIL_EARNED", causeId="r", businessId="r",
                       params=dict(rentalId="r", tenantId="001", rentPaid=200, returnPaid=100, totalPaid=300))
        self.row = dict(topic="central.mileage.alert-requested", message_key="u", id="id", payload=payload)
        self.event = dict(eventId="id", tenantId="001", eventType="EV-MIL-02", payload=deepcopy(payload))

    def check(self):
        validate_alert(self.row, self.row["topic"], self.row["message_key"], self.event, self.source)

    def test_valid(self):
        self.check()

    def test_wrong_topic_even_if_outbox_matches(self):
        self.row["topic"] = "other"
        with self.assertRaises(ValueError):
            self.check()

    def test_wrong_id(self):
        self.event["eventId"] = "other"
        with self.assertRaises(ValueError):
            self.check()

    def test_modified_payload(self):
        self.event["payload"]["extra"] = "other"
        with self.assertRaises(ValueError):
            self.check()

    def test_wrong_data_even_if_outbox_matches(self):
        for field in ("targetUserId", "causeId", "businessId", "rentalId", "tenantId", "returnPaid"):
            with self.subTest(field=field):
                row, event = deepcopy(self.row), deepcopy(self.event)
                for obj in (row, event):
                    payload = obj["payload"]
                    target = payload if field in payload else payload["params"]
                    target[field] = 200 if field == "returnPaid" else "other"
                if field == "targetUserId":
                    row["message_key"] = "other"
                with self.assertRaises(ValueError):
                    validate_alert(row, row["topic"], row["message_key"], event, self.source)
