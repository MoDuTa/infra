"""Rehearse immutable, redacted audit records in memory. No object store or execution authority."""

from catalog import require
from policy import canonical, fingerprint, parse, string
from tenant_checks import GATEWAY
from tenant_events import INVALIDATED, check_payload, check_tenant_id, check_time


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
    document = dict(version=1, verification=payload, review=review, revision=observed["infra"],
                    replicaSetUid=observed["units"][GATEWAY]["replicaSet"]["uid"],
                    requests=auth["gatewayReviews"][evidence]["traces"])
    return _create(objects, key, document)


def archive_invalidation(objects, flow, evidence, review_pin):
    """Append a separate link to the original. A missing observation cannot imply a reason."""
    tenant = flow.tenant
    record = read_record(objects, tenant, evidence, review_pin)
    original = record["verification"]
    entry = flow.state["evidence"].get(evidence)
    invalidation = flow.state["invalid"].get(evidence)
    check_payload(INVALIDATED, invalidation)
    require(flow.state["tenant"] == tenant and flow.state["active"] != evidence
            and entry and canonical(entry["payload"]) == canonical(original)
            and canonical(entry["review"]) == canonical(record["review"])
            and all(invalidation[k] == original[k] for k in ("tenantId", "evidenceId", "endAppliedNo", "verifyRound"))
            and check_time(invalidation["invalidatedAt"]) >= check_time(original["verifiedAt"]),
            "inconsistent invalidation")
    return _create(objects, object_key(tenant, evidence, invalidated=True),
                   dict(version=1, reviewPin=review_pin, invalidation=invalidation))
