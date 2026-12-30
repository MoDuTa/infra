import unittest
from copy import deepcopy

from validation import validate_alert


class AlertTest(unittest.TestCase):
    def setUp(self):
        payload = dict(targetUserId="u", alertType="MIL_EARNED",
                       params=dict(rentPaid=200, returnPaid=100, totalPaid=300))
        self.row = dict(topic="alerts", message_key="u", id="id", payload=payload)
        self.event = dict(eventId="id", eventType="EV-MIL-02", payload=deepcopy(payload))

    def test_valid(self):
        validate_alert(self.row, "alerts", "u", self.event)

    def test_wrong_route_or_event(self):
        for topic, key, eid in [("other", "u", "id"), ("alerts", "v", "id"), ("alerts", "u", "other")]:
            with self.subTest(topic=topic, key=key, eid=eid), self.assertRaises(ValueError):
                validate_alert(self.row, topic, key, dict(self.event, eventId=eid))

    def test_modified_payload(self):
        self.event["payload"]["targetUserId"] = "other"
        with self.assertRaises(ValueError):
            validate_alert(self.row, "alerts", "u", self.event)

    def test_wrong_amount_even_if_outbox_matches(self):
        for obj in [self.row, self.event]:
            obj["payload"]["params"]["returnPaid"] = 200
        with self.assertRaises(ValueError):
            validate_alert(self.row, "alerts", "u", self.event)
