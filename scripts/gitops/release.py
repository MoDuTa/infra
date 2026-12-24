"""Compare final desired objects, prepare a Git patch and evaluate rollout evidence."""

import difflib
import subprocess
import tempfile
from pathlib import Path

from catalog import AI, REGIONAL, ROOT, TENANTS, UNITS, require
from manifests import changed, decode, desired, materialize, render, resources
from policy import (REVIEW, approved, canonical, fence, fingerprint, fresh, integer, parse,
                    readiness, revision, route, string, DIGEST)


def targets(key):
    kind, target = key.split(":", 1)
    if kind == "route":
        return ["central/gateway"]
    if kind == "base":
        require(target in REGIONAL, "unknown base")
        return sorted(u.id for u in UNITS.values() if u.key == target)
    return [target if kind == "image" else "model/" + target]


def leased(units, observe_all=False):
    roles = {uid.split("/")[0] for uid in units}
    if observe_all or any(uid.startswith(("central/", "ai/", "model/")) for uid in units):
        roles.update(TENANTS)
    return [r + "/guard" for r in sorted(roles)]


def context(auth, head, units, restoring=False, key=None):
    fresh(auth)
    observers = set()
    if key and all(uid in UNITS for uid in units):
        # Smoke coverage also depends on the other region. Never exempt a direct target.
        direct = {TENANTS[UNITS[uid].role] for uid in units if UNITS[uid].role in TENANTS}
        if key.startswith("route:"):
            direct.add(key.split(":")[1])
        observers = set(TENANTS.values()) - direct
    fence(auth, head, leased(units, observe_all=bool(observers)), observers)
    return readiness(auth, units, restoring)


def retired(auth):
    return {role for role, number in TENANTS.items() if auth["lifecycle"][number]["state"] == "RETIRED"}


def gateway_routes(auth, values, lab):
    for role, number in TENANTS.items():
        key = "route:" + number
        approved(auth, key, values[key], lab)
        if role in retired(auth):
            require(values[key] == route(number, True), "retired regional route")


def history_for(auth, key):
    history = auth["history"].get(key)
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


def operating(auth, values, key):
    """Match the independently issued phase and roster to releases and controller history."""
    stage = auth.get("startup")
    require(isinstance(stage, dict) and set(stage) == {"phase", "revision", "operating", "firstFull"},
            "missing or ambiguous startup approval")
    removed = retired(auth)
    eligible = {uid for uid, unit in UNITS.items() if unit.role not in removed}
    running = {uid for uid in eligible if "image:" + uid in values}
    recorded = {uid for uid in eligible if "image:" + uid in auth["history"]}
    require(stage["revision"] == auth["head"] and stage["operating"] == sorted(running)
            and running == recorded, "uncertain service inventory")
    for uid in running:
        image = "image:" + uid
        last = history_for(auth, image)[-1]
        require(last["value"] == values[image] and
                (last["verified"] or (key == image and last["revision"] == auth["head"])),
                "unconfirmed service history")
    if stage["phase"] == "FULL":
        revision(stage["firstFull"])
        require(running == eligible, "incomplete full deployment")
    else:
        require(stage["phase"] == "STARTING" and stage["firstFull"] is None
                and running < eligible, "invalid startup or downgrade")
    return running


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


def controller_log(auth, uid):
    """Independent, per-Application records, including attempts stopped before Sync."""
    log = auth.get("controllers", {}).get(uid)
    require(isinstance(log, list) and log, "missing controller history")
    revisions = set()
    jobs = {p["job"]["jobUid"] for other, entries in auth["controllers"].items() if other != uid
            for p in entries if p["job"] is not None}
    last = 0
    for item in log:
        sha = revision(item["revision"])
        require(sha not in revisions and uid in targets(item["key"]), "ambiguous controller history")
        revisions.add(sha)
        last = integer(item["observedAt"], last)
        require(last <= auth["issued"], "controller observation after issuance")
        if item["job"] is not None:
            job = item["job"]["jobUid"]
            require(job not in jobs, "reused Flyway Job")
            jobs.add(job)
    return log


def matches_event(item, event):
    return all(item[k] == event[k] for k in ("key", "revision", "evidence"))


def compatible(ready, value):
    schema = ready["currentSchema"]
    require(isinstance(schema, str) and schema.strip() and ready["checkedSchema"] == schema
            and ready["compatibleWith"] == fingerprint(value), "compatibility proof for this version is missing")


def check_job(uid, job, head, digest):
    unit = UNITS[uid]
    require(isinstance(job, dict) and job["target"] == uid and job["namespace"] == unit.namespace
            and job["name"] == unit.name + "-flyway" and job["digest"] == digest
            and job["revision"] == head and job["archived"] is True and job["terminal"] is True
            and isinstance(job.get("jobUid"), str) and job["jobUid"].strip()
            and job["result"] in ("success", "failed", "timeout"), "no Flyway evidence")
    require(job["beforeRollout"] is True, "migration order unclear")


def check_identity(uid, rs, docs, digest, issued):
    unit = UNITS[uid]
    deployment = next(d for d in docs if d["kind"] == "Deployment")
    require(isinstance(rs, dict) and rs["target"] == uid and rs["namespace"] == unit.namespace
            and rs["deployment"] == deployment["metadata"]["name"] == unit.name
            and all(isinstance(rs[k], str) and rs[k].strip() for k in ("uid", "owner"))
            and integer(rs["createdAt"], 1) <= issued and rs["digest"] == digest
            and rs["template"] == fingerprint(deployment["spec"]["template"]), "wrong ReplicaSet identity")
    revision(rs["revision"])


def recovery_evidence(auth, failed, good, values, rendered, verifying=False):
    """Pin the failed observation and the last live controller across recheck and verify."""
    sha = failed["revision"]
    observation = auth["observations"].get(sha)
    string(observation, r"[a-f0-9]{64}", "failed observation")
    evidence, retained = {}, {}
    for uid in targets(failed["key"]):
        if uid not in UNITS or not UNITS[uid].db:
            continue
        log = controller_log(auth, uid)
        if verifying:
            log = log[:-1]
        require(len(log) >= 2 and matches_event(log[-1], failed), "failure not in controller history")
        prior, attempt = log[-2:]
        image = values["image:" + uid]["digest"]
        digest = failed["value"]["digest"] if failed["key"].startswith("image:") else image
        check_job(uid, attempt["job"], sha, digest)
        stopped = attempt["job"]["result"] != "success"
        require(attempt["phase"] == ("PreSync" if stopped else "Rollout")
                and (attempt["replicaSet"] is None) == stopped, "conflicting rollout evidence")
        # A regional base and a service image can both update this Deployment.
        previous_event = good if prior["key"] == good["key"] else history_for(auth, prior["key"])[-1]
        require(previous_event["verified"] and matches_event(prior, previous_event)
                and prior["phase"] in ("Rollout", "Retained"), "unverified controller baseline")
        rs = prior["replicaSet"]
        check_identity(uid, rs, rendered[uid], image, prior["observedAt"])
        require(any(p["phase"] == "Rollout" and p["revision"] == rs["revision"]
                    and p["replicaSet"] == rs for p in log[:-1]), "unknown ReplicaSet creation")
        if stopped:
            retained[uid] = rs
        evidence[uid] = [prior, attempt, auth["prepared"][uid]["currentSchema"]]
    jobs = {number: gate["jobId"] for number, gate in auth["lifecycle"].items()}
    return fingerprint([observation, evidence, jobs]), retained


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
        root = Path(folder).resolve()
        require(ROOT not in root.parents and not any((p / ".git").exists() for p in root.parents),
                "patch replay requires temporary storage outside a checkout")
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
    peak = context(auth, head, units, restore, key)
    operating(auth, values, key)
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
        for uid in units:
            if uid in UNITS and UNITS[uid].db and "image:" + uid in values:
                for source in ("image:" + uid, "base:" + UNITS[uid].key):
                    if source in auth["history"]:
                        require(history_for(auth, source)[-1]["verified"], "unresolved DB release")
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
        if restore and uid in UNITS and UNITS[uid].db:
            restores.add(uid)
            compatible(auth["prepared"][uid], new)
    values[key] = new
    if "central/gateway" in units:
        gateway_routes(auth, values, lab)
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
    if restore and any(uid in UNITS and UNITS[uid].db for uid in units):
        result["failureEvidence"], _ = recovery_evidence(
            auth, history_for(auth, key)[-1], healthy, values, render(actual, lab))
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


def history_smoke(rows, pod_uid, head, values, removed):
    """Bind both probes to this Pod and each tenant's own approved direction."""
    expected, destinations = {}, set()
    for number in TENANTS.values():
        regional = route(number, False)["history"]
        central = route(number, True)["history"]
        destinations.update((regional, central))
        history = values["route:" + number]["history"]
        if history == central:
            expected[number, "RT-GWY-06"] = (410, None)
            expected[number, "RT-GWY-14"] = (200, central)
        else:
            require(history == regional, "unknown history destination")
            expected[number, "RT-GWY-06"] = (200, regional)

    require(isinstance(rows, list) and len(rows) == len(expected), "missing Gateway history evidence")
    actual = {}
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"infra", "podUid", "route", "tenantId", "status", "servedBy"},
                "incomplete history observation")
        require(row["infra"] == head and row["podUid"] == pod_uid, "stale Gateway history evidence")
        request = (row["tenantId"], row["route"])
        require(request in expected and request not in actual, "wrong or duplicate history request")
        status, server = row["status"], row["servedBy"]
        require(integer(status, 100) <= 599 and
                ((server is None and status >= 400) or server in destinations),
                "incomplete history response")
        actual[request] = (status, server)
    for role in removed:
        number = TENANTS[role]
        require(actual[number, "RT-GWY-06"] == (410, None)
                and actual[number, "RT-GWY-14"] == (200, route(number, True)["history"]),
                "retired route not confirmed")
    return actual == expected


def smoke(data, head, values, auth, running, failed_jobs, retained):
    checks = data["smoke"]
    gateway = data["units"].get("central/gateway")
    # Called only after rollout has validated the entire ReplicaSet and terminal evidence.
    stalled = gateway is not None and gateway["replicaSet"]["desired"] == 1
    removed = retired(auth)
    starting = auth["startup"]["phase"] == "STARTING"
    names = {"central/admin-web": "web", **{role + "/rental-regional": role for role in TENANTS}}
    probes = {names.get(uid, uid): uid for uid in running
              if uid != "central/gateway" and (starting or uid in names or uid in retained)}
    required = set(probes)
    job_evidence = {name for name, uid in probes.items() if uid in failed_jobs}
    central_image = data["key"] == "image:central/gateway" and any(
        values["route:" + number]["history"] == route(number, True)["history"] for number in TENANTS.values())
    needs_history = data["key"].startswith("route:") or central_image
    if stalled:
        require(not removed and not central_image, "cannot confirm central routes without both Gateways")
        reason = checks.get("gatewayUnavailable")
        require(reason == dict(reason="first-pod-not-ready", infra=head,
                               replicaSetUid=gateway["replicaSet"]["uid"], podUid=gateway["pods"][0]["uid"]),
                "missing evidence for unavailable Gateway probes")
        required.add("gatewayUnavailable")
    elif "central/gateway" in running:
        required.update(("gateway-1", "gateway-2"))
    require(isinstance(checks, dict) and (set(checks) | job_evidence) == required, "incomplete smoke observations")
    ids = set()
    ok = not stalled
    for name in set(checks) - {"gatewayUnavailable"}:
        result = checks[name]
        require(result["infra"] == head and isinstance(result["podUid"], str) and result["podUid"].strip()
                and type(result["ok"]) is bool, "unknown response provenance")
        if name in job_evidence:
            # An old Pod may still answer after PreSync failed. It cannot prove a rollout.
            continue
        if name in probes and probes[name] in data["units"]:
            pods = data["units"][probes[name]]["pods"]
            require(result["podUid"] in {p["uid"] for p in pods},
                    "wrong startup Pod" if starting else "wrong service Pod")
        if name.startswith("gateway-"):
            ids.add(result["podUid"])
            require(result["tenantMismatch"] == 403 and result["stripCount"] == 1
                    and result["deviceInternal"] is True, "Gateway contract unknown")
            if needs_history:
                ok &= history_smoke(result.get("history"), result["podUid"], head, values, removed)
        ok &= result["ok"]
    if "central/gateway" in running and not stalled:
        require(len(ids) == 2, "both Gateways must answer")
        if gateway is not None:
            require(ids == {p["uid"] for p in gateway["pods"]}, "wrong Gateway samples")
    return ok


def rollout(uid, observed, values, restores, head, retained=None):
    u = UNITS[uid]
    expected = values["image:" + uid]
    require(observed["revision"] == head and observed["target"] == uid
            and observed["mode"] == "full" and observed["terminal"] is True
            and observed.get("query") == "complete",
            "incorrect revision, selective sync or rollout still running")
    valid = {"sync": ("Synced", "OutOfSync"), "health": ("Healthy", "Degraded")}
    for key, allowed in valid.items():
        require(observed[key] in allowed, "unknown " + key)
    good = observed["sync"] == "Synced" and observed["health"] == "Healthy"
    migration = observed["migration"]
    if u.db and uid not in restores:
        check_job(uid, migration, head, expected["digest"])
        if migration["result"] != "success":
            require(set(observed) == {"revision", "target", "mode", "terminal", "query", "sync",
                                      "health", "migration", "rollout", "replicaSet", "pods"}
                    and observed["rollout"] == "not-started" and observed["replicaSet"] is None
                    and observed["pods"] == [], "incomplete or conflicting PreSync stop")
            return False
    else:
        require(migration is None, "unexpected migration")
    require(observed["rollout"] in ("success", "failed", "timeout"), "unknown rollout")
    good &= observed["rollout"] == "success"
    rs = observed["replicaSet"]
    require(isinstance(rs, dict), "missing ReplicaSet")
    desired_count = integer(rs["desired"], 1)
    origin = head
    if retained is not None:
        require(u.db and uid in restores and all(rs[k] == v for k, v in retained.items()),
                "changed retained ReplicaSet")
        origin = retained["revision"]
    require(isinstance(rs["uid"], str) and rs["uid"].strip() and rs["revision"] == origin
            and desired_count in (1, 2), "unknown ReplicaSet")
    pods = observed["pods"]
    require(isinstance(pods, list) and len(pods) == desired_count
            and len({p["uid"] for p in pods}) == len(pods), "bad Pod sample")
    for p in pods:
        string(p["imageID"], DIGEST, "runtime image")
        require(all(isinstance(p[k], str) and p[k].strip() for k in ("uid", "node", "role"))
                and type(p["ready"]) is bool and type(p["responding"]) is bool, "incomplete Pod evidence")
        require(p["owner"] == rs["uid"], "Pod outside new ReplicaSet")
    ready = integer(rs["ready"])
    require(ready == sum(p["ready"] for p in pods), "inconsistent Ready count")

    # With two old pods and maxSurge=1 the second new pod may never be created.
    # One pod can only prove this terminal failure, never success.
    if desired_count == 1:
        pod = pods[0]
        require(observed["rollout"] == "timeout" and observed["health"] == "Degraded"
                and ready == 0 and not pod["responding"] and pod["role"] == u.role
                and pod["imageID"] == expected["digest"], "unconfirmed first Pod timeout")
        return False
    return good and ready == 2 and all(
        p["role"] == u.role and p["responding"] and p["imageID"] == expected["digest"] for p in pods)


def check_controller(auth, uid, entry, observed, docs, digest, issued, retained):
    log = controller_log(auth, uid)
    current = log[-1]
    require(matches_event(current, entry) and current["observedAt"] == issued
            and current["job"] == observed["migration"],
            "unconfirmed Flyway attempt")
    rs = observed["replicaSet"]
    if rs is None:
        require(current["phase"] == "PreSync" and current["replicaSet"] is None,
                "new rollout not ruled out")
        return
    identity = {k: v for k, v in rs.items() if k not in ("ready", "desired")}
    check_identity(uid, identity, docs, digest, issued)
    require(observed["deploymentUid"] == identity["owner"] and current["replicaSet"] == identity
            and current["phase"] == ("Retained" if retained else "Rollout"), "untrusted ReplicaSet")
    if not retained:
        require(all(p["replicaSet"] is None or p["replicaSet"]["uid"] != rs["uid"] for p in log[:-1]),
                "reused ReplicaSet outside PreSync recovery")


def judge(main, candidate, auth, data, lab=False, verify=False):
    key, head = data["key"], revision(data["infra"])
    values, restores = decode(main, lab)
    rendered = render(main, lab)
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
    context(auth, head, units, verify, key)
    running = operating(auth, values, key)
    if "central/gateway" in units:
        gateway_routes(auth, values, lab)
    require(set(data["units"]) == set(units), "incomplete observations")
    retained = {}
    if verify and any(uid in UNITS and UNITS[uid].db for uid in units):
        stamp, retained = recovery_evidence(auth, failed, good, values, rendered, verifying=True)
        require(entry.get("failureEvidence") == stamp, "changed recovery evidence")
    ok = True
    failed_jobs = set()
    for uid in units:
        if uid in UNITS:
            approved(auth, "image:" + uid, values["image:" + uid], lab)
            observed = data["units"][uid]
            if verify and UNITS[uid].db:
                require(uid in restores, "recovery did not suppress Flyway")
                compatible(auth["prepared"][uid], values[key])
            ok &= rollout(uid, observed, values, restores, head, retained.get(uid))
            if UNITS[uid].db:
                check_controller(auth, uid, entry, observed, rendered[uid], values["image:" + uid]["digest"],
                                 data["issued"], uid in retained)
            # Only a validated, terminal PreSync failure can replace this unit's probe.
            job = observed["migration"]
            if job is not None and job["result"] in ("failed", "timeout"):
                failed_jobs.add(uid)
        else:
            require(lab and data["units"][uid]["observed"] == values[key], "model evidence missing")
    ok &= smoke(data, head, values, auth, running, failed_jobs, retained)
    if ok:
        require(entry["result"] == "healthy" and entry["verified"] is True, "unconfirmed result")
        return {"status": "verified", "infra": head, "key": key}, None
    require(not verify, "recovery failed, manual intervention required")
    request = {"key": key, "head": head, "current": values[key], "lease": data["lease"]}
    recovery = propose(main, candidate, auth, request, lab, restore=True)
    return {"status": "failed", "rollback": recovery[0]["id"]}, recovery
