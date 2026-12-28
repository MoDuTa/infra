"""Offline GET and Gateway contracts. No credentials, network client or execution path."""

from catalog import TENANTS, require
from ledger import check_open_failures
from manifests import render
from policy import canonical, fingerprint, integer, route, string
from release import judge
import tenant_events

GATEWAY = "central/gateway"
VERIFIED = "central.infra.gateway-routes-verified"
ENDPOINTS = {
    "DEPLOY": "/internal/tenant/tenants/{tenantId}/deployment-jobs/{jobId}/eligibility",
    "TEARDOWN": "/internal/tenant/tenants/{tenantId}/teardown-jobs/{jobId}/approval",
}
FIELDS = {"podUid", "configVersion", "regionalDetailStatus", "regionalForwardCount",
          "centralDetailStatus", "otherTenantsPassed", "checkedAt"}


def check_results(rows):
    """The seven public fields. Independent trace and approval checks follow in check_gateway."""
    require(isinstance(rows, list) and len(rows) == 2, "expected two Gateway observations")
    for row in rows:
        require(isinstance(row, dict) and set(row) == FIELDS, "wrong Gateway fields")
        string(row["podUid"], r"\S+", "Gateway Pod UID")
        string(row["configVersion"], r"\S+", "Gateway config version")
        require(row["podUid"].isprintable() and row["configVersion"].isprintable(), "invalid Gateway ID")
        tenant_events.check_time(row["checkedAt"])
        require(integer(row["regionalDetailStatus"]) == 410 and integer(row["regionalForwardCount"]) == 0
                and integer(row["centralDetailStatus"]) == 200 and row["otherTenantsPassed"] is True,
                "Gateway route verification failed")
    require(rows[0]["podUid"] != rows[1]["podUid"]
            and rows[0]["configVersion"] == rows[1]["configVersion"], "duplicate Pod or mixed configuration")


def check_api(job_type, tenant_id, job_id, fetch, now, verified=None):
    """Query a fresh simulated transport on every attempt, never a previously stored decision."""
    require(job_type in ("DEPLOY", "TEARDOWN") and callable(fetch), "unsupported Tenant check")
    string(tenant_id, r"[0-9]{3}", "tenant ID")
    tenant_events.check_job_id(job_id)
    instant = tenant_events.check_time(now)
    expected = dict(tenantId=tenant_id, jobId=job_id, reasonCode=None, checkedAt=now)
    if job_type == "DEPLOY":
        require(verified is None, "wrong deployment evidence")
        # Candidate response only. Cancellation / closure / teardown are Tenant-side decisions.
        expected.update(currentJobId=job_id, jobStatus="WAITING", isExecutable=True)
    else:
        require(isinstance(verified, dict), "missing verification record")
        tenant_events.check_payload(VERIFIED, verified)
        issued = tenant_events.check_time(verified["verifiedAt"])
        require(verified["tenantId"] == tenant_id and issued <= instant
                and all(tenant_events.check_time(r["checkedAt"]) <= issued for r in verified["gatewayResults"]),
                "wrong or future verification")
        expected.update(isApproved=True, evidenceId=verified["evidenceId"],
                        endAppliedNo=verified["endAppliedNo"], verifyRound=verified["verifyRound"])
    path = ENDPOINTS[job_type].format(tenantId=tenant_id, jobId=job_id)
    try:
        response = fetch("GET", path)
    except OSError:
        raise ValueError("Tenant check unavailable") from None
    require(isinstance(response, tuple) and len(response) == 2, "missing Tenant response")
    status, body = response
    require(type(status) is int and status == 200 and isinstance(body, dict)
            and canonical(body) == canonical(dict(data=expected)), "denied, stale or inconsistent Tenant response")
    return now


def _verify_gateway(payload, files, auth, data, review):
    tenant_events.check_payload(VERIFIED, payload)
    tenant = payload["tenantId"]
    require(auth["environment"] == "simulation" and tenant in TENANTS.values()
            and auth["startup"]["phase"] == "FULL" and auth["head"] == data["infra"]
            and data["key"] in {"image:" + GATEWAY, *("route:" + n for n in TENANTS.values())},
            "missing current Gateway rollout")
    check_open_failures(auth)
    # Recheck the original Argo CD evidence and both independent history probes.
    restoring = auth["history"][data["key"]][-1]["action"] == "restore"
    result, _ = judge(files, files, auth, data, lab=True, verify=restoring, observe_only=True)
    require(result["status"] == "verified"
            and auth["history"]["route:" + tenant][-1]["value"] == route(tenant, True),
            "unverified central handover")
    config, = [o for o in render(files, True)[GATEWAY] if o["kind"] == "ConfigMap"]
    rows = {row["podUid"]: row for row in payload["gatewayResults"]}
    require(set(rows) == {p["uid"] for p in data["units"][GATEWAY]["pods"]}
            and all(r["configVersion"] == config["metadata"]["name"] for r in rows.values()),
            "Gateway Pod or mounted configuration changed")

    evidence = payload["evidenceId"]
    receipt = auth["gatewayReviews"][evidence]
    string(receipt["reviewer"], r"\S+", "independent reviewer")
    confirmed = tenant_events.check_time(review["confirmedAt"])
    require(confirmed <= tenant_events.check_time(payload["verifiedAt"])
            and all(tenant_events.check_time(row["checkedAt"]) <= confirmed for row in rows.values()),
            "out-of-order Gateway review")
    expected = dict(evidenceId=evidence, reviewer=receipt["reviewer"], confirmedAt=review["confirmedAt"],
                    confirmed=True, payload=fingerprint(payload), rollout=fingerprint(data),
                    traces=fingerprint(receipt["traces"]))
    require(canonical(review) == canonical(expected) and receipt["approval"] == fingerprint(review),
            "untrusted or incomplete infrastructure review")

    # Distinct request IDs and complete egress traces are additional local evidence.
    # Neither 410 nor a null servedBy implies that the old upstream was never called.
    traces = receipt["traces"]
    require(set(traces) == set(rows), "missing request traces")
    request_ids = set()
    for uid, row in rows.items():
        trace = traces[uid]
        regional, central = trace["regional"]["requestId"], trace["central"]["requestId"]
        for request_id in (regional, central):
            string(request_id, r"\S+", "request ID")
            require(request_id not in request_ids, "reused Gateway request")
            request_ids.add(request_id)
        expected = dict(tenantId=tenant, podUid=uid, checkedAt=row["checkedAt"],
                        configVersion=row["configVersion"], captureComplete=True,
                        regional=dict(requestId=regional, route="RT-GWY-06", forwards=[]),
                        central=dict(requestId=central, route="RT-GWY-14", servedBy=route(tenant, True)["history"]))
        require(canonical(trace) == canonical(expected), "incomplete or contradictory route trace")


def check_gateway(payload, files, auth, data, review):
    try:
        _verify_gateway(payload, files, auth, data, review)
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ValueError("incomplete Gateway evidence") from None
