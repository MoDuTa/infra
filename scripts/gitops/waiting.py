"""Offline projection of a single Tenant hold into the central Gateway write fence."""

from catalog import require
from ledger import attempt_key, deployment_id, runtime
from policy import REVIEW, canonical, fingerprint, fresh, parse
from tenant_access import scope
from tenant_events import check_time


def waiting_pin(flow, auth, job, target, baseline=None):
    """Describe the exact decision for independent review. This grants no permissions."""
    s, tenant = flow.state, flow.tenant
    gate = auth["lifecycle"][tenant]
    row = flow._job(job, "TEARDOWN")
    evidence = s["lastEvidence"]
    change = s["accessChanges"].get(evidence, {})
    decision = change.get("decision", {})
    require(s["teardowns"] == gate["teardowns"] == [job] and gate["state"] == "ACTIVE"
            and gate["tenantId"] == tenant and gate["currentJobId"] == gate["jobId"] == job
            and gate["revision"] == auth["head"] and gate["inFlight"] == [] and job not in gate["stops"]
            and row["phase"] == "waiting" and row.get("needsReapproval") is True
            and not row.get("superseded") and not any(r["phase"] == "running" for r in s["jobs"].values())
            and decision.get("finding") == "ALL_WITHDRAWN" and decision.get("jobId") == job
            and s["active"] is None and flow._notices_confirmed()
            and s["invalid"].get(evidence) and s["invalid"][evidence]["reason"] == "HISTORY_ACCESS_CHANGED",
            "not a confirmed waiting withdrawal")
    previous = s["evidence"][evidence]
    record = auth["routeApprovals"][tenant]
    last = auth["history"]["route:" + tenant][-1]
    require(last["verified"] is True and record["recoveryAllowed"] is True
            and record["endAppliedNo"] == decision["endAppliedNo"]
            and canonical(scope(previous["payload"])) == canonical(scope(decision))
            and auth["observations"].get(previous["attempt"]) == previous["review"]["rollout"],
            "unrelated withdrawal approval")
    if target == "ACTIVE":
        require(last["value"] == "BLOCKED" and "restored" not in change
                and "allWithdrawn" in record
                and record["verifyRound"] == decision["verifyRound"], "not the invalidated route")
    else:
        restored = change.get("restored")
        require(target == "BLOCKED" and last["value"] == "ACTIVE" and restored
                and attempt_key(last) == restored["attempt"]
                and auth["observations"].get(restored["attempt"]) == restored["rollout"]
                and record["verificationType"] == "WITHDRAWN_ONLY"
                and record["verifyRound"] > decision["verifyRound"]
                and "roundInvalidatedAt" in change and
                check_time(record["proof"]["handover"]["verifiedAt"]) > check_time(change["roundInvalidatedAt"]),
                "regional recovery and new handover required before blocking")
    # A separate approval commit changes HEAD but must leave every runtime file intact.
    source = previous["head"] if target == "ACTIVE" else last["revision"]
    delta = None
    if source != auth["head"]:
        require(baseline and fingerprint(baseline) == auth["tree"], "unverified approval tree")
        event = next((r for k in ("route:" + tenant, "image:central/gateway") for r in auth["history"][k]
                      if r["revision"] == source and r["verified"]), None)
        grant = parse(baseline[REVIEW])
        require(event and runtime(baseline) == event["runtime"] and grant.get("key") == "route:" + tenant
                and grant.get("next") == target and grant.get("delta"), "not an isolated route approval")
        fresh(grant)
        delta = grant["delta"]
    return dict(scope(decision), jobId=job, phase="WAITING", epoch=s["epoch"], target=target, delta=delta,
                head=auth["head"], route=fingerprint(record), decision=fingerprint(decision),
                notice=s["notices"][evidence]["eventId"], previous=attempt_key(last))


def bind_waiting(flow, auth, job, target, baseline=None):
    """Require a fresh external grant before projecting it into the serialized lease."""
    pin = waiting_pin(flow, auth, job, target, baseline)
    grant = auth.get("waitingApprovals", {}).get(flow.tenant)
    require(isinstance(grant, dict) and grant.get("approved") is True
            and canonical(grant.get("pin")) == canonical(pin), "missing waiting recovery approval")
    fresh(grant)
    change = flow.state["accessChanges"][pin["evidenceId"]]
    change["recoveryStarted"] = pin["epoch"]
    change.setdefault("routeGrants", {})[target] = fingerprint(grant)
    auth["lifecycle"][flow.tenant].update(phase="WAITING", epoch=pin["epoch"],
                                          waitingRecovery=fingerprint(grant))


def check_waiting(auth, tenant, old, new):
    """Recheck both before the write and against the resulting deployment identity."""
    gate = auth["lifecycle"][tenant]
    grant = auth.get("waitingApprovals", {}).get(tenant)
    require(isinstance(grant, dict) and grant.get("approved") is True
            and gate.get("waitingRecovery") == fingerprint(grant), "missing or revoked recovery")
    fresh(grant)
    pin = grant["pin"]
    record = auth["routeApprovals"][tenant]
    key = "route:" + tenant
    history = auth["history"][key]
    require(gate["state"] == "ACTIVE" and gate.get("phase") == pin["phase"] == "WAITING"
            and gate["teardowns"] == [pin["jobId"]] and gate["jobId"] == gate["currentJobId"] == pin["jobId"]
            and gate["tenantId"] == pin["tenantId"] == tenant and gate["inFlight"] == []
            and gate.get("epoch") == pin["epoch"] and pin["target"] == new
            and (old, new) in (("BLOCKED", "ACTIVE"), ("ACTIVE", "BLOCKED"))
            and pin["route"] == fingerprint(record) and record["recoveryAllowed"] is True
            and record["endAppliedNo"] == pin["endAppliedNo"], "waiting recovery scope changed")
    before = auth["head"] == pin["head"]
    if not before:
        require(len(history) >= 2 and history[-1]["revision"] == auth["head"]
                and history[-1]["deploymentId"] == deployment_id(pin["head"], key, "deploy", old, new)
                and history[-1]["value"] == new, "unrelated waiting deployment")
    prior = history[-1 if before else -2]
    require(prior["value"] == old and prior["verified"] is True and attempt_key(prior) == pin["previous"],
            "stale waiting recovery")


def check_receipt(change, authority, target):
    decision = change["decision"]
    gate = authority["lifecycle"][decision["tenantId"]]
    digest = change.get("routeGrants", {}).get(target)
    require(gate.get("epoch") == change["recoveryStarted"] and digest and gate["teardowns"] == [decision["jobId"]] and gate.get("waitingRecovery") == digest,
            "missing waiting deployment receipt")
