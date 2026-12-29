"""Closed Kustomize inputs, schema verification and rendered resource ownership."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

import yaml
from jsonschema import Draft4Validator

from catalog import (AI, COMPARE, REGIONAL, RELEASES, ROLES, ROOT, ROUTES, TENANTS, UNITS, application,
                     dump, kustomization, project, require, service, source, workload)
from policy import REVIEW, canonical, check_region, encode, parse, regular, shape, subscriber

sys.path.insert(0, str(ROOT / "scripts"))
from alb_schema import validators, validate_documents  # noqa: E402

ARGO_VERSION = "v3.6.7"
PINS = {
    "application-crd.yaml": "9fd0da3e7097ad6d1af614fabd5c960bc7ddb00d768c3ef485a2fda6e9460df8",
    "appproject-crd.yaml": "084150a2feccd188a1dee09cd8a3a259dfacecdfb7e10037df78900f60816482",
    "namespace-install.yaml": "4085696c4a88727a8e7c3c8b6c847b34c894faf4fff01ec2c8f573474f17bdb7",
}
FOLDERS = ("argocd", "kubernetes/common", "kubernetes/base", "kubernetes/overlays", "kubernetes/ai")


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        require(len(result) == len(node.value), "duplicate YAML key")
        return result

    def compose_node(self, parent, index):
        require(not self.check_event(yaml.AliasEvent), "YAML aliases disabled")
        return super().compose_node(parent, index)


def documents(text):
    return list(yaml.load_all(text, Loader=UniqueLoader))


def pinned(name):
    path = regular(Path(os.environ["GITOPS_SCHEMA_DIR"]) / name)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == PINS[name], "unverified Argo CD input " + name)
    return raw


@lru_cache
def schemas():
    version = json.loads(subprocess.check_output(["kubectl", "version", "--client", "-o", "json"]))
    require(version["clientVersion"]["gitVersion"] == "v1.36.1"
            and version["kustomizeVersion"] == "v5.8.1", "unexpected renderer")
    result = validators([])
    for kind in ("Application", "AppProject"):
        crd = yaml.safe_load(pinned(kind.lower() + "-crd.yaml"))["spec"]
        require(crd["group"] == "argoproj.io" and crd["names"]["kind"] == kind, "wrong CRD")
        version = next(v for v in crd["versions"] if v["name"] == "v1alpha1" and v["served"])
        schema = version["schema"]["openAPIV3Schema"]
        result["argoproj.io/v1alpha1", kind] = Draft4Validator(schema)
    return result


@lru_cache
def platform():
    # Keep upstream resources in the platform administrator's separate bootstrap bundle.
    items = list(yaml.safe_load_all(pinned("namespace-install.yaml")))
    patched = []
    for obj in items:
        if obj["kind"] in ("Deployment", "StatefulSet"):
            selector = obj["spec"]["template"]["spec"].setdefault("nodeSelector", {})
            selector["moduta.io/role"] = "platform"
            patched.append(obj)
    require(len(patched) == 7, "check platform placement against release")
    validate_documents(patched, schemas())
    return "---\n".join(dump(obj) for obj in items)


def app_path(u):
    return "argocd/apps/" + u.app + ".yaml.in"


def resources(root):
    files = {}
    for folder in FOLDERS:
        start = root / folder
        regular(start, False)
        if not start.exists():
            continue
        require(start.is_dir(), "invalid input directory")
        for entry in start.rglob("*"):
            require(not entry.is_symlink(), "symlink in GitOps inputs")
            if entry.is_dir():
                continue
            name = entry.relative_to(root).as_posix()
            if name == "argocd/README.md":
                continue
            files[name] = regular(entry).read_text()
    return files


def materialize(root, files):
    for name, text in files.items():
        require(not Path(name).is_absolute() and ".." not in Path(name).parts, "bad path")
        dest = regular(root / name, False)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")


def contracts():
    files = {f"argocd/projects/{role}.yaml.in": dump(project(role)) for role in ROLES}
    for u in UNITS.values():
        files[app_path(u)] = dump(application(u))
        files[u.base + "/service.yaml"] = dump(service(u))
        files[u.base + "/runtime/kustomization.yaml"] = dump(kustomization(["pods.yaml"]))
        if u.role != "central":
            files[u.base + "/kustomization.yaml"] = dump(kustomization(["service.yaml"]))
    return files


STATIC = contracts()


@lru_cache(maxsize=128)
def pod_text(u, grace, subscriptions=None):
    return "---\n".join(dump(x) for x in workload(u, grace, subscriptions))


@lru_cache(maxsize=128)
def common_grace(text):
    return documents(text)[0]["spec"]["template"]["spec"]["terminationGracePeriodSeconds"]


def routes_yaml(regions):
    """Produce one byte representation, including quoted leading zeroes."""
    require(isinstance(regions, dict) and regions, "empty Gateway routes")
    for number, status in regions.items():
        check_region(number, status)
    return "moduta:\n  gateway:\n    regions:\n" + "".join(
        f'      "{number}": {regions[number]}\n' for number in sorted(regions))


def parse_routes(text, enabled):
    try:
        config, = documents(text)
    except yaml.YAMLError as exc:
        raise ValueError("invalid Gateway YAML") from exc
    if not enabled:
        require(config == {}, "routes before Gateway commissioning")
        return {}
    for key in ("moduta", "gateway", "regions"):
        require(isinstance(config, dict) and set(config) == {key}, "unexpected Gateway fields")
        config = config[key]
    routes_yaml(config)
    return config


def desired(values, restores=(), review=None):
    files = STATIC.copy()
    images, routes, ai = {}, {}, {}
    for key, value in values.items():
        kind, target = key.split(":")
        if kind == "image" and target in UNITS:
            mode = "restore" if target in restores else "deploy"
            images[target] = dict(value, mode=mode)
            if subscriber(target):
                numbers = values.get("subscription:" + target)
                shape("subscription:" + target, numbers, False)
                images[target]["tenants"] = numbers
        elif kind == "route":
            routes[target] = value
        elif kind == "model" or target.startswith("ai/"):
            ai[key] = value
    require(all(k[13:] in images for k in values if k.startswith("subscription:")), "orphan subscription")
    files[ROUTES] = routes_yaml(routes) if routes else encode({})
    files[RELEASES] = encode(images)
    files[AI] = encode(ai)
    files[REVIEW] = encode(review or {})
    for u in UNITS.values():
        grace = values.get("base:" + u.key, 90)
        numbers = images.get(u.id, {}).get("tenants")
        files[u.base + "/runtime/pods.yaml"] = pod_text(u, grace, tuple(numbers) if numbers else None)
        files[u.source + "/kustomization.yaml"] = dump(source(u, images.get(u.id)))
    return files


def decode(files, lab=False):
    values, restores = {}, set()
    for uid, item in parse(files[RELEASES]).items():
        require(uid in UNITS, "unknown unit")
        mode = item.pop("mode")
        require(mode in ("deploy", "restore"), "bad migration mode")
        if mode == "restore":
            require(UNITS[uid].db, "only DB units can omit migration on rollback")
            restores.add(uid)
        if subscriber(uid):
            values["subscription:" + uid] = item.pop("tenants", None)
        values["image:" + uid] = item
    routes = parse_routes(files[ROUTES], "image:central/gateway" in values)
    if "image:central/gateway" in values:
        require(set(routes) == set(TENANTS.values()), "Gateway routes missing")
    for tenant, config in routes.items():
        values["route:" + tenant] = config
    ai = parse(files[AI])
    require(all(k.startswith(("model:", "image:ai/")) for k in ai), "unexpected AI entry")
    values.update(ai)
    for key in REGIONAL:
        path = f"kubernetes/base/{key}/runtime/pods.yaml"
        values["base:" + key] = common_grace(files[path])
    for name, value in values.items():
        shape(name, value, lab)
    review = parse(files[REVIEW])
    expected = desired(values, restores, review)
    require(set(files) == set(expected), "missing, orphan or unexpected GitOps path")
    for name, text in files.items():
        require(text == expected[name], "contract mismatch " + name)
    return values, restores


def validate_argo(enabled=()):
    result = [project(role) for role in ROLES]
    result.extend(application(u, u.id in enabled) for u in UNITS.values())
    validate_documents(result, schemas())
    return result


@lru_cache(maxsize=1024)
def render_one(path, inputs):
    # Only the validated, local, transitive closure reaches kubectl. No credentials or plugins.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        materialize(root, dict(inputs))
        env = {"PATH": os.environ["PATH"], "KUBECONFIG": os.devnull, "HOME": tmp}
        run = subprocess.run(["kubectl", "kustomize", str(root / path)], env=env,
                             text=True, capture_output=True, timeout=30)
        require(run.returncode == 0 and run.stdout.strip(), "Kustomize failed or empty " + path)
        docs = documents(run.stdout)
    validate_documents(docs, schemas())
    return docs


@lru_cache(maxsize=128)
def route_version(content):
    # Rebuild using only the approved file. Never trust a pair of matching
    # ConfigMap/volume names or an obsolete retained object as proof of content.
    spec = kustomization([])
    spec["namespace"] = "central"
    spec["configMapGenerator"] = [dict(name="gateway-routes", files=["routes.yaml"],
                                        options=dict(annotations={COMPARE: "IgnoreExtraneous"}))]
    config, = render_one("routes", (("routes/kustomization.yaml", dump(spec)),
                                    ("routes/routes.yaml", content)))
    return config["metadata"]["name"]


def check_unit(u, items, values, restores):
    release = values.get("image:" + u.id)
    expected = {"Service"}
    if release:
        expected.add("Deployment")
        if u.db and u.id not in restores:
            expected.add("Job")
        if u.key == "gateway":
            expected.add("ConfigMap")
    docs = {d["kind"]: d for d in items}
    require(set(docs) == expected and len(items) == len(docs), "wrong resource inventory")
    for doc in items:
        require(doc["metadata"]["namespace"] == u.namespace, "wrong namespace")
        annotations = doc["metadata"].get("annotations", {})
        if u.key == "gateway" and doc["kind"] == "ConfigMap":
            require(annotations.get(COMPARE) == "IgnoreExtraneous", "missing route retention policy")
        else:
            require(COMPARE not in annotations, "compare exception outside the route ConfigMap")
    svc = docs["Service"]
    require(svc["metadata"]["name"] == u.name and svc["spec"] == service(u)["spec"], "bad Service")
    if not release:
        return
    dep = docs["Deployment"]["spec"]
    require(dep["selector"]["matchLabels"] == dep["template"]["metadata"]["labels"] == u.labels
            and dep["replicas"] == 2, "selector or replica mismatch")
    if u.key == "gateway":
        spec = dep["template"]["spec"]
        config = docs["ConfigMap"]
        routes = routes_yaml({k[6:]: v for k, v in values.items() if k.startswith("route:")})
        version = route_version(routes)
        require(config["metadata"]["name"] == version and re.fullmatch(r"gateway-routes-[a-z0-9]{10}", version)
                and config["data"] == {"routes.yaml": routes} and "binaryData" not in config,
                "unexpected Gateway configuration or hash")
        require([v for v in spec["volumes"] if v["name"] == "routes"] ==
                [dict(name="routes", configMap=dict(name=version))]
                and [v for v in spec["containers"][0]["volumeMounts"] if v["name"] == "routes"] ==
                [dict(name="routes", mountPath="/etc/moduta/routes", readOnly=True)],
                "Gateway must mount the rendered, versioned routes")
        require(dep["strategy"] == dict(type="RollingUpdate", rollingUpdate=dict(maxSurge=1, maxUnavailable=0)),
                "Gateway availability contract")
    for kind in ("Job", "Deployment"):
        if kind not in docs:
            continue
        spec = docs[kind]["spec"]["template"]["spec"]
        c = spec["containers"][0]
        require(spec["nodeSelector"] == {"moduta.io/role": u.role}
                and not spec.get("tolerations") and spec["automountServiceAccountToken"] is False,
                "worker or permission mismatch")
        ref = release["uri"] + ":" + release["sha"] + "@" + release["digest"]
        require(c["image"] == ref, "image tag/digest mismatch")
        variables = {e["name"]: e.get("value") for e in c.get("env", [])}
        require(variables.get("MODUTA_TENANT_ID") == TENANTS.get(u.role), "tenant mismatch")
        subscriptions = [e["value"] for e in c.get("env", []) if e["name"] == "MODUTA_TENANTS"]
        expected = [",".join(values["subscription:" + u.id])] if subscriber(u.id) and kind == "Deployment" else []
        require(subscriptions == expected, "wrong rendered subscription")
        if kind == "Job":
            require(docs[kind]["metadata"]["annotations"]["argocd.argoproj.io/hook"] == "PreSync"
                    and c["command"] == ["java"] and c["args"][-1].endswith(".MigrationApplication")
                    and spec["serviceAccountName"] == u.name + "-flyway", "bad migration")
        else:
            require(c["ports"][0]["containerPort"] == u.port
                    and spec["serviceAccountName"] == u.name + "-app"
                    and not any(k.startswith("SPRING_FLYWAY_") and k != "SPRING_FLYWAY_ENABLED"
                                for k in variables), "workload contract")


def render(files, lab=False):
    values, restores = decode(files, lab)
    validate_argo()
    output, owners = {}, set()
    for u in UNITS.values():
        inputs = tuple(sorted((k, v) for k, v in files.items()
                              if k.startswith((u.source + "/", u.base + "/"))))
        items = render_one(u.source, inputs)
        check_unit(u, items, values, restores)
        for obj in items:
            identity = (obj["kind"], u.namespace, obj["metadata"]["name"])
            require(identity not in owners, "duplicate resource owner")
            owners.add(identity)
        output[u.id] = items
    return output


def changed(a, b):
    return sorted(k for k in a.keys() | b.keys() if canonical(a.get(k)) != canonical(b.get(k)))
