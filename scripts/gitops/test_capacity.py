"""Focused offline tests. Also see Inventory for real Kustomize / OpenAPI checks."""
import copy
import unittest

import yaml

from capacity import Size, capacity, check_proposal, group, inventory, patches, plan
from catalog import ROOT, UNITS, workload
from manifests import decode, desired, resources


def preview(unit, restore=False):
    # In-memory unit fixtures only. CI independently renders the actual overlays.
    docs = workload(unit)
    if restore:
        docs = [doc for doc in docs if doc["kind"] != "Job"]
    entries = patches(unit, restore)
    for doc in docs:
        doc["metadata"]["namespace"] = unit.namespace
        pod = doc["spec"]["template"]["spec"]
        pod["nodeSelector"]["moduta.io/role"] = unit.role
        entry, = [x for x in entries if x["target"]["kind"] == doc["kind"]]
        for op in yaml.safe_load(entry["patch"]):
            if op["op"] != "add":
                raise ValueError("unexpected patch")
            if op["path"] == "/spec/template/spec/containers/0/resources":
                pod["containers"][0]["resources"] = op["value"]
            elif op["path"] == "/spec/template/spec/topologySpreadConstraints":
                pod["topologySpreadConstraints"] = op["value"]
            elif op["path"] == "/spec/template/spec/topologySpreadConstraints/-":
                pod["topologySpreadConstraints"].append(op["value"])
            else:
                raise ValueError("unexpected target")
    return docs


class CapacityDesign(unittest.TestCase):
    def test_inventory_and_jobs(self):
        rows = [r for r in inventory() if r["kind"] == "app"]
        self.assertEqual({r["role"] + "/" + r["name"] for r in rows}, set(UNITS))
        self.assertEqual((len(rows), sum(r["count"] for r in rows), sum(r["db"] for r in rows)), (27, 54, 25))
        self.assertEqual(sum(r["count"] for r in inventory() if r["name"].startswith("argocd-")), 7)
        self.assertEqual(sum(r["count"] for r in inventory() if r["role"] == "ai"), 1)
        self.assertEqual(sum(r["count"] for r in inventory() if r["role"] == "platform"), 15)
        self.assertEqual(sum(r["count"] for r in inventory()), 70)

    def test_plan_has_no_release_side_effect(self):
        original = resources(ROOT)
        decode(original)
        baseline = desired({})
        plan()
        for u in UNITS.values():
            patches(u)
        self.assertEqual(original, resources(ROOT))
        self.assertEqual(baseline, desired({}))

    def test_all_units(self):
        for u in UNITS.values():
            with self.subTest(u.id):
                check_proposal(u, preview(u))
                if u.db:
                    check_proposal(u, preview(u, True), True)

    def test_restore_does_not_reintroduce_job(self):
        u = UNITS["seoul/rental-regional"]
        self.assertEqual([x["target"]["kind"] for x in patches(u, True)], ["Deployment"])
        with self.assertRaisesRegex(ValueError, "inventory"):
            check_proposal(u, preview(u), True)

    def test_only_database_units_can_restore(self):
        for uid in ("central/gateway", "central/admin-web"):
            u = UNITS[uid]
            with self.subTest(uid), self.assertRaisesRegex(ValueError, "DB unit"):
                patches(u, True)
            with self.subTest(uid), self.assertRaisesRegex(ValueError, "DB unit"):
                check_proposal(u, preview(u), True)

    def test_single_presync_attempt(self):
        u = UNITS["seoul/rental-regional"]
        for key, value in (("completions", 2), ("parallelism", 2), ("backoffLimit", 1),
                           ("activeDeadlineSeconds", 600)):
            docs = preview(u)
            docs[1]["spec"][key] = value
            with self.subTest(key), self.assertRaisesRegex(ValueError, "migration"):
                check_proposal(u, docs)
        for key in ("hook", "hook-delete-policy"):
            docs = preview(u)
            del docs[1]["metadata"]["annotations"]["argocd.argoproj.io/" + key]
            with self.subTest(key), self.assertRaisesRegex(ValueError, "migration"):
                check_proposal(u, docs)

    def test_placement_and_spread_drift(self):
        u = UNITS["central/gateway"]
        for change in ("zone", "selector", "skew", "hard", "worker", "replicas", "surge", "type", "unavailable"):
            docs = preview(u)
            d = docs[0]["spec"]
            p = d["template"]["spec"]
            spread = p["topologySpreadConstraints"]
            if change == "zone":
                spread.pop(0)
            if change == "selector":
                spread[-1]["labelSelector"]["matchLabels"] = {"app": "other"}
            if change == "skew":
                spread[-1]["maxSkew"] = 2
            if change == "hard":
                spread[-1]["whenUnsatisfiable"] = "DoNotSchedule"
            if change == "worker":
                p["nodeSelector"]["moduta.io/role"] = "seoul"
            if change == "replicas":
                d["replicas"] = 1
            if change == "surge":
                d["strategy"]["rollingUpdate"]["maxSurge"] = 2
            if change == "type":
                d["strategy"]["type"] = "Recreate"
            if change == "unavailable":
                d["strategy"]["rollingUpdate"]["maxUnavailable"] = 1
            with self.subTest(change), self.assertRaises(ValueError):
                check_proposal(u, docs)

    def test_missing_resources_and_cross_tenant(self):
        u = UNITS["daejeon/station"]
        for i in (0, 1):
            for field in ("limits", "requests"):
                docs = preview(u)
                del docs[i]["spec"]["template"]["spec"]["containers"][0]["resources"][field]
                with self.assertRaisesRegex(ValueError, "resource"):
                    check_proposal(u, docs)
            docs = preview(u)
            docs[i]["metadata"]["namespace"] = "region-001"
            with self.assertRaisesRegex(ValueError, "placement"):
                check_proposal(u, docs)

    def test_sizes_require_positive_integer_request_within_limit(self):
        for invalid in ((0, 384, 500, 768), (True, 384, 500, 768), (501, 384, 500, 768),
                        (100, 769, 500, 768), (100, -1, 500, 768)):
            with self.assertRaises(ValueError):
                Size(*invalid).resources()

    def test_group_limits_do_not_determine_scheduling(self):
        case = plan()["scenarios"]["central-two"]
        self.assertEqual(case["central"]["limits"], [13500, 19456])
        self.assertGreater(case["central"]["limits"][1], 2 * case["central"]["budget"][1])
        self.assertTrue(case["central"]["fits"])

    def test_java_memory_sensitivity(self):
        rows = copy.deepcopy(inventory())
        for r in rows:
            if r["kind"] == "app" and r["name"] != "admin-web":
                r["mem"] = 512
        self.assertEqual(capacity(group("central"), rows, 2)["free"], [[250, 256, 16]] * 2)
        self.assertFalse(capacity(group("seoul"), rows, 1)["fits"])
        self.assertFalse(capacity(group("central"), rows, 2)["rollout"]["billing"]["job"])
        self.assertTrue(capacity(group("daejeon"), rows, 2)["fits"])

    def test_steady_demand(self):
        base = plan()["scenarios"]["base"]
        self.assertEqual(base["central"]["demand"], [2700, 9728, 26])
        self.assertEqual(base["central"]["free"], [[-1100, -3072, 3]])
        self.assertFalse(base["central"]["fits"])
        self.assertFalse(base["central"]["rollout"]["account"]["job"])
        for name in ("seoul", "daejeon"):
            self.assertEqual(base[name]["demand"], [1400, 5632, 14])
            self.assertEqual(base[name]["free"], [[200, 1024, 15]])

    def test_replica_distribution_and_service_isolation(self):
        cases = plan()["scenarios"]
        for name, n in (("base", 5), ("central-two", 6), ("expanded", 10)):
            self.assertEqual(sum(g["workers"] for g in cases[name].values()), n)
            for role, item in cases[name].items():
                self.assertEqual(item["demand"], cases["base"][role]["demand"])
                self.assertEqual([sum(x) for x in zip(*item["used"])], item["demand"])
        self.assertEqual(cases["central-two"]["central"]["used"], [[1350, 4864, 13]] * 2)
        self.assertTrue(all(item["fits"] for item in cases["central-two"].values()))
        self.assertTrue(all(item["fits"] for item in cases["expanded"].values()))

    def test_surge_and_draining_are_separate(self):
        cases = plan()["scenarios"]
        regions = cases["central-two"]["seoul"]["rollout"]
        self.assertTrue(all(x["job"] and x["surge"] and x["overlapTwo"] and not x["stressThree"] for x in regions.values()))
        self.assertTrue(all(x["stressThree"] for x in cases["expanded"]["daejeon"]["rollout"].values()))
        gateway = cases["expanded"]["central"]["rollout"]["gateway"]
        self.assertEqual(gateway, dict(job=None, surge=True, overlapTwo=True, stressThree=False))

    def test_one_large_pod_cannot_pool_two_nodes(self):
        rows = copy.deepcopy(inventory())
        next(r for r in rows if r["kind"] == "ai").update(mem=3200, memLimit=4096)
        self.assertFalse(capacity(group("ai"), rows, 2)["fits"])

    def test_ai_and_controller_overlap(self):
        cases = plan()["scenarios"]
        self.assertEqual(cases["expanded"]["platform"]["free"], [[875, 4632, 21], [875, 4568, 22]])
        self.assertEqual(cases["expanded"]["ai"]["free"], [[1100, 1024, 10], [1600, 3072, 11]])
        rows = inventory()
        for r in rows:
            if r["name"] in ("ai-inference", "aws-load-balancer-controller"):
                r["count"] += 1
        self.assertEqual(capacity(group("ai"), rows, 1)["free"], [[600, -1024, 9]])
        self.assertTrue(capacity(group("ai"), rows, 2)["fits"])
        self.assertEqual(capacity(group("platform"), rows, 1)["free"], [[50, 2344, 13]])

    def test_zipkin_baseline_and_removal(self):
        rows = [r for r in inventory() if r["name"] != "zipkin"]
        self.assertEqual(sum(r["count"] for r in rows), 69)
        case = plan()["platformCases"]["withoutZipkin"]
        self.assertEqual(case, capacity(group("platform"), rows, 1))
        self.assertEqual(case["demand"], [1350, 3600, 14])
        self.assertEqual(case["free"], [[250, 3056, 15]])
        self.assertEqual(capacity(group("platform"), rows, 2)["free"], [[975, 5144, 22], [875, 4568, 22]])
        next(r for r in rows if r["name"] == "aws-load-balancer-controller")["count"] += 1
        self.assertEqual(capacity(group("platform"), rows, 1)["free"], [[150, 2856, 14]])

    def test_zipkin_pressure(self):
        cases = plan()["platformCases"]
        self.assertEqual(cases["steady"], plan()["scenarios"]["base"]["platform"])
        self.assertEqual(cases["steady"]["demand"], [1450, 4112, 15])
        self.assertEqual(cases["steady"]["free"], [[150, 2544, 14]])
        self.assertEqual(cases["controllerSurge"]["free"], [[50, 2344, 13]])
        self.assertEqual(cases["zipkinOverlap"]["free"], [[50, 2032, 13]])
        self.assertEqual(cases["simultaneous"]["free"], [[-50, 1832, 12]])
        self.assertFalse(cases["simultaneous"]["fits"])
        self.assertEqual(cases["twoNodes"], plan()["scenarios"]["expanded"]["platform"])
        self.assertEqual([b-a for a, b in zip(cases["withoutZipkin"]["limits"],
                                              cases["steady"]["limits"])], [500, 1024])
        self.assertEqual({r["name"] for r in inventory() if r["name"] in ("prometheus", "grafana")},
                         {"prometheus", "grafana"})

    def test_platform_exhaustion(self):
        for key, n in (("cpu", 1849), ("mem", 5647), ("pods", 20)):
            with self.subTest(key):
                self.assertFalse(capacity(dict(group("platform"), **{key: n}), inventory(), 1)["fits"])
        for key in ("cpu", "mem", "cpuLimit", "memLimit"):
            rows = inventory()
            next(r for r in rows if r["name"] == "zipkin")[key] = 0
            with self.assertRaises(ValueError):
                capacity(group("platform"), rows, 1)

    def test_invalid_reserves_and_adjusted_inputs(self):
        g = group("seoul")
        for field, value in (("reserveCpu", -1), ("reserveMem", g["mem"]), ("reservePods", False)):
            with self.subTest(field), self.assertRaises(ValueError):
                capacity(dict(g, **{field: value}), inventory(), 1)
        for field, value in (("cpu", 0), ("mem", 769), ("count", -1), ("count", True)):
            rows = inventory()
            next(r for r in rows if r["role"] == "seoul")[field] = value
            with self.subTest(field, value=value), self.assertRaises(ValueError):
                capacity(g, rows, 1)

    def test_pod_slots_and_invalid_nodes(self):
        g = group("seoul")
        self.assertFalse(capacity(dict(g, pods=19), inventory(), 1)["fits"])
        full = capacity(dict(g, pods=20), inventory(), 1)
        self.assertTrue(full["fits"])
        self.assertFalse(any(full["rollout"]["rental-regional"].values()))
        for n in (True, 0, 3):
            with self.assertRaises(ValueError):
                capacity(g, inventory(), n)
