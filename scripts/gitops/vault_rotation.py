"""Offline evidence checks only. No Secret values, deployment client or authority writes."""

from functools import wraps

from capacity import profile
from catalog import TENANTS, UNITS, require, workload
from ledger import check_open_failures, verified_or_rechecked
from policy import approved, canonical, fence, fingerprint, fresh, integer, route, string
from release import check_installation, compatible, context, controller_log, history_for, leased, matches_event, operating
from vault_contract import TOKEN, supplies


def _checked(function):
    @wraps(function)
    def verify(auth, ticket, report):
        try:
            function(auth, ticket, report)
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ValueError("malformed rehearsal evidence") from None
    return verify


def _match(actual, expected, reason):
    # Canonical comparison also distinguishes true/false from integers in receipts.
    require(canonical(actual) == canonical(expected), reason)


def _review(auth, ticket, report):
    """Bind independent approval and observation records to one fresh simulation."""
    require(auth["environment"] == "simulation", "rehearsal only")
    require(set(report) == {"issued", "expires", "approval", "steps"}
            and isinstance(report["steps"], list), "unexpected report fields")
    for record in (auth, ticket, report):
        fresh(record)
    pin = fingerprint(ticket)
    require(auth["issued"] <= ticket["issued"] <= report["issued"]
            and ticket["head"] == auth["head"] and ticket["lease"] == fingerprint(auth["lifecycle"])
            and auth["vault"]["approval"] == report["approval"] == pin and pin not in auth["consumed"]
            and auth["vault"]["observation"] == fingerprint(report), "unbound or reused rotation")
    require(auth["singleWriter"] is True and auth["inProgress"] == []
            and auth["startup"]["phase"] == "FULL", "concurrent or incomplete deployment")
    check_open_failures(auth)
    values = {key: events[-1]["value"] for key, events in auth["history"].items() if key.startswith("image:")}
    return operating(auth, values, None)


def _pods(auth, uid):
    observed = controller_log(auth, uid)[-1]
    event = history_for(auth, observed["key"])[-1]
    pods = observed["podUids"]
    rs = observed["replicaSet"]
    replicas = workload(UNITS[uid])[0]["spec"]["replicas"]
    require(matches_event(observed, event) and verified_or_rechecked(auth, event)
            and rs["target"] == uid and rs["namespace"] == UNITS[uid].namespace
            and rs["digest"] == auth["history"]["image:" + uid][-1]["value"]["digest"]
            and isinstance(pods, list) and all(isinstance(p, str) and p for p in pods)
            and len(set(pods)) == len(pods) == replicas, "incomplete Pod inventory")
    return pods


def _hash_read(receivers, address, phase, version, step):
    """A VSO write does not prove the running verifier reloaded its files."""
    _match(step, dict(phase=phase, address=address, version=version,
                      probes={uid: {pod: dict(reloaded=True, newAccepted=True,
                                              oldAccepted=phase == "overlap") for pod in pods}
                              for uid, pods in receivers.items()}), "incomplete hash reload or token probe")


def _sync(step, targets, version, prior):
    require(set(step) == {"phase", "secrets"} and step["phase"] == "sync"
            and set(step["secrets"]) == set(prior) == {s.name for s in targets},
            "incomplete synchronization")
    versions = {}
    for supply in targets:
        result = step["secrets"][supply.name]
        generation = integer(result["generation"], 1)
        rv = result["resourceVersion"]
        string(rv, r"[A-Za-z0-9._-]{1,128}", "resource version")
        string(prior[supply.name], r"[A-Za-z0-9._-]{1,128}", "prior resource version")
        require(rv != prior[supply.name], "old Secret observation")
        _match(result, dict(namespace=supply.namespace, path=supply.path, version=version,
                            keys=sorted(supply.keys), ready=True, generation=generation,
                            observedGeneration=generation, resourceVersion=rv), "stale or failed sync")
        versions[supply.name] = rv
    return versions


@_checked
def check_rotation(auth, ticket, report):
    """Check one approved service, including both receiver scans for an internal token."""
    running = _review(auth, ticket, report)
    uid, path, key = ticket["unit"], ticket["path"], ticket["key"]
    token = key == TOKEN
    extra = {"overlapVersion", "finalVersion"} if token else set()
    require(set(ticket) == {"head", "lease", "issued", "expires", "unit", "path", "key", "image",
                            "before", "version", "restoreFrom"} | extra, "unexpected approval fields")
    require(uid in running, "inactive service")
    targets = [s for s in supplies(uid) if s.path == path]
    require(any(key in s.keys for s in targets) and all(s.kind in ("app", "external") for s in targets),
            "unapproved environment source or Job")
    restoring = ticket["restoreFrom"] is not None
    context(auth, ticket["head"], [uid], restoring, "image:" + uid)
    image = history_for(auth, "image:" + uid)[-1]["value"]
    approved(auth, "image:" + uid, image, True)
    require(ticket["image"] == fingerprint(image), "different running image")
    record = auth["vault"]
    current = integer(record["current"], 1)
    version = integer(ticket["version"], current + 1)
    revoked = record["revoked"]
    require(integer(ticket["before"]) == current and isinstance(revoked, list)
            and all(integer(v, 1) for v in revoked) and version not in revoked and current not in revoked,
            "wrong or inactive credential version")
    if restoring:
        old = integer(ticket["restoreFrom"], 1)
        require(old < current and old == integer(record["lastGood"], 1) and old not in revoked,
                "invalid or revoked recovery source")
        if UNITS[uid].db:
            compatible(auth["prepared"][uid], image)

    # One replacement at a time. Keep the old Pod until its replacement is ready.
    unit = UNITS[uid]
    spec = workload(unit)[0]["spec"]
    size = profile(unit)
    room = record["spare"]
    require(room["measured"] is True and room["role"] == unit.role and integer(room["cpu"]) >= size.cpu
            and integer(room["memoryMi"]) >= size.mem and integer(room["slots"]) > 0,
            "insufficient measured surge capacity on target node")
    previous = _pods(auth, uid)
    steps = report["steps"]
    require(len(steps) == len(previous) + (6 if token else 4), "missing or additional rotation steps")
    _match(steps[0], dict(phase="prepare", source=ticket["restoreFrom"], providerReady=True,
                          compatibleImage=ticket["image"], oldValid=True, changedKeys=[key],
                          strategy=spec["strategy"], restartTargets=[]), "unsafe credential preparation")
    if token:
        hashes = {u: s for u in running for s in supplies(u) if s.kind == "hashes"}
        senders = {s.address for u in running for s in supplies(u) if TOKEN in s.keys}
        require(all(set(s.keys) == senders for s in hashes.values()), "stale sender roster")
        receivers = {u: _pods(auth, u) for u in hashes}
        ids = [pod for pods in receivers.values() for pod in pods]
        require(len(ids) == len(set(ids)), "reused receiver identity")
        address = targets[0].address
        require(uid in receivers and address == unit.name + "." + unit.namespace, "incorrect caller")
        overlap = integer(ticket["overlapVersion"], integer(record["hashVersion"], 1) + 1)
        final = integer(ticket["finalVersion"], overlap + 1)
        _hash_read(receivers, address, "overlap", overlap, steps[1])
    start = 2 if token else 1
    versions = _sync(steps[start], targets, version, record["priorVersions"])
    replacements = []
    existing = {pod for u in running for pod in auth["controllers"][u][-1]["podUids"]}
    for index, step in enumerate(steps[start + 1:start + 1 + len(previous)]):
        pod = step["new"]
        string(pod, r"[A-Za-z0-9._-]{1,128}", "replacement Pod UID")
        require(pod not in existing and pod not in replacements, "reused Pod")
        _match(step, dict(phase="replace", old=previous[index], new=pod, unit=uid,
                          image=image["digest"], versions=versions, ready=True, authenticated=True,
                          oldTerminated=True), "partial or failed replacement")
        replacements.append(pod)
    _match(steps[-3 if token else -2], dict(phase="drain", oldUsers=[], readyPods=replacements),
           "old credential still in use")
    if token:
        receivers[uid] = replacements
        _hash_read(receivers, address, "withdraw", final, steps[-2])
    _match(steps[-1], dict(phase="revoke", providerRevoked=True, oldRejected=True, newAccepted=True),
           "credential revocation unconfirmed")


@_checked
def check_retirement(auth, ticket, report):
    """A retired tenant needs proof beyond removing read permission in Vault."""
    running = _review(auth, ticket, report)
    check_installation(auth)
    role = ticket["role"]
    require(role in TENANTS and set(ticket) == {"head", "lease", "issued", "expires", "role"},
            "unexpected retirement scope")
    number = TENANTS[role]
    fence(auth, ticket["head"], leased([role + "/guard"], observe_all=True), [number])
    last = history_for(auth, "route:" + number)[-1]
    require(auth["lifecycle"][number]["state"] == "RETIRED" and last["verified"] is True
            and last["value"] == route(number, True), "incomplete traffic handover or teardown")
    removed = {uid for uid, u in UNITS.items() if u.role == role}
    _match(report["steps"], [
        dict(phase="fence", role=role, writersDisabled=True, syncDisabled=True, vaultAccessRevoked=True),
        dict(phase="drain", activePods=[], runningJobs=[], activeSessions=[]),
        dict(phase="revoke", credentials={uid: sorted(s.name for s in supplies(uid) if s.kind != "hashes")
                                           for uid in removed}, oldAccessDenied=True),
        dict(phase="cleanup", deleted={uid: sorted(s.name for s in supplies(uid)) for uid in removed},
             remainingSecrets=[], recreated=[]),
        dict(phase="verify", healthy=sorted(running), retiredCallersRejected=sorted(
            UNITS[uid].name + "." + UNITS[uid].namespace for uid in removed)),
    ], "incomplete retirement or collateral change")
