"""Independent offset, ownership, delivery and SQL checks with synthetic records."""

import unittest
from copy import deepcopy

from contract import sample, topic_for
from evidence import GROUP, NO_CREDIT, UNSET
from recovery_check import PARTITIONS, check_db, check_lag, consume, metrics, plan


def snapshot(lag=0):
    parts = [dict(topic=t, partition=p) for t, p in sorted(PARTITIONS)]
    return dict(group=GROUP, state="STABLE", members=1, assigned=parts,
                partitions=[dict(p, low=0, committed=2, end=2+lag, lag=lag) for p in parts])


class Offsets(unittest.TestCase):
    def setUp(self):
        self.active = snapshot()
        self.paused = snapshot(2)
        self.stopped = dict(snapshot(1), members=0, state="EMPTY", assigned=[])

    def test_committed_positions_and_regional_peak(self):
        # Peaks occur at different checkpoints.
        for p in self.paused["partitions"][3:]:
            p.update(committed=p["end"], lag=0)
        stages = []
        for name, item in (("paused", self.paused), ("stopped", self.stopped), ("final", self.active)):
            check_lag(item, name != "stopped")
            stages.append(dict(phase=name, kafka=item, db=dict(outbox={"001": [], "002": []}, ledger=[])))
        measured = metrics(dict(stages=stages, events={}))
        self.assertEqual([m["peakLag"] for m in measured.values()], [6, 3])
        self.assertEqual([m["finalLag"] for m in measured.values()], [0, 0])

    def test_still_subscribed(self):
        with self.assertRaises(ValueError):
            check_lag(self.active, False)

    def test_different_group(self):
        with self.assertRaises(ValueError):
            check_lag(dict(self.active, group=GROUP+"-other"), True)

    def test_rebalance_not_stable(self):
        with self.assertRaises(ValueError):
            check_lag(dict(self.active, state="PREPARING_REBALANCE"), True)

    def test_partial_assignment(self):
        self.active["assigned"].pop()
        with self.assertRaises(ValueError):
            check_lag(self.active, True)

    def test_missing_or_repeated_partition(self):
        for corruption in (self.active["partitions"][:-1], self.active["partitions"][:1]*6):
            with self.assertRaises(ValueError):
                check_lag(dict(self.active, partitions=corruption), True)

    def test_no_commit_or_failed_lookup(self):
        for value in (None, UNSET, -1, True):
            self.active["partitions"][0]["committed"] = value
            with self.assertRaises(ValueError):
                check_lag(self.active, True)

    def test_invalid_log_bounds(self):
        for changes in (dict(low=1), dict(end=1), dict(end=None), dict(committed=3)):
            with self.assertRaises(ValueError):
                bad = deepcopy(self.active)
                bad["partitions"][0].update(changes)
                check_lag(bad, True)

    def test_lag_falsely_reported_as_zero(self):
        self.stopped["partitions"][3]["lag"] = 0
        with self.assertRaises(ValueError):
            check_lag(self.stopped, False)


class Recovery(unittest.TestCase):
    def setUp(self):
        event = sample()
        self.ack = dict(eventId=event["eventId"], topic=topic_for("001"), partition=1, offset=9,
                        messageKey=event["payload"]["rentalId"])
        self.result = dict(NO_CREDIT, firstId=event["eventId"], firstReason="RETURNED",
                           credits=1, increments=1, creditedEvent=event["eventId"])
        original = dict(self.ack, session=1, committedBefore=9, committedAfter=9,
                        before=NO_CREDIT, after=self.result, decision="credited",
                        failure="OFFSET_METADATA_TOO_LARGE")
        replay = dict(self.ack, session=2, committedBefore=9, committedAfter=10, before=self.result,
                      after=self.result.copy(), decision="duplicate-business", failure=None)
        self.trace = dict(event=event, receipts=[original, replay], role="commit-gap")

    def test_commit_failure_and_replay(self):
        self.assertEqual(consume(self.trace, [self.ack], NO_CREDIT), self.result)

    def test_replay_cannot_be_discarded(self):
        self.trace["receipts"][1]["decision"] = "dead-lettered"
        with self.assertRaises(ValueError):
            consume(self.trace, [self.ack], NO_CREDIT)

    def test_missing_replay(self):
        self.trace["receipts"].pop()
        with self.assertRaises(ValueError):
            consume(self.trace, [self.ack], NO_CREDIT)

    def test_commit_despite_rejection(self):
        self.trace["receipts"][0]["committedAfter"] += 1
        with self.assertRaises(ValueError):
            consume(self.trace, [self.ack], NO_CREDIT)

    def test_replay_different_id_or_session(self):
        for changes in (dict(eventId=sample()["eventId"]), dict(session=1), dict(offset=10)):
            bad = deepcopy(self.trace)
            bad["receipts"][1].update(changes)
            with self.assertRaises(ValueError):
                consume(bad, [self.ack], NO_CREDIT)

    def test_second_credit_or_wrong_balance(self):
        for field in ("credits", "increments"):
            bad = deepcopy(self.trace)
            bad["receipts"][1]["after"][field] += 1
            with self.assertRaises(ValueError):
                consume(bad, [self.ack], NO_CREDIT)

    def test_regional_outbox_missing_or_crossed(self):
        event = self.trace["event"]
        trace = dict(event=event, eventId=event["eventId"], tenantId="001",
                     rentalId=self.ack["messageKey"])
        row = dict(link=dict(firstEventId=event["eventId"]), attempts=1, status="PENDING")
        db = dict(outbox={"001": [], "002": []}, ledger=[], decisions=[], balances={})
        with self.assertRaises(ValueError):
            check_db(db, [(trace, row)], {})
        db["outbox"]["002"].append(dict(id=event["eventId"], key=trace["rentalId"], tenant="001",
                                       first=event["eventId"], attempts=1, status="PENDING"))
        with self.assertRaises(ValueError):
            check_db(db, [(trace, row)], {})

    def test_physical_offset_without_business_effect(self):
        self.trace["receipts"][0]["after"] = NO_CREDIT
        with self.assertRaises(ValueError):
            consume(self.trace, [self.ack], NO_CREDIT)

    def test_both_independent_modes_cover_the_combined_inputs(self):
        self.assertEqual(set(plan("all")), set(plan("broker")) | set(plan("consumer")))
        with self.assertRaises(ValueError):
            plan("typo")
