"""Synthetic inputs for temp directories only. Never loaded by the production authority adapter."""

import copy
import time

from catalog import MODEL_KEYS, REGIONAL, TENANTS, UNITS
from manifests import decode, desired
from policy import ACCOUNT, REGION, fingerprint, route
from release import targets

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
    return dict(seq=seq, revision=head, key=key, value=value, source="infra/main",
                verified=healthy, result="healthy" if healthy else "failed", action=action,
                evidence=fingerprint([key, head, value]))


def state(key=RENTAL):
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
        if k.startswith("image:"):
            binding.update(key=a["uri"].split("/")[-1], repository=a["repository"],
                           module=a["target"], destination=k.split(":")[1].split("/")[0])
            for item in (a, b):
                stamp = {field: item[field] for field in ("run", "sha", "digest", "uri")}
                published[fingerprint(item)] = dict(stamp, available=True, immutable=True,
                                                    issued=now, expires=now + 3600)
        if k.startswith("model:"):
            models.extend(binding["values"])
        bindings[k] = binding
    files = desired(values)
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
                             checkedSchema="db-v2", compatibleWith=fingerprint(values[key]))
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
                initialRoutes={k: route(k, False) for k in TENANTS.values()},
                history={key: [record(key, values[key], head, 1, True, "deploy")]})
    req = dict(head=head, key=key, lease=fingerprint(auth["lifecycle"]), current=values[key], next=options(key)[1])
    return files, auth, req


def sample(files, key, head, failure):
    values, restores = decode(files, True)
    now = int(time.time())
    smoke = {name: dict(infra=head, podUid=name + "-uid", ok=True)
             for name in ("gateway-1", "gateway-2", "web", "seoul", "daejeon")}
    for name in ("gateway-1", "gateway-2"):
        smoke[name].update(tenantMismatch=403, stripCount=1, deviceInternal=True)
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
        rs = fingerprint([head, uid])[:12]
        pods = [dict(uid=rs + str(i), owner=rs, node="worker-" + unit.role,
                     role=unit.role, ready=True, responding=True, imageID=digest) for i in range(2)]
        if uid == "central/gateway":
            for index, pod in enumerate(pods, 1):
                smoke["gateway-" + str(index)]["podUid"] = pod["uid"]
        if failure:
            pods[1]["imageID"] = "sha256:" + fingerprint("bad-image")
        migration = None
        if unit.db and uid not in restores:
            migration = dict(result="success", jobUid="job-" + rs, revision=head, digest=digest,
                             beforeRollout=True, archived=True)
        data["units"][uid] = dict(revision=head, target=uid, mode="full", terminal=True, sync="Synced",
                                  health="Healthy", rollout="success", pods=pods, migration=migration,
                                  replicaSet=dict(uid=rs, revision=head, desired=2, ready=2))
    return data


def advance(auth, plan, after, failure):
    auth = copy.deepcopy(auth)
    head = fingerprint([auth["head"], plan["id"]])[:40]
    auth.update(head=head, tree=fingerprint(after))
    auth["consumed"].append(plan["id"])
    for gate in auth["lifecycle"].values():
        gate.update(revision=head)
    key = plan["key"]
    events = auth["history"][key]
    events.append(record(key, plan["next"], head, len(events) + 1, not failure, plan["operation"]))
    if plan["operation"] == "restore":
        events[-1].update(fromFailure=plan["head"], approvedHistory=plan["approvedHistory"])
    data = sample(after, key, head, failure)
    data["lease"] = fingerprint(auth["lifecycle"])
    auth["observations"][head] = fingerprint(data)
    return auth, data
