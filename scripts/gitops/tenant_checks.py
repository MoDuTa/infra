"""Offline GET and Gateway contracts. No credentials, network client or execution path."""

from dataclasses import dataclass
from ipaddress import ip_address
from time import monotonic
from typing import Callable

from catalog import TENANTS, require
from ledger import check_open_failures
from manifests import decode, render
from policy import canonical, fingerprint, integer, string
from release import judge
import tenant_events
from tenant_handover import CENTRAL_OUTCOME, check_handover, required_access

GATEWAY = "central/gateway"
RESPONSE_LIMIT_SECONDS = 3
VERIFIED = "central.infra.gateway-routes-verified"
ENDPOINTS = {
    "DEPLOY": "/internal/tenant/tenants/{tenantId}/deployment-jobs/{jobId}/eligibility",
    "TEARDOWN": "/internal/tenant/tenants/{tenantId}/teardown-jobs/{jobId}/approval",
}
FIELDS = {"podUid", "configVersion", "regionalDetailStatus", "regionalForwardCount",
          "centralRouteVerified", "centralDetailStatus", "centralResponseCode", "otherTenantsPassed", "checkedAt"}
DEPLOY_DENIALS = ("JOB_MISMATCH", "JOB_NOT_WAITING", "TENANT_ENDED", "DEPLOYMENT_CANCELLED")
TEARDOWN_DENIALS = ("JOB_MISMATCH", "JOB_NOT_WAITING", "REAPPROVAL_REQUIRED",
                    "EVIDENCE_INVALIDATED", "EVIDENCE_MISSING", "TEARDOWN_CONDITIONS_NOT_MET")


def first_denial(reasons):
    """Contract fixture only. Tenant supplies the reasons, never infer its internal state."""
    reasons = set(reasons)
    require(reasons.issubset(TEARDOWN_DENIALS), "unknown teardown reason")
    return next((reason for reason in TEARDOWN_DENIALS if reason in reasons), None)


class TenantDenied(ValueError):
    def __init__(self, reason, checked_at):
        self.reason = reason
        self.checked_at = checked_at
        self.action = "stop" if reason == "JOB_MISMATCH" else "hold"
        super().__init__("Tenant denied request: " + reason)


@dataclass(frozen=True)
class LookupPolicy:
    """Inject a monotonic test clock separately from any simulated server clock skew."""
    clock: Callable[[], float] = monotonic
    skew_seconds: int = 0

    def __post_init__(self):
        require(callable(self.clock) and type(self.skew_seconds) is int and self.skew_seconds >= 0,
                "invalid lookup policy")


def _query(fetch, path, policy):
    # Exactly one offline GET. A later recheck must go back through all lifecycle gates.
    started = policy.clock()
    try:
        response = fetch("GET", path)
    except Exception:
        raise ValueError("Tenant check unavailable") from None
    elapsed = policy.clock() - started
    require(0 <= elapsed <= RESPONSE_LIMIT_SECONDS, "Tenant GET deadline exceeded or invalid clock")
    require(isinstance(response, tuple) and len(response) == 2, "missing Tenant response")
    status, body = response
    require(type(status) is int, "invalid HTTP status")
    require(status != 403, "restore Tenant caller authentication before a fresh GET")
    require(status == 200 and type(body) is dict and set(body) == {"data"},
            "unexpected Tenant status or envelope")
    return body["data"]


def check_results(rows, verification_type="WITH_HISTORY"):
    """EV-INF-04 wire shape. Independent traces and approval are checked separately."""
    require(type(verification_type) is str and verification_type in CENTRAL_OUTCOME, "bad verification type")
    status, code = CENTRAL_OUTCOME[verification_type]
    require(isinstance(rows, list) and len(rows) == 2, "expected two Gateway observations")
    for row in rows:
        require(isinstance(row, dict) and set(row) == FIELDS, "wrong Gateway fields")
        string(row["podUid"], r"\S+", "Gateway Pod UID")
        string(row["configVersion"], r"\S+", "Gateway config version")
        require(row["podUid"].isprintable() and row["configVersion"].isprintable(), "invalid Gateway ID")
        tenant_events.check_time(row["checkedAt"])
        require(integer(row["regionalDetailStatus"]) == 410 and integer(row["regionalForwardCount"]) == 0
                and row["centralRouteVerified"] is True and integer(row["centralDetailStatus"]) == status
                and row["centralResponseCode"] == code and row["otherTenantsPassed"] is True,
                "Gateway route verification failed")
    require(rows[0]["podUid"] != rows[1]["podUid"]
            and rows[0]["configVersion"] == rows[1]["configVersion"], "duplicate Pod or mixed configuration")


def check_api(job_type, tenant_id, job_id, fetch, now, verified=None, *, policy=LookupPolicy()):
    """Query a fresh simulated transport on every attempt, never a previously stored decision."""
    require(job_type in ("DEPLOY", "TEARDOWN") and callable(fetch), "unsupported Tenant check")
    tenant_events.check_tenant_id(tenant_id)
    tenant_events.check_job_id(job_id)
    instant = tenant_events.check_time(now)
    expected = dict(tenantId=tenant_id, jobId=job_id, reasonCode=None)
    if job_type == "DEPLOY":
        require(verified is None, "wrong deployment evidence")
        # Tenant owns the WAITING decision. A local writer must still check its own fence.
        expected.update(currentJobId=job_id, isExecutable=True)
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
    data = _query(fetch, path, policy)
    require(type(data) is dict and set(data) == set(expected) | {"checkedAt"}, "wrong Tenant fields")
    checked = tenant_events.check_time(data["checkedAt"])
    require(data["tenantId"] == tenant_id and data["jobId"] == job_id
            and abs((instant - checked).total_seconds()) <= policy.skew_seconds,
            "misdirected or stale Tenant response")
    if job_type == "TEARDOWN":
        require(checked >= issued, "approval before evidence")
        if data["isApproved"] is False:
            require(data["reasonCode"] in TEARDOWN_DENIALS, "unknown teardown denial")
            for field in ("evidenceId", "endAppliedNo", "verifyRound"):
                require(data[field] is None, "inconsistent denied evidence")
            raise TenantDenied(data["reasonCode"], data["checkedAt"])
    elif data["isExecutable"] is False:
        require(data["reasonCode"] in DEPLOY_DENIALS, "unknown deployment denial")
        if data["currentJobId"] is not None:
            tenant_events.check_job_id(data["currentJobId"])
        raise TenantDenied(data["reasonCode"], data["checkedAt"])
    require(all(type(data[k]) is type(v) and data[k] == v for k, v in expected.items()),
            "denied, stale or inconsistent Tenant response")
    return data["checkedAt"]


def _targets(payload, approval, receipt, data, version, as_of):
    """Compare the independent observer's direct endpoints with the rendered rollout."""
    observed = receipt["observation"]
    checked = tenant_events.check_time(observed["checkedAt"])
    require(tenant_events.check_time(approval["checkedAt"]) <= checked
            <= tenant_events.check_time(payload["verifiedAt"]) <= tenant_events.check_time(as_of)
            < tenant_events.check_time(observed["expiresAt"]), "stale or future Gateway observation")
    expected = dict(observationId=payload["observationId"], tenantId=payload["tenantId"],
                    executionId=receipt["executionId"], infra=data["infra"], configVersion=version,
                    checkedAt=observed["checkedAt"], expiresAt=observed["expiresAt"], targets={})
    endpoints = set()
    for pod in data["units"][GATEWAY]["pods"]:
        uid = pod["uid"]
        address = observed["targets"][uid]["address"]
        require(type(address) is str and "%" not in address, "missing direct Gateway address")
        ip = ip_address(address)
        if ip.version == 6 and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        require(not ip.is_unspecified and not ip.is_loopback and not ip.is_multicast
                and ip not in endpoints, "indistinct Gateway endpoints")
        endpoints.add(ip)
        expected["targets"][uid] = dict(address=address, port=8080, ready=True, configVersion=version)
    require(canonical(observed) == canonical(expected) and len(endpoints) == 2, "wrong Gateway targets")
    return checked


def _compare_traces(payload, data, receipt, start, other, rollout_type):
    """Bind the six independent request records to current Pods and actual Rental handlers."""
    traces = receipt["traces"]
    require(set(traces) == {row["podUid"] for row in payload["gatewayResults"]}, "missing request traces")
    probes = {p["podUid"]: p["history"] for name, p in data["smoke"].items()
              if name in ("gateway-1", "gateway-2")}
    request_ids = set()
    histories = {"target": set(), "other": set()}
    tenant = payload["tenantId"]
    central, code = CENTRAL_OUTCOME[payload["verificationType"]]
    checks = (
        ("regional", tenant, "RT-GWY-06", 410, None),
        ("central", tenant, "RT-GWY-14", central, "http://rental.central:8080"),
        ("other", other, "RT-GWY-06", 200, f"http://rental.region-{other}:8080"),
    )
    for row in payload["gatewayResults"]:
        uid = row["podUid"]
        trace = traces[uid]
        responses = {(item["tenantId"], item["route"]): item for item in probes[uid]}
        target = receipt["observation"]["targets"][uid]
        expected = dict(tenantId=tenant, podUid=uid, checkedAt=row["checkedAt"], captureComplete=True,
                        configVersion=row["configVersion"], address=target["address"], port=target["port"])
        for side, number, endpoint, status, handler in checks:
            sample = trace[side]
            request_id = sample["requestId"]
            string(request_id, r"[A-Za-z0-9_-]+", "request ID")
            string(sample["historyRef"], r"[a-f0-9]{64}", "opaque history reference")
            require(request_id not in request_ids, "reused Gateway request")
            request_ids.add(request_id)
            histories["other" if side == "other" else "target"].add(sample["historyRef"])
            require(start <= tenant_events.check_time(sample["checkedAt"])
                    <= tenant_events.check_time(row["checkedAt"]), "request outside observation window")
            # The original rollout may have served a ride that has since expired.
            # Verify that immutable probe and the current trace against their own types.
            response = responses[number, endpoint]
            applied_status = CENTRAL_OUTCOME[rollout_type][0] if side == "central" else status
            require(response["servedBy"] == handler and response["status"] == applied_status,
                    "wrong rollout destination")
            record = dict(requestId=request_id, historyRef=sample["historyRef"], checkedAt=sample["checkedAt"],
                          route=endpoint, tenantId=number, status=status, servedBy=handler)
            if side == "regional":
                record["forwards"] = []
            else:
                # An error generated by the Gateway cannot substitute for the destination's processing log.
                record["processing"] = dict(requestId=request_id, tenantId=number, handler=handler, podUid=uid,
                                            status=status, code=code if side == "central" else None,
                                            tenantDataMixed=False)
            expected[side] = record
        require(canonical(trace) == canonical(expected), "incomplete or contradictory route trace")
    require(len(histories["target"]) == len(histories["other"]) == 1
            and histories["target"].isdisjoint(histories["other"]), "Gateway probes used wrong histories")
    return sorted(request_ids)


def _verify_gateway(payload, files, auth, data, review, as_of):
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
    values, _ = decode(files, True)
    other = next(n for n in TENANTS.values() if n != tenant and values["route:" + n] == "ACTIVE")
    require(result["status"] == "verified" and values["route:" + tenant] == "BLOCKED",
            "unverified Gateway block")
    config, = [o for o in render(files, True)[GATEWAY] if o["kind"] == "ConfigMap"]
    version = config["metadata"]["name"]
    rows = {row["podUid"]: row for row in payload["gatewayResults"]}
    require(set(rows) == {p["uid"] for p in data["units"][GATEWAY]["pods"]}
            and all(r["configVersion"] == version for r in rows.values()),
            "Gateway Pod or mounted configuration changed")

    evidence = payload["evidenceId"]
    receipt = auth["gatewayReviews"][evidence]
    approval = auth["routeApprovals"][tenant]
    original, current = approval["verificationType"], payload["verificationType"]
    expired = (original, current) == ("WITH_HISTORY", "EXPIRED_ONLY")
    require((original == current or expired) and all(canonical(approval[k]) == canonical(payload[k])
                for k in ("tenantId", "endAppliedNo", "verifyRound", "deploymentEvidenceId")),
            "route approval does not cover this verification")
    # Recheck Tenant's projection independently. Never grant the deployer access to Rental.
    proof = receipt["comparison"]
    check_handover(proof, tenant, payload["verificationType"], payload["endAppliedNo"],
                   payload["verifyRound"], payload["deploymentEvidenceId"], approval["checkedAt"])
    expected_proof = approval["proof"]
    if expired:
        check_handover(expected_proof, tenant, original, approval["endAppliedNo"], approval["verifyRound"],
                       approval["deploymentEvidenceId"], approval["checkedAt"])
        # Only request-time access may change. Keep the approved deployment and
        # every stored Rental field, including the original query samples.
        expected_proof = dict(expected_proof, handover=dict(expected_proof["handover"], **required_access(current)))
    require(canonical(proof) == canonical(expected_proof), "Tenant comparison differs from route approval")
    start = _targets(payload, approval, receipt, data, version, as_of)
    string(receipt["reviewer"], r"[A-Za-z0-9_-]+", "independent reviewer reference")
    confirmed = tenant_events.check_time(review["confirmedAt"])
    require(confirmed == tenant_events.check_time(payload["verifiedAt"])
            and all(tenant_events.check_time(row["checkedAt"]) <= confirmed for row in rows.values()),
            "out-of-order Gateway review")
    expected = dict(evidenceId=evidence, reviewer=receipt["reviewer"], confirmedAt=review["confirmedAt"],
                    confirmed=True, payload=fingerprint(payload), rollout=fingerprint(data),
                    traces=fingerprint(receipt["traces"]), observation=fingerprint(receipt["observation"]),
                    comparison=fingerprint(proof))
    require(canonical(review) == canonical(expected) and receipt["approval"] == fingerprint(review),
            "untrusted or incomplete infrastructure review")
    return _compare_traces(payload, data, receipt, start, other, original)


def check_gateway(payload, files, auth, data, review, *, as_of=None):
    """Return all six verified request IDs for replay checks across evidence revisions."""
    try:
        instant = payload["verifiedAt"] if as_of is None else as_of
        return _verify_gateway(payload, files, auth, data, review, instant)
    except (KeyError, IndexError, TypeError, AttributeError, StopIteration):
        raise ValueError("incomplete Gateway evidence") from None
