"""Synthetic mutations for the offline reader. No Docker or database client imports."""

import unittest
from copy import deepcopy

from contract import new_id, sample, topic_for
from evidence import EMPTY, GROUP, NO_CREDIT, dead_letter, verify_trace
from summary import RECEIPTS, scenario_names, summarize


class Evidence(unittest.TestCase):
    def setUp(self):
        event = sample()
        p = event["payload"]
        self.eid = event["eventId"]
        key = p["rentalId"]
        topic = topic_for("001")
        self.position = dict(topic=topic, partition=0, offset=7, messageKey=key, eventId=self.eid)
        credited = dict(NO_CREDIT, firstId=self.eid, firstReason="RETURNED",
                        credits=1, increments=1, creditedEvent=self.eid)
        self.row = dict(self.position, group=GROUP, tenantId="001", committedBefore=7,
                        afterDbOffset=7, committedAfter=8, transaction="committed", decision="credited",
                        before=NO_CREDIT.copy(), after=credited)
        link = dict(firstEventId=self.eid, eventId=self.eid, rentalId=key, messageKey=key,
                    firstEndedAt=p["endedAt"], endedAt=p["endedAt"], tenantId="001",
                    role="initial", matched=True)
        pending = dict(link=link, status="PENDING", attempts=0, sent_at=None, history=1,
                       events=1, ended=True, next_attempt_at=event["occurredAt"])
        sent = dict(pending, status="SENT", attempts=1, next_attempt_at=None, sent_at=event["occurredAt"])
        self.trace = dict(event=event, eventId=self.eid, eventType="EV-RNT-03", rentalId=key,
                          tenantId="001", topic=topic, expectedTopic=topic, messageKey=key,
                          isCorrection=False, success=True, consumed=1, applied=1,
                          beforeCommit=dict(writer=deepcopy(pending), observer=EMPTY.copy()),
                          outbox=[pending, sent], receipts=[self.row],
                          publish=[dict(ack=self.position, transaction="committed", statusAtAck="PENDING")])
        verify_trace(self.eid, self.trace)

    def reject(self, **overrides):
        with self.assertRaises(ValueError):
            verify_trace(self.eid, dict(self.trace, **overrides))

    def test_partial_success_is_not_a_completed_run(self):
        with self.assertRaises(ValueError):
            summarize({"success": True, "cases": []})
        for field in ("outbox", "publish", "receipts"):
            with self.subTest(field=field):
                self.reject(**{field: []})
        self.reject(outbox=[], publish=[], receipts=[], consumed=0, applied=0)

    def test_scenario_inventory(self):
        cases = [dict(scenario=name) for name in RECEIPTS]
        scenario_names(cases)
        for altered in (cases[:-1], cases[:-1] + cases[:1], cases[:-1] + [dict(scenario="unknown")]):
            with self.assertRaises(ValueError):
                scenario_names(altered)

    def test_cross_event_mix(self):
        for field in ("messageKey", "eventId", "tenantId"):
            self.reject(receipts=[dict(self.row, **{field: "other"})])
        self.reject(eventId=new_id())
        self.reject(rentalId=sample()["payload"]["rentalId"])
        self.reject(tenantId="002")
        self.reject(messageKey="other")
        self.reject(event=sample())

    def test_missing_or_mismatched_ack(self):
        for key in ("topic", "partition", "offset", "messageKey", "eventId"):
            self.reject(receipts=[dict(self.row, **{key: -1})])
            self.reject(publish=[dict(self.trace["publish"][0], ack=dict(self.position, **{key: -1}))])
        self.reject(receipts=[], consumed=0, applied=0)
        self.reject(publish=[dict(self.trace["publish"][0], statusAtAck="SENT")])

    def test_first_return_link(self):
        for key in ("firstEventId", "eventId", "rentalId", "tenantId", "messageKey",
                    "endedAt", "firstEndedAt", "matched", "role"):
            states = deepcopy(self.trace["outbox"])
            states[-1]["link"][key] = "different"
            self.reject(outbox=states)
        self.reject(beforeCommit=dict(writer=self.trace["outbox"][0], observer=self.trace["outbox"][0]))

    def test_premature_offset(self):
        self.row["afterDbOffset"] = 8
        self.reject()
        self.row.update(afterDbOffset=7, transaction="rolled-back")
        self.reject()

    def test_next_offset_is_exact(self):
        for value in (7, 9, -1, 8.0, True, "8", None):
            with self.subTest(value=value):
                self.reject(receipts=[dict(self.row, committedAfter=value)])
        verify_trace(self.eid, self.trace)

    def test_summary_and_real_effect_must_agree(self):
        for field in ("consumed", "applied"):
            for value in (0, -1, 2, True, 1.0):
                self.reject(**{field: value})
        for field in ("credits", "increments", "creditedEvent", "firstId"):
            self.reject(receipts=[dict(self.row, after=dict(self.row["after"], **{field: 0}))])

    def test_same_offset_replay_requires_single_credit(self):
        original = dict(self.row, committedAfter=7)
        replay = dict(self.row, decision="duplicate-business", before=self.row["after"].copy())
        trace = dict(self.trace, consumed=2, receipts=[original, replay])
        options = dict(name="commit-gap", decisions=("credited", "duplicate-business"))
        verify_trace(self.eid, trace, **options)
        for rows in ([original], [self.row, replay], [original, dict(replay, partition=1)],
                     [original, dict(replay, offset=8)],
                     [original, dict(replay, after=dict(replay["after"], credits=2))]):
            with self.assertRaises(ValueError):
                verify_trace(self.eid, dict(trace, receipts=rows, consumed=len(rows)), **options)

    def test_database_rollback_has_no_delivery(self):
        trace = dict(self.trace, rollback="outbox_event", outbox=[EMPTY.copy()],
                     receipts=[], publish=[], consumed=0, applied=0)
        options = dict(name="outbox-rollback", decisions=())
        verify_trace(self.eid, trace, **options)
        for changes in (dict(outbox=[]), dict(outbox=[dict(EMPTY, history=1)]),
                        dict(publish=self.trace["publish"]), dict(receipts=[self.row])):
            with self.assertRaises(ValueError):
                verify_trace(self.eid, dict(trace, **changes), **options)

    def test_dlt_identity_and_source_partition(self):
        event = self.trace["event"]
        target = self.row["topic"] + "." + GROUP + ".dlt"
        ack = dict(self.position, topic=target, offset=0)
        observed = dict(ack, event=event)
        row = dict(self.row, dlt=dict(ack=ack, observed=observed))
        dead_letter(row, event, 1)
        dead_letter(dict(row, dlt=dict(topic=target, failure="_MSG_TIMED_OUT")), event, 0)
        for change in (dict(eventId=new_id()), dict(messageKey="other"), dict(topic=self.row["topic"]),
                       dict(partition=1), dict(offset=1), dict(event=sample())):
            with self.assertRaises(ValueError):
                dead_letter(dict(row, dlt=dict(ack=ack, observed=dict(observed, **change))), event, 1)
        with self.assertRaises(ValueError):
            dead_letter(row, event, 0)
