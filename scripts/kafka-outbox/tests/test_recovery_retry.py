"""Offline retry evidence for the same event across lost ACK, timeout and success."""

import unittest
from copy import deepcopy

from contract import business_key, new_id, sample, topic_for
from evidence import EMPTY, instant, outbox, outbox_time
from recovery_check import states


def at(seconds):
    return f"2026-12-29T00:00:{seconds}+00:00"


def lost_response():
    event = sample()
    payload = event["payload"]
    eid, rental = event["eventId"], payload["rentalId"]
    topic = topic_for("001")
    link = dict(firstEventId=eid, eventId=eid, rentalId=rental, messageKey=rental,
                firstEndedAt=payload["endedAt"], endedAt=payload["endedAt"], tenantId="001",
                role="initial", matched=True)
    initial = dict(link=link, status="PENDING", attempts=0, sent_at=None, history=1,
                   events=1, ended=True, next_attempt_at="2026-12-28T23:59:59+00:00")
    first = dict(initial, attempts=1, next_attempt_at=at("01"),
                 failure=dict(eventId=eid, attempt=1, failed_at=at("00")))
    second = dict(initial, attempts=2, next_attempt_at=at("11"),
                  failure=dict(eventId=eid, attempt=2, failed_at=at("06")))
    sent = dict(initial, attempts=3, status="SENT", next_attempt_at=None, sent_at=at("15"))
    ack = dict(eventId=eid, messageKey=rental, topic=topic, partition=1, offset=3)
    return dict(role="lost-response", event=event, eventId=eid, eventType=event["eventType"],
                tenantId="001", expectedTopic=topic, rentalId=rental, partition=1,
                businessKey=list(business_key(event)), isCorrection=False,
                beforeCommit=dict(writer=deepcopy(initial), observer=EMPTY.copy()),
                outbox=[initial, first, second, sent],
                publish=[dict(observed=ack, failure="response-lost"),
                         dict(failure="_MSG_TIMED_OUT"),
                         dict(ack=dict(ack, offset=4), transaction="committed", statusAtAck="PENDING")])


class RetryEvidence(unittest.TestCase):
    def setUp(self):
        self.trace = lost_response()
        self.initial, self.first, self.second, self.sent = self.trace["outbox"]

    def test_wait_for_kafka_then_five_seconds_and_late_sent(self):
        self.assertEqual([r["offset"] for r in states(self.trace, self.trace)], [3, 4])

    def test_response_wait_cannot_cover_short_second_delay(self):
        states(self.trace, self.trace)
        self.second["next_attempt_at"] = at("07")
        with self.assertRaisesRegex(ValueError, f'{self.trace["eventId"]} attempt=2 expected=5s actual=1s'):
            states(self.trace, self.trace)

    def test_equivalent_offsets_and_microseconds(self):
        self.second["failure"]["failed_at"] = "2026-12-29T09:00:06.123456+09:00"
        self.second["next_attempt_at"] = "2026-12-29T00:00:11.123456Z"
        states(self.trace, self.trace)

    def test_exact_delays_even_at_microsecond_boundary(self):
        for index, due, detail in ((1, "00.999999", "expected=1s actual=0.999999s"),
                                   (2, "10.999999", "expected=5s actual=4.999999s"),
                                   (2, "11.000001", "expected=5s actual=5.000001s"),
                                   (2, "05", "expected=5s actual=-1s")):
            with self.subTest(due=due), self.assertRaisesRegex(ValueError, detail):
                trace = deepcopy(self.trace)
                trace["outbox"][index]["next_attempt_at"] = at(due)
                states(trace, trace)

    def test_missing_failure_or_due_time(self):
        for key in ("failed_at", "next_attempt_at"):
            trace = deepcopy(self.trace)
            row = trace["outbox"][2]
            del (row["failure"] if key == "failed_at" else row)[key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                states(trace, trace)

    def test_timestamps_must_be_valid_and_zoned(self):
        for value in (None, True, "invalid", "2026-02-30T00:00:06Z", "2026-12-29T00:00:06",
                      "2026-12-29T00:00:06+00:60", at("06.0000001")):
            self.second["failure"]["failed_at"] = value
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "failed_at invalid"):
                states(self.trace, self.trace)

    def test_failure_belongs_to_one_event_and_attempt(self):
        original = self.second["failure"]
        for change in (dict(eventId=new_id()), dict(attempt=1), dict(attempt=2.0)):
            self.second["failure"] = dict(original, **change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "mismatched failure"):
                states(self.trace, self.trace)

    def test_previous_due_cannot_replace_failed_at_even_with_matching_delay(self):
        self.second["failure"]["failed_at"] = self.first["next_attempt_at"]
        self.second["next_attempt_at"] = at("06")
        with self.assertRaisesRegex(ValueError, "failure not after previous due"):
            states(self.trace, self.trace)

    def test_missing_failure_history_never_falls_back_to_due_difference(self):
        del self.first["failure"]
        with self.assertRaisesRegex(ValueError, "attempt=1 .*missing"):
            states(self.trace, self.trace)

    def test_sent_requires_due_time_and_no_stale_failure(self):
        self.sent["sent_at"] = at("10")
        with self.assertRaisesRegex(ValueError, "sent before due"):
            states(self.trace, self.trace)
        self.sent.update(sent_at=at("11"), failure=self.second["failure"])
        with self.assertRaisesRegex(ValueError, "unexpected failure"):
            states(self.trace, self.trace)

    def test_rolled_back_ack_cannot_have_committed_failure(self):
        self.trace["role"] = "before-sent"
        self.trace["publish"][0] = dict(ack=self.trace["publish"][0]["observed"],
                                        transaction="rolled-back", statusAtAck="PENDING")
        self.trace["outbox"] = [self.initial, deepcopy(self.initial), self.first, dict(self.sent, attempts=2)]
        states(self.trace, self.trace)
        self.trace["outbox"][1]["failure"] = self.first["failure"]
        with self.assertRaisesRegex(ValueError, "unexpected failure"):
            states(self.trace, self.trace)

    def test_third_and_later_reservations(self):
        eid = self.trace["eventId"]
        previous = instant(at("11"), eid)
        for attempt, start, end in ((3, at("12"), at("42")),
                                    (4, at("43"), "2026-12-29T00:05:43Z")):
            row = dict(self.initial, attempts=attempt, next_attempt_at=end,
                       failure=dict(eventId=eid, attempt=attempt, failed_at=start))
            with self.subTest(attempt=attempt), self.assertRaisesRegex(ValueError, "actual=0s"):
                outbox_time(dict(row, next_attempt_at=start), eid, previous)
            previous = outbox_time(row, eid, previous)
            self.assertEqual(previous, instant(end, eid))

    def test_retry_limit_keeps_only_temporary_failure_scheduled(self):
        failure = dict(eventId=self.trace["eventId"], attempt=11, failed_at=at("00"))
        last = dict(self.initial, attempts=11, failure=failure, next_attempt_at="2026-12-29T00:05:00Z")
        trace = dict(self.trace, injectedAttempts=10, outbox=[self.initial, last],
                     publish=[dict(failure="_MSG_TIMED_OUT")])
        outbox(trace, trace["event"], "retry-limit", 0)
        last["status"] = "FAILED"
        trace["publish"] = [dict(failure="MSG_SIZE_TOO_LARGE")]
        with self.assertRaisesRegex(ValueError, "terminal retry scheduled"):
            outbox(trace, trace["event"], "retry-limit", 1)
        last["next_attempt_at"] = None
        outbox(trace, trace["event"], "retry-limit", 1)
