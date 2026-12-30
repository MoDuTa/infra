"""Local-only resource proposal for WBS 4.3.1.2.2 and 4.3.1.2.5.

Never feeds release approvals. Emit the plan as JSON or review one set of
Kustomize patch entries on stdout. Do not materialize these in a live overlay.
"""
import argparse
import json
from dataclasses import asdict, dataclass

from catalog import ROLES as APP_ROLES, UNITS, dump, require


@dataclass(frozen=True)
class Size:
    cpu: int  # millicores
    mem: int  # MiB
    cpuLimit: int
    memLimit: int

    def validate(self):
        require(all(type(v) is int and v > 0 for v in asdict(self).values())
                and self.cpu <= self.cpuLimit and self.mem <= self.memLimit, "invalid sizing assumption")

    def resources(self):
        self.validate()
        return dict(requests=dict(cpu=f"{self.cpu}m", memory=f"{self.mem}Mi"),
                    limits=dict(cpu=f"{self.cpuLimit}m", memory=f"{self.memLimit}Mi"))


# Starting hypotheses for tests, not measurements. Do not lower values to force a fit.
JVM = Size(100, 384, 500, 768)
PROFILES = {
    "gateway": Size(150, 384, 750, 768),
    "rental-regional": Size(100, 512, 500, 768),
    "admin-web": Size(100, 256, 500, 512),
}
FLYWAY = Size(200, 384, 500, 768)
# The ALB controller already has upstream requests. Others are planning allowances.
ZIPKIN = Size(100, 512, 500, 1024)
PLATFORM = (
    ("aws-load-balancer-controller", 2, Size(100, 200, 200, 500)),
    ("argocd-application-controller", 1, Size(150, 384, 500, 768)),
    ("argocd-applicationset-controller", 1, Size(75, 128, 300, 256)),
    ("argocd-dex-server", 1, Size(50, 96, 200, 256)),
    ("argocd-notifications-controller", 1, Size(50, 96, 200, 256)),
    ("argocd-redis", 1, Size(50, 128, 250, 256)),
    ("argocd-repo-server", 1, Size(150, 384, 750, 1024)),
    ("argocd-server", 1, Size(75, 192, 500, 384)),
    ("prometheus", 1, Size(250, 1024, 750, 2048)),
    ("grafana", 1, Size(100, 256, 500, 512)),
    ("cluster-autoscaler", 1, Size(50, 128, 250, 256)),
    ("vault", 1, Size(100, 256, 500, 512)),
    ("vault-secrets-operator", 1, Size(50, 128, 250, 256)),
    ("zipkin", 1, ZIPKIN),
)
ROLES = (*APP_ROLES, "ai", "platform")
SCENARIOS = {"base": (1, 1, 1, 1, 1), "central-two": (2, 1, 1, 1, 1), "expanded": (2, 2, 2, 2, 2)}


def profile(u):
    return PROFILES.get(u.key, JVM)


def patches(u, restore=False):
    """Review-only additions after the existing regional and image transforms."""
    require(not restore or u.db, "restore requires a DB unit")

    def entry(kind, size, extra=()):
        ops = [dict(op="add", path="/spec/template/spec/containers/0/resources",
                    value=size.resources()), *extra]
        return dict(target=dict(kind=kind), patch=dump(ops))

    spread = dict(maxSkew=1, topologyKey="kubernetes.io/hostname",
                  whenUnsatisfiable="ScheduleAnyway", labelSelector=dict(matchLabels=u.labels))
    path = "/spec/template/spec/topologySpreadConstraints"
    # Gateway already has a zone preference. Append to it rather than replacing it.
    hostname = (dict(op="add", path=path + "/-", value=spread) if u.key == "gateway"
                else dict(op="add", path=path, value=[spread]))
    result = [entry("Deployment", profile(u), [hostname])]
    if u.db and not restore:
        result.append(entry("Job", FLYWAY))
    return result


def check_proposal(u, items, restore=False):
    """Validate the proposed render in addition to manifests.check_unit()."""
    require(not restore or u.db, "restore requires a DB unit")
    expected = ["Deployment", "Job"] if u.db and not restore else ["Deployment"]
    workloads = [d for d in items if d["kind"] in ("Deployment", "Job")]
    require(sorted(d["kind"] for d in workloads) == expected, "wrong capacity inventory")
    for doc in workloads:
        job = doc["kind"] == "Job"
        spec = doc["spec"]
        pod = spec["template"]["spec"]
        require(doc["metadata"]["namespace"] == u.namespace
                and pod["nodeSelector"] == {"moduta.io/role": u.role}
                and not pod.get("tolerations"), "wrong placement")
        size = FLYWAY if job else profile(u)
        require(len(pod["containers"]) == 1 and not pod.get("initContainers")
                and pod["containers"][0].get("resources") == size.resources(), "resource mismatch")
        if job:
            annotations = doc["metadata"].get("annotations", {})
            require("topologySpreadConstraints" not in pod and pod.get("restartPolicy") == "Never"
                    and spec.get("parallelism", 1) == spec.get("completions", 1) == 1
                    and spec.get("backoffLimit") == 0 and spec.get("activeDeadlineSeconds") == 300
                    and annotations.get("argocd.argoproj.io/hook") == "PreSync"
                    and annotations.get("argocd.argoproj.io/hook-delete-policy") == "HookSucceeded",
                    "unexpected migration policy")
            continue
        require(spec["replicas"] == 2 and spec.get("strategy") ==
                dict(type="RollingUpdate", rollingUpdate=dict(maxSurge=1, maxUnavailable=0))
                and spec["selector"] == dict(matchLabels=u.labels)
                and spec["template"]["metadata"]["labels"] == u.labels,
                "rollout assumptions changed")
        keys = ["kubernetes.io/hostname"]
        if u.key == "gateway":
            keys.insert(0, "topology.kubernetes.io/zone")
        require(pod.get("topologySpreadConstraints") == [
            dict(topologyKey=k, whenUnsatisfiable="ScheduleAnyway", maxSkew=1,
                 labelSelector=dict(matchLabels=u.labels)) for k in keys], "unsafe spread")


def group(role):
    # Standard secondary IPv4 estimates only. Count system overhead once per worker.
    small = role == "ai"
    return dict(role=role, type="t3.medium" if small else "t3.large", cpu=2000,
                mem=4096 if small else 8192, pods=17 if small else 35, reserveCpu=400,
                reserveMem=1024 if small else 1536, reservePods=6)


def row(name, role, namespace, kind, count, size, db=False):
    size.validate()
    return dict(name=name, role=role, ns=namespace, count=count, db=db, kind=kind, **asdict(size))


def inventory():
    rows = [row(u.key, u.role, u.namespace, "app", 2, profile(u), u.db) for u in UNITS.values()]
    rows.append(row("ai-inference", "ai", "ai", "ai", 1, Size(500, 2048, 1000, 2560)))
    for name, count, size in PLATFORM:
        ns = "argocd" if name.startswith("argocd-") else "TBD"
        if name in ("aws-load-balancer-controller", "cluster-autoscaler"):
            ns = "kube-system"
        if name in ("zipkin", "prometheus", "grafana"):
            ns = "monitoring"
        rows.append(row(name, "platform", ns, "platform", count, size))
    return rows


def capacity(g, rows, workers):
    """One feasible balanced witness, not a simulation of kube-scheduler."""
    require(type(workers) is int and 1 <= workers <= 2, "worker count outside design")
    selected = [r for r in rows if r["role"] == g["role"]]
    for r in selected:
        require(type(r["count"]) is int and r["count"] > 0, "invalid replica count")
        Size(r["cpu"], r["mem"], r["cpuLimit"], r["memLimit"]).validate()
    require(all(type(g[k]) is int and g[k] >= 0 for k in
                ("cpu", "mem", "pods", "reserveCpu", "reserveMem", "reservePods")), "invalid node capacity")
    assigned = [r for r in selected for _ in range(r["count"])]
    cells = [(r["cpu"], r["mem"], 1) for r in assigned]
    limits = [sum(r[k] for r in assigned) for k in ("cpuLimit", "memLimit")]
    budget = (g["cpu"] - g["reserveCpu"], g["mem"] - g["reserveMem"], g["pods"] - g["reservePods"])
    require(cells and all(x > 0 for x in budget), "missing workload or invalid reserve")
    # Spread replicas in order. Distribute singleton components between the same nodes.

    def total(pods):
        return [sum(p[i] for p in pods) for i in range(3)]

    used = [total(cells[n::workers]) for n in range(workers)]
    free = [[b - demand for b, demand in zip(budget, node)] for node in used]
    out = dict(workers=workers, demand=total(cells), limits=limits, budget=list(budget), used=used, free=free,
               fits=all(min(node) >= 0 for node in free))

    def room(cpu, mem):
        return sum(max(0, min(c // cpu, m // mem, pods)) for c, m, pods in free)

    # PreSync runs separately. Compare +1 surge, +2 overlap and a separate +3 stress case.
    for r in selected:
        if r["kind"] != "app":
            continue
        extra = room(r["cpu"], r["mem"])
        out.setdefault("rollout", {})[r["name"]] = {
            "job": (out["fits"] and room(FLYWAY.cpu, FLYWAY.mem) >= 1) if r["db"] else None,
            "surge": out["fits"] and extra >= 1,
            "overlapTwo": out["fits"] and extra >= 2,
            "stressThree": out["fits"] and extra >= 3,
        }
    return out


def platform_cases(rows):
    """Keep the original inventory intact. Recreate should avoid the two overlap cases."""
    def evaluate(*, copies=1, surge=0, nodes=1):
        counts = {"zipkin": copies, "aws-load-balancer-controller": 2 + surge}
        changed = [dict(r, count=counts.get(r["name"], r["count"])) for r in rows
                   if copies or r["name"] != "zipkin"]
        return capacity(group("platform"), changed, nodes)

    return dict(withoutZipkin=evaluate(copies=0), steady=evaluate(),
                controllerSurge=evaluate(surge=1), zipkinOverlap=evaluate(copies=2),
                simultaneous=evaluate(copies=2, surge=1), twoNodes=evaluate(nodes=2))


OBSERVER = Size(75, 128, 250, 256)
ALERTMANAGER = Size(50, 128, 200, 256)
STATE = Size(50, 128, 200, 256)
# Sensitivity only. Kubelet resource metrics avoid a host-mounted DaemonSet.
NODE_AGENT = Size(50, 64, 100, 128)


def ingestion(targets, series, seconds=30, hours=6):
    require(all(type(n) is int and n > 0 for n in (targets, series, seconds, hours)), "invalid sample budget")
    samples = targets * series * ((hours * 3600 + seconds - 1) // seconds)
    return dict(activeSeries=targets * series, samples=samples, estimatedBlockBytes=samples * 2)


def stream_cases(rows):
    def case(*names, workers=1):
        additions = {"observer": OBSERVER, "alertmanager": ALERTMANAGER, "state": STATE}
        inventory = [*rows]
        for name in names:
            if name == "prometheus":
                inventory.append(next(r for r in rows if r["name"] == name))
            else:
                inventory.append(row(name, "platform", "monitoring", "platform", 1, additions[name]))
        return capacity(group("platform"), inventory, workers)

    pair = ("observer", "alertmanager")
    full = (*pair, "state")
    return dict(core=case(), observer=case("observer"), alerts=case("alertmanager"),
                both=case(*pair), full=case(*full), restart=case(*full, "observer"),
                replace=case(*full, "prometheus"), overlap=case(*full, *full, "state", "prometheus"),
                maximum=case(*full, workers=SCENARIOS["expanded"][ROLES.index("platform")]),
                recover=case(*pair, "observer"))


def monitoring_cases(rows):
    baseline = [r for r in rows if r["name"] not in ("prometheus", "grafana")]
    extra = rows + [row("kube-state-metrics", "platform", "monitoring", "platform", 1, STATE)]

    def surge(*names):
        return capacity(group("platform"), [dict(r, count=r["count"] + (r["name"] in names))
                                            for r in extra], 1)

    def cluster(workers, agents=False):
        result = {}
        for role, count in zip(ROLES, workers, strict=True):
            data = extra.copy()
            if agents:
                data.append(row("node-exporter", role, "monitoring", "daemon", count, NODE_AGENT))
            result[role] = capacity(group(role), data, count)
        return result

    return dict(stream=stream_cases(rows), before=capacity(group("platform"), baseline, 1),
                planned=capacity(group("platform"), rows, 1),
                core=capacity(group("platform"), rows, 1),
                extended=surge(), prometheusOverlap=surge("prometheus"),
                grafanaOverlap=surge("grafana"), zipkinOverlap=surge("zipkin"),
                controllerOverlap=surge("aws-load-balancer-controller"),
                simultaneous=surge("prometheus", "grafana", "kube-state-metrics"),
                extendedClusters={k: cluster(v) for k, v in SCENARIOS.items()},
                hypotheticalAgents={k: cluster(v, True) for k, v in SCENARIOS.items()},
                samples=dict(initial=ingestion(65, 500), growth=ingestion(100, 2000)),
                restartStressFreeMi=surge()["free"][0][1] - sum(
                    r["memLimit"] - r["mem"] for r in extra
                    if r["name"] in ("prometheus", "grafana", "kube-state-metrics")))


def plan():
    require(all(len(counts) == len(ROLES) for counts in SCENARIOS.values()), "incomplete scenario")
    groups = [group(role) for role in ROLES]
    rows = inventory()
    scenarios = {name: {g["role"]: capacity(g, rows, workers) for g, workers in zip(groups, counts)}
                 for name, counts in SCENARIOS.items()}
    return dict(groups=groups, rows=rows, flyway=asdict(FLYWAY), scenarios=scenarios,
                platformCases=platform_cases(rows), monitoring=monitoring_cases(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", choices=sorted(UNITS), help="show proposed patch entries for one unit")
    parser.add_argument("--restore", action="store_true", help="omit the Flyway patch for a DB unit")
    args = parser.parse_args()
    if args.preview:
        unit = UNITS[args.preview]
        if args.restore and not unit.db:
            parser.error("--restore requires a DB unit")
        print(dump({"patches": patches(unit, args.restore)}), end="")
    elif args.restore:
        parser.error("--restore requires --preview")
    else:
        print(json.dumps(plan(), ensure_ascii=False, indent=2))
