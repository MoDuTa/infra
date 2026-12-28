"""Validate rendered Kubernetes/Argo output and reject untrusted desired state."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from catalog import (AI, CENTRAL, REGIONAL, RELEASES, ROOT, SUBSCRIBERS, TENANTS, UNITS,
                     application, dump, project)
from cli import registration
from compare import compare, delta
from manifests import (PINS, app_path, changed, decode, desired, documents, materialize, pinned,
                       platform, render, resources, validate_argo)
from policy import REVIEW, approved, encode, fingerprint, parse, receipt
from rehearsal import RENTAL, options, state
from release import propose


class Inventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = resources(ROOT)
        cls.f, cls.a, cls.req = state()
        cls.rendered = render(cls.f, True)

    def test_disabled_sources_are_services_only(self):
        # The initial checkout has no grants. Keep a stable baseline after the first approved rollout.
        decode(self.tree)
        baseline = desired({})
        self.assertEqual(parse(baseline[REVIEW]), {})
        self.assertTrue(all([x["kind"] for x in docs] == ["Service"]
                            for docs in render(baseline).values()))

    def test_local_capacity_overlays(self):
        # Review a separate in-memory copy. Neither approvals nor live input validation change.
        from capacity import check_proposal, patches
        from manifests import check_unit, render_one

        values, _ = decode(self.f, True)
        checked = {False: 0, True: 0}
        for u in UNITS.values():
            for restore in ((False, True) if u.db else (False,)):
                with self.subTest(unit=u.id, restore=restore):
                    modes = {u.id} if restore else set()
                    files = desired(values, modes) if restore else self.f
                    path = u.source + "/kustomization.yaml"
                    inputs = {k: v for k, v in files.items()
                              if k.startswith((u.source + "/", u.base + "/"))}
                    original = render_one(u.source, tuple(sorted(inputs.items())))
                    config, = documents(inputs[path])
                    config.setdefault("patches", []).extend(patches(u, restore))
                    inputs[path] = dump(config)
                    items = render_one(u.source, tuple(sorted(inputs.items())))
                    check_unit(u, items, values, modes)
                    check_proposal(u, items, restore)

                    # Remove only the verified additions on a copy of the cached render.
                    stripped = copy.deepcopy(items)
                    for item in stripped:
                        if item["kind"] not in ("Deployment", "Job"):
                            continue
                        pod = item["spec"]["template"]["spec"]
                        del pod["containers"][0]["resources"]
                        if item["kind"] == "Deployment":
                            if u.key == "gateway":
                                pod["topologySpreadConstraints"].pop()
                            else:
                                del pod["topologySpreadConstraints"]
                    self.assertEqual(stripped, original)
                    checked[restore] += 1
        self.assertEqual(checked, {False: 27, True: 25})

    def test_inventory(self):
        self.assertEqual(len(UNITS), 27)
        self.assertEqual(len(set(CENTRAL + REGIONAL) - {"admin-web"}), 19)
        self.assertEqual(sum(u.db for u in UNITS.values()), 25)
        self.assertEqual(sum(x["spec"]["replicas"] for k, docs in self.rendered.items()
                             for x in docs if x["kind"] == "Deployment" and k != "central/admin-web"), 52)

    def test_no_cross_ownership(self):
        keys = [(o["kind"], o["metadata"]["namespace"], o["metadata"]["name"])
                for docs in self.rendered.values() for o in docs]
        self.assertEqual(len(set(keys)), len(keys))
        self.assertEqual(len(keys), 27 * 2 + 25 + 1)
        self.assertTrue(all(k[0] in ("Job", "Deployment", "Service", "ConfigMap") for k in keys))

    def test_names_and_registered_ports(self):
        for uid, docs in self.rendered.items():
            u = UNITS[uid]
            service = next(x for x in docs if x["kind"] == "Service")
            port = service["spec"]["ports"][0]
            self.assertEqual((port["port"], port["targetPort"]),
                             (80, 3000) if u.key == "admin-web" else (8080, 8080))
            if u.key.startswith("rental"):
                self.assertEqual(service["metadata"]["name"], "rental")
            self.assertNotIn("NodePort", dump(service))

    def test_placement_probes_and_secrets(self):
        for uid, docs in self.rendered.items():
            u = UNITS[uid]
            for doc in docs:
                if doc["kind"] not in ("Job", "Deployment"):
                    continue
                pod = doc["spec"]["template"]["spec"]
                self.assertEqual(pod["nodeSelector"]["moduta.io/role"], u.role)
                self.assertNotIn("tolerations", pod)
                c = pod["containers"][0]
                env = {x["name"]: x for x in c.get("env", [])}
                self.assertEqual(env.get("MODUTA_TENANT_ID", {}).get("value"), TENANTS.get(u.role))
                self.assertIn("@sha256:", c["image"])
                if doc["kind"] == "Job":
                    self.assertTrue(u.db)
                    self.assertEqual(c["workingDir"], "/app")
                    self.assertEqual(c["args"][1], "BOOT-INF/classes:BOOT-INF/lib/*")
                    self.assertEqual(doc["spec"]["backoffLimit"], 0)
                    self.assertNotIn("envFrom", c)
                    for k in ("SPRING_FLYWAY_URL", "SPRING_FLYWAY_PASSWORD"):
                        self.assertEqual(env[k]["valueFrom"]["secretKeyRef"]["name"], u.name + "-flyway")
                else:
                    self.assertNotIn("SPRING_FLYWAY_PASSWORD", env)
                    self.assertEqual("MODUTA_TENANTS" in env, u.key in SUBSCRIBERS)
                    if u.db:
                        self.assertEqual(env["SPRING_FLYWAY_ENABLED"]["value"], "false")
                    health = "/" if u.key == "admin-web" else "/actuator/health/readiness"
                    self.assertEqual(c["readinessProbe"]["httpGet"]["path"], health)
                    self.assertEqual(doc["spec"]["strategy"]["rollingUpdate"]["maxUnavailable"], 0)

    def test_argocd_defaults(self):
        docs = validate_argo()
        self.assertEqual(len(docs), 30)
        for d in docs[3:]:
            self.assertFalse(any(d["spec"]["syncPolicy"]["automated"].values()))
            self.assertEqual(d["spec"]["source"]["targetRevision"], "main")
            self.assertNotIn("finalizers", d["metadata"])
        self.assertEqual(len({d["spec"]["source"]["path"] for d in docs[3:]}), 27)

    def test_platform_and_schema_pins(self):
        for name in PINS:
            self.assertTrue(pinned(name))
        deployed = [d for d in documents_no_alias(platform()) if d["kind"] in ("Deployment", "StatefulSet")]
        self.assertEqual(len(deployed), 7)
        self.assertTrue(all(d["spec"]["template"]["spec"]["nodeSelector"]["moduta.io/role"] == "platform"
                            for d in deployed))

    def test_schema_tamper(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", GITOPS_SCHEMA_DIR=tmp):
            (Path(tmp) / "application-crd.yaml").write_text("bad")
            with self.assertRaises(ValueError):
                pinned("application-crd.yaml")

    def test_registration_without_approval(self):
        with self.assertRaises((KeyError, ValueError)):
            registration(self.tree, {}, "central/gateway", False, False)

    def test_two_phase_enrollment(self):
        uid = "seoul/rental-regional"
        blank = desired({})
        a = dict(self.a, tree=fingerprint(blank))
        initial = registration(blank, a, uid, False, True)
        self.assertIn("enabled: false", initial["02-application.yaml.preview"])
        active = registration(self.f, self.a, uid, True, True)
        app = documents(active["02-application.yaml.preview"])[0]
        self.assertTrue(app["spec"]["syncPolicy"]["automated"]["enabled"])
        self.assertEqual(app["spec"]["destination"]["namespace"], "region-001")
        self.assertEqual(app["spec"]["source"]["path"], "kubernetes/overlays/seoul/rental-regional")

    def test_unregistered_cannot_enable(self):
        a = copy.deepcopy(self.a)
        a["prepared"]["central/gateway"]["registeredDisabled"] = False
        with self.assertRaises(ValueError):
            registration(self.f, a, "central/gateway", True, True)

    def test_missing_target_binding(self):
        a = copy.deepcopy(self.a)
        a["prepared"]["central/admin-web"]["startup"].pop()
        with self.assertRaises(ValueError):
            registration(self.f, a, "central/admin-web", True, True)

    def test_unapproved_fixture(self):
        with self.assertRaises(ValueError):
            render(self.f)

    def test_duplicate_keys(self):
        for raw in ('{"a":1,"a":2}', '{"x":{"a":1,"a":2}}'):
            with self.assertRaises(ValueError):
                parse(raw)
        with self.assertRaises(ValueError):
            documents("a: 1\na: 2")

    def test_rogue_apps(self):
        u = UNITS["seoul/station"]
        for path, field, value in [("destination", "namespace", "argocd"),
                                    ("destination", "server", "https://other.invalid"),
                                    ("source", "repoURL", "https://other.invalid"),
                                    ("source", "targetRevision", "develop"),
                                    ("source", "path", "../other"),
                                    ("source", "plugin", {"name": "external"})]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                doc = application(u)
                doc["spec"][path][field] = value
                render({**self.f, app_path(u): dump(doc)}, True)

    def test_project_permissions(self):
        doc = project("central")
        doc["spec"]["clusterResourceWhitelist"] = [{"group": "*", "kind": "*"}]
        with self.assertRaises(ValueError):
            render({**self.f, "argocd/projects/central.yaml.in": dump(doc)}, True)

    def test_selector_port_and_namespace(self):
        for path, initial, altered in [
            ("common/admin-web/service.yaml", "3000", "80"),
            ("common/gateway/service.yaml", "/name: gateway", "/name: other"),
            ("overlays/seoul/station/kustomization.yaml", "region-001", "region-002"),
            ("base/bike/runtime/pods.yaml", "PreSync", "PostSync"),
            ("base/field-ops/runtime/pods.yaml", "runAsNonRoot: true", "runAsNonRoot: false"),
        ]:
            name = "kubernetes/" + path
            with self.subTest(path=path), self.assertRaises(ValueError):
                render({**self.f, name: self.f[name].replace(initial, altered)}, True)

    def test_empty_remote_and_traversal(self):
        path = "kubernetes/overlays/daejeon/report/kustomization.yaml"
        for resource in ("", "https://other.invalid/base", "../../../../../outside", "scripts/fixtures/alb"):
            with self.subTest(resource=resource), self.assertRaises(ValueError):
                render({**self.f, path: "resources: [" + resource + "]\n"}, True)

    def test_orphan_overlay(self):
        with self.assertRaises(ValueError):
            render({**self.f, "kubernetes/overlays/spare/kustomization.yaml": "resources: []"}, True)

    def test_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            materialize(root, {"argocd/in": "data"})
            (root / "argocd/link").symlink_to(root / "argocd/in")
            with self.assertRaises(ValueError):
                resources(root)

    def test_introduction_is_not_approval(self):
        empty = desired({})
        self.assertEqual(compare({}, empty, {}, list(empty))["promotion"], "blocked")
        with self.assertRaises(ValueError):
            compare({}, self.f, {}, list(self.f), True)

    def test_documentation_only(self):
        self.assertEqual(compare(self.f, self.f, {}, ["README.md"], True)["changed"], [])

    def test_deleted_source(self):
        missing = self.f.copy()
        del missing["kubernetes/overlays/daejeon/rental-regional/kustomization.yaml"]
        with self.assertRaises(ValueError):
            compare(self.f, missing, {}, list(missing), True)

    def test_previously_approved_diff(self):
        plan, _, after = propose(self.f, self.f, self.a, self.req, True)
        grant = {k: self.a[k] for k in ("issued", "expires", "environment", "account", "region",
                                        "tenants", "approved", "publications", "availableModels")}
        grant.update(key=RENTAL, next=plan["next"], delta=plan["delta"],
                     rollback=dict(next=plan["current"], delta=plan["rollbackDelta"]))
        old = {**self.f, REVIEW: encode(grant)}
        new = {**after, REVIEW: encode(grant)}
        files = list(delta(old, new))
        self.assertEqual(compare(old, new, old, files, True)["changed"], plan["units"])
        with self.assertRaises(ValueError):
            compare(old, new, old, files + ["unrelated.txt"], True)
        with self.assertRaises(ValueError):
            compare(self.f, new, self.f, files + [REVIEW], True)

    def test_no_silent_changes(self):
        old = desired({})
        values, _ = decode(old)
        values["base:station"] = 110
        with self.assertRaises(ValueError):
            compare(old, desired(values), old, ["kubernetes/base/station/runtime/pods.yaml"])

    def test_production_uri_parser_needs_no_cloud(self):
        value = options(RENTAL)[0]
        with self.assertRaises(ValueError):
            receipt("seoul/rental-regional", value, False)
        with self.assertRaises(ValueError):
            approved(self.a, RENTAL, value, False)

    def test_legacy_ingress_paths(self):
        for name, path, port in (("api", "/api", 8080), ("web", "/", 80)):
            doc = documents((ROOT / f"kubernetes/ingress/{name}.yaml").read_text())[0]
            backend = doc["spec"]["rules"][0]["http"]["paths"][0]
            self.assertEqual(backend["path"], path)
            self.assertEqual(backend["backend"]["service"]["port"]["number"], port)
            self.assertNotIn("rewrite", dump(doc))


def documents_no_alias(text):
    # Contains the pinned upstream platform YAML, never user input.
    import yaml
    return yaml.safe_load_all(text)
