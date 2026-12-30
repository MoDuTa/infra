"""Pure read-path and offline deployment contracts."""
import copy
import json
from pathlib import Path
import re
import tempfile
import unittest
import yaml

import bundle
from capacity import plan
from scrapes import backend
from stream.collector import state, measure, routes, SUFFIXES
from stream.exercise import INVENTORY, EXPECTED
from stream.policy import rules, AM
from stream.review import candidate, delivery_contract
from stream.routing import routing
from stream.views import views

TOPIC = INVENTORY[0][3]
IMAGE = "registry.invalid/observer@sha256:"+"a"*64


class Fake:
    def __init__(self, status="STABLE", values=(1, 8, 6)):
        self.status = status
        self.values = values

    def metadata(self, topics):
        return dict.fromkeys(topics, 2)

    def count(self, size):
        return size

    def offsets(self, group, parts):
        return self.status, dict.fromkeys(parts, self.values)


class Observer(unittest.TestCase):
    def sample(self, admin):
        points, ok = measure(admin, routes(INVENTORY))
        self.assertEqual(len(set(points)), len(points))
        return "".join(points), ok

    def test_quiescent(self):
        text, valid = self.sample(Fake("EMPTY", (2, 9, 9)))
        self.assertTrue(valid)
        self.assertRegex(text, r"group_active.+ 0\n")
        self.assertRegex(text, r"lag.+ 0\n")

    def test_active(self):
        text, valid = self.sample(Fake())
        self.assertTrue(valid)
        for key, value in [("log_start", 1), ("log_end", 8), ("committed", 6), ("lag", 2), ("group_active", 1)]:
            self.assertRegex(text, key+r".+ "+str(value)+"\n")

    def test_invalid_offsets(self):
        for triple, reason in [((0, 3, -1001), "uncommitted"), ((3, 4, 2), "expired"), ((0, 4, 5), "invalid"),
                               ((2, 1, 1), "bounds"), ((-1, 1, 0), "bounds"), ((0, 0, -2), "invalid")]:
            self.assertEqual(state(*triple), reason)
            text, valid = self.sample(Fake(values=triple))
            self.assertFalse(valid)
            self.assertNotIn("_lag", text)
            self.assertIn(reason, text)

    def test_rebalance_and_new(self):
        for status, key in [("DEAD", "new_group"), ("PREPARING_REBALANCING", "rebalance")]:
            text, valid = self.sample(Fake(status))
            self.assertFalse(valid)
            self.assertIn(key, text)
            self.assertNotIn("_lag", text)

    def test_partial(self):
        admin = Fake()
        admin.offsets = lambda group, parts: ("STABLE", {(TOPIC, 0): (0, 5, 3)})
        text, valid = self.sample(admin)
        self.assertFalse(valid)
        self.assertIn('reason="partition"', text)
        self.assertEqual(text.count("_lag{"), 1)

    def test_metadata(self):
        admin = Fake()
        admin.metadata = lambda topics: {}
        text, valid = self.sample(admin)
        self.assertFalse(valid)
        self.assertIn("metadata", text)
        self.assertNotIn("_lag", text)

    def test_authorization(self):
        class Denied:
            def name(self):
                return "GROUP_AUTHORIZATION_FAILED"
        class Private(Fake):
            def metadata(self, topics):
                raise ValueError(Denied())
        text, valid = self.sample(Private())
        self.assertFalse(valid)
        self.assertIn("access", text)
        self.assertNotIn("broker_up", text)
        self.assertNotIn("Denied", text)

    def test_transport_vs_denied(self):
        class Timeout(Fake):
            def metadata(self, topics):
                raise TimeoutError()
        admin = Timeout()
        text, valid = self.sample(admin)
        self.assertFalse(valid)
        self.assertIn("broker_up 0", text)
        admin.auth_failed = True
        text, valid = self.sample(admin)
        self.assertFalse(valid)
        self.assertNotIn("broker_up", text)
        self.assertIn("access", text)

    def test_dynamic_mismatch(self):
        admin = Fake()
        admin.metadata = lambda topics: {t: (4 if t.endswith("dlt") else 2) for t in topics}
        text, valid = self.sample(admin)
        self.assertTrue(valid)
        self.assertEqual(len(re.findall(r"partition_mismatch.+ 1\n", text)), 1)
        self.assertEqual(len(re.findall(r"partition_mismatch.+ 0\n", text)), 4)

    def test_derived(self):
        items = copy.deepcopy(INVENTORY)
        items[0][-1].update({"dlt": "mileage-central-dlt-replay", "retry-1000": "mileage-central-retry-1000"})
        points, valid = measure(Fake(), routes(items))
        self.assertTrue(valid)
        groups = [p for p in points if "_lag{" in p]
        for kind in ("retry", "replay", "main"):
            self.assertEqual(sum(f'kind="{kind}"' in line for line in groups), 2)

    def test_closed_inventory(self):
        for row in [[], INVENTORY*2, [["region-003", *INVENTORY[0][1:]]], [[*INVENTORY[0][:4], {}]],
                    [[*INVENTORY[0][:3], 'untrusted"sample', INVENTORY[0][-1]]]]:
            with self.assertRaises(ValueError):
                routes(row)

    def test_label_contract(self):
        names = [TOPIC+".mileage-central."+k for k in SUFFIXES]
        filters = backend(names)["metric_relabel_configs"]
        rule, = [r for r in filters if r.get("source_labels") == ["__name__", "to", "topic"]]
        pairs = [("dlt" if t.endswith("dlt") else "retry")+";"+t for t in names]
        for suffix in pairs:
            self.assertTrue(re.fullmatch(rule["regex"], "moduta_event_moved_total;"+suffix))
        for suffix in ["dlt;private", "retry;"+names[-1], "dlt;"+names[-1]+".extra", "dlt;"]:
            self.assertFalse(re.fullmatch(rule["regex"], "moduta_event_moved_total;"+suffix))
        for field in ("topic", "to", "gc", "cause", "action"):
            self.assertTrue(re.fullmatch(filters[-1]["regex"], field))

    def test_no_side_effects(self):
        text = Path(__file__).with_name("collector.py").read_text()
        for method in ("create_topics(", ".commit(", "produce(", "alter_", ".subscribe(", "Consumer("):
            self.assertNotIn(method, text)


class Review(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = candidate(["10.0.1.2"], {"node": "10.0.2.3"}, INVENTORY, EXPECTED, IMAGE)
        with tempfile.TemporaryDirectory() as tmp:
            bundle.write(Path(tmp), cls.data)
            cls.docs = bundle.render(tmp)

    def test_schema(self):
        bundle.validate_documents(self.docs+list(bundle.review("a"*40)), bundle.schemas())
        self.assertEqual(len(self.docs), 26)

    def test_off(self):
        bundle.verify()
        core = bundle.files()
        self.assertNotIn("alerting", yaml.safe_load(core["prometheus.yml"]))
        self.assertNotIn("observer", core["kustomization.yaml"])
        self.assertNotIn("alert:", core["rules.yml"])
        self.assertNotIn("url_file", self.data["alert.yml"])
        self.assertFalse(any(r.keys()-{"name"} for r in routing()["receivers"]))

    def test_egress(self):
        for doc in self.docs:
            name = doc["metadata"]["name"]
            if doc["kind"] == "NetworkPolicy":
                if name in ("observer", "alertmanager"):
                    self.assertEqual(doc["spec"]["egress"], [])
                for rule in doc["spec"]["egress"]:
                    self.assertNotIn(9092, [v["port"] for v in rule["ports"]])
                    if rule["ports"][0]["port"] == 8080:
                        self.assertEqual(rule["to"], [bundle.peer("monitoring", bundle.label(bundle.KSM))])
            if doc["kind"] == "Service":
                self.assertEqual(doc["spec"]["type"], "ClusterIP")

    def test_containers(self):
        for doc in self.docs:
            if doc["kind"] != "Deployment" or doc["metadata"]["name"] not in ("observer", "alertmanager"):
                continue
            pod = doc["spec"]["template"]["spec"]
            self.assertFalse(pod["automountServiceAccountToken"])
            self.assertTrue(pod["securityContext"]["runAsNonRoot"])
            container, = pod["containers"]
            self.assertIn(container["image"], (AM, IMAGE))
            self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
            self.assertEqual(container["securityContext"]["capabilities"]["drop"], ["ALL"])
            self.assertTrue(all(probe+"Probe" in container for probe in ("startup","readiness","liveness")))

    def test_contract(self):
        preview = delivery_contract()
        self.assertTrue(preview["mount"]["readOnly"])
        for target in preview["config"]["receivers"][1:]:
            item, = target["discord_configs"]
            self.assertNotIn("webhook_url", item)
            self.assertTrue(item["send_resolved"])
            self.assertEqual(item["webhook_url_file"], "/run/notify/"+target["name"])

    def test_unapproved(self):
        for expected, image in [(EXPECTED, "image:latest"), ([], IMAGE), (EXPECTED[:-1], IMAGE),
                                ([*EXPECTED, ("region-003", "rental", True)], IMAGE)]:
            with self.assertRaises(ValueError):
                candidate(["10.0.1.1"], {"node": "10.0.2.2"}, INVENTORY, expected, image)

    def test_resource_margin(self):
        data = plan()["monitoring"]["stream"]
        for key, cpu in dict(core=150, observer=75, alerts=100, both=25, full=-25, restart=-100,
                             replace=-275, overlap=-500, recover=-50).items():
            self.assertEqual(data[key]["free"][0][0], cpu)
            self.assertEqual(data[key]["fits"], cpu >= 0)
        self.assertEqual(data["full"]["demand"], [1625,4496,18])
        self.assertEqual(data["full"]["limits"], [6500,9576])
        self.assertTrue(data["maximum"]["fits"])

    def test_views(self):
        self.assertEqual(len(views()), 2)
        for payload in views().values():
            board = json.loads(payload)
            self.assertEqual(len(board["templating"]["list"]), 8)
            for panel in board["panels"]:
                self.assertEqual(panel["fieldConfig"]["defaults"]["noValue"], "자료 없음")
                self.assertNotIn("or vector(0)", panel["targets"][0]["expr"])

    def test_routing(self):
        cfg = routing()
        self.assertEqual(len(cfg["route"]["routes"]), 4)
        self.assertIn("consumer_group", cfg["inhibit_rules"][0]["equal"])
        self.assertEqual(cfg["route"]["repeat_interval"], "4h")
        self.assertNotIn("http://", str(cfg))

    def test_alert_contract(self):
        for entry in rules(EXPECTED)["groups"][-1]["rules"]:
            self.assertTrue(entry["for"])
            self.assertIn(entry["labels"]["team"], ("backend","infra"))
            self.assertIn(entry["labels"]["severity"], ("warning","critical"))
            for name in ("summary", "value", "started", "action", "impact", "duration", "runbook_url","recovery"):
                self.assertTrue(entry["annotations"][name])
