"""Reconstruct the rehearsal from persisted evidence without Kafka or SQL access."""

import json
import sys
from pathlib import Path

import races
from contract import TENANTS, topic_for
from evidence import GROUP, NO_CREDIT, UNSET, number, require, same, verify_trace


# One tuple per scenario, one decision sequence per event. Empty means no delivery.
CREDIT = ("credited",)
DUPLICATE = ("duplicate-business",)
REJECTED = ("ineligible",)
RECEIPTS = {
    "normal-prepublished": (CREDIT,),
    "history-rollback": ((),),
    "outbox-rollback": ((),),
    "duplicate-event": (CREDIT + DUPLICATE,),
    "business-key-order-and-lock": (CREDIT, DUPLICATE),
    "consumer-rollback": (("rolled-back", "credited"),),
    "commit-gap": (CREDIT + DUPLICATE,),
    "seoul-and-daejeon": (CREDIT, CREDIT),
    "already-credited-correction": (CREDIT, ("already-credited",)),
    "theft-correction": (REJECTED, CREDIT),
    "correction-before-original": (CREDIT, ("history-only",)),
    "ack-before-sent-crash": (CREDIT + DUPLICATE,),
    "delivery-timeout": (CREDIT, DUPLICATE),
    "retry-limit": ((), ()),
    "wrong-region": (("dlt-failed", "dead-lettered", "dead-lettered"), CREDIT),
    "history-linkage": (CREDIT, DUPLICATE),
    "same-user-rentals": (CREDIT, CREDIT),
    "late-theft-correction": (REJECTED, REJECTED + DUPLICATE, DUPLICATE),
    "repeated-correction": (REJECTED, CREDIT + DUPLICATE, DUPLICATE),
    "admin-return-correction": (REJECTED, ("not-correctable",)),
    "admin-closed-correction": (REJECTED, ("not-correctable",)),
    "reported-correction": (REJECTED, ("not-correctable",)),
}
CORRECTIONS = {
    "already-credited-correction": "RETURNED",
    "theft-correction": "THEFT_CONVERTED",
    "correction-before-original": "THEFT_CONVERTED",
    "late-theft-correction": "THEFT_CONVERTED",
    "repeated-correction": "THEFT_CONVERTED",
    "admin-return-correction": "ADMIN_RETURN",
    "admin-closed-correction": "ADMIN_CLOSED",
    "reported-correction": "THEFT_REPORTED",
}
TOPICS = {topic_for(t) for t in TENANTS}
PARTITIONS = {(t, p) for t in TOPICS for p in range(3)}


def assignment(rows, committed, pending, *, startup=False):
    require(type(rows) is list and len(rows) == len(PARTITIONS), "incomplete assignment")
    seen = set()
    for row in rows:
        tp = row["topic"], row["partition"]
        seen.add(tp)
        current = committed.get(tp, UNSET)
        start = 0 if current == UNSET else current
        require(number(tp[1]) and same(row["committed"], current) and same(row["low"], 0)
                and same(row["high"], start + pending.get(tp, 0)), "wrong partition bounds")
        if startup or tp in pending or "observed" in row:
            require(same(row["observed"], start), "incorrect resume position")
    require(seen == PARTITIONS, "unknown or duplicate partitions")


def inputs(case, traces):
    name = case["scenario"]
    payloads = [t["event"]["payload"] for t in traces]
    tenants = [t["tenantId"] for t in traces]
    expected = {"seoul-and-daejeon": ["001", "002"], "wrong-region": ["002", "001"]}
    require(tenants == expected.get(name, ["001"] * len(traces)), "wrong scenario region")
    distinct = name in ("seoul-and-daejeon", "same-user-rentals", "wrong-region", "retry-limit")
    require(len({p["rentalId"] for p in payloads}) == (len(traces) if distinct else 1)
            and len({p["userId"] for p in payloads}) ==
            (len(traces) if distinct and name != "same-user-rentals" else 1), "wrong business keys")
    if name == "history-linkage":
        require(case["rejected"] == ["history-id", "outbox-id", "message-key", "payload-key",
                                     "tenant", "history-time", "rental-time", "other-rental"],
                "missing linkage rejection")
    if name == "business-key-order-and-lock":
        require(same(payloads[1]["feeRevision"], 2), "missing changed fee revision")
    if name in CORRECTIONS:
        first, corrected = (payloads[1], payloads[0]) if name == "correction-before-original" else payloads[:2]
        require(not first["isCorrection"] and first["endReason"] == CORRECTIONS[name]
                and corrected["isCorrection"] and corrected["isLateReturn"] is (name == "late-theft-correction")
                and all(p["startedAt"] == first["startedAt"] and p["dueAt"] == first["dueAt"]
                        for p in payloads), "wrong correction inputs")
        if first["endReason"] == "THEFT_CONVERTED":
            require(corrected["endedAt"] < first["endedAt"], "missing earlier terminal evidence")
        if len(payloads) == 3:
            require(payloads[2]["isCorrection"] and not payloads[2]["isLateReturn"],
                    "missing repeated correction")
    else:
        require(all(p["endReason"] == "RETURNED" and not p["isCorrection"]
                    and not p["isLateReturn"] and not p["isNoCharge"] for p in payloads),
                "expected a normal return")
    if not distinct and len(traces) > 1:
        require(len({t["receipts"][0]["partition"] for t in traces}) == 1, "same key moved partitions")


def verify_case(case, positions):
    name = case["scenario"]
    expected = RECEIPTS[name]
    ids = case["sequence"]
    require(case["success"] is True and type(ids) is list and len(ids) == len(set(ids)) == len(expected)
            and set(ids) == set(case["events"]), "missing or extra event")
    traces = [case["events"][eid] for eid in ids]
    inputs(case, traces)
    if name in ("normal-prepublished", "wrong-region", "consumer-rollback", "commit-gap"):
        row = traces[0]["receipts"][0]
        tp = row["topic"], row["partition"]
        if name == "wrong-region":
            nxt = traces[1]["receipts"][0]
            require(tp == (nxt["topic"], nxt["partition"]) and nxt["offset"] == row["offset"] + 1
                    and same(case["high"], nxt["offset"] + 1), "blocked successor")
        restarts = case.get("resumed", [])
        require(len(restarts) == {"wrong-region": 2, "normal-prepublished": 0}.get(name, 1),
                "missing group restart")
        for rows in restarts:
            assignment(rows, positions, {tp: 2 if name == "wrong-region" else 1})
    rentals = {}
    balances = {}
    for i, (eid, trace, outcomes) in enumerate(zip(ids, traces, expected)):
        user = trace["event"]["payload"]["userId"]
        rental = trace["rentalId"]
        first, state = rentals.get(rental, (trace["event"], NO_CREDIT))
        state = verify_trace(eid, trace, name=name, index=i, first=first, decisions=outcomes,
                             positions=positions, state=dict(state, increments=balances.get(user, 0)))
        rentals[rental] = first, state
        balances[user] = state["increments"]


def scenario_names(cases):
    require(type(cases) is list and [c["scenario"] for c in cases] == list(RECEIPTS),
            "missing, repeated or unknown scenario")


def verify_report(report):
    require(report["success"] is True and report["postgres"] == "16.16", "incomplete test run")
    require(set(report["topics"]) == TOPICS | {t + "." + GROUP + ".dlt" for t in TOPICS},
            "missing source or DLT metadata")
    for parts in report["topics"].values():
        require(same(sorted(parts, key=lambda p: p["partition"]),
                     [dict(partition=i, leader=1, isr=[1], replicas=[1]) for i in range(3)]),
                "incorrect topology")
    races.verify(report["races"])
    cases = report["cases"]
    scenario_names(cases)
    first = cases[0]
    row = first["events"][first["sequence"][0]]["receipts"][0]
    assignment(report["startup"], {}, {(row["topic"], row["partition"]): 1}, startup=True)
    seen, rentals, users, positions = set(), set(), set(), {}
    for case in cases:
        require(seen.isdisjoint(case["events"]), "event reused across scenarios")
        seen.update(case["events"])
        try:
            verify_case(case, positions)
            # Each exercise creates fresh rentals and users. Within an exercise,
            # corrections and same-user returns deliberately share these keys.
            keys = {trace["rentalId"] for trace in case["events"].values()}
            owners = {trace["event"]["payload"]["userId"] for trace in case["events"].values()}
            require(rentals.isdisjoint(keys) and users.isdisjoint(owners), "reused scenario data")
            rentals.update(keys)
            users.update(owners)
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise ValueError(f"{case['scenario']}: {exc}") from exc


def summarize(report):
    try:
        verify_report(report)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError(f"incomplete evidence: {exc}") from exc
    print("PostgreSQL", report["postgres"], "Kafka partitions",
          {t: len(ps) for t, ps in report["topics"].items()})
    for case in report["cases"]:
        for eid, trace in case["events"].items():
            states = [s["status"] for s in trace["outbox"]]
            positions = [(r["partition"], r["offset"], r["committedAfter"]) for r in trace["receipts"]]
            print(case["scenario"], eid, trace["tenantId"], states, positions,
                  "consumed", trace["consumed"], "applied", trace["applied"])
    print(f"Kafka / Outbox: {len(report['cases'])} integration scenarios passed")


if __name__ == "__main__":
    summarize(json.loads(Path(sys.argv[1]).read_text()))
