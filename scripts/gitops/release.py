"""Compare final desired objects, prepare a Git patch and evaluate rollout evidence."""

import copy
import difflib
import subprocess
import tempfile
from pathlib import Path

import gateway
from catalog import AI, REGIONAL, ROOT, ROUTES, TENANTS, UNITS, require
from ledger import (attempt_key, check_attempt, check_binding, check_open_failures, check_renewal, failure_pin,
                    deployment_id, identity, observation, removal_resolution, retry_authorized,
                    verified_or_rechecked)
from manifests import changed, decode, desired, materialize, render, resources, route_version
from policy import (REVIEW, approved, canonical, fence, fingerprint, fresh, installation_services, integer, parse,
                    readiness, revision, shape, string, subscriber, subscription, DIGEST)


SERVICE_PROBES = {"central/admin-web": "web", **{role + "/rental-regional": role for role in TENANTS}}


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


def context(auth, head, units, restoring=False, key=None, removing=False):
    fresh(auth)
    observers = set()
    if key and all(uid in UNITS for uid in units):
        # Smoke coverage also depends on the other region. Never exempt a direct target.
        direct = {TENANTS[UNITS[uid].role] for uid in units if UNITS[uid].role in TENANTS}
        if key.startswith("route:") and not removing:
            direct.add(key.split(":")[1])
        observers = set(TENANTS.values()) - direct
    route = None
    if key and key.startswith("route:") and units == [gateway.GATEWAY] and not (restoring or removing):
        route = key[6:]
    fence(auth, head, leased(units, observe_all=bool(observers)), observers, gateway_route=route)
    return readiness(auth, units, restoring)


def retired(auth):
    return {role for role, number in TENANTS.items() if auth["lifecycle"][number]["state"] == "RETIRED"}


def require_destinations(values, running, auth=None):
    for role, number in TENANTS.items():
        central = values["route:" + number] != "ACTIVE"
        target = "central/rental-central" if central else role + "/rental-regional"
        require(target in running and "image:" + target in values, "Gateway Rental destination not ready")
        if auth is not None:
            last = history_for(auth, "image:" + target)[-1]
            prepared = auth["prepared"][target]
            require(last["verified"] and last["value"] == values["image:" + target]
                    and prepared["service"] is True and prepared["runtime"] is True
                    and prepared["network"] is True, "unverified Gateway destination")


def gateway_routes(auth, values, lab, *, changing=None):
    """Check all regions, including routes untouched by this release or rollback."""
    absent = gateway.never_deployed(auth, values)
    for role, number in TENANTS.items():
        key = "route:" + number
        state = values[key]
        approved(auth, key, state, lab)
        if role in retired(auth):
            require(state == "REMOVED" or (key == changing and state == "BLOCKED"), "retired regional route")
        else:
            require(state != "REMOVED", "teardown not complete")
        if role in absent:
            require(state != "ACTIVE", "never deployed region must stay blocked")
        if state != "ACTIVE":
            gateway.clearance(auth, number)
        if key != changing:
            last = auth["history"].get(key, [])
            previous = last[-1]["value"] if last else auth["initialRoutes"][number]
            require(state == previous, "unapproved change to another region")


def history_for(auth, key):
    history = auth["history"].get(key)
    require(isinstance(history, list) and history, "no verified history")
    config = key.startswith(("route:", "base:"))
    for seq, event in enumerate(history, 1):
        sha = revision(event["revision"])
        check_attempt(auth, history, seq - 1)
        require(integer(event["seq"], 1) == seq and event["key"] == key and
                event["source"] == "infra/main" and event["action"] in (("baseline",) if config and seq == 1 else ("deploy", "restore"))
                and event["result"] in ("healthy", "failed"), "ambiguous deployment history")
        require(event["verified"] is (event["result"] == "healthy") and
                event["evidence"] == fingerprint([key, sha, event["value"]]), "invalid history evidence")
        if key.startswith("route:"):
            shape(key, event["value"], False)
            gateway.require_transition(history[seq-2]["value"] if seq > 1 else None, event["value"])
    if config:
        check_baseline(auth, key, history[0])
    return history


def first_success(auth, uid):
    events = history_for(auth, "image:" + uid)
    first = next((e for e in events if e["verified"]), None)
    require(first is not None and first["action"] == "deploy", "missing first successful deployment")
    log = controller_log(auth, uid)
    for event, item in zip(events[:first["seq"]], log[:first["seq"]], strict=True):
        require(matches_event(item, event), "ambiguous commissioning attempt")
    prefix = log[:first["seq"]]
    control = prefix[-1]
    if control["phase"] == "Resumed":
        check_resumed(auth, uid, first, prefix)
    else:
        require(control["phase"] == "Rollout", "unverified initial workload")
        if first["attempt"] > 1:
            require(creation(auth, uid, prefix, control["replicaSet"]) == control,
                    "retry did not create the claimed ReplicaSet")
    return first, control


def installation_evidence(auth):
    """Bind every first successful report, including images without a configuration baseline."""
    receipts = {}
    for uid in installation_services(auth):
        first, control = first_success(auth, uid)
        require(first.get("installationPin") == auth["installationPin"], "changed initial approval")
        receipts[uid] = [fingerprint(first), observation(auth, first), fingerprint(control)]
    return fingerprint([auth["installationPin"], auth["firstFullKey"], receipts])


def check_installation(auth):
    required = {"route:" + n for n in TENANTS.values()} | {"base:" + k for k in REGIONAL}
    require(required == auth["configurationProofs"].keys(), "no verified history for initial configuration")
    for key in sorted(required):
        history_for(auth, key)
    require(auth.get("installationEvidence") == installation_evidence(auth),
            "missing or changed initial workload")


def check_baseline(auth, key, event):
    """A configuration was observed with the image rollout, never as a second rollout."""
    proof = event.get("origin")
    require(isinstance(proof, dict) and event["action"] == "baseline" and event["verified"]
            and proof.get("installationPin") == auth["installationPin"]
            and proof["key"] == key and proof["revision"] == event["revision"] == auth["startup"]["firstFull"]
            and proof["firstFullKey"] == auth["firstFullKey"]
            and proof["firstFullObservation"] == auth["observations"].get(proof["firstFullKey"])
            and auth["configurationProofs"].get(key) == fingerprint(proof), "missing configuration origin")
    fresh(proof)
    string(proof["firstFullObservation"], r"[0-9a-f]{64}", "unverified first full deployment")
    kind, name = key.split(":")
    original = auth["initialRoutes" if kind == "route" else "initialBases"][name]
    expected = set(targets(key)) & installation_services(auth)
    require(proof["value"] == event["value"] == original and expected and set(proof["units"]) == expected,
            "wrong configuration baseline")
    for uid, source in proof["units"].items():
        first, control = first_success(auth, uid)
        sha = first["revision"]
        require(first["verified"] and first["action"] == "deploy" and matches_event(control, first)
                and control["observedAt"] <= proof["issued"]
                and source["applied"] == identity(first)
                and source["revision"] == sha and source["controller"] == fingerprint(control)
                and source["observation"] == auth["observations"].get(attempt_key(first))
                and source["template"] == control["replicaSet"]["template"]
                and control["replicaSet"]["digest"] == first["value"]["digest"],
                "unverified initial workload")
        string(source["observation"], r"[0-9a-f]{64}", "initial observation")
        if kind == "route":
            values = {"route:" + number: value for number, value in auth["initialRoutes"].items()}
            approvals = {n: dict(verificationType=t) for n, t in auth["installation"]["verificationTypes"].items()}
            require(set(source["probes"]) == set(control["podUids"]) and len(source["probes"]) == 2,
                    "missing original Gateway")
            for pod, rows in source["probes"].items():
                require(history_smoke(rows, pod, sha, values, set(), approvals), "unverified initial Gateway route")
        else:
            check_job(uid, control["job"], sha, first["value"]["digest"])
            require(source["grace"] == original and control["job"]["result"] == "success",
                    "wrong initial regional base")


def operating(auth, values, key):
    """Match the independently issued phase and roster to releases and controller history."""
    stage = auth.get("startup")
    require(isinstance(stage, dict) and set(stage) == {"phase", "revision", "operating", "firstFull"},
            "missing or ambiguous startup approval")
    removed = retired(auth)
    absent = gateway.never_deployed(auth, values)
    roster = installation_services(auth)
    types = auth["installation"]["verificationTypes"]
    require(absent == {role for role, n in TENANTS.items() if types[n] == "NEVER_DEPLOYED"},
            "non-deployment differs from approved installation")
    if not auth["configurationProofs"]:
        require(all(auth["routeApprovals"][n]["verificationType"] == t for n, t in types.items()),
                "changed initial verification type")
    eligible = {uid for uid in roster if UNITS[uid].role not in removed}
    running = {uid for uid in eligible if "image:" + uid in values}
    recorded = {uid for uid in eligible if "image:" + uid in auth["history"]}
    require(stage["revision"] == auth["head"] and stage["operating"] == sorted(running)
            and running == recorded, "uncertain service inventory")
    for uid in running:
        image = "image:" + uid
        last = history_for(auth, image)[-1]
        require(last["value"] == values[image] and
                (last["verified"] or key == image),
                "unconfirmed service history")
    if stage["phase"] == "FULL":
        revision(stage["firstFull"])
        require(running == eligible, "incomplete full deployment")
    else:
        require(stage["phase"] == "STARTING" and stage["firstFull"] is None
                and (running < eligible or (key and key.startswith("image:")
                                            and not any(e["verified"] for e in auth["history"][key]))),
                "invalid startup or downgrade")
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
        sha = attempt_key(item)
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
    return all(item[k] == event[k] for k in ("key", "revision", "evidence", "deploymentId", "attempt"))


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


def check_identity(uid, rs, docs, digest, issued, previous_subscription=None):
    unit = UNITS[uid]
    deployment = next(d for d in docs if d["kind"] == "Deployment")
    template = deployment["spec"]["template"]
    if previous_subscription is not None:
        # Reconstruct just the old subscriber list without mutating cached Kustomize output.
        template = copy.deepcopy(template)
        env = template["spec"]["containers"][0]["env"]
        tenants, = [v for v in env if v["name"] == "MODUTA_TENANTS"]
        tenants["value"] = ",".join(previous_subscription)
    require(isinstance(rs, dict) and rs["target"] == uid and rs["namespace"] == unit.namespace
            and rs["deployment"] == deployment["metadata"]["name"] == unit.name
            and all(isinstance(rs[k], str) and rs[k].strip() for k in ("uid", "owner"))
            and integer(rs["createdAt"], 1) <= issued and rs["digest"] == digest
            and rs["template"] == fingerprint(template), "wrong ReplicaSet identity")
    revision(rs["revision"])


def creation(auth, uid, log, rs):
    matches = [item for item in log if item["phase"] == "Rollout" and item["replicaSet"]
               and item["replicaSet"]["uid"] == rs["uid"]]
    require(len(matches) == 1 and matches[0]["replicaSet"] == rs and matches[0]["revision"] == rs["revision"],
            "unknown ReplicaSet creation")
    source = matches[0]
    events = history_for(auth, source["key"])
    require(any(matches_event(source, e) for e in events)
            and rs["createdAt"] <= source["observedAt"], "unknown ReplicaSet creation")
    observation(auth, source)
    return source


def check_retry_report(auth, uid, event, item):
    """Reconcile archived evidence at observation time, not against a later approval HEAD."""
    report = item.get("report")
    require(isinstance(report, dict) and fingerprint(report) == observation(auth, event)
            and all(report[k] == event[k] for k in ("key", "value", "lease"))
            and [report["deploymentId"], report["infra"], integer(report["attempt"], 1)] == identity(event)
            and event["observedAt"] == item["observedAt"] == integer(report["issued"]) < integer(report["expires"])
            and set(report["units"]) == {uid}, "unconfirmed retry observation")
    observed = report["units"][uid]
    rs = item["replicaSet"]
    status = item["status"]
    require(rs == {k: v for k, v in observed["replicaSet"].items() if k not in ("ready", "desired")}
            and rs["owner"] == observed["deploymentUid"] and rs["revision"] == event["revision"]
            and canonical(status) == canonical(observed["deployment"]) and status["failedReplicaSet"] is None
            and integer(status["observedGeneration"], 1) == integer(status["generation"], 1)
            and sorted(item["podUids"]) == sorted(p["uid"] for p in observed["pods"])
            and item["job"] == observed["migration"], "retry controller differs from observation")
    healthy = rollout(uid, observed, {event["key"]: event["value"]}, set(), event["revision"])
    if item["phase"] == "Resumed":
        sample = [event["deploymentId"], event["attempt"], item["observedAt"]]
        checks = report["smoke"]
        probes = [p for k, p in checks.items() if k != "gatewayUnavailable"]
        require(all(canonical(p.get("sample")) == canonical(sample) for p in observed["pods"] + probes),
                "stale retry response")
        if event["verified"]:
            names = ("gateway-1", "gateway-2") if uid == "central/gateway" else (SERVICE_PROBES.get(uid, uid),)
            require(healthy and all(p.get("ok") is True and p["infra"] == event["revision"] for p in checks.values())
                    and all(name in checks and checks[name]["podUid"] in item["podUids"] for name in names)
                    and len({checks[name]["podUid"] for name in names}) == len(names),
                    "unhealthy resumed workload")


def check_resumed(auth, uid, entry, log):
    """Accept only a continuous chain from one creation through adjacent failed startup attempts."""
    key = "image:" + uid
    events = history_for(auth, key)[:entry["seq"]]
    require(entry["key"] == key and entry["action"] == "deploy" and entry == events[-1]
            and len(events) == len(log) == entry["attempt"] > 1, "not an initial deployment retry")
    rs = log[-1]["replicaSet"]
    require(all(matches_event(item, event) for item, event in zip(log, events, strict=True))
            and log[-2]["phase"] in ("Rollout", "Resumed") and log[-2]["replicaSet"] == rs,
            "not the immediately preceding ReplicaSet")
    source = creation(auth, uid, log, rs)
    start = source["attempt"] - 1
    require(start < len(log) - 1 and log[start] == source, "missing original startup rollout")
    for index in range(start, len(log)):
        item, event = log[index], events[index]
        require(item["replicaSet"] == rs and item["subscription"] == source["subscription"]
                and item["phase"] == ("Rollout" if index == start else "Resumed"),
                "not the immediately preceding ReplicaSet")
        check_retry_report(auth, uid, event, item)
        if index == start:
            continue
        before, now = log[index - 1], item["status"]
        require(events[index - 1]["result"] == "failed"
                and before["observedAt"] <= event["permission"]["issued"]
                and now["generation"] >= before["status"]["generation"]
                and integer(now["rolloutRevision"], 1) == integer(before["status"]["rolloutRevision"], 1),
                "invalid resumed rollout")


def reactivated(auth, uid, event):
    log = controller_log(auth, uid)
    current = log[-1]
    if current["phase"] != "Reactivated":
        return None
    rs = current["replicaSet"]
    require(event["action"] == "deploy" and len(log) >= 3 and rs["revision"] != event["revision"]
            and log[-2]["replicaSet"] is not None and log[-2]["replicaSet"]["uid"] != rs["uid"],
            "unproven forward reactivation")
    creation(auth, uid, log[:-1], rs)
    # A reactivated RS may scale back up, but stale Pod samples cannot certify a new attempt.
    retired_pods = {pod for old in log[:-1] if old["replicaSet"] == rs for pod in old["podUids"]}
    require(retired_pods.isdisjoint(current["podUids"]), "old reactivation Pod sample")
    return rs


def recovery_evidence(auth, failed, good, values, rendered, verifying=False):
    """Bind each affected Deployment to its own last healthy image or configuration change."""
    sha = failed["revision"]
    failed_report = observation(auth, failed)
    evidence, reused = {}, {}
    for uid in targets(failed["key"]):
        if uid not in UNITS:
            continue
        log = controller_log(auth, uid)
        if verifying:
            log = log[:-1]
        require(len(log) >= 2 and matches_event(log[-1], failed), "failure not in controller history")
        prior, attempt = log[-2:]
        image = values["image:" + uid]
        digest = failed["value"]["digest"] if failed["key"].startswith("image:") else image["digest"]
        schema = None
        if UNITS[uid].db:
            check_job(uid, attempt["job"], sha, digest)
            schema = auth["prepared"][uid]["currentSchema"]
        else:
            require(attempt["job"] is None, "unexpected migration")
        stopped = attempt["job"] is not None and attempt["job"]["result"] != "success"
        require(attempt["phase"] in (("PreSync",) if stopped else ("Rollout", "Reactivated"))
                and (attempt["replicaSet"] is None) == stopped, "conflicting rollout evidence")
        previous_event = good if prior["key"] == good["key"] else history_for(auth, prior["key"])[-1]
        require(verified_or_rechecked(auth, previous_event) and matches_event(prior, previous_event),
                "unverified controller baseline")
        if prior["phase"] == "Resumed":
            check_resumed(auth, uid, previous_event, log[:-1])
        else:
            require(prior["phase"] in ("Rollout", "Retained", "Reused", "Reactivated"),
                    "unverified controller baseline")
        rs = prior["replicaSet"]
        creation(auth, uid, log[:-1], rs)
        if not stopped:
            other = attempt["replicaSet"]
            if attempt["phase"] == "Reactivated":
                creation(auth, uid, log[:-1], other)
            else:
                require(other["revision"] == sha, "wrong failed rollout")
            require(other["uid"] != rs["uid"]
                    and other["owner"] == rs["owner"] and other["target"] == uid
                    and other["digest"] == digest, "unrelated failed ReplicaSet")

        # After retirement a prior image must be restored with today's approved subscription.
        # Its earlier template is then ineligible for reuse, even after a PreSync stop.
        numbers = values.get("subscription:" + uid)
        if subscriber(uid):
            shape("subscription:" + uid, prior["subscription"], False)
            require(attempt["subscription"] == numbers, "changed subscription since failure")
        changed_subscription = subscriber(uid) and prior["subscription"] != numbers
        check_identity(uid, rs, rendered[uid], image["digest"], prior["observedAt"],
                       prior["subscription"] if changed_subscription else None)
        if verifying:
            current = auth["controllers"][uid][-1]
            if current["phase"] != "Rollout":
                require(not changed_subscription and current["phase"] == ("Retained" if stopped else "Reused"),
                        "unapproved ReplicaSet reuse")
                reused[uid] = rs
        evidence[uid] = [prior, attempt, fingerprint(image), schema, numbers]
    jobs = {number: gate["jobId"] for number, gate in auth["lifecycle"].items()}
    return fingerprint([identity(failed), failed_report, evidence, jobs]), reused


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


def rollback_delta(before, after, key, lab):
    """Compute the reviewed recovery tree from Git, not from a caller's proposed inverse."""
    prior, skipped = decode(before, lab)
    if key not in prior:
        return None
    values, _ = decode(after, lab)
    if key.startswith("route:") and values[key] == "REMOVED":
        return None
    for uid in targets(key):
        if uid in UNITS and UNITS[uid].db:
            skipped.add(uid)
        if subscriber(uid):
            prior["subscription:" + uid] = values["subscription:" + uid]
    inverse = desired(prior, skipped, parse(before[REVIEW]))
    return fingerprint({k: [after[k], inverse[k]] for k in changed(after, inverse)})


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
    removing = key.startswith("route:") and request.get("next") == "REMOVED"
    peak = context(auth, head, units, restore, key, removing)
    if "image:central/gateway" in values:
        gateway_routes(auth, values, lab, changing=key if removing else None)
        if "central/gateway" in units and not restore:
            previous_pair = controller_log(auth, "central/gateway")[-1]
            gateway.current_pair(previous_pair, route_version(main[ROUTES]))
    running = operating(auth, values, key)
    check_open_failures(auth, key if restore else None)
    if old is not None:
        if restore:
            require(auth["startup"]["phase"] == "FULL", "no previous release during initial startup")
        else:
            require(auth["startup"]["phase"] == "FULL", "version change during initial startup")
        check_installation(auth)
    if key.startswith("image:") and units[0] in UNITS and old is None:
        require(units[0] in installation_services(auth), "service outside approved installation")
        require(auth["prepared"][units[0]]["registeredDisabled"] is True, "register disabled first")
    if key == "image:central/gateway" and old is None:
        for tenant in TENANTS.values():
            addr = auth["initialRoutes"][tenant]
            approved(auth, "route:" + tenant, addr, lab)
            values["route:" + tenant] = addr
    if old is not None:
        approved(auth, key, old, lab)
    baseline = None
    if key.startswith(("route:", "base:")):
        records = history_for(auth, key)
        require(records[-1]["value"] == old and (restore or records[-1]["verified"]),
                "unverified configuration before promotion")
        baseline = fingerprint(records[0])
    if restore:
        failed = history_for(auth, key)[-1]
        check_binding(main, auth, failed, units)
        healthy = previous(auth, failed["revision"], key, old, lab)
        new = healthy["value"]
    else:
        for uid in units:
            if uid in UNITS and UNITS[uid].db and "image:" + uid in values:
                for source in ("image:" + uid, "base:" + UNITS[uid].key):
                    if source in auth["history"]:
                        require(auth["history"][source][-1]["verified"] is True, "unresolved DB release")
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
    if key.startswith("route:"):
        gateway.transition(auth, key.split(":")[1], old, new)
    values[key] = new
    for uid in units:
        if subscriber(uid):
            values["subscription:" + uid] = subscription(auth, uid)
        if restore and uid in UNITS and UNITS[uid].db:
            restores.add(uid)
            compatible(auth["prepared"][uid], values["image:" + uid])
    if "central/gateway" in units:
        gateway_routes(auth, values, lab, changing=key)
        require_destinations(values, running, auth)
    for uid in units:
        if uid in UNITS:
            approved(auth, "image:" + uid, values["image:" + uid], lab)
    after = desired(values, restores, parse(main[REVIEW]))
    patch = git_patch(main, after)
    actual = applied(candidate, patch)
    require(actual == after, "patch did not reconstruct the expected tree")
    impact(main, actual, key, lab)
    operation = "restore" if restore else "deploy"
    deploy_id = deployment_id(head, key, operation, old, new)
    require(deploy_id not in auth["consumed"], "duplicate request")
    result = dict(id=deploy_id, operation=operation, key=key, head=head, current=old, next=new,
                  installationPin=auth["installationPin"],
                  approvedHistory=healthy["revision"] if restore else None, units=units,
                  files=changed(main, actual), changes=fingerprint(actual), peak=peak,
                  lease=fingerprint(auth["lifecycle"]), environment=auth["environment"])
    if "central/gateway" in units:
        result["routeApproval"] = fingerprint(auth["routeApprovals"])
        if old is not None:
            result["previousGateway"] = fingerprint(controller_log(auth, gateway.GATEWAY)[-1])
    if baseline:
        result["baseline"] = baseline
    result["delta"] = fingerprint({k: [main[k], actual[k]] for k in result["files"]})
    if key.startswith("route:") and new != "REMOVED" and auth["lifecycle"][key[6:]]["teardowns"]:
        delta = auth["waitingApprovals"][key[6:]]["pin"]["delta"]
        require(delta is None or delta == result["delta"], "wrong waiting recovery delta")
    if restore:
        result["failedAttempt"] = identity(failed)
        require(failed["rollbackDelta"] == result["delta"], "recovery delta changed since deployment")
    if restore and any(uid in UNITS for uid in units):
        result["failureEvidence"], _ = recovery_evidence(
            auth, history_for(auth, key)[-1], healthy, values, render(actual, lab))
    # Let the reviewer authorize an exact inverse in advance, without claiming it is safe to run.
    # A rollback still needs a fresh, verified failure and compatibility/history proofs.
    result["rollbackDelta"] = None if restore else rollback_delta(main, actual, key, lab)
    return result, patch, actual


def replay(main, candidate, auth, plan, patch, lab):
    restore = plan["operation"] == "restore"
    req = {k: plan[k] for k in ("key", "head", "current", "lease")}
    if not restore:
        req["next"] = plan["next"]
    fresh_plan, generated, after = propose(main, candidate, auth, req, lab, restore)
    require(canonical(plan) == canonical(fresh_plan) and generated == patch, "stale or modified patch")
    return after


def history_smoke(rows, pod_uid, head, values, removed, approvals=None):
    """Check both paths independently. A 404/409 is not proof of a central forward."""
    expected, destinations = {}, {gateway.CENTRAL}
    regions = {number: values["route:" + number] for number in TENANTS.values()}
    for number, state in regions.items():
        regional = f"http://rental.region-{number}:8080"
        destinations.add(regional)
        record = approvals.get(number) if approvals else None
        kind = record["verificationType"] if record else "WITH_HISTORY"
        local, target = gateway.destination(regions, number, "RT-GWY-06")
        if state == "ACTIVE":
            missing = record and gateway.recovery_not_found(record)
            expected[number, "RT-GWY-06"] = (404 if missing else 200, target)
        else:
            expected[number, "RT-GWY-06"] = (local, target)
            expected[number, "RT-GWY-14"] = (gateway.CENTRAL_OUTCOME[kind][0], gateway.CENTRAL)

    require(isinstance(rows, list) and len(rows) == len(expected), "missing Gateway history evidence")
    actual = {}
    for row in rows:
        fields = {"infra", "podUid", "route", "tenantId", "status", "servedBy"}
        require(isinstance(row, dict) and fields <= set(row), "incomplete history observation")
        require(row["infra"] == head and row["podUid"] == pod_uid, "stale Gateway history evidence")
        request = (row["tenantId"], row["route"])
        require(request in expected and request not in actual, "wrong or duplicate history request")
        status, server = row["status"], row["servedBy"]
        require(integer(status, 100) <= 599 and
                ((server is None and status >= 400) or server in destinations),
                "incomplete history response")
        desired, service = expected[request]
        if (approvals and any("allWithdrawn" in record for record in approvals.values())
                and request[1] == "RT-GWY-06" and service is not None):
            fields.update(("requestId", "processed", "tenantDataMixed"))
            require(isinstance(row.get("requestId"), str) and row["requestId"].strip()
                    and row.get("processed") is True and row.get("tenantDataMixed") is False,
                    "regional recovery processing or isolation unconfirmed")
        if desired in (404, 409):
            fields.update(("code", "processed"))
            code = "RNT_RIDE_NOT_FOUND" if desired == 404 else "RNT_DETAIL_NOT_SWITCHED"
            require(server == service and row.get("code") == code and row.get("processed") is True,
                    "missing upstream Rental evidence")
        require(set(row) == fields, "unexpected history observation")
        actual[request] = (status, server)
    for role in removed:
        number = TENANTS[role]
        require(actual[number, "RT-GWY-06"] == (410, None)
                and actual[number, "RT-GWY-14"] == expected[number, "RT-GWY-14"],
                "retired route not confirmed")
    return actual == expected


def smoke(data, head, values, auth, running, failed_jobs, retained):
    checks = data["smoke"]
    gateway = data["units"].get("central/gateway")
    # Called only after rollout has validated the entire ReplicaSet and terminal evidence.
    stalled = gateway is not None and gateway["replicaSet"]["desired"] == 1
    second = gateway is not None and not stalled and gateway["rollout"] == "timeout"
    if second:
        first, blocked = gateway["pods"]
        require(gateway["health"] == "Degraded" and first["ready"] and first["responding"]
                and not blocked["ready"] and not blocked["responding"]
                and checks.get("gatewayUnavailable") == dict(reason="second-pod-not-ready", infra=head,
                                                            replicaSetUid=gateway["replicaSet"]["uid"],
                                                            podUid=blocked["uid"]),
                "unconfirmed second Pod timeout")
    removed = retired(auth) | {role for role, n in TENANTS.items()
                               if auth["installation"]["verificationTypes"][n] == "NEVER_DEPLOYED"}
    starting = auth["startup"]["phase"] == "STARTING"
    if "central/gateway" in running:
        require_destinations(values, running, auth if gateway is not None else None)
    probes = {SERVICE_PROBES.get(uid, uid): uid for uid in running if uid != "central/gateway"
              and (starting or uid in SERVICE_PROBES or uid in retained)}
    required = set(probes)
    job_evidence = {name for name, uid in probes.items() if uid in failed_jobs}
    central_image = data["key"] == "image:central/gateway" and any(
        values["route:" + number] != "ACTIVE" for number in TENANTS.values())
    needs_history = (data["key"].startswith("route:") or central_image or bool(removed)
                     or (gateway is not None and auth["history"][data["key"]][-1]["action"] == "restore")
                     or (gateway is not None and data["key"] == "image:central/gateway"
                         and not any(e["verified"] for e in auth["history"][data["key"]][:-1])))
    if stalled:
        require(not removed and not central_image, "cannot confirm central routes without both Gateways")
        reason = checks.get("gatewayUnavailable")
        require(reason == dict(reason="first-pod-not-ready", infra=head,
                               replicaSetUid=gateway["replicaSet"]["uid"], podUid=gateway["pods"][0]["uid"]),
                "missing evidence for unavailable Gateway probes")
        required.add("gatewayUnavailable")
    elif second:
        require(not removed and not central_image, "cannot confirm central routes without both Gateways")
        required.update(("gateway-1", "gatewayUnavailable"))
    elif "central/gateway" in running:
        required.update(("gateway-1", "gateway-2"))
    require(isinstance(checks, dict) and (set(checks) | job_evidence) == required, "incomplete smoke observations")
    ids = set()
    ok = not (stalled or second)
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
            if len(pods) == 1:
                require(result["ok"] is False and pods[0]["responding"] is False,
                        "contradictory first Pod response")
        if name.startswith("gateway-"):
            ids.add(result["podUid"])
            require(result["tenantMismatch"] == 403 and result["stripCount"] == 1
                    and result["deviceInternal"] is True, "Gateway contract unknown")
            if needs_history:
                ok &= history_smoke(result.get("history"), result["podUid"], head, values, removed,
                                    auth["routeApprovals"])
        ok &= result["ok"]
    if second:
        require(ids == {first["uid"]}, "wrong surviving Gateway probe")
    elif "central/gateway" in running and not stalled:
        require(len(ids) == 2, "both Gateways must answer")
        if gateway is not None:
            require(ids == {p["uid"] for p in gateway["pods"]}, "wrong Gateway samples")
        else:
            require(ids == set(controller_log(auth, "central/gateway")[-1]["podUids"]),
                    "wrong existing Gateway samples")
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
        require(all(rs[k] == v for k, v in retained.items()), "unknown ReplicaSet for recovery")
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


def check_controller(auth, uid, entry, observed, docs, digest, issued, reused=False):
    """Return the validated phase so a resumed service still requires a live probe at first FULL."""
    log = controller_log(auth, uid)
    current = log[-1]
    require(matches_event(current, entry) and current["observedAt"] == issued
            and current["job"] == observed["migration"], "unconfirmed controller attempt")
    require(sorted(current["podUids"]) == sorted(p["uid"] for p in observed["pods"]),
            "controller Pod mismatch")
    if subscriber(uid):
        require(current["subscription"] == subscription(auth, uid), "controller subscription mismatch")
    rs = observed["replicaSet"]
    if rs is None:
        require(current["phase"] == "PreSync" and current["replicaSet"] is None
                and current["status"] is None, "new rollout not ruled out")
        return "PreSync"
    identity = {k: v for k, v in rs.items() if k not in ("ready", "desired")}
    check_identity(uid, identity, docs, digest, issued)
    require(observed["deploymentUid"] == identity["owner"] and current["replicaSet"] == identity,
            "untrusted ReplicaSet")
    status = observed["deployment"]
    generation = integer(status["generation"], 1)
    number = integer(status["rolloutRevision"], 1)
    require(integer(status["observedGeneration"], 1) == generation
            and canonical(current["status"]) == canonical(status), "stale Deployment status")
    if uid == "central/gateway":
        config = next(item for item in docs if item["kind"] == "ConfigMap")
        if len(log) > 1 and entry["attempt"] == 1:
            require(entry.get("previousGateway") == fingerprint(log[-2]), "prior Gateway pair changed")
        gateway.check_replacement(log, observed, config["metadata"]["name"])
    if current["phase"] == "Resumed":
        require(not reused and status["failedReplicaSet"] is None, "conflicting reuse evidence")
        check_resumed(auth, uid, entry, log)
        return "Resumed"
    phases = ("Retained", "Reused") if entry["action"] == "restore" else ("Reactivated",)
    require(current["phase"] in (phases if reused else ("Rollout",)), "untrusted ReplicaSet")
    last = next((p for p in reversed(log[:-1]) if p["replicaSet"] is not None), None)
    if last:
        before = last["status"]
        require(identity["owner"] == last["replicaSet"]["owner"], "Deployment owner changed")
        if current["phase"] == "Retained":
            require(generation >= before["generation"] and number == before["rolloutRevision"],
                    "not the retained rollout")
        else:
            require(generation > before["generation"] and number > before["rolloutRevision"],
                    "unobserved rollout")
    if not reused:
        require(all(p["replicaSet"] is None or p["replicaSet"]["uid"] != rs["uid"] for p in log[:-1]),
                "reused ReplicaSet outside approved recovery")
    if entry["action"] == "restore" and log[-2]["phase"] in ("Rollout", "Reactivated"):
        failed = log[-2]
        drain = status["failedReplicaSet"]
        require(isinstance(drain, dict) and drain["query"] == "complete" and drain["infra"] == entry["revision"]
                and drain["uid"] == failed["replicaSet"]["uid"] and drain["owner"] == identity["owner"]
                and all(integer(drain[k]) == 0 for k in ("desired", "replicas", "ready"))
                and drain["pods"] == [] and drain["serving"] == []
                and set(failed["podUids"]).isdisjoint(p["uid"] for p in observed["pods"]),
                "failed ReplicaSet still active or serving")
    else:
        require(status["failedReplicaSet"] is None, "unexpected failed ReplicaSet")
    return current["phase"]


def judge(main, candidate, auth, data, lab=False, verify=False, observe_only=False):
    key, head = data["key"], revision(data["infra"])
    values, restores = decode(main, lab)
    rendered = render(main, lab)
    require(auth["tree"] == fingerprint(main) and main == candidate and data["value"] == values[key],
            "wrong observed tree")
    history = history_for(auth, key)
    entry = history[-1]
    units = targets(key)
    require(data["lease"] == entry["lease"] and data["deploymentId"] == entry["deploymentId"]
            and integer(data["attempt"], 1) == entry["attempt"], "wrong observation job")
    check_binding(main, auth, entry, units)
    if entry["attempt"] > 1:
        require(entry["observedAt"] == data["issued"], "retry observation time changed")
    if verify:
        require(len(history) >= 3, "recovery chain missing")
        failed = history[-2]
        good = previous(auth, failed["revision"], key, failed["value"], lab, verifying=True)
        require(entry["value"] == good["value"] and entry["fromFailure"] == failed["revision"]
                and entry["failedAttempt"] == identity(failed)
                and entry["approvedHistory"] == good["revision"], "recovery provenance mismatch")
    require(entry["revision"] == head and entry["value"] == values[key] and entry["key"] == key
            and entry["source"] == "infra/main" and entry["action"] == ("restore" if verify else "deploy"),
            "observation does not match the deployment record")
    require(observation(auth, entry) == fingerprint(data), "untrusted observation")
    fresh(data)
    approved(auth, key, values[key], lab)
    context(auth, auth["head"], units, verify, key, key.startswith("route:") and entry["value"] == "REMOVED")
    running = operating(auth, values, key)
    if auth["startup"]["phase"] == "FULL":
        if auth["configurationProofs"] or auth["startup"]["firstFull"] != head:
            check_installation(auth)
        else:
            require(key.startswith("image:") and key[6:] in running and entry["verified"]
                    and not any(e["verified"] for e in history[:-1])
                    and running == installation_services(auth) and auth["firstFullKey"] == attempt_key(entry),
                    "not the final startup attempt")
    if "image:central/gateway" in values:
        gateway_routes(auth, values, lab)
        if gateway.GATEWAY not in units:
            gateway.current_pair(controller_log(auth, gateway.GATEWAY)[-1], route_version(main[ROUTES]))
    if key.startswith("route:"):
        gateway.transition(auth, key.split(":")[1], history[-2]["value"], entry["value"])
    require(set(data["units"]) == set(units), "incomplete observations")
    retained = {}
    if verify and any(uid in UNITS for uid in units):
        stamp, retained = recovery_evidence(auth, failed, good, values, rendered, verifying=True)
        require(entry.get("failureEvidence") == stamp, "changed recovery evidence")
    ok = True
    failed_jobs = set()
    for uid in units:
        if uid in UNITS:
            approved(auth, "image:" + uid, values["image:" + uid], lab)
            if subscriber(uid):
                require(subscription(auth, uid) == values["subscription:" + uid], "unapproved subscription")
            observed = data["units"][uid]
            if verify and UNITS[uid].db:
                require(uid in restores, "recovery did not suppress Flyway")
                compatible(auth["prepared"][uid], values["image:" + uid])
            if not verify:
                reused = reactivated(auth, uid, entry)
                if reused:
                    retained[uid] = reused
            ok &= rollout(uid, observed, values, restores, head, retained.get(uid))
            phase = check_controller(auth, uid, entry, observed, rendered[uid], values["image:" + uid]["digest"],
                                     data["issued"], uid in retained)
            if phase == "Resumed":
                retained[uid] = observed["replicaSet"]
            # Only a validated, terminal PreSync failure can replace this unit's probe.
            job = observed["migration"]
            if job is not None and job["result"] in ("failed", "timeout"):
                failed_jobs.add(uid)
        else:
            require(lab and data["units"][uid]["observed"] == values[key], "model evidence missing")
    ok &= smoke(data, head, values, auth, running, failed_jobs, retained)
    if verify and gateway.GATEWAY in retained:
        observed = data["units"][gateway.GATEWAY]
        if observed["rollout"] == "success" and observed["replacement"]["remaining"]:
            require(entry["observedAt"] == data["issued"] >= failed["observedAt"],
                    "wrong retained Gateway observation time")
            gateway.check_samples(observed, data["smoke"], [entry["deploymentId"], entry["attempt"], data["issued"]])
    if ok:
        require(entry["result"] == "healthy" and entry["verified"] is True, "unconfirmed result")
        return {"status": "verified", "infra": head, "key": key}, None
    require(not verify, "recovery failed, manual intervention required")
    require(entry["result"] == "failed" and not entry["verified"], "wrong failure or unconfirmed result")
    if key.startswith("route:") and entry["value"] == "REMOVED":
        return {"status": "failed", "applied": identity(entry), "recovery": "revalidate-removed"}, None
    if observe_only:
        return {"status": "failed", "applied": identity(entry), "recovery": "not prepared"}, None
    request = {"key": key, "head": auth["head"], "current": values[key],
               "lease": fingerprint(auth["lifecycle"])}
    recovery = propose(main, candidate, auth, request, lab, restore=True)
    return {"status": "failed", "rollback": recovery[0]["id"]}, recovery


def manual_retry(main, auth, data, lab=False):
    """Authorize a new observation attempt on an unchanged first release, never a new Git patch."""
    key = data["key"]
    events = history_for(auth, key)
    failure = events[-1]
    require(key.startswith("image:") and key[6:] in UNITS
            and auth["startup"]["phase"] == "STARTING"
            and not any(e["verified"] for e in events), "not an initial failure")
    check_open_failures(auth, key)
    require(judge(main, main, auth, data, lab, observe_only=True)[0]["status"] == "failed",
            "no confirmed failure to retry")
    ticket = auth["manualRetry"]
    fresh(ticket)
    number = failure["attempt"] + 1
    pin = failure_pin(auth, failure)
    retry_authorized(ticket, pin, number)
    plan = dict(id=failure["deploymentId"], head=auth["head"], key=key, attempt=number,
                operation="deploy", next=failure["value"], delta=failure["delta"],
                rollbackDelta=None, retryOf=identity(failure), permission=copy.deepcopy(ticket))
    if failure["revision"] != auth["head"]:
        renewal = auth.get("renewal")
        check_renewal(renewal, pin)
        fresh(renewal)
        plan["renewal"] = copy.deepcopy(renewal)
    return plan


def removal_pin(auth, event):
    """The issuer must approve a new observation of exactly this failed teardown."""
    number = event["key"][6:]
    control = controller_log(auth, gateway.GATEWAY)[-1]
    return dict(failure_pin(auth, event), tenantId=number, jobId=auth["lifecycle"][number]["jobId"],
                history=fingerprint(auth["history"][event["key"]]), controller=fingerprint(control),
                configVersion=control["configVersion"], approvals=fingerprint(auth["routeApprovals"]))


def revalidate_removed(main, auth, data, lab=False):
    """Verify an unchanged tombstone. No deployment, patch, new attempt or authority write."""
    key = data["key"]
    require(key.startswith("route:") and auth["tree"] == fingerprint(main), "wrong removal scope")
    events = history_for(auth, key)
    event, uid = events[-1], gateway.GATEWAY
    slot = attempt_key(event)
    require(event["value"] == "REMOVED" and event["action"] == "deploy" and event["result"] == "failed"
            and event["verified"] is False and event["rollbackDelta"] is None
            and slot not in auth.get("resolutions", {}), "not an unresolved removal")
    receipt = auth.get("removalChecks", {}).get(slot)
    require(isinstance(receipt, dict) and fingerprint(receipt["report"]) == fingerprint(data),
            "untrusted removal observation")
    ticket = receipt["authorization"]
    fresh(ticket)
    fresh(data)
    require(ticket["reviewed"] is True and canonical(ticket["pin"]) == canonical(removal_pin(auth, event))
            and event["observedAt"] < ticket["issued"] <= data["issued"] <= auth["issued"]
            and data["authorization"] == fingerprint(ticket), "unapproved or stale removal recheck")
    head = revision(data["infra"])
    require(head == event["revision"] and data["lease"] == event["lease"]
            and data["deploymentId"] == event["deploymentId"] and integer(data["attempt"], 1) == event["attempt"]
            and data["value"] == "REMOVED" and set(data["units"]) == {uid}, "wrong removal deployment")
    check_binding(main, auth, event, [uid])
    context(auth, auth["head"], [uid], key=key, removing=True)
    values, restores = decode(main, lab)
    require(values[key] == "REMOVED", "removal no longer applied")
    gateway_routes(auth, values, lab)
    gateway.transition(auth, key[6:], events[-2]["value"], values[key])
    running = operating(auth, values, key)
    check_installation(auth)
    image = values["image:" + uid]
    approved(auth, "image:" + uid, image, lab)

    # The same ReplicaSet may have replaced Pods since the failed observation. Only the
    # time and live inventory can change. Never count an old sample as a second response.
    original = controller_log(auth, uid)[-1]
    unit = data["units"][uid]
    live = data["controller"]
    version = route_version(main[ROUTES])
    pods = [p["uid"] for p in unit["pods"]]
    expected = dict(original, observedAt=data["issued"], podUids=pods, serving=pods,
                    mountedVersions=dict.fromkeys(pods, version))
    rs = original["replicaSet"]
    require(matches_event(original, event) and original["observedAt"] == event["observedAt"]
            and canonical(receipt["appliedController"]) == canonical(original)
            and canonical(live) == canonical(expected) and original["configVersion"] == version
            and canonical(unit["deployment"]) == canonical(original["status"])
            and unit["deployment"]["observedGeneration"] == unit["deployment"]["generation"]
            and unit["deploymentUid"] == rs["owner"] and "replacement" not in unit
            and all(p["configVersion"] == version for p in unit["pods"]), "changed removal controller")
    check_identity(uid, rs, render(main, lab)[uid], image["digest"], original["observedAt"])
    gateway.current_pair(live, version)
    gateway.check_samples(unit, data["smoke"], [data["authorization"], data["issued"]])
    for name in ("gateway-1", "gateway-2"):
        require(canonical(data["smoke"][name].get("regionalForwards")) == canonical({key[6:]: 0}),
                "retired regional forwarding not ruled out")
    require(rollout(uid, unit, values, restores, head, rs)
            and smoke(data, head, values, auth, running, set(), {}), "unhealthy removal recheck")
    return dict(status="verified", key=key, applied=identity(event), resolution=removal_resolution(auth, event))
