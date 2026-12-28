"""Reject partial runs, then print a short per-event index for humans and CI."""

import json
import sys
from pathlib import Path


def verify_trace(eid, trace):
    """Join broker deliveries back to ACKs, including re-reads of the same offset."""
    receipts = trace["receipts"]
    if trace["success"] is not True or trace["eventId"] != eid or trace["consumed"] != len(receipts):
        raise ValueError("incomplete event trace")
    positions = ("topic", "partition", "offset")
    acks = {tuple(p["ack"][k] for k in positions) for p in trace["publish"] if "ack" in p}
    if acks != {tuple(r[k] for k in positions) for r in receipts}:
        raise ValueError("acknowledgement/receipt mismatch")
    for r in receipts:
        if r["eventId"] != eid or r["messageKey"] != trace["rentalId"]:
            raise ValueError("different record")
        if r["committedBefore"] != r["afterDbOffset"] or (
                r["transaction"] == "rolled-back" and r["committedBefore"] != r["committedAfter"]):
            raise ValueError("offset advanced without durable records")
    applied = sum(r["after"]["applied"] - r["before"]["applied"] for r in receipts)
    if applied not in (0, 1) or applied != trace["applied"]:
        raise ValueError("ledger mismatch")


def summarize(report):
    cases = report["cases"]
    if (report["success"] is not True or len(cases) != 15
            or len({case["scenario"] for case in cases}) != len(cases)
            or not all(case["success"] is True and case["events"] for case in cases)):
        raise ValueError("incomplete Outbox run")
    print("PostgreSQL", report["postgres"], "Kafka partitions",
          {t: len(ps) for t, ps in report["topics"].items()})
    for case in cases:
        for eid, trace in case["events"].items():
            verify_trace(eid, trace)
            states = [s["status"] for s in trace["outbox"]]
            positions = [(r["partition"], r["offset"], r["committedAfter"])
                         for r in trace["receipts"]]
            print(case["scenario"], eid, trace["tenantId"], states, positions,
                  "consumed", trace["consumed"], "applied", trace["applied"])
    print(f"Kafka / Outbox: {len(cases)} integration scenarios passed")


if __name__ == "__main__":
    summarize(json.loads(Path(sys.argv[1]).read_text()))
