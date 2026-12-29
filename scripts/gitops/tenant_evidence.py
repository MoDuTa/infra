"""Offline Gateway result handoff and redacted audit records. No object store or execution authority."""

from catalog import require
from policy import canonical, fingerprint, parse, string
from tenant_checks import GATEWAY
from tenant_events import INVALIDATED, OBSERVATION, VERIFIED, check_payload, check_tenant_id, check_time
from vault_infra import execution_contract


def _response(probe):
    """The Job records the response, not the upstream's independently collected log."""
    response = {k: v for k, v in probe.items() if k != "processing"}
    return dict(response, code=probe["processing"]["code"], forwarded=True)


def check_delivery(payload, auth, review):
    """Bind the Job JSON to the independent traces and approval assessed by check_gateway."""
    check_payload(VERIFIED, payload)
    try:
        receipt = auth["gatewayReviews"][payload["evidenceId"]]
        run = receipt["executionId"]
        string(run, r"[0-9a-f]{64}", "Gateway simulation execution ID")
        actor = execution_contract()["verification"]
        require(all(canonical(receipt[key]) == canonical(actor[key]) for key in (
                    "namespace", "serviceAccount", "labels", "egress", "kafkaGrants", "publishEvents"))
                and type(receipt["exitCode"]) is int and receipt["exitCode"] == 0,
                "unsuccessful Gateway verification Job")
        deliveries = auth["gatewayJobResults"]
        require(type(deliveries) is dict and set(deliveries) == {run}, "mixed Gateway executions")
        text = deliveries[run]
        require(type(text) is str, "missing Gateway result JSON")
        result = parse(text)
        # The collector binds a run to a review outside the verifier's JSON.
        require(receipt["approval"] == fingerprint(review) and review["confirmed"] is True
                and receipt["resultPin"] == fingerprint([run, result, review]),
                "unapproved Gateway result")
        expected = {k: payload[k] for k in OBSERVATION}
        expected.update(executionId=run, pods=[])
        requests = []
        access = receipt["accessCheck"]
        for row in payload["gatewayResults"]:
            trace = receipt["traces"][row["podUid"]]
            for side in ("regional", "central", "other"):
                probe = trace[side]
                reference = "otherHistoryRef" if side == "other" else "historyRef"
                require(probe["historyRef"] == access[reference], "unexpected citizen history")
                requests.append(probe["requestId"])
            expected["pods"].append(dict(
                podUid=row["podUid"], configVersion=row["configVersion"], checkedAt=row["checkedAt"],
                address=trace["address"], port=trace["port"],
                otherTenantsPassed=row["otherTenantsPassed"], captureComplete=trace["captureComplete"],
                regional=trace["regional"], central=_response(trace["central"]), other=_response(trace["other"])))
        require(canonical(result) == canonical(expected), "Gateway result differs from original observations")
        # Trusted observations contain outcomes and credential *types* only. No session
        # identifier, account or bearer material travels with the Job result.
        session = dict(executionId=run, role="CITIZEN", ordinarySession=True, approvedLogin=True,
                       credentials=["Access Token"], authenticated=True, validThroughout=True,
                       oneSession=True, loginPerPod=False, sameCitizen=True,
                       historyRef=access["historyRef"], otherHistoryRef=access["otherHistoryRef"],
                       existingTarget=payload["verificationType"] == "WITH_HISTORY", requestIds=sorted(requests))
        require(canonical(access) == canonical(session), "unverified citizen access")
        return run
    except (KeyError, IndexError, TypeError, AttributeError, RecursionError):
        raise ValueError("incomplete Gateway result or approval") from None


def object_key(tenant, evidence, *, invalidated=False):
    check_tenant_id(tenant)
    string(evidence, r"[A-Za-z0-9_-]+", "evidence path component")
    name = "invalidated" if invalidated else "verified"
    return f"demo/teardown/{tenant}/{evidence}/{name}.json"


def _create(objects, key, document):
    require(key not in objects, "evidence object already exists")
    text = canonical(document)
    objects[key] = text
    return fingerprint([key, text])


def read_record(objects, tenant, evidence, pin, *, invalidated=False):
    """The pin comes from an independent ledger, never from the object or its metadata."""
    key = object_key(tenant, evidence, invalidated=invalidated)
    text = objects.get(key)
    require(type(text) is str and fingerprint([key, text]) == pin, "missing or changed evidence")
    return parse(text)


def archive_review(objects, flow, sample):
    """Keep only the assessed fields. Never serialize the authority, manifests or runtime context."""
    flow.check_evidence(sample)
    payload, _, auth, observed, review = sample
    tenant, evidence = payload["tenantId"], payload["evidenceId"]
    key = object_key(tenant, evidence)
    require(object_key(tenant, evidence, invalidated=True) not in objects, "previously revoked evidence")
    receipt = auth["gatewayReviews"][evidence]
    document = dict(version=2, verification=payload, review=review, revision=observed["infra"],
                    replicaSetUid=observed["units"][GATEWAY]["replicaSet"]["uid"],
                    requests=receipt["traces"], executionId=receipt["executionId"], resultPin=receipt["resultPin"])
    return _create(objects, key, document)


def archive_invalidation(objects, flow, evidence, review_pin):
    """Append a separate link to the original. A missing observation cannot imply a reason."""
    tenant = flow.tenant
    record = read_record(objects, tenant, evidence, review_pin)
    string(record.get("executionId"), r"[0-9a-f]{64}", "archived Gateway execution ID")
    original = record["verification"]
    entry = flow.state["evidence"].get(evidence)
    invalidation = flow.state["invalid"].get(evidence)
    check_payload(INVALIDATED, invalidation)
    require(flow.state["tenant"] == tenant and flow.state["active"] != evidence
            and entry and entry.get("executionId") == record["executionId"]
            and canonical(entry["payload"]) == canonical(original)
            and canonical(entry["review"]) == canonical(record["review"])
            and all(invalidation[k] == original[k] for k in ("tenantId", "evidenceId", "endAppliedNo", "verifyRound"))
            and check_time(invalidation["invalidatedAt"]) >= check_time(original["verifiedAt"]),
            "inconsistent invalidation")
    return _create(objects, object_key(tenant, evidence, invalidated=True),
                   dict(version=1, reviewPin=review_pin, invalidation=invalidation))
