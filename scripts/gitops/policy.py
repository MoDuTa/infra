"""Offline inputs. A service build is not an approval or proof of availability."""

import hashlib
import json
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from catalog import CENTRAL, MODEL_KEYS, REGIONAL, SUBSCRIBERS, TENANTS, UNITS, require

SHA = r"[a-f0-9]{40}"
DIGEST = r"sha256:[a-f0-9]{64}"
SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
ACCOUNT = "000000000000"  # Reserved for the isolated rehearsal, rejected by the live adapter.
REGION = "ap-northeast-2"
RECEIPT = {"repository", "ref", "protected", "result", "target", "run", "platform", "sha",
           "digest", "uri", "published", "requested"}
REVIEW = "argocd/approval.json"


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def fingerprint(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def unique(pairs):
    data = {}
    for key, value in pairs:
        require(key not in data, "duplicate key")
        data[key] = value
    return data


def parse(text):
    obj = json.loads(text, object_pairs_hook=unique, parse_constant=lambda _: require(False, "invalid number"))
    require(isinstance(obj, dict), "object required")
    return obj


def regular(path, exists=True):
    path = Path(path).absolute()
    require(path == path.resolve() and ".." not in path.parts, "unsafe or symbolic path")
    if exists:
        require(path.is_file() and path.stat().st_size <= 4_000_000, "missing or large input")
    return path


def read(path):
    return parse(regular(path).read_text(encoding="utf-8"))


def string(value, pattern, label):
    require(isinstance(value, str) and re.fullmatch(pattern, value), "invalid " + label)


def integer(n, low=0):
    require(type(n) is int and n >= low, "missing or invalid count")
    return n


def revision(sha):
    string(sha, SHA, "revision")
    require(sha != "0" * 40, "empty revision")
    return sha


def check_tenant_id(value):
    require(type(value) is str and re.fullmatch("[0-9]{3}", value) and value != "000",
            "invalid tenant number")


def check_region(number, status):
    check_tenant_id(number)
    require(status in ("ACTIVE", "BLOCKED", "REMOVED"), "invalid Gateway region status")


def route(tenant, blocked):
    """The release value is a state. Addresses are selected by Gateway."""
    require(type(blocked) is bool, "expected a routing decision")
    value = "BLOCKED" if blocked else "ACTIVE"
    check_region(tenant, value)
    return value


def receipt(target, item, lab):
    require(isinstance(item, dict) and set(item) == RECEIPT, "incomplete publication")
    if target in UNITS:
        module = UNITS[target].key
        repo = "admin-web" if module == "admin-web" else "backend"
    else:
        require(lab and target in ("ai/average", "ai/models"), "AI deployment pending")
        module, repo = target.split("/")[1], "ai-backend"
    require(item["target"] == module and item["repository"] == "MoDuTa/" + repo,
            "wrong service repository or target")
    require(item["protected"] is True and item["ref"] == "refs/heads/main"
            and item["result"] == "success" and item["platform"] == "linux/amd64",
            "unverified publication")
    revision(item["sha"])
    string(item["digest"], DIGEST, "digest")
    require(item["digest"] != "sha256:" + "0" * 64, "empty digest")
    integer(item["run"], 1)
    targets = {"backend": (set(CENTRAL + REGIONAL) - {"admin-web"}),
               "admin-web": {"admin-web"}, "ai-backend": {"average", "models"}}
    wanted = item["requested"]
    require(isinstance(wanted, list) and all(isinstance(k, str) for k in wanted)
            and wanted == sorted(set(wanted)) and module in wanted
            and set(wanted) <= targets[repo] and item["published"] == wanted, "incomplete or duplicate batch")
    match = re.fullmatch(r"([0-9]{12})\.dkr\.ecr\.ap-northeast-2\.amazonaws\.com/moduta/demo/("
                         + SLUG + ")", item["uri"])
    require(match and len(item["uri"]) <= 256 and (match[1] == ACCOUNT) == lab,
            "bad ECR account, region or repository")
    return match[1], match[2]


def model(value):
    require(set(value) == {"version", "path"}, "bad model schema")
    string(value["version"], SLUG, "model version")
    string(value["path"], r"s3://[a-z0-9-]+/(?:[a-z0-9_-]+/)+", "model prefix")
    require(value["path"].endswith("/" + value["version"] + "/"), "model version mismatch")


def subscriber(uid):
    return uid in UNITS and UNITS[uid].role == "central" and UNITS[uid].key in SUBSCRIBERS


def installation_services(auth):
    """The issuer approves the roster and verification types before the first image."""
    from tenant_handover import CENTRAL_OUTCOME

    scope = auth.get("installation")
    require(isinstance(scope, dict) and set(scope) == {"services", "verificationTypes"}
            and auth.get("installationPin") == fingerprint(scope), "unapproved installation")
    types = scope["verificationTypes"]
    require(isinstance(types, dict) and set(types) == set(TENANTS.values())
            and all(isinstance(t, str) and t in CENTRAL_OUTCOME for t in types.values()),
            "missing initial verification type")
    absent = {role for role, n in TENANTS.items() if types[n] == "NEVER_DEPLOYED"}
    expected = {uid for uid, unit in UNITS.items() if unit.role not in absent}
    require(scope["services"] == sorted(expected), "wrong approved installation roster")
    return expected


def subscription(auth, uid):
    """Read one service's prior grant. Never derive approval from a manifest or request."""
    grant = auth["approved"]["image:" + uid].get("subscription")
    require(isinstance(grant, dict) and set(grant) == {"target", "tenants", "issued", "expires"}
            and grant["target"] == uid, "missing or misdirected subscription grant")
    fresh(grant)
    numbers = grant["tenants"]
    shape("subscription:" + uid, numbers, False)
    if "lifecycle" in auth:
        services = installation_services(auth)
        active = sorted(n for role, n in TENANTS.items() if auth["lifecycle"][n]["state"] == "ACTIVE"
                        and role + "/rental-regional" in services)
        require(numbers == active, "stale or incomplete subscription")
    return numbers


def shape(key, value, lab):
    scope, target = key.split(":", 1)
    if scope == "image":
        receipt(target, value, lab)
    elif scope == "subscription":
        require(subscriber(target) and isinstance(value, list) and value
                and all(n in TENANTS.values() for n in value) and value == sorted(set(value)),
                "invalid subscription")
    elif scope == "route":
        check_region(target, value)
        require(target in TENANTS.values(), "unknown Gateway profile")
    elif scope == "base":
        require(target in REGIONAL and 90 <= integer(value) <= 180, "unsafe common grace period")
    elif scope == "model":
        require(lab and target in MODEL_KEYS, "model registration pending")
        model(value)
    else:
        raise ValueError("unknown release type")


_windows = ContextVar("approval_windows", default=None)


@contextmanager
def fresh_through_fence():
    """Recheck the exact validity windows used by a full review without re-running renderers."""
    windows = set()
    token = _windows.set(windows)
    try:
        yield
        now = int(time.time())
        require(windows and all(start <= now < end for start, end in windows), "expired evidence")
    finally:
        _windows.reset(token)


def fresh(record):
    now = int(time.time())
    start, end = integer(record["issued"]), integer(record["expires"])
    require(start <= now < end, "expired evidence")
    if (windows := _windows.get()) is not None:
        windows.add((start, end))


def approved(auth, key, value, lab):
    shape(key, value, lab)
    fresh(auth)
    require(auth["environment"] == ("simulation" if lab else "demo")
            and auth["region"] == REGION and auth["tenants"] == TENANTS, "wrong approval domain")
    binding = auth["approved"].get(key)
    require(binding and isinstance(binding["values"], list) and fingerprint(value) in binding["values"], "unapproved or revoked release")
    if key.startswith("image:"):
        target = key.split(":")[1]
        account, service = receipt(target, value, lab)
        require(account == auth["account"] and binding["key"] == service
                and binding["repository"] == value["repository"]
                and binding["module"] == value["target"]
                and binding["destination"] == target.split("/")[0], "wrong independent mapping")
        identity = (value["repository"], value["target"])
        for other, spec in auth["approved"].items():
            if other.startswith("image:"):
                require((spec["key"] == service) == ((spec["repository"], spec["module"]) == identity),
                        "ECR key collision or inconsistent shared regional image")
        proof = auth["publications"][fingerprint(value)]
        require(type(proof["run"]) is int and proof["run"] == value["run"] and proof["sha"] == value["sha"]
                and proof["uri"] == value["uri"] and proof["digest"] == value["digest"]
                and proof["available"] is True and proof["immutable"] is True,
                "missing publication or immutable tag evidence")
        fresh(proof)
    elif key.startswith("route:"):
        require(binding.get("tenantId") == key.split(":")[1], "misdirected Gateway approval")
    elif key.startswith("model:"):
        require(fingerprint(value) in auth["availableModels"], "model unavailable")


def fence(auth, revision_id, units, observers=(), *, gateway_route=None):
    require(auth["head"] == revision(revision_id) and auth["serializedThroughMerge"] is True,
            "stale HEAD or missing write fence")
    for unit in units:
        role = unit.split("/")[0]
        if role in TENANTS:
            tenant = TENANTS[role]
            gate = auth["lifecycle"][tenant]
            string(gate["jobId"], r"[a-zA-Z0-9_-]{1,128}", "job ID")
            for log in (gate["stops"], gate["teardowns"]):
                require(isinstance(log, list), "missing lifecycle log")
                for job in log:
                    string(job, r"[a-zA-Z0-9_-]{1,128}", "recorded job ID")
            require(gate["tenantId"] == tenant and gate["jobId"] == gate["currentJobId"]
                    and gate["revision"] == revision_id and gate["jobId"] not in gate["stops"]
                    and gate["inFlight"] == [], "stale job or suspended tenant")
            if (gateway_route == tenant and gate["state"] == "ACTIVE"
                    and (gate["teardowns"] or "waitingRecovery" in gate
                         or tenant in auth.get("waitingApprovals", {}))):
                grant = auth.get("waitingApprovals", {}).get(tenant)
                require(isinstance(grant, dict) and grant.get("approved") is True
                        and gate.get("waitingRecovery") == fingerprint(grant)
                        and gate.get("phase") == "WAITING"
                        and gate["teardowns"] == [gate["jobId"]],
                        "no waiting Gateway grant")
                fresh(grant)
            elif tenant in observers and gate["state"] == "RETIRED":
                require(gate["teardowns"] and gate["teardowns"][-1] == gate["jobId"],
                        "missing completed teardown")
            else:
                require(gate["state"] == "ACTIVE" and not gate["teardowns"], "inactive or retired tenant")


def readiness(auth, units, restore=False):
    require(auth["fullSyncOnly"] is True and auth["restrictedBootstrap"] is True
            and auth["mainProtected"] is True and auth["accessReviewed"] is True
            and auth["singleWriter"] is True and auth["inProgress"] == [],
            "manual/selective sync or uncontrolled concurrency")
    capacity = auth["db"]
    extra = integer(capacity["terminating"], 2) + integer(capacity["surge"], 1)
    jobs = integer(capacity["jobConnections"], 1)
    admin = integer(capacity["management"], 1)
    require(integer(capacity["steadyPods"]) == 50 and capacity["pool"] == 5
            and capacity["limit"] == 300 and capacity["measured"] is True, "unknown DB limits")
    db = [u for u in units if u in UNITS and UNITS[u].db]
    # A shared base change can affect two Applications at once. Reserve both peaks.
    peak = (50 + extra * max(1, len(db))) * 5 + jobs * max(1, len(db)) + admin
    require(peak <= 300 and len(db) <= integer(capacity["parallel"], 1), "connection or batch limit")
    for uid in units:
        if uid not in UNITS:
            continue
        u = UNITS[uid]
        ready = auth["prepared"][uid]
        require(ready["namespace"] == u.namespace and ready["role"] == u.role
                and ready["serviceAccount"] == u.name + "-app" and ready["runtime"] is True
                and ready["network"] is True and ready["capacity"] is True and ready["secretsVerified"] is True
                and ready["service"] is True, "missing namespace, placement, identity, Service or runtime")
        if u.key in ("gateway", "admin-web"):
            require(ready["startup"] == ["namespace-label", "Service", "Ingress", "TargetGroupBinding"]
                    and ready["routesConfirmed"] is True, "ALB readiness or Gateway contract missing")
        if u.db:
            require(ready["appUser"] == u.schema + "_app" and ready["owner"] == u.schema + "_flyway"
                    and ready["flywaySA"] == ready["flywaySecret"] == u.name + "-flyway"
                    and ready["directRDS"] is True and ready["separated"] is True
                    and ready["pendingJobs"] == [] and ready["archiveEvidence"] is True,
                    "Flyway prerequisites or retry evidence missing")
            if restore:
                require(ready["backwardCompatible"] is True and ready["skipOldMigration"] is True,
                        "unverified rollback compatibility")
    return peak
