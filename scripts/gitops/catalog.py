"""Stable identities and the closed resource contract. No AWS or cluster client."""

from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
REPO = "https://github.com/MoDuTa/infra.git"
CLUSTER = "https://kubernetes.default.svc"
CENTRAL = "gateway account tenant policy notification billing payment settlement mileage statistics simulator rental-central admin-web".split()
REGIONAL = "rental-regional station bike integration field-ops report prediction".split()
SUBSCRIBERS = set("billing mileage notification simulator statistics tenant rental-central".split())
TENANTS = {"seoul": "001", "daejeon": "002"}
ROLES = ("central", *TENANTS)
KIND = "kustomize.config.k8s.io/v1beta1"
ARGO = "argoproj.io/v1alpha1"
COMPARE = "argocd.argoproj.io/compare-options"
ROUTES = "kubernetes/common/gateway/routes.yaml"
RELEASES = "argocd/releases.json"
AI = "kubernetes/ai/versions.json"
MODEL_KEYS = ("seoul", "daejeon", "recommendation")
AUTO = dict(enabled=False, prune=False, selfHeal=False, allowEmpty=False)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


class Plain(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def dump(obj):
    return yaml.dump(obj, Dumper=Plain, sort_keys=False, allow_unicode=True, width=110)


@dataclass(frozen=True)
class Unit:
    role: str
    key: str

    @property
    def id(self):
        return self.role + "/" + self.key

    @property
    def name(self):
        return "rental" if self.key.startswith("rental-") else self.key

    @property
    def namespace(self):
        return "central" if self.role == "central" else "region-" + TENANTS[self.role]

    @property
    def app(self):
        return f"{self.role}-{self.name}"

    @property
    def source(self):
        folder = "common" if self.role == "central" else "overlays/" + self.role
        return f"kubernetes/{folder}/{self.key}"

    @property
    def base(self):
        return self.source if self.role == "central" else "kubernetes/base/" + self.key

    @property
    def db(self):
        return self.key not in ("gateway", "admin-web")

    @property
    def schema(self):
        prefix = "central" if self.role == "central" else "r" + TENANTS[self.role]
        return prefix + "_" + self.name.replace("-", "_")

    @property
    def port(self):
        return 3000 if self.key == "admin-web" else 8080

    @property
    def labels(self):
        return {"app.kubernetes.io/name": self.name}

    @property
    def image(self):
        # Logical name consumed only by the Kustomize image transformer.
        return "build.invalid/" + self.key


UNITS = {u.id: u for role in ROLES for key in (CENTRAL if role == "central" else REGIONAL)
         for u in [Unit(role, key)]}


def project(role):
    ns = next(u.namespace for u in UNITS.values() if u.role == role)
    allowed = [("apps", "Deployment"), ("", "Service"), ("batch", "Job")]
    if role == "central":
        allowed.append(("", "ConfigMap"))
    return dict(apiVersion=ARGO, kind="AppProject",
                metadata=dict(name="moduta-" + role, namespace="argocd"),
                spec=dict(sourceRepos=[REPO], destinations=[dict(server=CLUSTER, namespace=ns)],
                          clusterResourceWhitelist=[], namespaceResourceWhitelist=[
                              dict(group=g, kind=k) for g, k in allowed]))


def application(u, enabled=False):
    return dict(apiVersion=ARGO, kind="Application",
                metadata=dict(name=u.app, namespace="argocd"),
                spec=dict(project="moduta-" + u.role,
                          source=dict(repoURL=REPO, targetRevision="main", path=u.source),
                          destination=dict(server=CLUSTER, namespace=u.namespace),
                          syncPolicy=dict(automated=dict(AUTO, enabled=enabled),
                                          syncOptions=["FailOnSharedResource=true"])))


def service(u):
    return dict(apiVersion="v1", kind="Service", metadata=dict(name=u.name),
                spec=dict(type="ClusterIP", selector=u.labels, ports=[
                    dict(name="http", protocol="TCP", port=80 if u.port == 3000 else 8080,
                         targetPort=u.port)]))


def env(name, value):
    return dict(name=name, value=value)


def secret(name, source):
    return dict(name=name, valueFrom=dict(secretKeyRef=dict(name=source, key=name)))


def pod(u, job=False, subscriptions=None):
    web = u.key == "admin-web"
    name = u.name + ("-flyway" if job else "-app")
    container = dict(name="flyway" if job else u.name, image=u.image,
                     imagePullPolicy="IfNotPresent", securityContext=dict(
                         allowPrivilegeEscalation=False, capabilities=dict(drop=["ALL"])))
    spec = dict(serviceAccountName=name, automountServiceAccountToken=False,
                nodeSelector={"moduta.io/role": "central" if u.role == "central" else "regional"},
                securityContext=dict(runAsNonRoot=True, runAsUser=1000 if web else 10001,
                                     seccompProfile=dict(type="RuntimeDefault")),
                terminationGracePeriodSeconds=30 if job else 90, containers=[container])
    if job:
        container.update(command=["java"], workingDir="/app",
                         args=["-cp", "BOOT-INF/classes:BOOT-INF/lib/*",
                               "com.moduta.common.persistence.MigrationApplication"],
                         env=[secret("SPRING_FLYWAY_URL", name), secret("SPRING_FLYWAY_PASSWORD", name)])
        spec["restartPolicy"] = "Never"
        return spec

    def probe(kind, attempts):
        path = "/" if web else "/actuator/health/" + kind
        return dict(httpGet=dict(path=path, port=u.port), timeoutSeconds=2,
                    periodSeconds=5, failureThreshold=attempts)

    container.update(ports=[dict(name="http", containerPort=u.port)],
                     startupProbe=probe("liveness", 36), livenessProbe=probe("liveness", 3),
                     readinessProbe=probe("readiness", 3),
                     lifecycle=dict(preStop=dict(sleep=dict(seconds=5))))
    if not web:
        values = [env("MODUTA_SERVICE_PORT", "8080"), env("SPRING_FLYWAY_ENABLED", "false")]
        if u.key in SUBSCRIBERS:
            # Disabled sources retain their original inert, unreferenced template.
            numbers = TENANTS.values() if subscriptions is None else subscriptions
            values.append(env("MODUTA_TENANTS", ",".join(numbers)))
        if u.db:
            values += [secret("SPRING_DATASOURCE_URL", name),
                       secret("SPRING_DATASOURCE_PASSWORD", name),
                       env("SPRING_DATASOURCE_HIKARI_MAXIMUM_POOL_SIZE", "5")]
        values.append(env("MODUTA_INTERNAL_TOKEN_HASHES_DIR", "/etc/moduta/hashes"))
        container.update(env=values, envFrom=[dict(secretRef=dict(name=u.name + "-runtime"))],
                         volumeMounts=[dict(name="hashes", mountPath="/etc/moduta/hashes", readOnly=True)])
        spec["volumes"] = [dict(name="hashes", secret=dict(secretName=u.name + "-hashes"))]
        if u.key == "gateway":
            spec["topologySpreadConstraints"] = [
                dict(maxSkew=1, topologyKey="topology.kubernetes.io/zone", whenUnsatisfiable="ScheduleAnyway",
                     labelSelector=dict(matchLabels=u.labels))]
            spec["volumes"].append(dict(name="routes", configMap=dict(name="gateway-routes")))
            container["volumeMounts"].append(dict(name="routes", mountPath="/etc/moduta/routes", readOnly=True))
    return spec


def workload(u, grace=90, subscriptions=None):
    spec = pod(u, subscriptions=subscriptions)
    spec["terminationGracePeriodSeconds"] = grace
    deployment = dict(apiVersion="apps/v1", kind="Deployment", metadata=dict(name=u.name),
                      spec=dict(replicas=2, revisionHistoryLimit=2, progressDeadlineSeconds=420,
                                minReadySeconds=10, selector=dict(matchLabels=u.labels),
                                strategy=dict(type="RollingUpdate", rollingUpdate=dict(maxUnavailable=0, maxSurge=1)),
                                template=dict(metadata=dict(labels=u.labels), spec=spec)))
    result = [deployment]
    if u.db:
        hook = {"argocd.argoproj.io/hook": "PreSync",
                "argocd.argoproj.io/hook-delete-policy": "HookSucceeded"}
        result.append(dict(apiVersion="batch/v1", kind="Job",
                           metadata=dict(name=u.name + "-flyway", annotations=hook),
                           spec=dict(backoffLimit=0, activeDeadlineSeconds=300,
                                     template=dict(spec=pod(u, True)))))
    return result


def kustomization(resources):
    return dict(apiVersion=KIND, kind="Kustomization", resources=resources)


def source(u, release):
    central = u.role == "central"
    base = "../../../base/" + u.key
    k = kustomization(["service.yaml" if central else base])
    k["namespace"] = u.namespace
    if release is None:
        return k
    k["resources"].append("runtime" if central else base + "/runtime")
    k["images"] = [dict(name=u.image, newName=release["uri"], newTag=release["sha"],
                        digest=release["digest"])]
    patches = []
    if not central:
        for kind in ("Deployment", "Job"):
            ops = [dict(op="replace", path="/spec/template/spec/nodeSelector/moduta.io~1role", value=u.role),
                   dict(op="add", path="/spec/template/spec/containers/0/env/-",
                        value=env("MODUTA_TENANT_ID", TENANTS[u.role]))]
            patches.append(dict(target=dict(kind=kind), patch=dump(ops)))
    if u.db and release["mode"] == "restore":
        remove = dict(apiVersion="batch/v1", kind="Job", metadata=dict(name=u.name + "-flyway"))
        remove["$patch"] = "delete"
        patches.append(dict(patch=dump(remove)))
    if patches:
        k["patches"] = patches
    if u.key == "gateway":
        k["configMapGenerator"] = [dict(name="gateway-routes", files=["routes.yaml"],
                                        options=dict(annotations={COMPARE: "IgnoreExtraneous"}))]
    return k
