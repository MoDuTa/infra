"""Only discovered by the dedicated metrics job (no package marker)."""
import json
import re
import tempfile
import unittest
from pathlib import Path

import bundle as b
from boards import dashboards, gc_change, UID, SOURCE
from lab import synthetic
from capacity import plan, ingestion
from catalog import UNITS, workload
from scrapes import zipkin_review, config, REGIONS, BACKENDS, STATE_METRICS

NODES = {"test-node": "10.0.5.10"}
API = ["10.0.2.10"]


class Contract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = b.render(b.BASE/"runtime")
        with tempfile.TemporaryDirectory() as tmp:
            b.write(Path(tmp), b.files(API, NODES))
            cls.extra = b.render(tmp)

    def test_render_and_schema(self):
        b.verify()
        self.assertEqual(len(self.core), 12)
        self.assertEqual(len(self.extra), 16)
        schemas = b.schemas()
        for items in [self.core, self.extra, list(b.permissions(NODES)), list(b.review("a"*40))]:
            b.validate_documents(items, schemas)

    def test_runtime_scope(self):
        for x in self.core+self.extra:
            self.assertEqual(x["metadata"]["namespace"], "monitoring")
            self.assertIn(x["kind"], ["ConfigMap", "Deployment", "ServiceAccount", "Service", "NetworkPolicy"])
            if x["kind"] == "Service":
                self.assertEqual(x["spec"]["type"], "ClusterIP")
                self.assertNotIn("externalIPs", x["spec"])

    def test_pins_and_capacity(self):
        for x in self.extra:
            if x["kind"] != "Deployment":
                continue
            app = x["metadata"]["name"]
            self.assertEqual(x["spec"]["strategy"]["type"], "Recreate")
            self.assertEqual(x["spec"]["replicas"], 1)
            pod = x["spec"]["template"]["spec"]
            self.assertEqual(pod["nodeSelector"], {"moduta.io/role": "platform"})
            self.assertEqual(pod["serviceAccountName"], app)
            self.assertNotIn("initContainers", pod)
            c, = pod["containers"]
            self.assertRegex(c["image"], r":v?\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$")
            self.assertEqual(c["resources"], b.SIZES[app].resources())
            self.assertFalse(c["securityContext"]["allowPrivilegeEscalation"])
            self.assertTrue(c["securityContext"]["readOnlyRootFilesystem"])
            self.assertEqual(c["securityContext"]["capabilities"]["drop"], ["ALL"])

    def test_no_bootstrap_access(self):
        for x in self.core:
            if x["kind"] == "Deployment":
                pod = x["spec"]["template"]["spec"]
                self.assertFalse(pod["automountServiceAccountToken"])
                self.assertNotIn("hostNetwork", pod)
            if x["kind"] == "ServiceAccount":
                self.assertFalse(x["automountServiceAccountToken"])
        self.assertEqual([i["job_name"] for i in config()["scrape_configs"]], ["prometheus", "grafana"])

    def test_grafana_credentials(self):
        pod = b.deployment("grafana", False)["spec"]["template"]["spec"]
        secret, = [v["secret"] for v in pod["volumes"] if "secret" in v]
        self.assertEqual(secret["secretName"], "grafana-runtime")
        self.assertFalse(secret.get("optional"))
        self.assertEqual({k["key"] for k in secret["items"]}, {"password", "key"})
        self.assertNotIn("GF_SECURITY_ADMIN_PASSWORD", b.GRAFANA)
        self.assertEqual(b.GRAFANA["GF_AUTH_ANONYMOUS_ENABLED"], "false")
        self.assertEqual(b.GRAFANA["GF_USERS_ALLOW_SIGN_UP"], "false")

    def test_no_broad_roles(self):
        for item in b.permissions(NODES):
            for rule in item.get("rules", []):
                self.assertTrue(set(rule["resources"]) <= {"nodes", "pods", "deployments", "nodes/metrics"})
                if rule["resources"] == ["nodes/metrics"]:
                    self.assertEqual(rule["resourceNames"], list(NODES))
                    self.assertEqual(rule["verbs"], ["get"])
                else:
                    self.assertEqual(rule["verbs"], ["list", "watch"])
                    if rule["resources"] != ["nodes"]:
                        self.assertIn(item["metadata"]["namespace"], REGIONS)

    def test_no_unapproved_ingress(self):
        for app, allowed in [("prometheus", "grafana"), ("grafana", "prometheus"),
                             ("kube-state-metrics", "prometheus")]:
            rule, = b.policy(app, API, NODES)["spec"]["ingress"]
            self.assertEqual(rule["from"], [b.peer("monitoring", b.label(allowed))])
            self.assertEqual(rule["ports"], [{"port": b.PORTS[app], "protocol": "TCP"}])

    def test_separate_zipkin_review(self):
        self.assertEqual(zipkin_review()["metrics_path"], "/prometheus")
        for nodes in [None, NODES]:
            self.assertNotIn("zipkin", str(config(nodes)))

    def test_egress(self):
        for app in b.PORTS:
            rules = b.policy(app, API, NODES)["spec"]["egress"]
            self.assertEqual({p["protocol"] for p in rules[0]["ports"]}, {"UDP", "TCP"})
            for rule in rules:
                for dest in rule["to"]:
                    if "ipBlock" in dest:
                        self.assertIn(dest["ipBlock"]["cidr"], ["10.0.2.10/32", "10.0.5.10/32"])
                    else:
                        self.assertEqual(set(dest), {"namespaceSelector", "podSelector"})
            self.assertNotIn("9411", str(rules))
        self.assertNotIn("8080", str(b.policy("prometheus", (), None)))

    def test_private_only(self):
        for ip in ("0.0.0.0/0", "0.0.0.0", "169.254.169.254", "8.8.8.8", "10.0.5.10"):
            with self.assertRaises(ValueError):
                b.files([ip], NODES)
        with self.assertRaises(ValueError):
            b.files(API)

    def test_resource_metrics(self):
        job = config(NODES)["scrape_configs"][-1]
        self.assertEqual(job["scheme"], "https")
        self.assertEqual(job["metrics_path"], "/metrics/resource")
        self.assertNotIn("insecure_skip_verify", job["tls_config"])
        self.assertFalse(job["follow_redirects"])
        self.assertIn("kube_pod_container_resource_limits", STATE_METRICS)
        self.assertIn("kube_node_status_condition", STATE_METRICS)

    def test_pod_discovery(self):
        job = config(NODES)["scrape_configs"][2]
        self.assertEqual(job["kubernetes_sd_configs"][0]["role"], "pod")
        self.assertEqual(len(set(BACKENDS)), 26)
        self.assertNotIn(("central", "admin-web"), BACKENDS)
        self.assertEqual(len(UNITS), 27)
        self.assertEqual(sum(u.db for u in UNITS.values()), 25)
        for u in UNITS.values():
            if u.key == "admin-web":
                continue
            deploy, = [d for d in workload(u) if d["kind"] == "Deployment"]
            c, = deploy["spec"]["template"]["spec"]["containers"]
            self.assertEqual(c["ports"], [{"name": "http", "containerPort": 8080}])
            self.assertRegex(f"{u.namespace};{u.labels[b.LABEL]};{c['name']}",
                             "^("+job["relabel_configs"][2]["regex"]+")$")

    def test_replica_filter(self):
        job = config(NODES)["scrape_configs"][2]
        rules = job["relabel_configs"]
        def accept(phase, port, scope):
            return all(re.fullmatch(r["regex"], val) for r, val in zip(rules[:3], (phase, port, scope)))
        ok = ("Running;true;false", "http;8080;TCP", "central;rental;rental")
        self.assertTrue(accept(*ok))
        for i, wrong in [(0,"Running;false;false"), (0,"Running;true;true"), (1,"other;8080;TCP"),
                         (1,"http;9090;TCP"), (2,"central;station;station"), (2,"region-003;rental;rental"),
                         (2,"central;rental;sidecar")]:
            bad = list(ok)
            bad[i] = wrong
            self.assertFalse(accept(*bad))
        self.assertIn("pod", [r.get("target_label") for r in rules])
        self.assertEqual({r["replacement"] for r in rules if r.get("target_label") == "region"},
                         {"central","001","002","platform"})

    def test_label_contract(self):
        rules = config(NODES)["scrape_configs"][2]["metric_relabel_configs"]
        for k in ["traceId", "eventId", "email", "session", "requestId", "user", "token", "bikeId"]:
            self.assertIsNone(re.fullmatch(rules[-1]["regex"], k))
        for field, unsafe in [("uri", "/user/123"), ("uri", "/?token=example"), ("id", "person@example.invalid"),
                              ("status", "5999"), ("pool", "tenant-user")]:
            guard, = [r for r in rules if r.get("source_labels") == [field]]
            self.assertIsNone(re.fullmatch(guard["regex"], unsafe))

    def test_gc_source_contract(self):
        cfg = config(NODES)
        backend = cfg["scrape_configs"][2]
        self.assertEqual(synthetic()["scrape_configs"][2]["metric_relabel_configs"],
                         backend["metric_relabel_configs"])
        self.assertEqual(backend["target_limit"], 78)
        for key, value in [("sample_limit", 5000), ("target_limit", 12), ("label_limit", 32),
                           ("label_value_length_limit", 128)]:
            self.assertEqual(cfg["global"][key], value)

    def test_gc_identity_and_legacy(self):
        rules = config(NODES)["scrape_configs"][2]["metric_relabel_configs"]
        for field, labels in [("gc", ["G1 Young Generation", "Copy", "PS MarkSweep"]),
                              ("cause", ["G1 Evacuation Pause", "System.gc()", "Allocation Failure"]),
                              ("action", ["end of minor GC", "end of major GC"])]:
            self.assertRegex(field, "^("+rules[-1]["regex"]+")$")
            guard, = [r for r in rules if r.get("source_labels") == [field]]
            self.assertEqual(guard["action"], "keep")
            for label in ["", *labels]:
                self.assertIsNotNone(re.fullmatch(guard["regex"], label))
            for invalid in ["unknown", "event-123", "user@example.invalid", "SystemXgc()", "x"*160]:
                self.assertIsNone(re.fullmatch(guard["regex"], invalid))

    def test_gc_labels_confined_to_pause_metrics(self):
        rules = config(NODES)["scrape_configs"][2]["metric_relabel_configs"]
        for field in ["gc", "action", "cause"]:
            clear, = [r for r in rules if r.get("target_label") == field]
            self.assertEqual((clear["action"], clear["replacement"], clear["source_labels"]),
                             ("replace", "", ["__name__"]))
            for name in ["http_server_requests_seconds_bucket", "jvm_threads_live_threads",
                         "jvm_memory_used_bytes", "hikaricp_connections_active"]:
                self.assertIsNotNone(re.fullmatch(clear["regex"], name))
            for suffix in ["count", "sum"]:
                self.assertIsNone(re.fullmatch(clear["regex"], "jvm_gc_pause_seconds_"+suffix))

    def test_gc_dashboard_units_and_filters(self):
        panels = json.loads(dashboards()["moduta-runtime.json"])["panels"]
        by_title = {p["title"]: p for p in panels}
        for label, suffix, unit in [("횟수", "count", "short"), ("누적 시간", "sum", "s")]:
            panel = by_title["GC "+label+" · 5분"]
            self.assertEqual(panel["fieldConfig"]["defaults"]["unit"], unit)
            expr = panel["targets"][0]["expr"]
            self.assertEqual(expr, gc_change(suffix))
            self.assertIn("sum by (namespace,service,region) (increase(jvm_gc_pause_seconds_"+suffix, expr)
            for key in ("environment", "region", "namespace", "pod", "service"):
                self.assertIn(key+'=~"$'+key+'"', expr)

    def test_board_contract(self):
        boards = [json.loads(v) for v in dashboards().values()]
        self.assertEqual(len({doc["uid"] for doc in boards}), 4)
        self.assertEqual(UID, "moduta-prometheus")
        for doc in boards:
            self.assertEqual(len(set(p["id"] for p in doc["panels"])), len(doc["panels"]))
            self.assertEqual({v["name"] for v in doc["templating"]["list"]},
                             {"namespace", "region", "pod", "environment", "service"})
            for panel in doc["panels"]:
                self.assertEqual(panel["datasource"], SOURCE)
                self.assertEqual(panel["targets"][0]["datasource"], SOURCE)
                if "비율" in panel["title"]:
                    self.assertEqual(panel["fieldConfig"]["defaults"]["max"], 1)
                self.assertNotIn("or vector(0)", panel["targets"][0]["expr"])

    def test_project(self):
        project, app = b.review("1"*40)
        self.assertFalse(project["spec"]["clusterResourceWhitelist"])
        self.assertEqual(app["spec"]["destination"]["namespace"], "monitoring")
        self.assertEqual(app["spec"]["source"]["path"], "kubernetes/metrics/runtime")
        self.assertFalse(any(app["spec"]["syncPolicy"]["automated"].values()))
        for key in ["main", "develop", "*", "0"*40, "abc1234"]:
            with self.assertRaises(ValueError):
                b.review(key)

    def test_capacity(self):
        m = plan()["monitoring"]
        self.assertEqual(m["planned"], m["core"])
        self.assertEqual(m["core"]["demand"], [1450, 4112, 15])
        self.assertEqual(m["before"]["demand"], [1100, 2832, 13])
        self.assertEqual(m["extended"]["free"], [[100, 2416, 13]])
        self.assertEqual(m["extended"]["limits"], [6050, 9064])
        self.assertEqual(m["prometheusOverlap"]["free"], [[-150, 1392, 12]])
        self.assertEqual(m["simultaneous"]["free"], [[-300, 1008, 10]])
        self.assertEqual(m["restartStressFreeMi"], 1008)

    def test_agents_per_worker(self):
        m = plan()["monitoring"]
        for key, groups in m["extendedClusters"].items():
            for name, group in groups.items():
                agents = m["hypotheticalAgents"][key][name]
                for before, after in zip(group["free"], agents["free"], strict=True):
                    self.assertEqual([a-b for a,b in zip(before,after)], [50,64,1])
        self.assertEqual(m["extendedClusters"]["base"]["central"]["free"], [[-1100,-3072,3]])

    def test_growth(self):
        self.assertEqual(ingestion(65,500)["samples"], 23400000)
        self.assertGreater(ingestion(100,2000)["activeSeries"], ingestion(65,500)["activeSeries"])
        with self.assertRaises(ValueError):
            ingestion(0,1)

    def mutate(self, filename, before, after):
        with tempfile.TemporaryDirectory() as tmp:
            data = b.sources()
            self.assertIn(before, data[filename])
            data[filename] = data[filename].replace(before, after)
            b.write(Path(tmp), data)
            with self.assertRaises(ValueError):
                b.verify(Path(tmp))

    def test_exposure(self):
        self.mutate("runtime/prometheus.yaml", "ClusterIP", "NodePort")

    def test_wrong_source(self):
        self.mutate("runtime/moduta-api.json", UID, "untrusted")

    def test_duplicate_dashboard(self):
        self.mutate("runtime/moduta-api.json", "moduta-api", "moduta-runtime")

    def test_wrong_network(self):
        self.mutate("runtime/grafana.yaml", "port: 9090", "port: 9411")

    def test_wrong_privilege(self):
        self.mutate("runtime/grafana.yaml", "allowPrivilegeEscalation: false", "allowPrivilegeEscalation: true")

    def test_wrong_project(self):
        self.mutate("review/project.yaml", "namespace: monitoring", "namespace: default")

    def test_password(self):
        self.mutate("runtime/grafana.yaml", "GF_SECURITY_ADMIN_PASSWORD__FILE", "GF_SECURITY_ADMIN_PASSWORD")

    def test_unpinned(self):
        self.mutate("runtime/prometheus.yaml", b.IMAGES[b.PROM], "prom/prometheus:latest")

    def test_memory(self):
        self.mutate("runtime/prometheus.yaml", "1024Mi", "512Mi")

    def test_unapproved_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            b.write(Path(tmp), dict(b.sources(), **{"runtime/extra.yaml": "kind: Secret"}))
            with self.assertRaises(ValueError):
                b.verify(Path(tmp))
