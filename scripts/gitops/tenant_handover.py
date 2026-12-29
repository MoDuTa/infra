"""Cross-check independent inputs to the offline route gate. Tenant owns the Rental lookup.

The local proof groups the #419 response and prior deployment records. The latter
are a simulation-only projection, never new fields of the Rental or Tenant API.
"""

import re

from catalog import require

CENTRAL_OUTCOME = {
    "WITH_HISTORY": (200, None),
    "ZERO_HISTORY": (404, "RNT_RIDE_NOT_FOUND"),
    "WITHDRAWN_ONLY": (404, "RNT_RIDE_NOT_FOUND"),
    "NEVER_DEPLOYED": (409, "RNT_DETAIL_NOT_SWITCHED"),
    # Local #375 projection pending the backend contract and service rollout.
    "EXPIRED_ONLY": (404, "RNT_RIDE_NOT_FOUND"),
}
ROLES = ("citizen", "tenantAdmin", "centralAdmin")
RECORD = {"endAppliedNo", "verifyRound", "isPassed", "verifiedAt", "sourceCount",
          "receivedCount", "missingCount", "mismatchCount", "switchedAt", "invalidatedAt",
          "queryResults"}
# The observer must supply all sources, including explicit empty histories.
HISTORIES = {"gitops", "argoSync", "deployment", "replicaSet", "pod", "service",
             "schema", "migration", "execution", "existingResources", "data", "evRnt13"}


def required_access(kind):
    """#419 reports two current flags separately from the stored query samples."""
    require(kind in CENTRAL_OUTCOME, "unapproved Gateway verification type")
    if kind == "NEVER_DEPLOYED":
        return dict(hasLinkedRides=None, hasViewableRides=None)
    return dict(hasLinkedRides=kind in ("WITH_HISTORY", "EXPIRED_ONLY"),
                hasViewableRides=kind == "WITH_HISTORY")


def _count(n):
    require(type(n) is int and 0 <= n < 2**53, "invalid handover count or revision")
    return n


def check_scope(verification_type, end_applied_no, verify_round, deployment_evidence_id):
    require(type(verification_type) is str and verification_type in CENTRAL_OUTCOME
            and _count(end_applied_no) > 0, "invalid verification scope")
    if verification_type == "NEVER_DEPLOYED":
        require(verify_round is None and type(deployment_evidence_id) is str
                and re.fullmatch(r"[A-Za-z0-9_-]+", deployment_evidence_id),
                "cancellation and deployment evidence required without a Rental round")
    else:
        require(_count(verify_round) > 0 and deployment_evidence_id is None,
                "actual Rental verification round required")


def _absent(deployment, tenant, end, evidence, deadline):
    from tenant_events import check_job_id, check_time

    require(set(deployment) == {"tenantId", "endAppliedNo", "deploymentEvidenceId", "checkedAt",
                                "cancellation", "jobs", "inventory", "complete"}
            and deployment["tenantId"] == tenant and _count(deployment["endAppliedNo"]) == end
            and deployment["deploymentEvidenceId"] == evidence and deployment["complete"] is True
            and check_time(deployment["checkedAt"]) <= deadline, "missing independent deployment history")
    cancellation = deployment["cancellation"]
    require(type(cancellation) is dict and set(cancellation) == {"tenantId", "endAppliedNo", "confirmedAt"}
            and cancellation["tenantId"] == tenant and _count(cancellation["endAppliedNo"]) == end
            and check_time(cancellation["confirmedAt"]) <= check_time(deployment["checkedAt"]),
            "registration cancellation not confirmed")
    jobs = deployment["jobs"]
    require(type(jobs) is list, "deployment jobs not observed")
    seen = set()
    for job in jobs:
        require(type(job) is dict and set(job) == {"tenantId", "jobId", "result"}
                and job["tenantId"] == tenant and job["result"] == "CANCELLED",
                "unresolved, partial or successful deployment")
        check_job_id(job["jobId"])
        require(job["jobId"] not in seen, "ambiguous deployment job history")
        seen.add(job["jobId"])
    inventory = deployment["inventory"]
    require(type(inventory) is dict and set(inventory) == HISTORIES
            and all(items == [] for items in inventory.values()),
            "partial deployment, conflicting receipt or unknown resources")


def check_handover(proof, tenant, verification_type, end_applied_no, verify_round,
                   deployment_evidence_id, as_of):
    """Validate the selected type, never derive it from a status or missing record."""
    from tenant_events import check_tenant_id, check_time

    check_tenant_id(tenant)
    check_scope(verification_type, end_applied_no, verify_round, deployment_evidence_id)
    deadline = check_time(as_of)
    require(type(proof) is dict and set(proof) == {"handover", "deployment"},
            "missing handover or deployment observations")
    row, deployment = proof["handover"], proof["deployment"]
    access = required_access(verification_type)
    require(type(row) is dict and set(row) == RECORD | {"prevTenantId", "isSwitched"} | access.keys()
            and row["prevTenantId"] == tenant and type(deployment) is dict, "incomplete handover")
    require(all(row[k] is value for k, value in access.items()), "current citizen access is not confirmed")
    if verification_type == "NEVER_DEPLOYED":
        require(row["isSwitched"] is False and all(row[k] is None for k in RECORD),
                "Rental record contradicts non-deployment")
        _absent(deployment, tenant, end_applied_no, deployment_evidence_id, deadline)
        return

    require(deployment == {"tenantId": tenant, "rentalDeployed": True}
            and deployment["rentalDeployed"] is True, "missing prior Rental deployment")
    require(row["isPassed"] is True and row["isSwitched"] is True and row["invalidatedAt"] is None
            and _count(row["endAppliedNo"]) == end_applied_no and _count(row["verifyRound"]) == verify_round
            and check_time(row["verifiedAt"]) <= check_time(row["switchedAt"]) <= deadline,
            "invalid or unswitched Rental round")
    count = _count(row["sourceCount"])
    zero = verification_type == "ZERO_HISTORY"
    require((count == 0) == zero and _count(row["receivedCount"]) == count
            and _count(row["missingCount"]) == _count(row["mismatchCount"]) == 0,
            "Rental inventory mismatch")
    results = row["queryResults"]
    require(type(results) is dict and set(results) == set(ROLES), "missing Rental query results")
    for role in ROLES:
        result = results[role]
        # The handover's internal citizen query includes linked rides older
        # than one year. Only the public detail endpoint applies the cutoff.
        empty = zero or (role == "citizen" and verification_type == "WITHDRAWN_ONLY")
        require(type(result) is dict and set(result) == {"isSuccess", "checkedCount"}
                and result["isSuccess"] is True and (_count(result["checkedCount"]) == 0) == empty,
                "missing, failed or inconsistent Rental query")


def check_stored_verification(record, tenant, end, revision, as_of, *, is_fresh):
    """Candidate Tenant DB projection only. No GET, credentials, or default freshness policy."""
    from tenant_events import check_time

    require(type(record) is dict and set(record) == {"verificationType", "rentalCheckedAt", "comparison"}
            and record["verificationType"] != "NEVER_DEPLOYED", "missing stored Rental comparison")
    checked = check_time(record["rentalCheckedAt"])
    now = check_time(as_of)
    require(checked <= now and callable(is_fresh) and is_fresh(checked, now) is True,
            "unconfirmed Rental freshness")
    check_handover(record["comparison"], tenant, record["verificationType"], end, revision,
                   None, record["rentalCheckedAt"])
    return record["verificationType"]


def simulation_handover(tenant, verification_type, end_applied_no=5, verify_round=1, deployment_evidence_id=None):
    """Synthetic inputs from the simulated collector and Tenant, before any Gateway event."""
    if verification_type == "NEVER_DEPLOYED":
        cancellation = dict(tenantId=tenant, endAppliedNo=end_applied_no, confirmedAt="2026-12-28T13:59:56+09:00")
        deployment = dict(tenantId=tenant, endAppliedNo=end_applied_no, deploymentEvidenceId=deployment_evidence_id,
                          checkedAt="2026-12-28T13:59:58+09:00", complete=True, cancellation=cancellation,
                          jobs=[dict(tenantId=tenant, jobId="registration", result="CANCELLED")],
                          inventory={source: [] for source in sorted(HISTORIES)})
        row = dict.fromkeys(sorted(RECORD))
        row.update(prevTenantId=tenant, isSwitched=False)
    else:
        deployment = dict(tenantId=tenant, rentalDeployed=True)
        count = 0 if verification_type == "ZERO_HISTORY" else 2
        queries = {k: dict(isSuccess=True, checkedCount=min(count, 1)) for k in ROLES}
        if verification_type == "WITHDRAWN_ONLY":
            queries["citizen"]["checkedCount"] = 0
        row = dict(prevTenantId=tenant, endAppliedNo=end_applied_no, verifyRound=verify_round, isPassed=True,
                   sourceCount=count, receivedCount=count, missingCount=0, mismatchCount=0, queryResults=queries,
                   verifiedAt="2026-12-28T13:59:57+09:00", isSwitched=True,
                   switchedAt="2026-12-28T13:59:58+09:00", invalidatedAt=None)
    row.update(required_access(verification_type))
    return dict(handover=row, deployment=deployment)
