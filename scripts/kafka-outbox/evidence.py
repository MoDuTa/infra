"""Offline checks for observed SQL changes, ACKs and consumer transactions."""

import re
from datetime import datetime, timedelta, timezone

from contract import eligible, topic_for, validate

GROUP = "mileage-central"
UNSET = -1001
EMPTY = dict(history=0, events=0, ended=False, status=None, attempts=None,
             sent_at=None, next_attempt_at=None)
NO_CREDIT = dict(firstId=None, firstReason=None, correctionId=None, correctionApplied=False,
                 credits=0, increments=0, creditedEvent=None)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def same(actual, expected):
    """JSON booleans, integers and reals must not compare interchangeably."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(same(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(map(same, actual, expected))
    return actual == expected


def number(value):
    return type(value) is int and value >= 0


def position(row):
    require(number(row["partition"]) and row["partition"] < 3 and number(row["offset"]),
            "invalid Kafka position")
    return row["topic"], row["partition"], row["offset"]


def instant(value, context):
    """Parse report timestamps without truncating sub-microsecond input or guessing a zone."""
    require(isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
        r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value), f"{context} invalid timestamp")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError(f"{context} invalid timestamp") from None


def outbox_time(row, eid, previous):
    """Check a validated state transition. Only the current failure sets its retry delay."""
    status, count = row["status"], row["attempts"]
    context = f"{eid} attempt={count}"
    if status == "SENT" or count == 0:
        require("failure" not in row, f"{context} unexpected failure")
        if status == "SENT":
            require(row["next_attempt_at"] is None and
                    instant(row.get("sent_at"), context) >= previous, f"{context} sent before due")
            return None
        due = instant(row.get("next_attempt_at"), context)
        require(row["sent_at"] is None and (previous is None or previous == due),
                f"{context} rollback changed next attempt")
        return due

    delay = (1, 5, 30, 300)[min(count - 1, 3)]
    context += f" expected={delay}s" if status == "PENDING" else " expected=terminal"
    failure = row.get("failure")
    require(isinstance(failure, dict) and failure.get("eventId") == eid
            and same(failure.get("attempt"), count) and row["sent_at"] is None,
            f"{context} missing or mismatched failure")
    failed = instant(failure.get("failed_at"), f"{context} failed_at")
    require(failed > previous, f"{context} failure not after previous due time")
    if status == "FAILED":
        require(row["next_attempt_at"] is None, f"{context} terminal retry scheduled")
        return None
    due = instant(row.get("next_attempt_at"), f"{context} next_attempt_at")
    actual = due - failed
    require(actual == timedelta(seconds=delay), f"{context} actual={actual.total_seconds():.15g}s")
    return due


def outbox(trace, first, name, index):
    event = trace["event"]
    states, attempts = trace["outbox"], trace["publish"]
    require(type(states) is list and type(attempts) is list, "invalid publication history")
    if name in ("history-rollback", "outbox-rollback"):
        target = "outbox_event" if name == "outbox-rollback" else "rental_end_record"
        require(trace["rollback"] == target and same(states, [EMPTY]) and not attempts,
                "return survived rollback")
        return
    if name == "wrong-region" or name == "correction-before-original" or index == 2:
        source = ("order-injection" if name == "correction-before-original" else
                  "duplicate-injection" if index == 2 else
                  ("wrong-topic-injection", "successor-injection")[index])
        require(not states and len(attempts) == 1 and attempts[0]["source"] == source
                and set(attempts[0]) == {"source", "ack"}, "invalid direct injection")
        return

    initial = first["eventId"] == trace["eventId"]
    link = dict(firstEventId=first["eventId"], eventId=trace["eventId"],
                rentalId=trace["rentalId"], tenantId=trace["tenantId"], messageKey=trace["rentalId"],
                firstEndedAt=first["payload"]["endedAt"], endedAt=event["payload"]["endedAt"],
                role="initial" if initial else "following", matched=True)
    if initial:
        require(states and same(trace["beforeCommit"], dict(writer=states[0], observer=EMPTY)),
                "missing writer or observer evidence")
    expected = [("PENDING", 0), ("SENT", 1)]
    publications = ["committed"]
    if name == "retry-limit":
        require(same(trace["injectedAttempts"], 10), "retry boundary not exercised")
        expected[-1] = ("FAILED" if index else "PENDING", 11)
        publications = ["MSG_SIZE_TOO_LARGE" if index else "_MSG_TIMED_OUT"]
    elif name == "delivery-timeout" and initial:
        expected = [("PENDING", 0), ("PENDING", 1), ("SENT", 2)]
        publications.insert(0, "_MSG_TIMED_OUT")
    elif name == "ack-before-sent-crash":
        expected.insert(1, ("PENDING", 0))
        publications.insert(0, "rolled-back")
    elif name == "duplicate-event" or (name in ("late-theft-correction", "repeated-correction") and index == 1):
        publications.append("duplicate-injection")
    require(len(states) == len(expected) and len(attempts) == len(publications), "incomplete Outbox")
    previous = None
    for row, (status, count) in zip(states, expected):
        require(same(row["link"], link) and row["ended"] is True and same(row["history"], 1)
                and same(row["events"], 1) and row["status"] == status and same(row["attempts"], count),
                "broken rental link or state")
        previous = outbox_time(row, trace["eventId"], previous)
    for row, action in zip(attempts, publications):
        if action in ("rolled-back", "committed"):
            require(set(row) == {"ack", "statusAtAck", "transaction"} and row["statusAtAck"] == "PENDING"
                    and row["transaction"] == action, "missing ACK transaction")
        elif action == "duplicate-injection":
            require(set(row) == {"source", "ack"} and row["source"] == action, "missing duplicate")
        else:
            require(row == {"failure": action}, "unproven publication failure")


def decision_state(before, event, decision):
    """Derive the only valid DB transition from the recorded prior state."""
    p, eid = event["payload"], event["eventId"]
    state = before.copy()
    if decision in ("dlt-failed", "dead-lettered"):
        return state
    correction = p["isCorrection"]
    prior = before["correctionId" if correction else "firstId"]
    if prior:
        require(decision == "duplicate-business", "repeat bypassed rental decision")
        return state
    if correction:
        state["correctionId"] = eid
        if before["credits"] or before["firstReason"] not in (None, "THEFT_CONVERTED"):
            require(decision == ("already-credited" if before["credits"] else "not-correctable"),
                    "invalid correction")
            return state
        state["correctionApplied"] = True
    else:
        state.update(firstId=eid, firstReason=p["endReason"])
        if before["correctionId"]:
            require(decision == "history-only", "late original changed decision")
            return state
    require(decision == ("credited" if eligible(p) else "ineligible"), "incorrect eligibility")
    if decision == "credited":
        state.update(creditedEvent=eid, credits=1, increments=before["increments"] + 1)
    return state


def dead_letter(row, event, attempt):
    topic = row["topic"] + "." + GROUP + ".dlt"
    dlt = row["dlt"]
    if attempt == 0:
        require(dlt == dict(topic=topic, failure="_MSG_TIMED_OUT"), "missing DLT failure")
        return
    expected = dict(topic=topic, partition=row["partition"], offset=attempt - 1,
                    messageKey=row["messageKey"], eventId=row["eventId"])
    require(same(dlt, dict(ack=expected, observed=dict(expected, event=event))), "DLT read-back mismatch")


def verify_trace(eid, trace, *, name="normal-prepublished", index=0, first=None,
                 decisions=("credited",), state=None, positions=None):
    event, rows = trace["event"], trace["receipts"]
    p = event["payload"]
    topic, key = topic_for(event["tenantId"]), p["rentalId"]
    validate(topic, key, event)
    require(trace["success"] is True and eid == event["eventId"] == trace["eventId"]
            and trace["rentalId"] == key and trace["tenantId"] == event["tenantId"]
            and trace["isCorrection"] is p["isCorrection"] and trace["eventType"] == event["eventType"]
            and trace["expectedTopic"] == topic, "wrong event identity")
    require(type(rows) is list and same(trace["consumed"], len(rows)) and len(rows) == len(decisions),
            "missing or extra receipt")
    outbox(trace, first or event, name, index)
    acks = [a["ack"] for a in trace["publish"] if "ack" in a]
    misplaced = name == "wrong-region" and index == 0
    if misplaced:
        topic = topic_for("001")
    replay = misplaced or name in ("consumer-rollback", "commit-gap")
    require(len(acks) == (1 if replay else len(rows)), "unexpected delivery count")
    if rows:
        require(trace["topic"] == topic and trace["messageKey"] == key, "wrong delivered topic or key")
    if state is None:
        state = NO_CREDIT
    prior_credit = state["credits"]
    for i, (row, decision) in enumerate(zip(rows, decisions)):
        ack = acks[0 if replay else i]
        pos = position(row)
        require(position(ack) == pos and pos[0] == topic and row["group"] == GROUP
                and row["tenantId"] == event["tenantId"] and row["decision"] == decision
                and row["messageKey"] == ack["messageKey"] == key
                and row["eventId"] == ack["eventId"] == eid, "unmatched ACK or receipt")
        if i and not replay:
            require(pos[1] == rows[i-1]["partition"] and pos[2] == rows[i-1]["offset"] + 1,
                    "missing physical duplicate")
        start = row["committedBefore"]
        require((same(start, UNSET) and pos[2] == 0 or same(start, pos[2]))
                and same(start, row["afterDbOffset"]), "unexpected initial offset or premature commit")
        if positions is not None:
            require(same(start, positions.get(pos[:2], UNSET)), "partition commit discontinuity")
        if misplaced:
            dead_letter(row, event, i)
        else:
            require("dlt" not in row, "unexpected DLT")
        rolled = decision == "rolled-back"
        require(row["transaction"] == ("rolled-back" if rolled or misplaced else "committed")
                and same(row["before"], state), "incorrect consumer transaction")
        if rolled:
            require(same(row["uncommitted"], decision_state(state, event, "credited")), "missing rollback")
        else:
            state = decision_state(state, event, decision)
        require(same(row["after"], state), "incorrect ledger or balance")
        end = start if replay and i < len(rows) - 1 else pos[2] + 1
        require(same(row["committedAfter"], end), "incorrect final commit")
        if positions is not None:
            positions[pos[:2]] = end
    require(same(trace["applied"], state["credits"] - prior_credit), "incorrect credit count")
    return state
