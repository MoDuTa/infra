"""Local Gateway routing and sequential rollout contracts, with no cluster client."""

from catalog import TENANTS, require
from policy import canonical, check_region, check_tenant_id
from tenant_handover import CENTRAL_OUTCOME, check_handover, required_access

GATEWAY = "central/gateway"
CENTRAL = "http://rental.central:8080"
HISTORY_ROUTES = {"RT-GWY-14", "RT-GWY-15", "RT-GWY-16"}


def destination(regions, number, path):
    """Return (local response, upstream). Forwarding never predicts Rental's HTTP result."""
    check_tenant_id(number)
    require(path == "RT-GWY-06" or path in HISTORY_ROUTES, "unknown Rental probe")
    if number not in regions:
        return 404, None
    state = regions[number]
    check_region(number, state)
    if path in HISTORY_ROUTES:
        return None, CENTRAL
    if state == "ACTIVE":
        return None, f"http://rental.region-{number}:8080"
    return 410, None


def require_transition(old, new):
    allowed = {None: ("ACTIVE", "BLOCKED"), "ACTIVE": ("BLOCKED",),
               "BLOCKED": ("ACTIVE", "REMOVED"), "REMOVED": ()}
    require(old in allowed and new in allowed[old], "unsafe Gateway state transition")


def clearance(auth, number):
    """Authority-only local projection. Never reconstruct prerequisites from the route change."""
    record = auth.get("routeApprovals", {}).get(number)
    required = {"tenantId", "verificationType", "endAppliedNo", "verifyRound", "deploymentEvidenceId",
                "proof", "checkedAt", "cleanupCompleted", "reconciled", "recoveryAllowed"}
    require(isinstance(record, dict) and required <= record.keys() <= required | {"allWithdrawn"}
            and record["tenantId"] == number, "missing or misdirected route approval")
    kind = record["verificationType"]
    if kind != "NEVER_DEPLOYED":
        require(record["cleanupCompleted"] is True and record["reconciled"] is True,
                "regional cleanup or reconciliation incomplete")
    check_handover(record["proof"], number, kind, record["endAppliedNo"], record["verifyRound"],
                   record["deploymentEvidenceId"], record["checkedAt"])
    if "allWithdrawn" in record:
        expected = dict(tenantId=number, endAppliedNo=record["endAppliedNo"],
                        verifyRound=record["verifyRound"], independentlyConfirmed=True,
                        **required_access("WITHDRAWN_ONLY"))
        require(kind == "WITH_HISTORY" and canonical(record["allWithdrawn"]) == canonical(expected),
                "unknown current citizen access")
    return record


def never_deployed(auth, values):
    """An empty observer report never overrides a local release, controller or live service."""
    absent = set()
    for role, number in TENANTS.items():
        receipt = auth.get("routeApprovals", {}).get(number, {})
        require(isinstance(receipt, dict), "invalid route approval")
        if receipt.get("verificationType") == "NEVER_DEPLOYED":
            clearance(auth, number)
            prefix = role + "/"
            require(not any(key.startswith("image:" + prefix) for key in values.keys() | auth["history"].keys())
                    and not any(uid.startswith(prefix) for uid in auth["controllers"])
                    and not any(uid.startswith(prefix) for uid in auth["startup"]["operating"]),
                    "contradictory regional deployment")
            absent.add(role)
    return absent


def transition(auth, number, old, new):
    require_transition(old, new)
    record = clearance(auth, number)
    gate = auth["lifecycle"][number]
    if new == "REMOVED":
        require(gate["state"] == "RETIRED" and gate["teardowns"] and gate["teardowns"][-1] == gate["jobId"],
                "teardown not complete")
    else:
        require(gate["state"] == "ACTIVE" and not gate["teardowns"], "retired tenant")
        if new == "ACTIVE":
            require(record["recoveryAllowed"] is True and record["verificationType"] != "NEVER_DEPLOYED",
                    "regional recovery unavailable")
        if new == "BLOCKED":
            require("allWithdrawn" not in record, "renew the Rental handover before blocking")
            prior = next((event for event in reversed(auth["history"]["route:" + number])
                          if event["verified"] and event["value"] == "ACTIVE"), {})
            if "withdrawalRecovery" in prior:
                restored = prior["withdrawalRecovery"]
                require(record["verificationType"] == "WITHDRAWN_ONLY"
                        and record["endAppliedNo"] == restored["endAppliedNo"]
                        and record["verifyRound"] > restored["verifyRound"],
                        "new withdrawal handover required after regional recovery")


def recovery_not_found(record):
    """Only after the authority confirms that no citizen detail is available."""
    return record["verificationType"] in ("WITHDRAWN_ONLY", "ZERO_HISTORY") or "allWithdrawn" in record


def current_pair(item, version):
    """The controller and direct observations have to describe the same serving pair."""
    pods = item.get("podUids")
    require(isinstance(pods, list) and len(pods) == len(set(pods)) == 2 and
            all(isinstance(uid, str) and uid.strip() for uid in pods)
            and item.get("serving") == pods and item.get("configVersion") == version
            and item.get("mountedVersions") == dict.fromkeys(pods, version),
            "unknown Gateway inventory or mixed versions")


def check_replacement(log, observed, version):
    """Validate each readiness checkpoint against independent old and new controller inventories."""
    pods = observed["pods"]
    current = log[-1]
    require(current.get("configVersion") == version
            and all(p.get("configVersion") == version for p in pods), "Gateway config version mismatch")
    if observed["rollout"] == "success":
        current_pair(current, version)
    # Startup has no previous pair. A retry may legitimately resume the same ReplicaSet.
    if len(log) == 1 or current["phase"] == "Resumed" or current["attempt"] > 1:
        return
    before = log[-2]
    trace = observed.get("replacement")
    old = before.get("serving")
    require(isinstance(old, list) and len(old) == len(set(old)) == 2
            and all(isinstance(n, str) and n for n in old)
            and isinstance(trace, dict) and trace.get("previous") == old
            and trace.get("previousVersions") == before.get("mountedVersions")
            and set(trace.get("previousVersions", {})) == set(old),
            "missing previous Gateway observations")
    if current["phase"] not in ("Reused", "Retained") and before.get("serving") == before["podUids"]:
        current_pair(before, before["configVersion"])
    ids = [pod["uid"] for pod in pods]
    require(set(ids).isdisjoint(old), "previous Gateway Pod retained")
    steps = trace.get("steps")
    require(isinstance(steps, list) and len(steps) == len(ids), "partial Gateway rollout evidence")
    serving = list(old)
    for index, (step, pod) in enumerate(zip(steps, pods, strict=True)):
        ready = pod["ready"] and pod["responding"]
        require(ready or index == len(steps) - 1, "replacement after unhealthy Gateway")
        expected = dict(podUid=pod["uid"], ready=ready, configVersion=version,
                        servingBefore=list(serving))
        if ready:
            serving[index] = pod["uid"]
        expected["servingAfter"] = list(serving)
        require(canonical(step) == canonical(expected), "Gateway availability or order not observed")
    mounted = {uid: version if uid in ids else trace["previousVersions"][uid] for uid in serving}
    require(current.get("mountedVersions") == mounted
            and current.get("serving") == serving and trace.get("serving") == serving
            and trace.get("remaining") == [uid for uid in old if uid in serving],
            "old Gateway inventory not reconciled")
    if observed["rollout"] == "success":
        require(serving == ids and trace["remaining"] == [], "old Gateway still serving")
