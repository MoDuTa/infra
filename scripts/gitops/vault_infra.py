"""합성 입력으로 검토하는 infra.central 인증과 작업별 통신 계약. 기동 및 발급 경로는 없다."""

import argparse
import base64
import hashlib
import hmac
import re
from dataclasses import dataclass, replace

from catalog import UNITS, dump, require
from manifests import schemas, validate_documents
from policy import approved, canonical, encode, fingerprint, integer, string
from release import context
from tenant_checks import ENDPOINTS
from tenant_events import check_job_id, check_tenant_id
from tenant_kafka import GROUPS, REPLAY_ACCOUNT, REPLAY_GROUP
from vault_contract import (AUTH, HASH_PATH, SELF, TOKEN, VSO, access, bundle, filtered,
                            parse_policy, policy, resource, static, supplies, validate,
                            verify_projection)
from vault_platform import validate_vso
from vault_rotation import _checked, _hash_read, _match, _pods, _review, _sync

TENANT = "central/tenant"
ADDRESS = "infra.central"
HASH_FILE = "/etc/moduta/hashes/" + ADDRESS
DENIED = "403 TNT_CALLER_DENIED"
TENANT_HOST = "tenant.central"
REQUEST_ID = r"[A-Za-z0-9._:-]{1,80}"
OPS = "infra-ops"
DEPLOYER = "infra-deployer"
VERIFIER = "infra-gateway-verifier"
REPLAY = "kafka-replay"


def _check_token(value):
    # Check the exact printable output of a 32-byte Base64 encoding without a trailing newline.
    string(value, r"[A-Za-z0-9+/]{43}=", "infra credential")
    raw = base64.b64decode(value, validate=True)
    require(len(raw) == 32 and base64.b64encode(raw).decode("ascii") == value, DENIED)


def _check_verifier(value, expected):
    _check_token(value)
    require(type(expected) is str and expected.isascii(), DENIED)
    hashes = re.split(r"[\s,]+", expected.strip(), flags=re.ASCII)
    require(1 <= len(hashes) <= 2 and len(set(hashes)) == len(hashes)
            and all(re.fullmatch("[0-9a-f]{64}", item) for item in hashes), DENIED)
    actual = hashlib.sha256(value.encode("ascii")).hexdigest()
    matched = False
    for item in hashes:
        matched |= hmac.compare_digest(item, actual)
    require(matched, DENIED)


def request_headers(request_id, token_source):
    """Model the sender's application headers using synthetic input only."""
    string(request_id, REQUEST_ID, "request ID")
    require(type(token_source) is dict and set(token_source) == {TOKEN}, DENIED)
    _check_token(token_source[TOKEN])
    return {"X-Internal-Service": "infra", "X-Internal-Token": token_source[TOKEN], "X-Request-ID": request_id}


def check_request(job_type, tenant_id, job_id, method, path, headers, expected_hash):
    """Model Tenant's checks independently of the sender. Never include credentials in errors."""
    try:
        check_tenant_id(tenant_id)
        check_job_id(job_id)
        require(job_type in ("DEPLOY", "TEARDOWN") and method == "GET"
                and path == ENDPOINTS[job_type].format(tenantId=tenant_id, jobId=job_id), DENIED)
        require(type(headers) is dict and set(headers) == {"X-Internal-Service", "X-Internal-Token", "X-Request-ID"}
                and headers["X-Internal-Service"] == "infra", DENIED)
        string(headers["X-Request-ID"], REQUEST_ID, "request ID")
        _check_verifier(headers["X-Internal-Token"], expected_hash)
    except ValueError:
        raise ValueError(DENIED) from None


def authenticated_fetch(job_type, tenant_id, job_id, request_id, token_source, tenant_hashes, respond,
                        *, namespace=OPS, service_account=DEPLOYER):
    """Offline transport for check_api. The sender never receives the verifier's hash list."""
    # Local workload restriction. Tenant authenticates the three headers, not a claimed SA.
    require((namespace, service_account) == (OPS, DEPLOYER), "not the deployment workload")

    def fetch(method, path):
        try:
            headers = request_headers(request_id, token_source)
            require(type(tenant_hashes) is dict, DENIED)
            check_request(job_type, tenant_id, job_id, method, path, headers, tenant_hashes.get(ADDRESS))
        except ValueError:
            return 403, {"code": "TNT_CALLER_DENIED"}
        return respond(method, path)
    return fetch


@dataclass(frozen=True)
class Sender:
    namespace: str
    auth: str
    name: str
    path = "demo/" + ADDRESS
    keys = (TOKEN,)
    kind = "infra"

    def __post_init__(self):
        for value in (self.namespace, self.auth, self.name):
            string(value, r"lab-[a-z0-9](?:[a-z0-9-]{0,57}[a-z0-9])?", "simulation-only name")
        require(self.namespace not in {u.namespace for u in UNITS.values()}, "existing namespace")


def receiver():
    original, = [s for s in supplies(TENANT) if s.kind == "hashes"]
    require(ADDRESS not in original.keys and original.path == HASH_PATH, "review changed Tenant baseline")
    return replace(original, keys=(*original.keys, ADDRESS))


def _actor(name, component):
    labels = {"app.kubernetes.io/name": name, "app.kubernetes.io/component": component,
              "app.kubernetes.io/part-of": "moduta"}
    # Both selectors belong to one NetworkPolicy peer, never separate alternatives.
    peer = dict(namespaceSelector={"matchLabels": {"kubernetes.io/metadata.name": OPS}},
                podSelector={"matchLabels": {"app.kubernetes.io/name": name}})
    return dict(namespace=OPS, serviceAccount=name, labels=labels, sourcePeer=peer,
                automountServiceAccountToken=False, secretVerbs=[], gitWrite=False, kafkaGrants=[],
                defaultDeny=True, egress=[dict(target="cluster-dns", protocol=p, port=53)
                                         for p in ("UDP", "TCP")],
                internalCaller=None, kafkaAccount=None, publishEvents=[])


def execution_contract():
    """Agreed scopes only. No workload, account, credential or permission is provisioned."""
    deployment = _actor(DEPLOYER, "deployment")
    deployment.update(vsoServiceAccount=None, internalCaller=ADDRESS, kafkaAccount="infra.central",
                      consumerGroup=GROUPS["infra"], publishEvents=[f"EV-INF-{i:02d}" for i in range(1, 6)])
    deployment["egress"].extend([dict(target=TENANT_HOST, protocol="TCP", port=8080),
                                 dict(target="kafka", protocol="TCP", port=9092)])
    verification = _actor(VERIFIER, "verification")
    verification.update(probeRole="CITIZEN", credentials=["Access Token"], oneSession=True, loginPerPod=False,
                        preparedBy=dict(citizen="Account", history="Rental", accessToken="infra"))
    verification["egress"].append(dict(namespace="central", target="gateway", kind="Pod",
                                       count=2, protocol="TCP", port=8080))
    replay = _actor(REPLAY, "replay")
    replay.update(kafkaAccount=REPLAY_ACCOUNT, consumerGroup=REPLAY_GROUP,
                  vsoServiceAccount="vso-kafka-replay", preInjectedSecret="kafka-replay")
    replay["egress"].append(dict(target="kafka", protocol="TCP", port=9092))
    return dict(deployment=deployment, verification=verification, replay=replay)


def candidate(sender):
    """Return only the proposed additions and the one existing object to replace."""
    require(type(sender) is Sender, "simulation identity required")
    require(set(ENDPOINTS) == {"DEPLOY", "TEARDOWN"}, "unexpected Tenant access scope")
    ns, account = sender.namespace, sender.auth
    role = ns + "-" + account
    base = bundle()
    connection, = [obj for obj in base["resources"] if obj["kind"] == "VaultConnection"
                   and obj["metadata"]["namespace"] == receiver().namespace]
    connection["metadata"]["namespace"] = ns
    login = dict(role=role, serviceAccount=account, audiences=["vault"], tokenExpirationSeconds=600)
    auth = resource(VSO, "VaultAuth", ns, account, spec=dict(
        vaultConnectionRef=connection["metadata"]["name"], method="kubernetes", mount=AUTH, kubernetes=login))
    service_account = resource("v1", "ServiceAccount", ns, account, automountServiceAccountToken=False)
    binding = dict(bound_service_account_names=[account], bound_service_account_namespaces=[ns],
                   audience="vault", token_policies=[role], token_no_default_policy=True,
                   token_ttl="10m", token_max_ttl="30m")
    return dict(environment="simulation", enabled=False, address=ADDRESS, executionContract=execution_contract(),
                caller={"X-Internal-Service": "infra", "X-Internal-Token": {"fromEnv": TOKEN},
                        "X-Request-ID": {"fromRequest": "requestId"}},
                allowedRequests=[dict(method="GET", path=path) for path in ENDPOINTS.values()],
                hashFile=HASH_FILE, roles={role: binding}, policies={role: SELF + policy([sender.path], "read")},
                additions=[service_account, *access(ns, [account], [sender.name]), connection, auth, static(sender)],
                replacement=static(receiver()))


def check(sender, data):
    """Check against a separately supplied lab scope, then merge in memory for collision checks."""
    require(type(sender) is Sender and canonical(data) == canonical(candidate(sender)),
            "unapproved identity, activation or supply change")
    base = bundle()
    validate(base)
    role, = data["roles"]
    require(role not in base["roles"] and role not in base["policies"]
            and parse_policy(data["policies"][role]) == {sender.path: "read"}
            and all(sender.path not in parse_policy(p) for p in base["policies"].values()),
            "shared sender credential")
    resources = base["resources"]
    replacement = data["replacement"]
    index, = [i for i, obj in enumerate(resources) if obj["kind"] == "VaultStaticSecret"
              and obj["metadata"] == replacement["metadata"]]
    resources[index] = replacement
    resources.extend(data["additions"])
    validate_documents([r for r in resources if r["apiVersion"] != VSO], schemas())
    outputs = set()
    for obj in resources:
        if obj["apiVersion"] != VSO:
            continue
        validate_vso(obj)
        if obj["kind"] != "VaultStaticSecret":
            continue
        spec = obj["spec"]
        target = obj["metadata"]["namespace"], spec["destination"]["name"]
        require(target not in outputs, "duplicate destination")
        outputs.add(target)
        require((spec["path"] == sender.path) == (target == (sender.namespace, sender.name)),
                "wrong token consumer")
        if spec["path"] == HASH_PATH:
            transform = spec["destination"]["transformation"]
            matches = filtered(transform, {ADDRESS: "synthetic"})
            require(bool(matches) == (target == (receiver().namespace, receiver().name)),
                    "unexpected infra.central verifier")


def check_projection(sender, data, token_source, shared):
    """Only synthetic inputs. Check the whole shared record before filtering for non-Tenant consumers."""
    check(sender, data)
    source, = [r for r in data["additions"] if r["kind"] == "VaultStaticSecret"]
    verify_projection(sender, source["spec"]["destination"]["transformation"], token_source)
    verify_projection(receiver(), data["replacement"]["spec"]["destination"]["transformation"], shared)
    _check_verifier(token_source[TOKEN], shared[ADDRESS])
    require(all(token_source[TOKEN] not in re.split(r"[\s,]+", text) for text in shared.values()),
            "credential copied into verifier data")
    for uid in UNITS:
        if uid == TENANT:
            continue
        for s in supplies(uid):
            if s.kind == "hashes":
                transform = static(s)["spec"]["destination"]["transformation"]
                verify_projection(s, transform, filtered(transform, shared))


@_checked
def check_rotation(auth, ticket, report):
    """Reuse approval, inventory, VSO receipts and per-Pod reload checks without creating a workload."""
    running = _review(auth, ticket, report)
    require(set(ticket) == {"head", "lease", "issued", "expires", "identity", "before", "version",
                            "restoreFrom", "overlapVersion", "finalVersion"} and TENANT in running,
            "unexpected approval scope")
    sender = Sender(**ticket["identity"])
    record = auth["vault"]
    require(record["candidate"] == fingerprint(candidate(sender)), "different candidate")
    context(auth, ticket["head"], [TENANT])
    image = auth["history"]["image:" + TENANT][-1]["value"]
    approved(auth, "image:" + TENANT, image, True)
    receivers = {TENANT: _pods(auth, TENANT)}
    current = integer(record["current"], 1)
    version = integer(ticket["version"], current + 1)
    denied = record["revoked"]
    require(integer(ticket["before"]) == current and isinstance(denied, list)
            and all(integer(v, 1) for v in denied) and current not in denied and version not in denied,
            "wrong or revoked sender version")
    original = ticket["restoreFrom"]
    if original is not None:
        require(integer(original, 1) == integer(record["lastGood"], 1) < current and original not in denied
                and record["recoveryApproved"] is True,
                "invalid recovery source")
    overlap = integer(ticket["overlapVersion"], integer(record["hashVersion"], 1) + 1)
    final = integer(ticket["finalVersion"], overlap + 1)
    steps = report["steps"]
    require(len(steps) == 8, "incomplete infra rotation")
    _match(steps[0], dict(phase="prepare", address=ADDRESS, source=original, sourceValid=True,
                          changedKeys=[TOKEN], restartTargets=[]), "unconfirmed provider")
    target = receiver()
    before = {target.name: record["hashResourceVersion"]}
    dual = _sync(steps[1], [target], overlap, before)
    _hash_read(receivers, ADDRESS, "overlap", overlap, steps[2])
    versions = _sync(steps[3], [sender], version, {sender.name: record["senderResourceVersion"]})
    _match(steps[4], dict(phase="switch", address=ADDRESS, versions=versions, authenticated=True,
                          oldUsers=[]), "sender not reloaded or still using old credential")
    after = _sync(steps[5], [target], final, dual)
    require(after != before, "old hash observation")
    _hash_read(receivers, ADDRESS, "withdraw", final, steps[6])
    _match(steps[7], dict(phase="revoke", providerRevoked=True, oldRejected=True, newAccepted=True),
           "sender revocation unconfirmed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("view", choices=["check", "vault", "kubernetes"])
    for option in ("namespace", "account", "destination"):
        parser.add_argument("--" + option, required=True)
    args = parser.parse_args()
    scope = Sender(args.namespace, args.account, args.destination)
    plan = candidate(scope)
    check(scope, plan)
    if args.view == "kubernetes":
        print("---\n".join(dump(r) for r in [*plan["additions"], plan["replacement"]]), end="")
    elif args.view == "vault":
        print(encode({k: v for k, v in plan.items() if k not in {"additions", "replacement"}}), end="")
    else:
        print("infra.central 합성 후보 검증 완료. Tenant 기존 검증 키 유지. 운영 비활성")
