"""No Docker or driver imports. Exercise the same contract as the live consumer."""

import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

from contract import business_key, eligible, new_id, sample, theft_pair, topic_for, validate


class RideEnded(unittest.TestCase):
    def setUp(self):
        self.event = sample()
        self.payload = self.event["payload"]
        self.topic = "001.rental.ride-ended"
        self.key = self.payload["rentalId"]

    def reject(self, **fields):
        with self.assertRaises(ValueError):
            validate(self.topic, self.key, {**self.event, **fields})

    def test_normal_return_in_each_region(self):
        for tenant in ("001", "002"):
            event = sample(tenant)
            p = event["payload"]
            self.assertEqual(topic_for(tenant), f"{tenant}.rental.ride-ended")
            validate(topic_for(tenant), p["rentalId"], event)
            self.assertLess(p["endedAt"], p["dueAt"])
            self.assertFalse(p["isCorrection"] or p["isNoCharge"] or p["isLateReturn"])
            self.assertTrue(eligible(p))

    def test_ordered_uuid7_with_a_frozen_clock_and_counter_rollover(self):
        with patch("contract.time.time_ns", return_value=0):
            ids = [new_id() for _ in range(4100)]
        self.assertEqual(ids, sorted(set(ids)))
        self.assertTrue(all(UUID(value).version == 7 for value in ids))

    def test_required_envelope_and_return_fields(self):
        for name in self.event:
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate(self.topic, self.key, {k: v for k, v in self.event.items() if k != name})
        for name in self.payload:
            with self.subTest(name=name):
                self.reject(payload={k: v for k, v in self.payload.items() if k != name})

    def test_compatible_additions(self):
        self.event["newField"] = {"example": 1}
        self.payload["optionalField"] = None
        validate(self.topic, self.key, self.event)

    def test_message_key_and_topic(self):
        with self.assertRaises(ValueError):
            validate(self.topic, sample()["payload"]["rentalId"], self.event)
        for topic in ("002.rental.ride-ended", "001.rental.fee-confirmed", "central.rental.ride-ended"):
            with self.subTest(topic=topic), self.assertRaises(ValueError):
                validate(topic, self.key, self.event)

    def test_reject_cross_region_even_when_key_matches(self):
        foreign = sample("002")["payload"]
        for field in ("rentalId", "rentStationId", "returnStationId", "bikeNo"):
            p = {**self.payload, field: foreign[field]}
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate(self.topic, p["rentalId"], {**self.event, "payload": p})
        for tenant in (1, "1", "000", "003", "００１", None):
            with self.subTest(tenant=tenant), self.assertRaises(ValueError):
                topic_for(tenant)

    def test_reject_invalid_envelope(self):
        for field, values in {
            "eventId": [str(uuid4()), new_id().replace("-", ""), None],
            "eventType": ["EV-RNT-02", "", None],
            "schemaVersion": [True, 0, 2, 1.0, "1"],
            "payload": [None, "{}", []],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.reject(**{field: value})

    def test_invalid_identifiers_and_reason(self):
        for field, value in (
            ("userId", str(uuid4())), ("rentStationId", new_id()),
            ("bikeNo", "001-000000"), ("bikeNo", "001-12345"), ("bikeNo", "001-１２３４５６"),
            ("returnStationId", None), ("endReason", "RETURN"),
        ):
            with self.subTest(field=field):
                self.reject(payload={**self.payload, field: value})

    def test_strict_boolean_types(self):
        for field in ("isLateReturn", "isNoCharge", "isCorrection"):
            for value in (0, 1, "false", None):
                with self.subTest(field=field, value=value):
                    self.reject(payload={**self.payload, field: value})

    def test_timestamps_and_order(self):
        for value in (1, "2026-02-31T12:00:00+09:00", "2026-12-28T12:00:00Z", "2026-12-28"):
            with self.subTest(value=value):
                self.reject(occurredAt=value)
        self.reject(payload={**self.payload, "endedAt": self.payload["dueAt"]})
        self.reject(payload={**self.payload, "startedAt": self.payload["dueAt"]})
        self.reject(payload={**self.payload, "isLateReturn": True})

    def test_minimum_duration(self):
        start = datetime.fromisoformat(self.payload["startedAt"])
        for seconds, expected in ((299, False), (300, True)):
            self.payload["endedAt"] = (start + timedelta(seconds=seconds)).isoformat()
            validate(self.topic, self.key, self.event)
            self.assertEqual(eligible(self.payload), expected)

    def test_valid_late_return_cannot_earn(self):
        start = datetime.fromisoformat(self.payload["startedAt"])
        self.payload.update(dueAt=(start + timedelta(minutes=10)).isoformat(), isLateReturn=True)
        validate(self.topic, self.key, self.event)
        self.assertFalse(eligible(self.payload))

    def test_non_return_and_correction(self):
        self.payload["endReason"] = "ADMIN_RETURN"
        validate(self.topic, self.key, self.event)
        self.assertFalse(eligible(self.payload))
        self.event, corrected = theft_pair()
        self.payload = self.event["payload"]
        self.key = self.payload["rentalId"]
        self.payload["returnStationId"] = corrected["payload"]["returnStationId"]
        self.reject()
        self.payload.pop("returnStationId")
        validate(self.topic, self.key, self.event)
        self.payload["returnStationId"] = None
        validate(self.topic, self.key, self.event)
        self.assertFalse(eligible(self.payload))
        self.payload["isCorrection"] = True
        self.reject()
        validate(self.topic, self.key, corrected)
        self.assertTrue(eligible(corrected["payload"]))

    def test_conversion_and_terminal_lock_times(self):
        for late in (False, True):
            initial, correction = theft_pair(late)
            left, right = initial["payload"], correction["payload"]
            for event in (initial, correction):
                validate(self.topic, left["rentalId"], event)
            self.assertLess(left["dueAt"], left["endedAt"])
            self.assertLess(right["endedAt"], left["endedAt"])
            self.assertEqual(right["endedAt"] > left["dueAt"], late)
            self.assertEqual(eligible(right), not late)
            for changes in (dict(endedAt=left["dueAt"]), dict(isLateReturn=False)):
                with self.assertRaises(ValueError):
                    validate(self.topic, left["rentalId"], dict(initial, payload=dict(left, **changes)))

    def test_fee_revision_does_not_change_ride_key(self):
        initial = business_key(self.event)
        self.payload["feeRevision"] = 2
        self.assertEqual(initial, business_key(self.event))
        self.payload["isCorrection"] = True
        corrected = business_key(self.event)
        self.assertNotEqual(initial, corrected)
        fee = {"eventType": "EV-RNT-02", "payload": {"rentalId": self.key, "feeRevision": 1}}
        self.assertNotEqual(corrected, business_key(fee))
        first = business_key(fee)
        fee["payload"]["feeRevision"] = 2
        self.assertNotEqual(first, business_key(fee))
        for invalid in (0, False, 1.0):
            fee["payload"]["feeRevision"] = invalid
            with self.assertRaises(ValueError):
                business_key(fee)
