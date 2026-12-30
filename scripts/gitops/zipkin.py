"""Offline review of the separate platform application. Never registers or syncs."""
import argparse
import re
import subprocess

from catalog import ARGO, AUTO, CLUSTER, KIND, REPO, ROOT, UNITS, dump, require
from capacity import ZIPKIN
from manifests import documents, schemas, validate_documents

from monitoring.settings import CENTRAL, IMAGE, NAMESPACES, OPTIONS, REGIONAL, SCOPE

DIRECTORY = "kubernetes/monitoring/zipkin"
APP = "moduta-zipkin"
NS = "monitoring"
LABEL = "app.kubernetes.io/name"
SELECT = {LABEL: "zipkin"}
NS_LABEL = "kubernetes.io/metadata.name"
RESOURCES = ["serviceaccount.yaml", "networkpolicy.yaml", "service.yaml", "deployment.yaml"]
KINDS = [("", "ServiceAccount"), ("", "Service"), ("apps", "Deployment"),
         ("networking.k8s.io", "NetworkPolicy")]


def check_policy(spec):
    allowed = {(u.namespace, u.name) for u in UNITS.values() if u.key != "admin-web"}
    require(allowed == {(ns, service) for ns in NAMESPACES
                        for service in (CENTRAL if ns == "central" else REGIONAL)}, "source inventory")

    def peer(namespace, names):
        selector = dict(matchExpressions=[dict(key=LABEL, operator="In", values=names)])
        return dict(namespaceSelector=namespace, podSelector=selector)

    sources = [peer(dict(matchLabels={NS_LABEL: "central"}), sorted(CENTRAL)),
               peer(dict(matchLabels={SCOPE: "region"}), sorted(REGIONAL))]
    rule = {"ports": [dict(protocol="TCP", port=9411)], "from": sources}
    require(spec == dict(podSelector=dict(matchLabels=SELECT), policyTypes=["Ingress", "Egress"],
                         ingress=[rule], egress=[]), "incorrect namespace, port, identity or egress")


def check_neighbors(items):
    """No additional policy in the shared metrics bundle may select Zipkin."""
    policies = [item for item in items if item["kind"] == "NetworkPolicy"]
    require(len(policies) == 2 and {p["metadata"]["name"] for p in policies} == {"grafana", "prometheus"},
            "unexpected monitoring policies")
    for policy in policies:
        name = policy["metadata"]["name"]
        require(policy["metadata"]["namespace"] == NS and
                policy["spec"]["podSelector"] == {"matchLabels": {LABEL: name}}, "overlapping policy")


def check_runtime(items):
    validate_documents(items, schemas())
    by = {d["kind"]: d for d in items}
    require(len(items) == 4 and set(by) == {kind for _, kind in KINDS}, "runtime inventory")
    for group, kind in KINDS:
        item = by[kind]
        wave = {"Service": "-1", "ServiceAccount": "-2", "NetworkPolicy": "-2"}.get(kind)
        metadata = dict(name="zipkin", namespace=NS)
        if wave:
            metadata["annotations"] = {"argocd.argoproj.io/sync-wave": wave}
        require(item["metadata"] == metadata and item["apiVersion"] == (group + "/" if group else "") + "v1",
                "runtime identity or annotations")
    sa = by["ServiceAccount"]
    require(set(sa) == {"apiVersion", "kind", "metadata", "automountServiceAccountToken"}
            and sa["automountServiceAccountToken"] is False, "service account permissions")
    require(by["Service"]["spec"] == dict(type="ClusterIP", selector=SELECT,
            ports=[dict(name="http", protocol="TCP", port=9411, targetPort=9411)]), "service exposure")
    check_policy(by["NetworkPolicy"]["spec"])
    spec = by["Deployment"]["spec"]
    template = spec["template"]
    require(spec == dict(replicas=1, strategy=dict(type="Recreate"), revisionHistoryLimit=2,
                         progressDeadlineSeconds=300, selector=dict(matchLabels=SELECT), template=template)
            and template["metadata"] == dict(labels=SELECT), "replacement or selector")
    pod = template["spec"]
    container, = pod["containers"]
    require(pod == dict(serviceAccountName="zipkin", automountServiceAccountToken=False, enableServiceLinks=False,
                        nodeSelector={"moduta.io/role": "platform"}, terminationGracePeriodSeconds=30,
                        securityContext=dict(runAsNonRoot=True, runAsUser=1000, runAsGroup=1000, fsGroup=1000,
                                             seccompProfile=dict(type="RuntimeDefault")),
                        containers=[container], volumes=[dict(name="tmp", emptyDir=dict(medium="Memory",
                                                                                       sizeLimit="32Mi"))]),
            "unexpected pod privileges, placement or volumes")
    resources = ZIPKIN.resources()
    require(resources["limits"]["memory"] == "1024Mi", "Zipkin memory limit")
    resources["limits"]["memory"] = "1Gi"

    def probe(period, timeout, failures):
        return dict(httpGet=dict(path="/health", port=9411), periodSeconds=period, timeoutSeconds=timeout,
                    failureThreshold=failures)

    require(container == dict(name="zipkin", image=IMAGE, imagePullPolicy="IfNotPresent",
                              securityContext=dict(allowPrivilegeEscalation=False, readOnlyRootFilesystem=True,
                                                   capabilities=dict(drop=["ALL"])),
                              ports=[dict(name="http", containerPort=9411, protocol="TCP")],
                              env=[dict(name="STORAGE_TYPE", value="mem"), dict(name="MEM_MAX_SPANS", value="10000"),
                                   dict(name="JAVA_OPTS", value=OPTIONS)], resources=resources,
                              startupProbe=probe(5, 3, 36), readinessProbe=probe(5, 3, 3), livenessProbe=probe(15, 5, 4),
                              volumeMounts=[dict(name="tmp", mountPath="/tmp")]), "image, resources or runtime drift")


def review(sha, root=ROOT):
    require(re.fullmatch("[0-9a-f]{40}", sha) and int(sha, 16), "approved main commit required")
    base = root / DIRECTORY
    runtime = base / "runtime"
    expected = {"runtime/" + f for f in RESOURCES + ["kustomization.yaml"]}
    expected.update({"review/namespace.yaml", "review/application.yaml.in", "review/project.yaml"})
    require(not base.is_symlink() and not base.parent.is_symlink(), "platform link")
    for path in base.parent.rglob("*"):
        require(not path.is_symlink() and (path in (base, runtime, base / "review") or
                (path.is_file() and path.is_relative_to(base) and str(path.relative_to(base)) in expected)),
                "unexpected monitoring input")
    for f in RESOURCES:
        item, = documents((runtime / f).read_text())
        require(item["kind"].lower() + ".yaml" == f, "runtime file identity")
    k, = documents((runtime / "kustomization.yaml").read_text())
    require(k == dict(apiVersion=KIND, kind="Kustomization", namespace=NS, resources=RESOURCES), "unsafe source")
    items = documents(subprocess.check_output(["kubectl", "kustomize", str(runtime)], timeout=30))
    check_runtime(items)

    def load(path):
        doc, = documents((base / "review" / path).read_text())
        return doc

    namespace, project, app = map(load, ("namespace.yaml", "project.yaml", "application.yaml.in"))
    require(namespace == dict(apiVersion="v1", kind="Namespace", metadata=dict(name=NS)), "bootstrap namespace")
    dest = dict(namespace=NS, server=CLUSTER)
    meta = dict(name=APP, namespace="argocd")
    require(project == dict(apiVersion=ARGO, kind="AppProject", metadata=meta,
                            spec=dict(sourceRepos=[REPO], destinations=[dest], clusterResourceWhitelist=[],
                                      namespaceResourceWhitelist=[dict(group=g, kind=k) for g, k in KINDS])),
            "project permissions")
    source = dict(repoURL=REPO, targetRevision="__APPROVED_MAIN_SHA__", path=DIRECTORY + "/runtime")
    require(app == dict(apiVersion=ARGO, kind="Application", metadata=meta,
                        spec=dict(project=APP, source=source, destination=dest, syncPolicy=dict(automated=AUTO))),
            "unexpected application source or sync")
    app["spec"]["source"]["targetRevision"] = sha
    validate_documents([namespace, project, app], schemas())
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("approved_main_sha")
    sha = parser.parse_args().approved_main_sha
    app = review(sha)
    check_neighbors(documents(subprocess.check_output(
        ["kubectl", "kustomize", str(ROOT / "kubernetes/metrics/runtime")], timeout=30)))
    # A reviewer still confirms the approved SHA and source repo independently.
    subprocess.run(["git", "merge-base", "--is-ancestor", sha, "refs/remotes/origin/main"],
                   cwd=ROOT, check=True)
    subprocess.run(["git", "diff", "--exit-code", "--quiet", sha, "--", DIRECTORY],
                   cwd=ROOT, check=True)
    require(not subprocess.check_output(["git", "ls-files", "--others", "--", DIRECTORY], cwd=ROOT),
            "untracked platform input")
    print(dump(app), end="")
