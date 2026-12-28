"""Offline regression tests for the evidence join, not integration results."""

import unittest

from summary import summarize, verify_trace


class Evidence(unittest.TestCase):
    def setUp(self):
        self.position = {"topic": "test", "partition": 0, "offset": 7}
        self.row = dict(self.position, eventId="evt", messageKey="ride", committedBefore=7,
                        afterDbOffset=7, committedAfter=8, transaction="committed",
                        before={"applied": 0}, after={"applied": 1})
        self.trace = dict(eventId="evt", rentalId="ride", success=True, consumed=1, applied=1,
                          publish=[{"ack": self.position}], receipts=[self.row])

    def test_partial_success_is_not_a_completed_run(self):
        with self.assertRaises(ValueError):
            summarize({"success": True, "cases": []})

    def test_cross_event_mix(self):
        verify_trace("evt", self.trace)
        for key in ("messageKey", "eventId"):
            with self.assertRaises(ValueError):
                verify_trace("evt", dict(self.trace, receipts=[dict(self.row, **{key: "other"})]))

    def test_missing_or_mismatched_ack(self):
        for key in ("topic", "partition", "offset"):
            with self.assertRaises(ValueError):
                verify_trace("evt", dict(self.trace, receipts=[dict(self.row, **{key: -1})]))
        with self.assertRaises(ValueError):
            verify_trace("evt", dict(self.trace, receipts=[], consumed=0, applied=0))

    def test_premature_offset(self):
        self.row["afterDbOffset"] = 8
        with self.assertRaises(ValueError):
            verify_trace("evt", self.trace)
        self.row.update(afterDbOffset=7, transaction="rolled-back")
        with self.assertRaises(ValueError):
            verify_trace("evt", self.trace)

    def test_same_offset_replay_requires_single_credit(self):
        self.row["committedAfter"] = 7
        replay = dict(self.row, committedAfter=8, before={"applied": 1})
        self.trace.update(consumed=2, receipts=[self.row, replay])
        verify_trace("evt", self.trace)
        replay["after"] = {"applied": 2}
        with self.assertRaises(ValueError):
            verify_trace("evt", self.trace)
