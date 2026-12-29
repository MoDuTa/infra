"""Local evidence for the gap between Rental verification and the last Tenant GET.

These records are supplied by independent simulation actors. They are not wire
fields in #419, API-TNT-34, or a new Kafka event. No production adapter is enabled.
"""

from catalog import require
from ledger import attempt_key
from policy import canonical, fingerprint
from tenant_events import check_job_id, check_time
from tenant_handover import required_access


def scope(payload):
    return {k: payload[k] for k in ("tenantId", "endAppliedNo", "verifyRound", "evidenceId")}


def review_current(previous, record, revoked_at, prior):
    """Interpret a separate, current observation, never the old citizen checkedCount."""
    payload = previous["payload"]
    require(payload["verificationType"] in ("WITH_HISTORY", "EXPIRED_ONLY") and type(record) is dict,
            "missing independent citizen linkage")
    checked = record.get("checkedAt")
    kind = record.get("finding")
    job = record.get("jobId")
    check_job_id(job)
    types = {"OTHER_LINKED": "WITH_HISTORY", "ALL_WITHDRAWN": "WITHDRAWN_ONLY",
             "EXPIRED_ONLY": "EXPIRED_ONLY"}
    require(type(kind) is str and kind in types
            and check_time(checked) >= check_time(revoked_at), "unconfirmed access change")
    if prior:
        require(prior[-1]["jobId"] == job and check_time(checked) > check_time(prior[-1]["checkedAt"]),
                "stale or unrelated citizen decision")
    expected = dict(scope(payload), jobId=job, checkedAt=checked, finding=kind,
                    independentlyConfirmed=True, **required_access(types[kind]))
    if kind != "ALL_WITHDRAWN":
        expected["existingSwitchValid"] = True
    if kind == "OTHER_LINKED":
        history = record.get("replacementHistory")
        require(type(history) is str and len(history) == 64 and history != previous["historyRef"]
                and all(history != item.get("replacementHistory") for item in prior)
                and all(c in "0123456789abcdef" for c in history), "new history required")
        expected.update(replacementHistory=history, differentCitizen=True, queryable=True)
    require(canonical(expected) == canonical(record), "wrong history access observation")


def detail_outcome(previous, result):
    """Redacted API-RNT-25 simulation. The reference is opaque and scoped to one rehearsal."""
    payload = previous["payload"]
    require(type(result) is dict and payload["verificationType"] == "WITH_HISTORY",
            "missing citizen detail observation")
    at = result.get("checkedAt")
    status, code = result.get("status"), result.get("code")
    require(status is None or type(status) is int, "invalid detail status")
    central = status in (200, 404, 409)
    expected = dict(scope(payload), historyRef=previous["historyRef"], checkedAt=at, sameCitizen=True,
                    status=status, code=code, centralProcessed=central, tenantDataMixed=False)
    require(canonical(expected) == canonical(result) and check_time(at) >= check_time(payload["verifiedAt"]),
            "unverified or unrelated citizen detail")
    if status is None or 500 <= status <= 599:
        return "RECHECK"
    if status in (401, 403):
        return "CHECK_AUTH"
    if status == 409 and code == "RNT_DETAIL_NOT_SWITCHED":
        return "CHECK_SWITCH"
    if status == 404 and code == "RNT_RIDE_NOT_FOUND":
        return "HISTORY_ACCESS_CHANGED"
    require(status == 200 and code is None, "unconfirmed citizen detail")
    return "KEEP"


def check_restoration(previous, decision, rollout, receipt):
    """Verify both ACTIVE probes before accepting a separate reversal of the Rental switch."""
    from release import judge

    files, auth, data = rollout
    payload = previous["payload"]
    tenant = payload["tenantId"]
    require(decision["finding"] == "ALL_WITHDRAWN" and auth["environment"] == "simulation"
            and data["key"] == "route:" + tenant and data["infra"] == auth["head"]
            and auth["observations"].get(previous["attempt"]) == previous["review"]["rollout"]
            and auth["history"][data["key"]][-1]["value"] == "ACTIVE", "missing regional restoration")
    confirmation = dict(tenantId=tenant, endAppliedNo=payload["endAppliedNo"],
                        verifyRound=payload["verifyRound"], independentlyConfirmed=True,
                        **required_access("WITHDRAWN_ONLY"))
    require(canonical(auth["routeApprovals"][tenant].get("allWithdrawn")) == canonical(confirmation),
            "wrong scope for regional recovery")
    restoring = auth["history"][data["key"]][-1]["action"] == "restore"
    result, _ = judge(files, files, auth, data, lab=True, verify=restoring, observe_only=True)
    require(result["status"] == "verified", "unverified regional recovery")
    checked = receipt["checkedAt"]
    pods = {p["uid"] for p in data["units"]["central/gateway"]["pods"]}
    old = {p["podUid"] for p in payload["gatewayResults"]}
    require(len(pods) == 2 and pods.isdisjoint(old) and check_time(checked) >= check_time(decision["checkedAt"]),
            "old Gateway still present or recovery out of order")
    request_ids = set()
    for name in ("gateway-1", "gateway-2"):
        probe = data["smoke"][name]
        rows = [r for r in probe["history"] if r["tenantId"] == tenant and r["route"] == "RT-GWY-06"]
        require(len(rows) == 1 and probe["podUid"] in pods
                and rows[0]["status"] == 404 and rows[0]["code"] == "RNT_RIDE_NOT_FOUND"
                and rows[0]["processed"] is True and rows[0]["servedBy"] == f"http://rental.region-{tenant}:8080",
                "regional Rental processing not confirmed")
        others = [r for r in probe["history"] if r["tenantId"] != tenant and r["route"] == "RT-GWY-06"
                  and r["status"] == 200 and r["servedBy"] == f"http://rental.region-{r['tenantId']}:8080"]
        require(others, "other region not confirmed")
        for row in rows + others:
            require(row["requestId"] not in request_ids, "reused recovery request")
            request_ids.add(row["requestId"])
        pods.remove(probe["podUid"])
    require(canonical(receipt) == canonical(dict(scope(payload), rollout=fingerprint(data), checkedAt=checked)),
            "unrelated recovery receipt")
    return dict(receipt, attempt=attempt_key(auth["history"][data["key"]][-1]))


def check_replacement(previous, invalid, change, new, history_ref, handover, auth):
    """Reject implicit reclassification and backdating even with a fresh evidence ID."""
    old = previous["payload"]
    require(invalid is not None, "unclassified revocation")
    require(new["endAppliedNo"] == old["endAppliedNo"], "different operation end")
    old_pair = {p["podUid"] for p in old["gatewayResults"]}
    new_pair = {p["podUid"] for p in new["gatewayResults"]}
    if invalid["reason"] == "POD_REPLACED":
        require(old_pair != new_pair, "replaced Pod still present")
    if new["verifyRound"] == old["verifyRound"]:
        # Only the two request-time flags may evolve. check_handover has already
        # checked their new values against the selected verification type.
        archived = dict(handover, **required_access(old["verificationType"]))
        require(fingerprint(archived) == previous["handover"], "changed Rental record for same round")
    if change is None:
        require(new["verificationType"] == old["verificationType"]
                and (new["verifyRound"] is None or new["verifyRound"] >= old["verifyRound"]),
                "unapproved type change or older round")
        return
    decision = change.get("decision")
    require(decision and check_time(new["verifiedAt"]) >= check_time(decision["checkedAt"]),
            "unresolved history access")
    if decision["finding"] == "OTHER_LINKED":
        require(new["verificationType"] == "WITH_HISTORY" and new["verifyRound"] == old["verifyRound"]
                and history_ref == decision["replacementHistory"], "wrong replacement citizen or handover")
    elif decision["finding"] == "EXPIRED_ONLY":
        require(new["verificationType"] == "EXPIRED_ONLY" and new["verifyRound"] == old["verifyRound"]
                and auth["observations"].get(previous["attempt"]) == previous["review"]["rollout"],
                "expiry requires the same valid Rental round and intact rollout history")
    else:
        require(change.get("roundInvalidatedAt") and new["verificationType"] == "WITHDRAWN_ONLY"
                and new["verifyRound"] > old["verifyRound"]
                and old_pair.isdisjoint(new_pair)
                and check_time(handover["verifiedAt"]) > check_time(change["roundInvalidatedAt"]),
                "restore both regional paths and switch a new Rental round first")
        restored = change["restored"]
        routes = auth["history"]["route:" + old["tenantId"]]
        prior = next((r for r in reversed(routes[:-1]) if r["verified"] and r["value"] == "ACTIVE"), {})
        expected = dict(tenantId=old["tenantId"], endAppliedNo=old["endAppliedNo"],
                        verifyRound=old["verifyRound"], independentlyConfirmed=True, **required_access("WITHDRAWN_ONLY"))
        require(prior and attempt_key(prior) == restored["attempt"]
                and auth["observations"].get(restored["attempt"]) == restored["rollout"]
                and canonical(prior.get("withdrawalRecovery")) == canonical(expected),
                "unrelated regional recovery history")
