"""Render the independent platform bundle with the same pinned schemas as GitOps."""
import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from jsonschema import ValidationError

import zipkin as z
from catalog import ROOT, TENANTS, UNITS, dump
import regions
from manifests import documents, resources, schemas, validate_documents
from monitoring.network_check import fixtures, PROGRAM, NAMESPACES


class ZipkinPlatform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = ROOT / z.DIRECTORY
        cls.items = documents(subprocess.check_output(["kubectl", "kustomize", str(cls.base / "runtime")]))
        cls.by = {d["kind"]: d for d in cls.items}

    def test_separate_registration(self):
        self.assertEqual((len(UNITS), sum(u.db for u in UNITS.values())), (27, 25))
        self.assertFalse(any("zipkin" in path for path in resources(ROOT)))
        self.assertEqual(z.review("a"*40)["spec"]["source"]["targetRevision"], "a"*40)
        self.assertEqual(set(self.by), {"Deployment", "ServiceAccount", "NetworkPolicy", "Service"})

    def test_unapproved_revision(self):
        for ref in ["main", "latest", "0"*40, "../chart", "abc1234"]:
            with self.assertRaises(ValueError):
                z.review(ref)

    def test_refuse_extra_inputs_and_wrong_source(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            base = root / z.DIRECTORY
            shutil.copytree(self.base, base)
            extra = base / "runtime/ingress.yaml"
            extra.write_text("kind: Ingress")
            with self.assertRaises(ValueError):
                z.review("b"*40, root)
            extra.unlink()
            for file, key, value in [
                    ("application.yaml.in", "source", "untrusted"),
                    ("application.yaml.in", "destination", {"namespace": "central"}),
                    ("application.yaml.in", "syncPolicy", {"automated": {"enabled": True}}),
                    ("project.yaml", "clusterResourceWhitelist", [{"group": "*", "kind": "*"}]),
                    ("project.yaml", "sourceRepos", ["*"])]:
                path = base / "review" / file
                s = path.read_text()
                doc, = documents(s)
                doc["spec"][key] = value
                path.write_text(dump(doc))
                with self.subTest(key), self.assertRaises(ValueError):
                    z.review("b"*40, root)
                path.write_text(s)

    def test_failed_change_and_restore(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw) / z.DIRECTORY
            shutil.copytree(self.base, base)
            path = base / "runtime/deployment.yaml"
            previous = path.read_text()
            initial = z.review("a"*40, Path(raw))
            path.write_text(previous.replace("-Xmx512m", "-Xmx2048m"))
            with self.assertRaises(ValueError):
                z.review("b"*40, Path(raw))
            path.write_text(previous)
            self.assertEqual(z.review("a"*40, Path(raw)), initial)

    def test_reject_external_exposure(self):
        for kind, field, value in [("Service", "type", "LoadBalancer"), ("Service", "type", "NodePort"),
                                   ("Service", "externalIPs", ["192.0.2.1"]), ("Deployment", "replicas", 2),
                                   ("Deployment", "strategy", {"type": "RollingUpdate"})]:
            docs = copy.deepcopy(self.by)
            docs[kind]["spec"][field] = value
            with self.subTest(field), self.assertRaises((ValueError, ValidationError)):
                z.check_runtime(list(docs.values()))

    def test_reject_pod_drift(self):
        for key, value in [("nodeSelector", {}), ("hostNetwork", True), ("automountServiceAccountToken", True),
                           ("securityContext", {}), ("volumes", []), ("image", "openzipkin/zipkin:latest"),
                           ("ports", [dict(containerPort=9411, hostPort=9411)]), ("resources", {}),
                           ("startupProbe", {}), ("readinessProbe", {}), ("livenessProbe", {}), ("env", [])]:
            docs = copy.deepcopy(self.by)
            pod = docs["Deployment"]["spec"]["template"]["spec"]
            target = pod if key in {"nodeSelector", "hostNetwork", "automountServiceAccountToken",
                                    "securityContext", "volumes"} else pod["containers"][0]
            target[key] = value
            with self.subTest(key), self.assertRaises((ValueError, ValidationError)):
                z.check_runtime(list(docs.values()))

    def test_region_peer_uses_shared_scope(self):
        rule, = self.by["NetworkPolicy"]["spec"]["ingress"]
        peer = rule["from"][1]
        self.assertEqual(peer["namespaceSelector"], {"matchLabels": {"moduta.io/scope": "region"}})

    def services(self, labels):
        rule, = self.by["NetworkPolicy"]["spec"]["ingress"]
        result = set()
        for peer in rule["from"]:
            if peer["namespaceSelector"]["matchLabels"].items() <= labels.items():
                expr, = peer["podSelector"]["matchExpressions"]
                self.assertEqual((expr["key"], expr["operator"]), (z.LABEL, "In"))
                result.update(expr["values"])
        return result

    def test_allowed_pairs(self):
        z.check_policy(self.by["NetworkPolicy"]["spec"])
        allowed = set()
        for ns in [*NAMESPACES, "ai", "other"]:
            labels = {z.NS_LABEL: ns}
            if ns in regions.namespaces():
                labels[regions.SCOPE] = "region"
            allowed.update((ns, app) for app in self.services(labels))
        self.assertEqual(len(allowed), 12 + 7 * 2)
        self.assertEqual(allowed, {(u.namespace, u.labels[z.LABEL]) for u in UNITS.values() if u.key != "admin-web"})
        self.assertIn(("central", "simulator"), allowed)
        for pair in [("central", "admin-web"), ("ai", "ai-inference"), ("region-002", "payment"),
                     ("central", "station"), ("central", "test"), ("other", "rental")]:
            self.assertNotIn(pair, allowed)

    def test_additional_approved_region_without_policy_edit(self):
        extra = dict(TENANTS, example="003")
        ns = regions.candidates(extra)[-1]["metadata"]
        self.assertEqual(ns["name"], "region-003")
        labels = {z.NS_LABEL: ns["name"]}
        self.assertFalse(self.services(labels))
        self.assertEqual(self.services({**labels, **ns["labels"]}), z.REGIONAL)
        self.assertNotIn(ns["name"], NAMESPACES)
        self.assertNotIn(ns["name"], json.dumps(self.items))

    def test_split_peer_and_extra_grant(self):
        for split in (True, False):
            spec = copy.deepcopy(self.by["NetworkPolicy"]["spec"])
            rule, = spec["ingress"]
            if split:
                region = rule["from"][-1]
                rule["from"].append(dict(podSelector=region.pop("podSelector")))
            else:
                rule["from"][-1]["namespaceSelector"] = {}
            with self.assertRaises(ValueError):
                z.check_policy(spec)

    def test_other_monitoring_policies_cannot_select_zipkin(self):
        docs = documents(subprocess.check_output(["kubectl", "kustomize", str(ROOT / "kubernetes/metrics/runtime")]))
        z.check_neighbors(docs)
        policy = next(d for d in docs if d["kind"] == "NetworkPolicy")
        with self.assertRaises(ValueError):
            z.check_neighbors(docs + [policy])
        policy["spec"]["podSelector"] = {}
        with self.assertRaises(ValueError):
            z.check_neighbors(docs)

    def test_reject_broader_network(self):
        for mode in ("namespace", "pod", "cidr", "all", "udp", "port", "egress", "admin"):
            spec = copy.deepcopy(self.by["NetworkPolicy"]["spec"])
            rule = spec["ingress"][0]
            peer = rule["from"][0]
            if mode in ("namespace", "pod"):
                del peer[mode+"Selector"]
            elif mode == "cidr":
                rule["from"].append({"ipBlock": {"cidr": "0.0.0.0/0"}})
            elif mode == "all":
                del rule["from"]
            elif mode == "udp":
                rule["ports"][0]["protocol"] = "UDP"
            elif mode == "port":
                rule["ports"][0]["port"] = 80
            elif mode == "egress":
                spec["egress"] = [{}]
            else:
                peer["podSelector"]["matchExpressions"][0]["values"].append("admin-web")
            with self.subTest(mode), self.assertRaises(ValueError):
                z.check_policy(spec)

    def test_temporary_probes_are_separate(self):
        compile(PROGRAM, "probe", "exec")
        for ns in NAMESPACES:
            deny, allow, policy = list(fixtures(ns, "123456789abc"))
            validate_documents([deny, allow, policy], schemas())
            peer, = policy["spec"]["ingress"][0]["from"]
            labels = {z.NS_LABEL: ns}
            if ns != "central":
                labels["moduta.io/scope"] = "region"
            self.assertEqual(peer["namespaceSelector"], dict(matchLabels=labels))
            self.assertEqual(set(peer), {"namespaceSelector", "podSelector"})
            self.assertEqual(policy["spec"]["ingress"][0]["ports"], [{"protocol": "TCP", "port": 9411}])
            self.assertEqual(peer["podSelector"], allow["spec"]["selector"])
            self.assertNotEqual(peer["podSelector"], deny["spec"]["selector"])
            self.assertNotIn(z.LABEL, allow["spec"]["selector"]["matchLabels"])
            self.assertNotIn("zipkin-check", json.dumps(self.items))
        for ns, run in [("ai", "123456789abc"), ("central", "*")]:
            with self.assertRaises(ValueError):
                list(fixtures(ns, run))
