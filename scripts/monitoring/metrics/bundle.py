"""Render only local review artifacts. No API client or cluster credentials."""
import argparse
import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "gitops"))
from catalog import ARGO, AUTO, CLUSTER, KIND, REPO, ROOT, dump, require
from capacity import PLATFORM, STATE
from manifests import documents, schemas, validate_documents
from boards import dashboards
from stream.views import views
from scrapes import BACKENDS, DATASOURCE, PROVIDER, REGIONS, RULES, STATE_METRICS, config

PATH = "kubernetes/metrics"
BASE = ROOT / PATH
APP = "moduta-metrics"
PROM = "prometheus"
GF = "grafana"
KSM = "kube-state-metrics"
IMAGES = {
    PROM: "prom/prometheus:v3.17.0@sha256:a6f2ddb4d32d78318cb4b13444db5bc15121785be19b74599ae1067a9a20761c",
    GF: "grafana/grafana:13.4.1@sha256:5733544633c2af3000acf7cb689848aaa9a87f8562d15e3f27b3f0f1341263a7",
    KSM: "registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.21.0@sha256:f087de8d12aa88c73469aaec9e72371c299bab95ee662144ba7a31ce848b0b47"}
PORTS = {PROM: 9090, GF: 3000, KSM: 8080}
SIZES = {name: size for name, _, size in PLATFORM}
SIZES[KSM] = STATE
OPTIONS = ["--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.path=/prometheus",
           "--storage.tsdb.retention.time=6h", "--storage.tsdb.retention.size=512MB",
           "--storage.tsdb.wal-compression", "--query.max-samples=2000000", "--query.timeout=20s"]
GRAFANA = {"GF_AUTH_ANONYMOUS_ENABLED": "false", "GF_USERS_ALLOW_SIGN_UP": "false",
           "GF_USERS_ALLOW_ORG_CREATE": "false", "GF_USERS_AUTO_ASSIGN_ORG_ROLE": "Viewer",
           "GF_SECURITY_ADMIN_PASSWORD__FILE": "/etc/moduta-auth/password",
           "GF_SECURITY_SECRET_KEY__FILE": "/etc/moduta-auth/key",
           "GF_ANALYTICS_REPORTING_ENABLED": "false", "GF_ANALYTICS_CHECK_FOR_UPDATES": "false",
           "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES": "false", "GF_PLUGINS_PREINSTALL_DISABLED": "true",
           "GF_METRICS_ENABLED": "true"}
# Missing keys block the volume. Also reject empty, malformed or identical values.
GUARD = """for f in /etc/moduta-auth/password /etc/moduta-auth/key; do
  test "$(wc -c < "$f")" -eq 64 && grep -Eq '^[a-f0-9]{64}$' "$f" || exit 1
done
test "$(cat /etc/moduta-auth/password)" != "$(cat /etc/moduta-auth/key)" || exit 1
exec /run.sh"""
LABEL = "app.kubernetes.io/name"
NS = "monitoring"
API = "rbac.authorization.k8s.io"
REV = "__APPROVED_MAIN_SHA__"


def obj(version, kind, name, namespace=NS, **fields):
    meta = dict(name=name)
    if namespace:
        meta["namespace"] = namespace
    return dict(apiVersion=version, kind=kind, metadata=meta, **fields)


def label(app):
    return {LABEL: app}


def peer(ns, labels):
    return dict(namespaceSelector=dict(matchLabels={"kubernetes.io/metadata.name": ns}),
                podSelector=dict(matchLabels=labels))


def policy(app, api_ips, nodes):
    def flow(key, peers, port, dns=False):
        return {key: peers, "ports": [dict(port=port, protocol=p) for p in (["TCP", "UDP"] if dns else ["TCP"])]}

    def allow(name):
        return flow("to", [peer(NS, label(name))], PORTS[name])

    egress = [flow("to", [peer("kube-system", {"k8s-app": "kube-dns"})], 53, True)]
    incoming = GF if app == PROM else PROM
    ingress = [flow("from", [peer(NS, label(incoming))], PORTS[app])]
    if app == GF:
        egress.append(allow(PROM))
    else:
        if app == PROM:
            egress.append(allow(GF))
            if nodes:
                egress.append(allow(KSM))
                egress.append(flow("to", [peer(ns, label(service)) for ns, service in BACKENDS], 8080))
                egress.append(flow("to", [dict(ipBlock=dict(cidr=ip+"/32")) for ip in nodes.values()], 10250))
        if api_ips:
            egress.append(flow("to", [dict(ipBlock=dict(cidr=ip+"/32")) for ip in api_ips], 443))
    return obj("networking.k8s.io/v1", "NetworkPolicy", app,
               spec=dict(podSelector=dict(matchLabels=label(app)), policyTypes=["Ingress", "Egress"],
                         ingress=ingress, egress=egress))


def deployment(app, extended):
    user = 472 if app == GF else 65534
    paths = {PROM: ("/-/ready", "/-/healthy"), GF: ("/api/health", "/api/health"), KSM: ("/readyz", "/livez")}
    def probe(live, interval, retries):
        port = 8081 if app == KSM and not live else PORTS[app]
        return dict(httpGet=dict(path=paths[app][int(live)], port=port), periodSeconds=interval,
                    failureThreshold=retries, timeoutSeconds=3)

    container = dict(name=app, image=IMAGES[app], resources=SIZES[app].resources(),
                     ports=[dict(name="http", containerPort=PORTS[app])],
                     startupProbe=probe(False, 5, 60), readinessProbe=probe(False, 10, 3),
                     livenessProbe=probe(True, 15, 5),
                     securityContext=dict(readOnlyRootFilesystem=True, allowPrivilegeEscalation=False,
                                          capabilities=dict(drop=["ALL"])))
    pod = dict(containers=[container], serviceAccountName=app, automountServiceAccountToken=extended and app != GF,
               enableServiceLinks=False, nodeSelector={"moduta.io/role": "platform"},
               terminationGracePeriodSeconds=60, securityContext=dict(runAsUser=user, runAsGroup=user, fsGroup=user,
               runAsNonRoot=True, seccompProfile=dict(type="RuntimeDefault")))

    def mount(name, path, **volume):
        pod.setdefault("volumes", []).append(dict(name=name, **volume))
        container.setdefault("volumeMounts", []).append(dict(name=name, mountPath=path, readOnly="emptyDir" not in volume))

    if app == GF:
        container["command"] = ["/bin/sh", "-ec", GUARD]
        container["env"] = [dict(name=k, value=v) for k, v in GRAFANA.items()]
        mount("auth", "/etc/moduta-auth", secret=dict(secretName="grafana-runtime", defaultMode=288,
              items=[dict(key=k, path=k) for k in ["password", "key"]]))
        mount("datasources", "/etc/grafana/provisioning/datasources", configMap=dict(name="metrics-source"))
        mount("providers", "/etc/grafana/provisioning/dashboards", configMap=dict(name="metrics-provider"))
        mount("dashboards", "/etc/moduta", configMap=dict(name="metrics-dashboards"))
        mount("data", "/var/lib/grafana", emptyDir=dict(sizeLimit="256Mi"))
        mount("tmp", "/tmp", emptyDir=dict(sizeLimit="32Mi"))
    elif app == PROM:
        container["args"] = OPTIONS
        mount("config", "/etc/prometheus", configMap=dict(name="metrics-config"))
        mount("data", "/prometheus", emptyDir=dict(sizeLimit="2Gi"))
    else:
        container["args"] = ["--resources=pods,deployments,nodes", "--namespaces="+",".join(REGIONS),
                             "--metric-allowlist="+",".join(STATE_METRICS)]
    return obj("apps/v1", "Deployment", app, spec=dict(replicas=1, strategy=dict(type="Recreate"),
               selector=dict(matchLabels=label(app)), template=dict(metadata=dict(labels=label(app)), spec=pod)))


def permissions(nodes):
    """Separate bootstrap. No cluster-scoped permissions in the Argo project."""
    for app in (PROM, KSM):
        subject = dict(kind="ServiceAccount", name=app, namespace=NS)
        def pair(namespace, rules):
            name = APP+"-"+app
            kind = "Role" if namespace else "ClusterRole"
            yield obj(API+"/v1", kind, name, namespace, rules=rules)
            yield obj(API+"/v1", kind+"Binding", name, namespace, subjects=[subject],
                      roleRef=dict(name=name, kind=kind, apiGroup=API))
        for ns in REGIONS:
            if app == PROM and ns == NS:
                continue
            rules = [dict(apiGroups=[""], resources=["pods"], verbs=["list", "watch"])]
            if app == KSM:
                rules.append(dict(apiGroups=["apps"], resources=["deployments"], verbs=["list", "watch"]))
            yield from pair(ns, rules)
        rule = (dict(resources=["nodes/metrics"], resourceNames=sorted(nodes), verbs=["get"]) if app == PROM
                else dict(resources=["nodes"], verbs=["list", "watch"]))
        yield from pair(None, [dict(apiGroups=[""], **rule)])


def review(sha):
    require(sha == REV or (re.fullmatch("[0-9a-f]{40}", sha) and int(sha, 16)), "main SHA required")
    dest = dict(namespace=NS, server=CLUSTER)
    kinds = [("", k) for k in ("ConfigMap", "Service", "ServiceAccount")]
    kinds += [("apps", "Deployment"), ("networking.k8s.io", "NetworkPolicy")]
    project = obj(ARGO, "AppProject", APP, "argocd", spec=dict(sourceRepos=[REPO], destinations=[dest],
                  clusterResourceWhitelist=[], namespaceResourceWhitelist=[dict(group=g, kind=k) for g, k in kinds]))
    app = obj(ARGO, "Application", APP, "argocd", spec=dict(project=APP, destination=dest,
              source=dict(repoURL=REPO, targetRevision=sha, path=PATH+"/runtime"), syncPolicy=dict(automated=AUTO)))
    return project, app


def files(api_ips=(), nodes=None):
    require(bool(nodes) == bool(api_ips), "both API and node targets required")
    if nodes:
        require(isinstance(nodes, dict) and isinstance(api_ips, list) and len(nodes) <= 10 and len(api_ips) <= 6 and
                len(set(nodes.values())) == len(nodes) and not set(api_ips).intersection(nodes.values()), "target count")
        for ip in [*api_ips, *nodes.values()]:
            require(type(ip) is str and str(ipaddress.IPv4Address(ip)) == ip, "invalid address")
            require(any(ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(net)
                        for net in ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12")), "private IPv4 required")
        require(all(re.fullmatch("[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]", n) for n in nodes), "node name")
    result = {**dashboards(), **views()}
    groups = {"metrics-dashboards": sorted(result), "metrics-source": ["datasource.yml"],
              "metrics-provider": ["provider.yml"], "metrics-config": ["prometheus.yml", "rules.yml"]}
    result.update({"datasource.yml": dump(DATASOURCE), "provider.yml": dump(PROVIDER),
                   "prometheus.yml": dump(config(nodes)), "rules.yml": dump(RULES)})
    resources = []
    for app in ([PROM, GF, KSM] if nodes else [PROM, GF]):
        name = app+".yaml"
        resources.append(name)
        net = policy(app, api_ips, nodes)
        net["metadata"]["annotations"] = {"argocd.argoproj.io/sync-wave": "-2"}
        items = [net, obj("v1", "ServiceAccount", app, automountServiceAccountToken=False),
                 obj("v1", "Service", app, spec=dict(type="ClusterIP", selector=label(app),
                     ports=[dict(port=PORTS[app], targetPort=PORTS[app], protocol="TCP")])),
                 deployment(app, bool(nodes))]
        result[name] = "---\n".join(map(dump, items))
    result["kustomization.yaml"] = dump(dict(apiVersion=KIND, kind="Kustomization", namespace=NS,
        resources=resources, configMapGenerator=[dict(name=k, files=v) for k, v in groups.items()]))
    return result


def sources():
    project, app = review(REV)
    return {"review/project.yaml": dump(project), "review/application.yaml.in": dump(app),
            **{"runtime/"+k: v for k, v in files().items()}}


def verify(root=BASE):
    expected = sources()
    require(not root.is_symlink() and not root.parent.is_symlink(), "unsafe path")
    actual = {}
    for f in root.rglob("*"):
        require(not f.is_symlink(), "unsafe link")
        if f.is_file():
            actual[str(f.relative_to(root))] = f.read_bytes()
    require(actual == {k: v.encode() for k, v in expected.items()}, "unexpected metrics input or drift")


def render(root):
    return documents(subprocess.check_output(["kubectl", "kustomize", str(root)], timeout=30))


def write(path, data):
    for name, text in data.items():
        f = path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", action="store_true")
    mode.add_argument("--main", help="previously approved full main SHA")
    mode.add_argument("--candidate", type=Path, help="private offline input with api_ips and nodes")
    args = parser.parse_args()
    if args.generate:
        write(BASE, sources())
    elif args.candidate:
        import tempfile
        settings = json.loads(args.candidate.read_text())
        require(set(settings) == {"api_ips", "nodes"} and settings["nodes"], "incomplete review input")
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp), files(**settings))
            result = list(permissions(settings["nodes"])) + render(tmp)
            validate_documents(result, schemas())
            print("---\n".join(map(dump, result)), end="")
    else:
        verify()
        require(args.main != REV, "unresolved revision")
        project, app = review(args.main)
        subprocess.run(["git", "merge-base", "--is-ancestor", args.main, "refs/remotes/origin/main"],
                       cwd=ROOT, check=True)
        subprocess.run(["git", "diff", "--quiet", args.main, "--", PATH, "scripts/monitoring/metrics"], cwd=ROOT, check=True)
        validate_documents([project, app, *render(BASE/"runtime")], schemas())
        require(not subprocess.check_output(["git", "ls-files", "--others", "--", PATH,
                                            "scripts/monitoring/metrics"], cwd=ROOT), "untracked inputs")
        print(dump(app), end="")
