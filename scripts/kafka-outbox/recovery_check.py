"""Reconcile a saved recovery report offline with no Docker or Kafka dependencies."""

import json
import re
import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from contract import TENANTS, business_key, topic_for, validate
from evidence import (EMPTY, GROUP, NO_CREDIT, UNSET, decision_state, instant, number, outbox_time, position,
                      require, same)

PARTITIONS = {(topic_for(t), p) for t in TENANTS for p in range(3)}


def indexed(rows):
    result = {(r["topic"], r["partition"]): r for r in rows}
    require(len(rows) == 6 and result.keys() == PARTITIONS
            and all(number(r["partition"]) for r in rows), "incomplete partition set")
    return result


def fingerprint(event):
    return sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()


def check_lag(snapshot, active):
    """Require an actual broker result for each of the central group's six positions."""
    require(snapshot["group"] == GROUP, "incorrect group")
    require(snapshot["state"] == ("STABLE" if active else "EMPTY")
            and same(snapshot["members"], int(active)), "group not ready")
    if active:
        indexed(snapshot["assigned"])
    else:
        require(snapshot["assigned"] == [], "consumer still assigned")
    for row in indexed(snapshot["partitions"]).values():
        low, committed, end, lag = (row[k] for k in ("low", "committed", "end", "lag"))
        require(all(number(v) for v in (low, committed, end, lag))
                and low == 0 < committed <= end and lag == end - committed, "invalid offset or lag")


def metrics(report):
    rows = {s["phase"]: s for s in report["stages"]}
    final = rows["final"]["db"]
    result = {}
    for tenant in TENANTS:
        events = [e for e in report["events"].values() if e["tenantId"] == tenant]
        credits = [r for r in final["ledger"] if r["tenant"] == tenant]
        expected = {e["rentalId"] for e in events}
        actual = {r["key"] for r in credits}
        pending = [r for r in rows.get("offline", rows["final"])["db"]["outbox"][tenant]
                   if r["status"] == "PENDING"]
        sent = {r["id"] for r in final["outbox"][tenant] if r["status"] == "SENT"}
        lag = [sum(p["lag"] for p in s["kafka"]["partitions"] if p["topic"] == topic_for(tenant))
               for s in rows.values() if "kafka" in s]
        result[tenant] = dict(events=len(events), physical=sum(
            "ack" in a or "observed" in a for e in events for a in e["publish"]),
            receipts=sum(len(e["receipts"]) for e in events),
            expected=len(expected), credits=len(credits), lost=len(expected-actual),
            duplicates=len(credits)-len(actual), peakLag=max(lag), finalLag=lag[-1],
            pending=len(pending), retried=sum(r["id"] in sent for r in pending),
            unsent=len(events)-len(sent))
    return result


def plan(mode):
    # Insertion phase, topic and partition of every independent test input.
    require(mode in ("consumer", "broker", "all"), "unknown mode")
    jobs = [("normal", "warmup", t, p) for t in TENANTS for p in range(3)]
    if mode != "broker":
        jobs.extend(("seoul-paused", "pause", t, p) for t in TENANTS for p in range(3))
    if mode != "consumer":
        jobs.append(("stopped", "commit-gap", "002", 0))
    jobs.extend(("backlog", "backlog", t, p) for t in TENANTS for p in range(3))
    if mode != "consumer":
        jobs.extend([("before-stop", "lost-response", "001", 1),
                     ("before-stop", "before-sent", "002", 1),
                     ("offline", "offline", "001", 2), ("offline", "offline", "002", 2),
                     ("final", "original", "002", 2), ("final", "new-id", "002", 2),
                     ("final", "theft", "001", 0), ("final", "correction", "001", 0)])
    return jobs


def states(trace, first):
    """Return the acknowledged positions, including the independently observed lost ACK."""
    role = trace["role"]
    eid, tenant, key = trace["eventId"], trace["tenantId"], trace["rentalId"]
    validate(topic_for(tenant), key, trace["event"])
    event = trace["event"]
    require(event["eventId"] == eid and same(trace["businessKey"], list(business_key(event)))
            and trace["eventType"] == event["eventType"] and trace["expectedTopic"] == topic_for(tenant)
            and trace["isCorrection"] is event["payload"]["isCorrection"]
            and event["payload"]["isCorrection"] == (role == "correction")
            and event["payload"]["endReason"] == ("THEFT_CONVERTED" if role == "theft" else "RETURNED"),
            "wrong business key or event")
    expected = {
        "offline": ["timeout", "committed"],
        "lost-response": ["lost", "timeout", "committed"],
        "before-sent": ["rolled-back", "timeout", "committed"],
    }.get(role, ["committed"])
    rows, publications = trace["outbox"], trace["publish"]
    require(len(rows) == len(publications)+1 == len(expected)+1, f"{eid} missing publication attempt")
    initial = key == first["rentalId"] and eid == first["eventId"]
    if initial:
        require(same(trace["beforeCommit"], dict(writer=rows[0], observer=EMPTY)), "dirty read")
    else:
        require(key == first["rentalId"] and tenant == first["tenantId"] and
                event["payload"]["userId"] == first["event"]["payload"]["userId"],
                "unrelated follow-up")
    link = dict(firstEventId=first["eventId"], eventId=eid, rentalId=key,
                tenantId=tenant, messageKey=key, matched=True,
                firstEndedAt=first["event"]["payload"]["endedAt"], endedAt=event["payload"]["endedAt"],
                role="initial" if initial else "following")
    count, delivered, previous = 0, [], None
    for i, row in enumerate(rows):
        sent = i == len(expected)
        require(same(row["link"], link) and same(row["attempts"], count)
                and row["ended"] is True and same(row["events"], 1) and same(row["history"], 1)
                and row["status"] == ("SENT" if sent else "PENDING"),
                f"{eid} attempt={count} broken Outbox history")
        previous = outbox_time(row, eid, previous)
        if sent:
            break
        action, attempt = expected[i], publications[i]
        count += action != "rolled-back"
        if action == "timeout":
            require(attempt == {"failure": "_MSG_TIMED_OUT"}, "missing Kafka timeout")
            continue
        if action == "lost":
            ack = attempt["observed"]
            require(attempt == dict(observed=ack, failure="response-lost"), "lost ACK reached relay")
        else:
            ack = attempt["ack"]
            require(attempt == dict(ack=ack, transaction=action, statusAtAck="PENDING"), "invalid ACK")
        require(position(ack)[:2] == (topic_for(tenant), trace["partition"]) and
                ack["eventId"] == eid and ack["messageKey"] == key, "different replay")
        delivered.append(ack)
    return delivered


def consume(trace, delivered, previous):
    gap = trace["role"] == "commit-gap"
    expected = delivered * (2 if gap else 1)
    require(len(trace["receipts"]) == len(expected), "missing or extra receipt")
    for index, (ack, receipt) in enumerate(zip(expected, trace["receipts"])):
        session = 1 if trace["role"] in ("warmup", "pause") or gap and index == 0 else 2
        rejected = gap and index == 0
        offset = ack["offset"]
        require(same({k: receipt[k] for k in ack}, ack) and same(receipt["session"], session)
                and same(receipt["committedBefore"], offset if offset else UNSET)
                and same(receipt["committedAfter"], offset if rejected else offset+1)
                and receipt["failure"] == ("OFFSET_METADATA_TOO_LARGE" if rejected else None),
                "incorrect replay, session or offset")
        require(same(receipt["before"], previous), "discontinuous DB history")
        require(receipt["decision"] in ("credited", "duplicate-business", "ineligible"),
                "normal event diverted from Mileage")
        previous = decision_state(previous, trace["event"], receipt["decision"])
        require(same(receipt["after"], previous), "wrong credit or balance")
    return previous


def check_db(db, visible, consumed):
    """Independently reconstruct every row expected at this checkpoint."""
    regional = {tenant: [] for tenant in TENANTS}
    expected_ledger, decisions, balances = [], {}, {}
    for item, row in visible:
        tenant, key, eid = item["tenantId"], item["rentalId"], item["eventId"]
        owner = item["event"]["payload"]["userId"]
        regional[tenant].append(dict(id=eid, key=key, tenant=tenant, status=row["status"],
                                     attempts=row["attempts"], first=row["link"]["firstEventId"]))
        if eid not in consumed:
            continue
        state = consumed[eid]
        decisions[key] = dict(key=key, tenant=tenant, owner=owner, first=state["firstId"],
                              correction=state["correctionId"])
        if state["creditedEvent"] == eid:
            expected_ledger.append(dict(key=key, tenant=tenant, id=eid, owner=owner))
            balances[owner] = state["increments"]
    for rows in regional.values():
        rows.sort(key=lambda r: r["id"])
    require(same(db["outbox"], regional), "missing Outbox, unexpected SENT or wrong region")
    require(same(db["ledger"], sorted(expected_ledger, key=lambda r: r["key"]))
            and same(db["balances"], balances)
            and same(db["decisions"], [decisions[k] for k in sorted(decisions)]),
            "missing business result, duplicate credit or crossed region")


def validate_stages(report, stages):
    # Replay the observed physical log against the independently specified fault schedule.
    jobs = plan(report["mode"])
    events = {(e["role"], e["tenantId"], e["partition"]): e for e in report["events"].values()}
    require(len(events) == len(jobs) == len(report["events"]), "incomplete scenario inputs")
    firsts, db, consumed, log, outbox = {}, {}, {}, {}, {}
    for name, role, tenant, p in jobs:
        trace = events[role, tenant, p]
        eid, key = trace["eventId"], trace["rentalId"]
        require(report["events"][eid] is trace and number(trace["partition"]), "event identity")
        predecessor = {"new-id": "original", "correction": "theft"}.get(role)
        require((firsts[key]["role"] if key in firsts else None) == predecessor, "rental reuse")
        first = firsts.setdefault(key, trace)
        deliveries = states(trace, first)
        if predecessor:
            prior = first["publish"][0]["ack"]
            require(position(prior)[:2] == position(deliveries[0])[:2]
                    and prior["offset"]+1 == deliveries[0]["offset"], "incorrect follow-up order")
        if len(deliveries) > 1:
            require(deliveries[0]["offset"] < deliveries[1]["offset"], "retransmission out of order")
        db[key] = consume(trace, deliveries, db.get(key, NO_CREDIT))
        consumed[eid] = db[key]
        outbox[eid] = (name, trace)
        for i, ack in enumerate(deliveries):
            pos = position(ack)
            require(pos not in log, "physical offset reused")
            published = "republished" if role == "offline" or i else name
            log[pos] = (published, eid)
    require(all(v["credits"] == v["increments"] == 1 for v in db.values()), "uncredited rental")
    if report["mode"] != "consumer":
        key = events["original", "002", 2]["rentalId"]
        require(same(report["feeKeys"], [["EV-RNT-02", key, i] for i in (1, 2)]), "fee revision")
        stored = report["storageBefore"]
        topics = {topic_for(t) for t in TENANTS}
        names = topics | {f"{t}.{GROUP}.dlt" for t in topics}
        require(same(stored, report["storageAfter"]) and stored["cluster"]
                and stored["topics"].keys() == report["topics"].keys() == names
                and len(set(stored["topics"].values())) == 4, "KRaft storage changed")
        expected = {(*pos, report["events"][eid]["rentalId"], eid,
                     fingerprint(report["events"][eid]["event"]))
                    for pos, (phase, eid) in log.items() if phase not in ("republished", "final")}
        records = stored["records"]
        require({tuple(r) for r in records} == expected and len(records) == len(expected),
                "retained log missing or changed")
    seen = set()
    for phase, stage in stages.items():
        seen.add(phase)
        visible, applied = [], {}
        for eid, (created, trace) in outbox.items():
            if created not in seen:
                continue
            role = trace["role"]
            retrying = role in ("lost-response", "before-sent", "offline")
            index = -1
            if retrying and "republished" not in seen:
                index = -2 if "offline" in seen else 1
            visible.append((trace, trace["outbox"][index]))
            if role == "pause" and trace["tenantId"] == "001" and "resumed" not in seen:
                continue
            if (role == "backlog" or retrying) and "drained" not in seen:
                continue
            applied[eid] = consumed[eid]
        check_db(stage["db"], visible, applied)
        if phase == "offline":
            require("kafka" not in stage, "no offsets while down")
            continue
        kafka = stage["kafka"]
        active = "stopped" not in seen or "drained" in seen
        check_lag(kafka, active)
        for tp, row in indexed(kafka["partitions"]).items():
            entries = {pos[2]: eid for pos, (start, eid) in log.items()
                       if pos[:2] == tp and start in seen}
            require(set(entries) == set(range(row["end"])), "missing physical delivery")
            committed = [idx for idx, eid in entries.items() if eid in applied and
                         (active or report["events"][eid]["role"] != "commit-gap")]
            require(set(committed) == set(range(row["committed"])), "DB and Kafka position diverged")
    startup, resume = report["sessions"]
    checkpoint = stages.get("republished", stages["backlog"])
    resume_at = indexed(checkpoint["kafka"]["partitions"])
    for rows, original in ((startup, True), (resume, False)):
        for tp, row in indexed(rows).items():
            commit = UNSET if original else resume_at[tp]["committed"]
            require(same(row["low"], 0) and same(row["committed"], commit)
                    and same(row["high"], 0 if original else resume_at[tp]["end"])
                    and same(row["observed"], 0 if original else commit), "wrong resume point")


def lifecycle(report, with_broker):
    expected = ["stop", "start"] if with_broker else []
    host = report["host"]
    require(report["controls"] == expected and [r["phase"] for r in host] ==
            ["initial", *expected, "final"], "missing lifecycle evidence")
    for i, item in enumerate(host):
        status = item["kafka"]
        down = item["phase"] == "stop"
        require(item["db"] == host[0]["db"] and item["db"]["status"] == "running"
                and item["volume"] == host[0]["volume"] and item["volume"].startswith(report["runId"]+"_kraft ")
                and status["id"] == host[0]["kafka"]["id"]
                and status["status"] == ("exited" if down else "running")
                and status["exitCode"] in ((0, 143) if down else (0,))
                and (status["startedAt"] != host[0]["kafka"]["startedAt"]) == (i >= 2),
                "unexpected DB, volume or broker lifecycle")
    require(host[-1]["kafka"]["startedAt"] == host[-2]["kafka"]["startedAt"],
            "broker restarted after recovery")
    times = [datetime.fromisoformat(item["time"]) for item in host]
    require(all(a < b for a, b in zip(times, times[1:])), "invalid host observation order")
    if with_broker:
        require(report["unavailable"] in ("_TRANSPORT", "_ALL_BROKERS_DOWN", "_TIMED_OUT"),
                "missing broker outage")
    start, end = (datetime.fromisoformat(report[k]) for k in ("startedAt", "endedAt"))
    require(start.tzinfo and end.tzinfo and start < end, "invalid run time")
    faults = report["faults"]
    require(set(faults) == ({"group"} | ({"seoul"} if report["mode"] != "broker" else set()) |
                            ({"broker"} if with_broker else set())), "missing fault")
    checkpoints = {s["phase"]: datetime.fromisoformat(s["time"]) for s in report["stages"]}
    windows = {"group": ("stopped", "drained"), "broker": ("offline", "republished"),
               "seoul": ("seoul-paused", "resumed")}
    for name, fault in faults.items():
        a, b, c = (datetime.fromisoformat(fault[k]) for k in ("startedAt", "recoveryStartedAt", "endedAt"))
        stopped, resumed = windows[name]
        require(a <= checkpoints[stopped] < b <= checkpoints[resumed] <= c, "fault outside checkpoints")
        require(type(fault["recoverySeconds"]) in (float, int) and fault["recoverySeconds"] > 0,
                "invalid measured duration")
        require(a < b < c and abs((c-b).total_seconds()-fault["recoverySeconds"]) < 0.25,
                "invalid recovery duration")


def verify(report):
    mode = report["mode"]
    require(report["success"] is True and report["error"] is None and report["scenario"] == mode and
            same(report["remainingResources"], 0) and re.fullmatch("[0-9a-f]{40}", report["gitSha"]),
            "unsuccessful or incomplete run")
    lifecycle(report, mode != "consumer")
    topics = {topic_for(t) for t in TENANTS}
    require(report["topics"].keys() == topics | {f"{t}.{GROUP}.dlt" for t in topics}, "topic list")
    expected = [dict(partition=p, leader=1, isr=[1], replicas=[1]) for p in range(3)]
    for partitions in report["topics"].values():
        require(same(sorted(partitions, key=lambda p: p["partition"]), expected), "replica or ISR")
    names = ["normal"]
    if mode != "broker":
        names += ["seoul-paused", "resumed"]
    names += ["stopped", "backlog"]
    if mode != "consumer":
        names += ["before-stop", "offline", "broker-ready", "republished"]
    names += ["drained", "final"]
    require([s["phase"] for s in report["stages"]] == names, "wrong phase order")
    times = [datetime.fromisoformat(s["time"]) for s in report["stages"]]
    require(all(a < b for a, b in zip(times, times[1:])), "invalid checkpoint order")
    validate_stages(report, dict(zip(names, report["stages"])))
    require(same(report["metrics"], metrics(report)), "unreconciled totals")
    for row in report["metrics"].values():
        require(not any(row[k] for k in ("lost", "duplicates", "unsent", "finalLag")), "not recovered")


def markdown(report):
    lines = [f'# Kafka recovery · {report["scenario"]} · {report["runId"]}', "",
             f'Git `{report["gitSha"]}` · {report["startedAt"]} – {report["endedAt"]}', "",
             "## 소비 지연 점검표", "", "각 칸은 커밋 / 로그 끝 / Lag입니다.", "",
             "| 단계 | 서울 0 | 서울 1 | 서울 2 | 대전 0 | 대전 1 | 대전 2 | 합산 Lag | 대기 | 적립 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for s in report["stages"]:
        pending = sum(r["status"] == "PENDING" for rows in s["db"]["outbox"].values() for r in rows)
        cells = ["조회 불가"] * 7
        if "kafka" in s:
            parts = indexed(s["kafka"]["partitions"])
            cells = ["{committed}/{end}/{lag}".format(**parts[k]) for k in sorted(parts)]
            cells.append(str(sum(p["lag"] for p in parts.values())))
        lines.append(f'| {s["phase"]} | {" | ".join(cells)} | {pending} | {len(s["db"]["ledger"])} |')
    lines += ["", "## 발행 재시도 대조표", "",
              "| 지역 | eventId | 상태(시도) | 전송 결과 | 수신 | 적립 |", "|---|---|---|---|---|---|"]
    for eid, e in report["events"].items():
        status = " → ".join(f'{r["status"]}({r["attempts"]})' for r in e["outbox"])
        results = " → ".join(a.get("failure") or "ACK/"+a["transaction"] for a in e["publish"])
        credited = sum(r["decision"] == "credited" for r in e["receipts"])
        lines.append(f'| {e["tenantId"]} | {eid} | {status} | {results} | {len(e["receipts"])} | {credited} |')
    if report["mode"] != "consumer":
        lines += ["", "## DB 재시도 예약", "",
                  "| eventId | 실패 회차 | 실패 시각 | 다음 예약 | 간격 |", "|---|---|---|---|---|"]
        for eid, event in report["events"].items():
            for row in event["outbox"]:
                if "failure" in row:
                    start, end = row["failure"]["failed_at"], row["next_attempt_at"]
                    gap = instant(end, eid) - instant(start, eid)
                    lines.append(f'| {eid} | {row["attempts"]} | {start} | {end} | {gap.total_seconds():g}초 |')
    lines += ["", "## 지역별 업무 결과", "",
              "| 지역 | 이벤트 | 물리 발행 | 수신 | 예상 | 적립 | 유실 | 중복 | 대기 | 재발행 | 미발행 | 최종 Lag |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for tenant, m in report["metrics"].items():
        lines.append(("| "+tenant+" | {events} | {physical} | {receipts} | {expected} | {credits} | "
                      "{lost} | {duplicates} | {pending} | {retried} | {unsent} | {finalLag} |").format(**m))
    lines += ["", "복구 구간 실측값", ""]
    for name, f in report["faults"].items():
        lines.append(f'- {name} {f["recoverySeconds"]:.3f}초')
    cases = {"all": "ABCD", "broker": "BC", "consumer": "A"}
    lines.append(f'\nPASS Kafka recovery {cases[report["mode"]]} · Docker 잔여 {report["remainingResources"]}개\n')
    return "\n".join(lines)


if __name__ == "__main__":
    data = json.loads(Path(sys.argv[1]).read_text())
    verify(data)
    print(markdown(data))
