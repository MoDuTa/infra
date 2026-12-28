"""합성 입력으로만 검토하는 infra.central 인증 후보. 기동 및 발급 경로는 없다."""

import argparse
import re
from dataclasses import dataclass, replace

from catalog import UNITS, dump, require
from manifests import schemas, validate_documents
from policy import approved, canonical, encode, fingerprint, integer, string
from release import context
from tenant_checks import ENDPOINTS
from vault_contract import (AUTH, HASH_PATH, SELF, TOKEN, VSO, access, bundle, filtered,
                            parse_policy, policy, resource, static, supplies, validate,
                            verify_projection)
from vault_platform import validate_vso
from vault_rotation import _checked, _hash_read, _match, _pods, _review, _sync

TENANT = "central/tenant"
ADDRESS = "infra.central"
HASH_FILE = "/etc/moduta/hashes/" + ADDRESS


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
    return dict(environment="simulation", enabled=False, address=ADDRESS,
                caller={"X-Internal-Service": "infra", "X-Internal-Token": {"fromEnv": TOKEN}},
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
