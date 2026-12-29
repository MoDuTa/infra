"""Synthetic inputs for temp directories only. Never loaded by the production authority adapter."""

import copy
import time

from gateway import CENTRAL_OUTCOME, GATEWAY, recovery_not_found
from tenant_handover import simulation_handover

from catalog import MODEL_KEYS, REGIONAL, TENANTS, UNITS, require
from ledger import (attempt_key, check_binding, check_open_failures, constraints, identity, observation,
                    resolution, runtime)
from manifests import decode, desired, render
from policy import ACCOUNT, REGION, approved, fingerprint, fresh, installation_services, route, subscriber
from release import (SERVICE_PROBES, check_controller, first_success, history_for, installation_evidence, judge, operating,
                     require_destinations, rollout, targets)

RENTAL = "image:seoul/rental-regional"


def mock_image(target, version):
    module = target.split("/")[1]
    repo = ("ai-backend" if target.startswith("ai/") else
            "admin-web" if module == "admin-web" else "backend")
    sha = fingerprint([repo, version])[:40]
    return dict(repository="MoDuTa/" + repo, ref="refs/heads/main", protected=True, result="success",
                target=module, run=version, platform="linux/amd64", sha=sha,
                digest="sha256:" + fingerprint([module, sha]),
                uri=f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/moduta/demo/test-{module}",
                requested=[module], published=[module])


def options(key):
    kind, target = key.split(":")
    if kind == "image":
        return [mock_image(target, i) for i in (1, 2)]
    if kind == "route":
        return [route(target, v) for v in (False, True)]
    if kind == "model":
        return [dict(version=v, path=f"s3://simulation-invalid/{target}/{v}/") for v in ("a", "b")]
    return [90, 105]


def record(key, value, head, seq, healthy, action):
    return dict(seq=seq, deploymentId=fingerprint([key, head, value]), attempt=1, revision=head, key=key, value=value, source="infra/main",
                verified=healthy, result="healthy" if healthy else "failed", action=action,
                evidence=fingerprint([key, head, value]))


def replica(uid, docs, head, digest, now):
    deployment = next(doc for doc in docs if doc["kind"] == "Deployment")
    return dict(uid=fingerprint([head, uid])[:12], revision=head, createdAt=now,
                owner="deployment-" + fingerprint(uid)[:12], target=uid, digest=digest,
                deployment=deployment["metadata"]["name"], namespace=deployment["metadata"]["namespace"],
                template=fingerprint(deployment["spec"]["template"]))


def job(uid, head, digest, result):
    unit = UNITS[uid]
    return dict(target=uid, name=unit.name + "-flyway", namespace=unit.namespace, terminal=True,
                result=result, jobUid="job-" + fingerprint([uid, head])[:12], revision=head,
                digest=digest, beforeRollout=True, archived=True)


def controller(event, phase, migration, rs, observed_at, status, pods, numbers):
    return dict(deploymentId=event["deploymentId"], attempt=event["attempt"],
                key=event["key"], revision=event["revision"], evidence=event["evidence"],
                observedAt=observed_at, phase=phase, job=copy.deepcopy(migration), replicaSet=copy.deepcopy(rs),
                status=copy.deepcopy(status), podUids=pods, subscription=numbers)


def seed_controllers(auth, files):
    """An existing installation with a single independently observed inventory snapshot."""
    auth["controllers"] = {}
    if not auth["startup"]["operating"]:
        return
    lab = auth["environment"] == "simulation"
    rendered = render(files, lab)
    values = decode(files, lab)[0]
    for uid in auth["startup"]["operating"]:
        event = auth["history"]["image:" + uid][-1]
        event["installationPin"] = auth["installationPin"]
        head, digest = event["revision"], event["value"]["digest"]
        rs = replica(uid, rendered[uid], head, digest, auth["issued"])
        migration = job(uid, head, digest, "success") if UNITS[uid].db else None
        status = dict(generation=1, observedGeneration=1, rolloutRevision=1, failedReplicaSet=None)
        pods = [rs["uid"] + str(i) for i in range(2)]
        auth["controllers"][uid] = [controller(event, "Rollout", migration, rs, auth["issued"],
                                               status, pods, values.get("subscription:" + uid))]
        if uid == GATEWAY:
            version = next(o for o in rendered[uid] if o["kind"] == "ConfigMap")["metadata"]["name"]
            auth["controllers"][uid][0].update(configVersion=version, serving=pods,
                                                     mountedVersions=dict.fromkeys(pods, version))
    auth["firstFullKey"] = auth["head"]
    auth["observations"][auth["head"]] = fingerprint(auth["controllers"])
    if auth["startup"]["phase"] == "FULL":
        auth["installationEvidence"] = installation_evidence(auth)
    if lab and auth["startup"]["phase"] == "FULL":
        pods = auth["controllers"]["central/gateway"][0]["podUids"]
        rows = {pod: history_samples(values, auth["head"], pod, None) for pod in pods}
        _configuration_records(auth, values, rendered, rows)


def _configuration_records(auth, values, rendered, gateways):
    """Construct the issuer's configuration receipts from archived controller observations."""
    require(auth["environment"] == "simulation", "offline issuer only")
    roster = installation_services(auth)
    records = {}
    for key in ["route:" + n for n in TENANTS.values()] + ["base:" + k for k in REGIONAL]:
        require(key not in auth["history"] and key not in auth["configurationProofs"],
                "duplicate configuration baseline")
        value = values[key]
        approved(auth, key, value, True)
        event = record(key, value, auth["startup"]["firstFull"], 1, True, "baseline")
        units = {}
        for uid in sorted(set(targets(key)) & roster):
            event_image, first = first_success(auth, uid)
            sha = first["revision"]
            template = next(d for d in rendered[uid] if d["kind"] == "Deployment")["spec"]["template"]
            source = dict(revision=sha, applied=identity(event_image), controller=fingerprint(first),
                          observation=observation(auth, event_image),
                          template=fingerprint(template))
            if key.startswith("route:"):
                source["probes"] = copy.deepcopy(gateways)
            else:
                source["grace"] = template["spec"]["terminationGracePeriodSeconds"]
            units[uid] = source
        event["origin"] = dict(key=key, value=value, revision=event["revision"], units=units,
                               installationPin=auth["installationPin"],
                               firstFullKey=auth["firstFullKey"],
                               firstFullObservation=auth["observations"][auth["firstFullKey"]],
                               issued=auth["issued"], expires=auth["expires"])
        records[key] = [event]
    auth["history"].update(records)
    auth["configurationProofs"].update({k: fingerprint(v[0]["origin"]) for k, v in records.items()})
    for key in records:
        history_for(auth, key)


def issue_baselines(files, auth, reports):
    """Offline issuer rehearsal only. Explicitly certify the first complete installation once."""
    roster = installation_services(auth)
    require(auth["environment"] == "simulation" and auth["tree"] == fingerprint(files)
            and auth["startup"]["phase"] == "FULL"
            and set(reports) == roster, "incomplete first installation")
    revisions = {report["infra"] for report in reports.values()}
    completed = auth["startup"]["firstFull"]
    require(len(revisions) == len(roster) and completed in revisions
            and set(auth["controllers"]) == roster, "ambiguous installation history")
    check_open_failures(auth)
    issued = copy.deepcopy(auth)
    values, restores = decode(files, True)
    rendered = render(files, True)
    require(not restores and operating(issued, values, None) == roster, "not the original installation")
    for uid, report in reports.items():
        key = "image:" + uid
        events = history_for(issued, key)
        first, control = first_success(issued, uid)
        sha = first["revision"]
        require(first == events[-1] and control == issued["controllers"][uid][-1]
                and set(report["units"]) == {uid} and report["key"] == key
                and report["infra"] == sha and report["value"] == values[key]
                and report["deploymentId"] == first["deploymentId"] and report["attempt"] == first["attempt"]
                and observation(issued, first) == fingerprint(report), "missing initial observation")
        if sha == completed:
            require(issued["firstFullKey"] == attempt_key(first)
                    and (sha == issued["head"] or (first["attempt"] > 1 and "renewal" in first
                                                  and first["renewal"]["pin"]["head"] == issued["head"])),
                    "wrong final commissioning attempt")
            check_binding(files, issued, first, [uid])
        fresh(report)
        require(all(probe["infra"] == sha and probe["ok"] is True for probe in report["smoke"].values()),
                "unhealthy initial smoke")
        approved(issued, key, values[key], True)
        observed = report["units"][uid]
        require(rollout(uid, observed, values, restores, sha), "unhealthy initial rollout")
        check_controller(issued, uid, first, observed, rendered[uid], values[key]["digest"],
                         report["issued"])
    results = reports["central/gateway"]["smoke"]
    gateways = {}
    for name in ("gateway-1", "gateway-2"):
        probe = results[name]
        require(probe["stripCount"] == 1 and probe["tenantMismatch"] == 403 and probe["deviceInternal"] is True,
                "unverified initial routes")
        gateways[probe["podUid"]] = probe["history"]
    _configuration_records(issued, values, rendered, gateways)
    issued["installationEvidence"] = installation_evidence(issued)
    return issued


def route_approval(number, verification="WITH_HISTORY", verify_round=1, end_applied_no=5,
                   deployment_evidence_id=None, times=None):
    proof = simulation_handover(number, verification, end_applied_no, verify_round, deployment_evidence_id)
    checked = "2026-12-28T13:59:59+09:00"
    if times:
        proof["handover"]["verifiedAt"], proof["handover"]["switchedAt"], checked = times
    return dict(tenantId=number, verificationType=verification, verifyRound=verify_round,
                endAppliedNo=end_applied_no, deploymentEvidenceId=deployment_evidence_id, proof=proof,
                checkedAt=checked, cleanupCompleted=True,
                reconciled=True, recoveryAllowed=verification != "NEVER_DEPLOYED")


def state(key=RENTAL, initial=False, *, never=None):
    now = int(time.time())
    head = fingerprint("simulated-infra-revision-a")[:40]
    keys = [f"image:{uid}" for uid in [*UNITS, "ai/average", "ai/models"]]
    keys += ["route:" + x for x in TENANTS.values()]
    keys += ["model:" + x for x in MODEL_KEYS] + ["base:" + x for x in REGIONAL]
    values, bindings, published, models = {}, {}, {}, []
    for k in keys:
        a, b = options(k)
        values[k] = a
        binding = {"values": [fingerprint(a), fingerprint(b)]}
        if k.startswith("route:"):
            binding.update(tenantId=k[6:])
            binding["values"].append(fingerprint("REMOVED"))
        if k.startswith("image:"):
            binding.update(key=a["uri"].split("/")[-1], repository=a["repository"],
                           module=a["target"], destination=k.split(":")[1].split("/")[0])
            for item in (a, b):
                stamp = {field: item[field] for field in ("run", "sha", "digest", "uri")}
                published[fingerprint(item)] = dict(stamp, available=True, immutable=True,
                                                    issued=now, expires=now + 3600)
        if k.startswith("image:") and subscriber(k[6:]):
            numbers = list(TENANTS.values())
            binding["subscription"] = dict(target=k[6:], tenants=numbers, issued=now, expires=now + 3600)
            values["subscription:" + k[6:]] = list(numbers)
        if k.startswith("model:"):
            models.extend(binding["values"])
        bindings[k] = binding
    require(not initial or key in {"image:" + uid for uid in UNITS}, "start with a service image")
    initial_routes = {k: route(k, False) for k in TENANTS.values()}
    if never:
        # This alternate initial roster never had regional workloads or a Gateway.
        role = next(r for r, n in TENANTS.items() if n == never)
        initial_routes[never] = "BLOCKED"
        values = {k: v for k, v in values.items() if not k.startswith(("image:" + role + "/", "route:"))
                  and k != "image:" + GATEWAY}
        for k in list(values):
            if k.startswith("subscription:"):
                values[k] = [n for n in values[k] if n != never]
                bindings["image:" + k[13:]]["subscription"]["tenants"] = list(values[k])
    files = desired({} if initial else values)
    prepared = {}
    for uid, unit in UNITS.items():
        prepared[uid] = dict(namespace=unit.namespace, role=unit.role, serviceAccount=unit.name + "-app",
                             registeredDisabled=True, runtime=True, network=True, capacity=True,
                             secretsVerified=True, service=True, routesConfirmed=True,
                             startup=["namespace-label", "Service", "Ingress", "TargetGroupBinding"],
                             appUser=unit.schema + "_app", owner=unit.schema + "_flyway",
                             flywaySA=unit.name + "-flyway", flywaySecret=unit.name + "-flyway",
                             directRDS=True, separated=True, archiveEvidence=True, pendingJobs=[],
                             backwardCompatible=True, skipOldMigration=True, currentSchema="db-v2",
                             checkedSchema="db-v2", compatibleWith=fingerprint(values.get("image:" + uid)))
    auth = dict(environment="simulation", tenants=TENANTS, region=REGION, account=ACCOUNT,
                issued=now, expires=now + 3600, head=head, tree=fingerprint(files), approved=bindings,
                publications=published, availableModels=models, prepared=prepared, observations={},
                bootstrap=True, singleWriter=True, serializedThroughMerge=True, mainProtected=True, inProgress=[],
                restrictedBootstrap=True, fullSyncOnly=True, accessReviewed=True, consumed=[],
                db=dict(steadyPods=50, terminating=2, surge=1, jobConnections=2, management=10,
                        pool=5, limit=300, measured=True, parallel=2),
                lifecycle={t: dict(tenantId=t, jobId="A", currentJobId="A", revision=head,
                                   state="ACTIVE", stops=[], teardowns=[], inFlight=[])
                           for t in TENANTS.values()},
                initialBases={k: 90 for k in REGIONAL}, configurationProofs={},
                initialRoutes=initial_routes,
                routeApprovals={n: route_approval(n) for n in TENANTS.values()},
                startup=dict(phase="STARTING" if initial else "FULL", revision=head,
                             firstFull=None if initial else head, operating=[] if initial else sorted(UNITS)),
                history={} if initial else {k: [record(k, v, head, 1, True, "deploy")] for k, v in values.items()
                                             if k.startswith(("image:", "model:"))})
    if never:
        auth["routeApprovals"][never] = route_approval(
            never, "NEVER_DEPLOYED", None, deployment_evidence_id="deployment-" + never)
    auth["installation"] = dict(
        services=sorted(uid for uid, unit in UNITS.items() if not never or TENANTS.get(unit.role) != never),
        verificationTypes={n: grant["verificationType"] for n, grant in auth["routeApprovals"].items()})
    auth["installationPin"] = fingerprint(auth["installation"])
    if never and not initial:
        auth["startup"].update(phase="STARTING", firstFull=None,
                               operating=sorted(uid for uid in UNITS if "image:" + uid in values))
    seed_controllers(auth, files)
    req = dict(head=head, key=key, lease=fingerprint(auth["lifecycle"]),
               current=None if initial or never else values[key], next=options(key)[1])
    return files, auth, req


def history_samples(values, head, pod_uid, failed_tenant, approvals=None):
    # The client probes the central endpoint independently of the regional response.
    def response(number, endpoint, status, server):
        return dict(tenantId=number, route=endpoint, podUid=pod_uid, infra=head,
                    status=status, servedBy=server)

    require_destinations(values, {key[6:] for key in values if key.startswith("image:")})
    rows = []
    for number in TENANTS.values():
        regional = f"http://rental.region-{number}:8080"
        record = approvals.get(number) if approvals else None
        if values["route:" + number] != "ACTIVE":
            failed = number == failed_tenant
            rows.append(response(number, "RT-GWY-06", 200 if failed else 410, regional if failed else None))
            status, code = CENTRAL_OUTCOME[record["verificationType"] if record else "WITH_HISTORY"]
            rows.append(response(number, "RT-GWY-14", status, "http://rental.central:8080"))
            if code:
                rows[-1].update(code=code, processed=True)
        elif record and recovery_not_found(record):
            rows.append(response(number, "RT-GWY-06", 404, regional))
            rows[-1].update(code="RNT_RIDE_NOT_FOUND", processed=True)
        elif number == failed_tenant:
            rows.append(response(number, "RT-GWY-06", 410, None))
        else:
            rows.append(response(number, "RT-GWY-06", 200, regional))
    if approvals and any("allWithdrawn" in record for record in approvals.values()):
        for row in rows:
            if row["route"] == "RT-GWY-06" and row["servedBy"] is not None:
                row.update(requestId=fingerprint([head, pod_uid, row["tenantId"]]),
                           processed=True, tenantDataMixed=False)
    return rows


def sample(files, key, head, failure, stage, removed, stall, presync, controllers, lab, restoring,
           fresh_rs, attempt, resume=False, approvals=None, second_stall=False, retain_gateway=False):
    values, restores = decode(files, lab)
    rendered = render(files, lab)
    require(not retain_gateway or (restoring and targets(key) == [GATEWAY] and not fresh_rs),
            "retention requires a Gateway rollback")
    require(not presync or (not failure and not stall and all(
        uid in targets(key) and UNITS[uid].db and uid not in restores and result in ("failed", "timeout")
        for uid, result in presync.items())), "invalid PreSync scenario")
    require(not stall or (not failure and len(targets(key)) == 1 and targets(key)[0] in UNITS),
            "stall requires one workload")
    require(not resume or (attempt > 1 and key.startswith("image:") and key[6:] in UNITS
                           and not restoring and not fresh_rs and not presync), "invalid resume scenario")
    now = int(time.time())
    checks = set()
    if stage["phase"] == "FULL":
        checks.update({"web", "seoul", "daejeon"} - removed)
    else:
        checks.update(SERVICE_PROBES.get(uid, uid) for uid in stage["operating"] if uid != "central/gateway")
    smoke = {name: dict(infra=head, podUid=name + "-uid", ok=True) for name in checks}
    if "image:central/gateway" in values:
        require_destinations(values, stage["operating"])
        for index, name in enumerate(("gateway-1", "gateway-2")):
            live = controllers[GATEWAY][-1]["podUids"][index] if GATEWAY not in targets(key) else None
            smoke[name] = dict(infra=head, podUid=live, ok=True, tenantMismatch=403,
                               stripCount=1, deviceInternal=True)
            if removed:
                smoke[name]["history"] = history_samples(values, head, smoke[name]["podUid"], None, approvals)
    data = dict(infra=head, issued=now, expires=now + 3600, key=key, value=values[key],
                units={}, smoke=smoke)
    for uid in targets(key):
        if uid not in UNITS:
            data["units"][uid] = {"observed": values[key]}
            if failure:
                smoke["seoul"]["ok"] = False
            continue
        unit = UNITS[uid]
        digest = values["image:" + uid]["digest"]
        name = SERVICE_PROBES.get(uid, uid)
        migration = None
        if unit.db and uid not in restores:
            migration = job(uid, head, digest, presync.get(uid, "success"))
        if attempt > 1 and migration:
            migration["jobUid"] = "job-" + fingerprint([uid, head, attempt])[:12]
        if uid in presync:
            smoke.pop(name, None)
            data["units"][uid] = dict(revision=head, target=uid, mode="full", terminal=True,
                                      query="complete", sync="OutOfSync", health="Healthy",
                                      rollout="not-started", pods=[], migration=migration, replicaSet=None)
            continue
        identity_rs = replica(uid, rendered[uid], head, digest, now)
        log = controllers.get(uid, [])
        stopped = restoring and log[-1]["phase"] == "PreSync"
        last = next((p for p in reversed(log) if p["replicaSet"] is not None), None)
        if attempt > 1:
            identity_rs["uid"] = fingerprint([uid, head, attempt])[:12]
        generation = last["status"]["generation"] + 1 if last else 1
        number = last["status"]["rolloutRevision"] + 1 if last else 1
        drain = None
        reactivating = False
        if resume:
            require(log and log[-1]["replicaSet"] is not None, "previous attempt has no ReplicaSet")
            identity_rs = copy.deepcopy(log[-1]["replicaSet"])
            generation = log[-1]["status"]["generation"]
            number = log[-1]["status"]["rolloutRevision"]
            if uid != "central/gateway":
                smoke[name] = dict(infra=head, ok=True)
                checks.add(name)
        elif not restoring and uid not in fresh_rs and attempt == 1:
            for old in reversed(log):
                rs = old["replicaSet"]
                if old["phase"] == "Rollout" and rs["template"] == identity_rs["template"]:
                    identity_rs, reactivating = rs, True
                    if uid != "central/gateway":
                        checks.add(name)
                        smoke[name] = dict(infra=head, ok=True)
                    break
        if restoring:
            prior = log[-2]["replicaSet"]
            if uid not in fresh_rs and identity_rs["template"] == prior["template"]:
                identity_rs = prior
                if stopped:
                    generation -= 1
                    number -= 1
                if uid != "central/gateway":
                    checks.add(name)
                    smoke[name] = dict(infra=head, ok=True)
            if not stopped:
                failed = log[-1]["replicaSet"]
                drain = dict(query="complete", infra=head, uid=failed["uid"], owner=failed["owner"],
                             desired=0, replicas=0, ready=0, pods=[], serving=[])
        status = dict(generation=generation, observedGeneration=generation,
                      rolloutRevision=number, failedReplicaSet=drain)
        rs = identity_rs["uid"]
        prefix = fingerprint([head, rs])[:12] if reactivating or (restoring and uid == GATEWAY) else rs
        pods = [dict(uid=prefix + str(i), owner=rs, node="worker-" + unit.role,
                     role=unit.role, ready=True, responding=True, imageID=digest) for i in range(2)]
        if name in checks:
            smoke[name]["podUid"] = pods[0]["uid"]
        if uid == "central/gateway":
            if retain_gateway:
                previous = log[-1]["serving"]
                survivor, = set(previous) & set(log[-2]["podUids"])
                pods[previous.index(survivor)]["uid"] = survivor
            central = any(values["route:" + number] != "ACTIVE"
                          for number in TENANTS.values())
            for index, pod in enumerate(pods, 1):
                pod["configVersion"] = next(o for o in rendered[uid] if o["kind"] == "ConfigMap")["metadata"]["name"]
                result = smoke["gateway-" + str(index)]
                result["podUid"] = pod["uid"]
                if key.startswith("route:") or central or not log or restoring or attempt > 1:
                    failed = key.split(":")[1] if failure and index == 2 else None
                    result["history"] = history_samples(values, head, pod["uid"], failed, approvals)
        if failure and not key.startswith("route:"):
            pods[1]["imageID"] = "sha256:" + fingerprint("bad-image")
        if stall:
            pods = pods[:1]
            pods[0].update(ready=False, responding=False)
            if name in smoke:
                smoke[name]["ok"] = False
            if uid == "central/gateway":
                del smoke["gateway-1"], smoke["gateway-2"]
                smoke["gatewayUnavailable"] = dict(reason="first-pod-not-ready", infra=head,
                                                   replicaSetUid=rs, podUid=pods[0]["uid"])
        if second_stall:
            require(uid == GATEWAY and log and not (failure or stall or restoring), "invalid second stall")
            pods[1].update(ready=False, responding=False)
            del smoke["gateway-2"]
            smoke["gatewayUnavailable"] = dict(reason="second-pod-not-ready", infra=head,
                                               replicaSetUid=rs, podUid=pods[1]["uid"])
        timed_out = stall or second_stall
        data["units"][uid] = dict(revision=head, target=uid, mode="full", terminal=True, sync="Synced",
                                  query="complete", health="Degraded" if timed_out else "Healthy",
                                  rollout="timeout" if timed_out else "success", pods=pods, migration=migration,
                                  replicaSet=dict(identity_rs, desired=len(pods), ready=sum(p["ready"] for p in pods)))
        data["units"][uid].update(deploymentUid=identity_rs["owner"], deployment=status)
        if uid == GATEWAY and log and attempt == 1:
            data["units"][uid]["replacement"] = replacement(log[-1], pods)
    return data


def replacement(prior, pods):
    old = prior["serving"]
    serving = old.copy()
    steps = []
    for index, pod in enumerate(pods):
        if pod["uid"] == old[index]:
            continue
        ready = pod["ready"] and pod["responding"]
        before = list(serving)
        if ready:
            serving[index] = pod["uid"]
        steps.append(dict(podUid=pod["uid"], ready=ready, configVersion=pod["configVersion"],
                          servingBefore=before, servingAfter=list(serving)))
    return dict(previous=list(old), previousVersions=prior["mountedVersions"].copy(), steps=steps, serving=serving,
                remaining=[uid for uid in old if uid in serving])


def advance(auth, plan, after, failure, stall=False, presync=None, head=None, fresh_rs=(), resume=False,
            second_stall=False, retain_gateway=False):
    auth = copy.deepcopy(auth)
    number = plan.get("attempt", 1)
    head = head or (plan["head"] if number > 1 else fingerprint([auth["head"], plan["id"]])[:40])
    presync = presync or {}
    auth.update(head=head, tree=fingerprint(after))
    if number > 1:
        # Retry the original applied revision under the current approval fence.
        head = plan["retryOf"][1]
    if number == 1:
        auth["consumed"].append(plan["id"])
    for gate in auth["lifecycle"].values():
        gate.update(revision=auth["head"])
    key = plan["key"]
    events = auth["history"].setdefault(key, [])
    events.append(record(key, plan["next"], head, len(events) + 1, not (failure or stall or presync or second_stall), plan["operation"]))
    event = events[-1]
    event["installationPin"] = auth["installationPin"]
    event.update(deploymentId=plan["id"], attempt=number, lease=fingerprint(auth["lifecycle"]),
                 tree=auth["tree"], runtime=runtime(after), constraints=constraints(auth, targets(key)),
                 delta=plan["delta"], rollbackDelta=plan["rollbackDelta"])
    if "previousGateway" in plan:
        event["previousGateway"] = plan["previousGateway"]
    if key.startswith("route:") and plan["next"] == "ACTIVE":
        record_before_recovery = auth["routeApprovals"][key[6:]].get("allWithdrawn")
        if record_before_recovery:
            event["withdrawalRecovery"] = copy.deepcopy(record_before_recovery)
    if number > 1:
        event.update(retryOf=plan["retryOf"], permission=plan["permission"])
        if "renewal" in plan:
            event["renewal"] = plan["renewal"]
    if plan["operation"] == "restore":
        event.update(fromFailure=plan["failedAttempt"][1], failedAttempt=plan["failedAttempt"],
                     approvedHistory=plan["approvedHistory"])
        if "failureEvidence" in plan:
            events[-1]["failureEvidence"] = plan["failureEvidence"]
    removed = {r for r, t in TENANTS.items() if auth["lifecycle"][t]["state"] == "RETIRED"}
    removed.update(role for role, number in TENANTS.items()
                   if auth["routeApprovals"][number]["verificationType"] == "NEVER_DEPLOYED")
    stage = auth["startup"]
    stage["revision"] = auth["head"]
    if key.startswith("image:") and key[6:] in UNITS and key[6:] not in stage["operating"]:
        stage["operating"] = sorted([*stage["operating"], key[6:]])
    if stage["firstFull"] is None and stage["operating"] == sorted(installation_services(auth)) and event["verified"]:
        auth["firstFullKey"] = attempt_key(event)
        stage.update(phase="FULL", firstFull=head)
    data = sample(after, key, head, failure, stage, removed, stall, presync, auth["controllers"],
                  auth["environment"] == "simulation", plan["operation"] == "restore", fresh_rs, number,
                  resume, auth["routeApprovals"], second_stall, retain_gateway)
    event["observedAt"] = auth["issued"] = data["issued"]
    data.update(lease=event["lease"], deploymentId=event["deploymentId"], attempt=number)
    if resume or retain_gateway:
        # The same Pod may answer again. Collect fresh evidence for this particular attempt.
        probes = [p for name, p in data["smoke"].items() if name != "gatewayUnavailable"]
        for probe in data["units"][GATEWAY if retain_gateway else key[6:]]["pods"] + probes:
            probe["sample"] = [event["deploymentId"], number, data["issued"]]
    values = decode(after, auth["environment"] == "simulation")[0]
    for uid, observed in data["units"].items():
        if uid in UNITS:
            rs = observed["replicaSet"]
            phase = "PreSync"
            if rs is not None:
                phase = "Resumed" if resume else "Rollout"
                if rs["revision"] != head:
                    phase = "Reactivated"
                    if plan["operation"] == "restore":
                        phase = "Retained" if auth["controllers"][uid][-1]["phase"] == "PreSync" else "Reused"
                rs = {k: v for k, v in rs.items() if k not in ("desired", "ready")}
            log = auth["controllers"].setdefault(uid, [])
            log.append(controller(events[-1], phase, observed["migration"], rs, data["issued"],
                                  observed.get("deployment"), [p["uid"] for p in observed["pods"]],
                                  values.get("subscription:" + uid)))
            if uid == GATEWAY:
                served = observed.get("replacement", {}).get("serving", log[-1]["podUids"])
                version = observed["pods"][0]["configVersion"]
                prior = observed.get("replacement", {}).get("previousVersions", {})
                log[-1].update(configVersion=version, serving=served,
                               mountedVersions={p: prior.get(p, version) for p in served})
            if resume or (event["seq"] == number and not event["verified"] and key == "image:" + uid):
                log[-1]["report"] = copy.deepcopy(data)
    slot = attempt_key(event)
    require(slot not in auth["observations"], "attempt already recorded")
    auth["observations"][slot] = fingerprint(data)
    return auth, data


def confirm(files, auth, data):
    """Rehearse the issuer recording a successful separate verify or first retry judgment."""
    failed, current = history_for(auth, data["key"])[-2:]
    restoring = current["action"] == "restore"
    require(auth["environment"] == "simulation" and not failed["verified"]
            and (restoring or current["attempt"] > 1), "no pending simulation")
    require(judge(files, files, auth, data, True, restoring)[0]["status"] == "verified",
            "recovery was not verified")
    issued = copy.deepcopy(auth)
    issued.setdefault("resolutions", {})[attempt_key(failed)] = resolution(auth, failed, current)
    check_open_failures(issued)
    return issued


def confirm_removal(files, auth, data):
    """Simulate the issuer atomically archiving this resolution and its new live inventory."""
    from release import revalidate_removed

    require(auth["environment"] == "simulation", "offline issuer only")
    result = revalidate_removed(files, auth, data, True)
    issued = copy.deepcopy(auth)
    slot = attempt_key(auth["history"][data["key"]][-1])
    issued.setdefault("resolutions", {})[slot] = result["resolution"]
    issued["controllers"][GATEWAY][-1] = copy.deepcopy(data["controller"])
    return issued
