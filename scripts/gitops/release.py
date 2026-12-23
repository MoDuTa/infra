"""Compare final desired objects, prepare a Git patch and evaluate rollout evidence."""

import difflib
import subprocess
import tempfile
from pathlib import Path

from catalog import AI, REGIONAL, TENANTS, UNITS, require
from manifests import changed, decode, desired, materialize, render, resources
from policy import (REVIEW, approved, canonical, fence, fingerprint, fresh, integer, parse,
                    readiness, revision, string, DIGEST)


def targets(key):
    kind, target = key.split(":", 1)
    if kind == "route":
        return ["central/gateway"]
    if kind == "base":
        require(target in REGIONAL, "unknown base")
        return sorted(u.id for u in UNITS.values() if u.key == target)
    return [target if kind == "image" else "model/" + target]


def leased(units):
    roles = {uid.split("/")[0] for uid in units}
    if any(uid.startswith(("central/", "ai/", "model/")) for uid in units):
        roles.update(TENANTS)
    return [r + "/guard" for r in sorted(roles)]


def context(auth, head, units, restoring=False):
    fresh(auth)
    fence(auth, head, leased(units))
    return readiness(auth, units, restoring)


def history_for(auth, key):
    history = auth["history"][key]
    require(isinstance(history, list) and history, "no verified history")
    ids = set()
    for seq, event in enumerate(history, 1):
        sha = revision(event["revision"])
        require(sha not in ids and integer(event["seq"], 1) == seq and event["key"] == key and
                event["source"] == "infra/main" and event["action"] in ("deploy", "restore")
                and event["result"] in ("healthy", "failed"), "ambiguous deployment history")
        require(event["verified"] is (event["result"] == "healthy") and
                event["evidence"] == fingerprint([key, sha, event["value"]]), "invalid history evidence")
        ids.add(sha)
    return history


def previous(auth, head, key, current, lab, verifying=False):
    history = history_for(auth, key)
    if verifying:
        history = history[:-1]
    require(len(history) >= 2, "no previous release")
    last = history[-1]
    require(last["revision"] == head and last["action"] == "deploy"
            and last["value"] == current and last["result"] == "failed",
            "wrong failure, already restored, or recovery failed")
    good = next((entry for entry in reversed(history[:-1]) if entry["result"] == "healthy"), None)
    require(good and good["value"] != current,
            "missing last successful verification")
    approved(auth, key, good["value"], lab)
    return good


def git_patch(old, new):
    lines = []
    require(set(old) == set(new), "creation or deletion outside release scope")
    for name in sorted(old):
        if old[name] != new[name]:
            lines.extend(difflib.unified_diff(old[name].splitlines(True), new[name].splitlines(True),
                                              "a/" + name, "b/" + name))
    require(lines, "no effective change")
    return "".join(lines)


def applied(files, patch):
    # Only internally generated patches enter git, in a fresh non-repository directory.
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        materialize(root, files)
        for flags in (["--check"], []):
            subprocess.run(["git", "apply", "--whitespace=error", *flags, "-"], cwd=root,
                           input=patch, text=True, check=True, capture_output=True, timeout=30)
        return resources(root)


def impact(old, new, key, lab):
    before, after = render(old, lab), render(new, lab)
    touched = changed(before, after)
    expected = targets(key)
    if key.startswith(("image:ai/", "model:")):
        require(not touched and changed(old, new) == [AI], "AI change escaped its scope")
    else:
        require(touched == expected, "no effect or unexpected rendered change")
    return expected


def propose(main, candidate, auth, request, lab=False, restore=False):
    # Whole Git trees, not just the selected file, must have been compared by the adapter.
    require(set(request) == ({"key", "head", "current", "lease"} if restore else
                             {"key", "head", "current", "next", "lease"}), "bad request")
    require(main == candidate, "isolate pending develop changes before promotion")
    key, head = request["key"], request["head"]
    require(request["lease"] == fingerprint(auth["lifecycle"]), "stale deployment job")
    values, restores = decode(main, lab)
    old = values.get(key)
    require(old == request["current"] and auth["tree"] == fingerprint(main), "stale baseline")
    units = targets(key)
    peak = context(auth, head, units, restore)
    if key.startswith("image:") and units[0] in UNITS and old is None:
        require(auth["prepared"][units[0]]["registeredDisabled"] is True, "register disabled first")
    if key == "image:central/gateway" and old is None:
        for tenant in TENANTS.values():
            addr = auth["initialRoutes"][tenant]
            approved(auth, "route:" + tenant, addr, lab)
            values["route:" + tenant] = addr
    if old is not None:
        approved(auth, key, old, lab)
    if restore:
        healthy = previous(auth, head, key, old, lab)
        new = healthy["value"]
    else:
        new = request["next"]
    approved(auth, key, new, lab)
    require(new != old, "already at requested release")
    if key.startswith("image:") and old:
        require(new["sha"] != old["sha"] and new["digest"] != old["digest"],
                "same SHA rebuild or unchanged digest")
    if key.startswith("image:") and units[0] in UNITS:
        uid = units[0]
        if restore and UNITS[uid].db:
            restores.add(uid)
        else:
            restores.discard(uid)
    require(not (key.startswith("base:") and not restore and restores.intersection(units)),
            "a previously restored unit requires a verified forward release")
    for uid in units:
        if uid in UNITS and UNITS[uid].db:
            if restore:
                restores.add(uid)
                ready = auth["prepared"][uid]
                require(ready["compatibleWith"] == fingerprint(new)
                        and ready["checkedSchema"] == ready["currentSchema"] and ready["currentSchema"],
                        "compatibility proof for this version is missing")
    values[key] = new
    for uid in units:
        if uid in UNITS:
            approved(auth, "image:" + uid, values["image:" + uid], lab)
    after = desired(values, restores, parse(main[REVIEW]))
    patch = git_patch(main, after)
    actual = applied(candidate, patch)
    require(actual == after, "patch did not reconstruct the expected tree")
    impact(main, actual, key, lab)
    operation = "restore" if restore else "deploy"
    identity = fingerprint([head, key, operation, old, new])
    require(identity not in auth["consumed"], "duplicate request")
    result = dict(id=identity, operation=operation, key=key, head=head, current=old, next=new,
                  approvedHistory=healthy["revision"] if restore else None, units=units,
                  files=changed(main, actual), changes=fingerprint(actual), peak=peak,
                  lease=fingerprint(auth["lifecycle"]), environment=auth["environment"])
    result["delta"] = fingerprint({k: [main[k], actual[k]] for k in result["files"]})
    # Let the reviewer authorize an exact inverse in advance, without claiming it is safe to run.
    # A rollback still needs a fresh, verified failure and compatibility/history proofs.
    result["rollbackDelta"] = None
    if not restore and old is not None:
        prior, skipped = decode(main, lab)
        skipped.update(uid for uid in units if uid in UNITS and UNITS[uid].db)
        inverse = desired(prior, skipped, parse(main[REVIEW]))
        result["rollbackDelta"] = fingerprint({k: [actual[k], inverse[k]] for k in changed(actual, inverse)})
    return result, patch, actual


def replay(main, candidate, auth, plan, patch, lab):
    restore = plan["operation"] == "restore"
    req = {k: plan[k] for k in ("key", "head", "current", "lease")}
    if not restore:
        req["next"] = plan["next"]
    fresh_plan, generated, after = propose(main, candidate, auth, req, lab, restore)
    require(canonical(plan) == canonical(fresh_plan) and generated == patch, "stale or modified patch")
    return after


def smoke(data, head):
    checks = data["smoke"]
    required = {"gateway-1", "gateway-2", "web", "seoul", "daejeon"}
    require(set(checks) == required, "incomplete smoke observations")
    ids = set()
    ok = True
    for name, result in checks.items():
        require(result["infra"] == head and result["podUid"]
                and type(result["ok"]) is bool, "unknown response provenance")
        if name.startswith("gateway-"):
            ids.add(result["podUid"])
            require(result["tenantMismatch"] == 403 and result["stripCount"] == 1
                    and result["deviceInternal"] is True, "Gateway contract unknown")
        ok &= result["ok"]
    require(len(ids) == 2, "both Gateways must answer")
    return ok


def rollout(uid, observed, values, restores, head):
    u = UNITS[uid]
    expected = values["image:" + uid]
    require(observed["revision"] == head and observed["target"] == uid
            and observed["mode"] == "full" and observed["terminal"] is True,
            "incorrect revision, selective sync or rollout still running")
    valid = {"sync": ("Synced", "OutOfSync"), "health": ("Healthy", "Degraded"),
             "rollout": ("success", "failed", "timeout")}
    for key, allowed in valid.items():
        require(observed[key] in allowed, "unknown " + key)
    good = observed["sync"] == "Synced" and observed["health"] == "Healthy"
    good &= observed["rollout"] == "success"
    migration = observed["migration"]
    if u.db and uid not in restores:
        require(migration["digest"] == expected["digest"] and migration["revision"] == head
                and migration["archived"] is True and migration["jobUid"]
                and migration["result"] in ("success", "failed", "timeout"), "no Flyway evidence")
        if migration["result"] != "success":
            require(observed["pods"] == [], "new pods after failed migration")
            return False
        require(migration["beforeRollout"] is True, "migration order unclear")
    else:
        require(migration is None, "unexpected migration")
    rs = observed["replicaSet"]
    require(rs["uid"] and rs["revision"] == head and integer(rs["desired"]) == 2, "unknown ReplicaSet")
    pods = observed["pods"]
    require(isinstance(pods, list) and len({p["uid"] for p in pods}) == len(pods), "bad Pod sample")
    good &= integer(rs["ready"]) == 2 and len(pods) == 2
    for p in pods:
        string(p["imageID"], DIGEST, "runtime image")
        require(p["uid"] and p["owner"] and p["node"] and p["role"] and type(p["ready"]) is bool
                and type(p["responding"]) is bool, "incomplete Pod evidence")
        good &= (p["owner"] == rs["uid"] and p["role"] == u.role and p["ready"]
                 and p["responding"] and p["imageID"] == expected["digest"])
    return bool(good)


def judge(main, candidate, auth, data, lab=False, verify=False):
    key, head = data["key"], revision(data["infra"])
    values, restores = decode(main, lab)
    render(main, lab)
    require(auth["tree"] == fingerprint(main) and main == candidate and data["value"] == values[key],
            "wrong observed tree")
    require(data["lease"] == fingerprint(auth["lifecycle"]), "wrong observation job")
    history = history_for(auth, key)
    entry = history[-1]
    if verify:
        require(len(history) >= 3, "recovery chain missing")
        failed = history[-2]
        good = previous(auth, failed["revision"], key, failed["value"], lab, verifying=True)
        require(entry["value"] == good["value"] and entry["fromFailure"] == failed["revision"]
                and entry["approvedHistory"] == good["revision"], "recovery provenance mismatch")
    require(entry["revision"] == head and entry["value"] == values[key] and entry["key"] == key
            and entry["source"] == "infra/main" and entry["action"] == ("restore" if verify else "deploy"),
            "observation does not match the deployment record")
    require(auth["observations"][head] == fingerprint(data), "untrusted observation")
    fresh(data)
    approved(auth, key, values[key], lab)
    units = targets(key)
    context(auth, head, units, verify)
    require(set(data["units"]) == set(units), "incomplete observations")
    ok = smoke(data, head)
    for uid in units:
        if uid in UNITS:
            approved(auth, "image:" + uid, values["image:" + uid], lab)
            observed = data["units"][uid]
            if verify and UNITS[uid].db:
                ready = auth["prepared"][uid]
                require(uid in restores and ready["compatibleWith"] == fingerprint(values[key])
                        and ready["checkedSchema"] == ready["currentSchema"] and ready["currentSchema"],
                        "recovery did not preserve the verified schema")
            if uid == "central/gateway":
                checked = {data["smoke"][name]["podUid"] for name in ("gateway-1", "gateway-2")}
                require(checked == {p["uid"] for p in observed["pods"]}, "wrong Gateway samples")
            ok &= rollout(uid, observed, values, restores, head)
        else:
            require(lab and data["units"][uid]["observed"] == values[key], "model evidence missing")
    if ok:
        require(entry["result"] == "healthy" and entry["verified"] is True, "unconfirmed result")
        return {"status": "verified", "infra": head, "key": key}, None
    require(not verify, "recovery failed, manual intervention required")
    request = {"key": key, "head": head, "current": values[key], "lease": data["lease"]}
    recovery = propose(main, candidate, auth, request, lab, restore=True)
    return {"status": "failed", "rollback": recovery[0]["id"]}, recovery
