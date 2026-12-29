"""Regression coverage for retained route maps, stalled rollouts and route handover."""

import copy
import unittest
from functools import lru_cache

from catalog import ROUTES, UNITS
from manifests import check_unit, decode, desired, documents, render
from policy import fingerprint
from rehearsal import RENTAL, advance, route_approval, state
from release import judge, propose, rollout

GATEWAY = "central/gateway"
RENTAL_UID = RENTAL.split(":")[1]
COMPARE = "argocd.argoproj.io/compare-options"


@lru_cache(None)
def deployment(key, verification="WITH_HISTORY", verify_round=1, end_applied_no=5, deployment_evidence_id=None, times=None):
    never = verification == "NEVER_DEPLOYED"
    before, auth, request = state("image:" + GATEWAY if never else key, never=key[6:] if never else None)
    if key.startswith("route:"):
        auth["routeApprovals"][key[6:]] = route_approval(key[6:], verification, verify_round, end_applied_no,
                                                       deployment_evidence_id, times)
    plan, _, after = propose(before, before, auth, request, True)
    return before, auth, plan, after


def observed(key, failure=False, stall=False, **scope):
    _, auth, plan, after = deployment(key, **scope)
    updated, data = advance(auth, plan, after, failure, stall)
    return after, updated, data


def issue(auth, data):
    # Stand in for the independent issuer in simulation only, before exercising the policy.
    if auth["environment"] != "simulation":
        raise ValueError("not a rehearsal")
    auth["observations"][data["infra"]] = fingerprint(data)


def config_map(files):
    return next(o for o in render(files, True)[GATEWAY] if o["kind"] == "ConfigMap")


def retained_sync(current, extra):
    # Model only the sync contribution of a previously generated object, not Argo CD health.
    if (current["metadata"]["name"] != extra["metadata"]["name"]
            and extra["metadata"].get("annotations", {}).get(COMPARE) != "IgnoreExtraneous"):
        return "OutOfSync"
    return "Synced"


class Review(unittest.TestCase):
    def test_retained_route_map(self):
        before, _, _, after = deployment("route:001")
        a, b = config_map(before), config_map(after)
        self.assertNotEqual(a["metadata"]["name"], b["metadata"]["name"])
        self.assertEqual(retained_sync(b, a), "Synced")

    def test_first_pod_stalled(self):
        files, auth, data = observed(RENTAL, True)
        unit = data["units"][RENTAL_UID]
        unit.update(health="Degraded", rollout="timeout", pods=unit["pods"][:1])
        unit["replicaSet"].update(desired=1, ready=0)
        unit["pods"][0].update(ready=False, responding=False)
        auth["controllers"][RENTAL_UID][-1]["podUids"] = [unit["pods"][0]["uid"]]
        data["smoke"]["seoul"]["ok"] = False
        issue(auth, data)
        self.assertFalse(rollout(RENTAL_UID, unit, *decode(files, True), data["infra"]))
        verdict, recovery = judge(files, files, auth, data, True)
        self.assertEqual(verdict["status"], "failed")
        self.assertIsNotNone(recovery)

    def test_generic_smoke_does_not_prove_handover(self):
        files, auth, data = observed("route:001")
        for gateway in ("gateway-1", "gateway-2"):
            data["smoke"][gateway].pop("history", None)
        issue(auth, data)
        with self.assertRaises(ValueError):
            judge(files, files, auth, data, True)


class Retention(unittest.TestCase):
    def test_generator_scope(self):
        blank = desired({})
        self.assertEqual([x["kind"] for x in render(blank)[GATEWAY]], ["Service"])
        active, _, _, _ = deployment("route:001")
        k = documents(active[UNITS[GATEWAY].source + "/kustomization.yaml"])[0]
        self.assertNotIn("generatorOptions", k)
        self.assertEqual(k["configMapGenerator"], [
            dict(name="gateway-routes", files=["routes.yaml"],
                 options=dict(annotations={COMPARE: "IgnoreExtraneous"}))])
        for uid, objects in render(active, True).items():
            for obj in objects:
                actual = obj["metadata"].get("annotations", {}).get(COMPARE)
                intended = uid == GATEWAY and obj["kind"] == "ConfigMap"
                self.assertEqual(actual, "IgnoreExtraneous" if intended else None)

    def test_a_b_a_preserved_and_rolling(self):
        a, _, _, b = deployment("route:001")
        _, auth, data = observed("route:001", failure=True)
        _, (plan, _, restored) = judge(b, b, auth, data, True)
        self.assertEqual(plan["files"], [ROUTES])
        self.assertEqual(restored, a)
        names = []
        for files in (a, b, restored):
            cm = config_map(files)
            self.assertEqual(cm["data"], {"routes.yaml": files[ROUTES]})
            name = cm["metadata"]["name"]
            self.assertRegex(name, r"^gateway-routes-[a-z0-9]{10}$")
            names.append(name)
            dep = next(x["spec"] for x in render(files, True)[GATEWAY] if x["kind"] == "Deployment")
            self.assertEqual(dep["replicas"], 2)
            self.assertEqual(dep["strategy"]["rollingUpdate"], {"maxSurge": 1, "maxUnavailable": 0})
            volume = next(x for x in dep["template"]["spec"]["volumes"] if x["name"] == "routes")
            self.assertEqual(volume["configMap"]["name"], name)
        self.assertEqual(names[0], names[2])
        self.assertNotEqual(names[0], names[1])
        self.assertEqual(retained_sync(config_map(restored), config_map(b)), "Synced")
        legacy = copy.deepcopy(config_map(b))
        del legacy["metadata"]["annotations"][COMPARE]
        self.assertEqual(retained_sync(config_map(restored), legacy), "OutOfSync")

    def test_reject_missing_or_misplaced_annotation(self):
        files = deployment("route:001")[0]
        for target in ("ConfigMap", "Service", "Deployment"):
            objects = copy.deepcopy(render(files, True)[GATEWAY])
            metadata = next(d["metadata"] for d in objects if d["kind"] == target)
            if target == "ConfigMap":
                del metadata["annotations"][COMPARE]
            else:
                metadata["annotations"] = {COMPARE: "IgnoreExtraneous"}
            with self.subTest(target=target), self.assertRaises(ValueError):
                check_unit(UNITS[GATEWAY], objects, *decode(files, True))

    def test_retention_does_not_ignore_current_map_or_reference(self):
        before, _, _, after = deployment("route:001")
        for mode in ("content", "reference"):
            objects = copy.deepcopy(render(after, True)[GATEWAY])
            if mode == "content":
                next(d for d in objects if d["kind"] == "ConfigMap")["data"]["routes.yaml"] = before[ROUTES]
            else:
                dep = next(d for d in objects if d["kind"] == "Deployment")
                vs = dep["spec"]["template"]["spec"]["volumes"]
                next(v for v in vs if v["name"] == "routes")["configMap"]["name"] = config_map(before)["metadata"]["name"]
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                check_unit(UNITS[GATEWAY], objects, *decode(after, True))

    def test_actual_status_never_overridden(self):
        for field, value in (("sync", "OutOfSync"), ("health", "Degraded")):
            files, auth, data = observed("route:001")
            data["units"][GATEWAY][field] = value
            issue(auth, data)
            with self.subTest(field=field), self.assertRaises(ValueError):
                judge(files, files, auth, data, True)


class Rollout(unittest.TestCase):
    cases = ((RENTAL, RENTAL_UID), ("route:001", GATEWAY))

    def test_two_ready_or_first_pod_deadline(self):
        for key, uid in self.cases:
            for stall in (False, True):
                files, auth, data = observed(key, stall=stall)
                unit = data["units"][uid]
                with self.subTest(uid=uid, stall=stall):
                    self.assertEqual(rollout(uid, unit, *decode(files, True), data["infra"]), not stall)
                    result, candidate = judge(files, files, auth, data, True)
                    self.assertEqual(result["status"], "failed" if stall else "verified")
                    if stall:
                        self.assertEqual(candidate[0]["units"], [uid])
                        self.assertEqual(candidate[0]["next"], deployment(key)[2]["current"])
                    else:
                        self.assertIsNone(candidate)

    def test_unknown_stall_cannot_trigger_rollback(self):
        for key, uid in self.cases:
            for part, field, value in [
                ("unit", "terminal", False), ("unit", "query", "timeout"), ("unit", "mode", "selective"),
                ("unit", "rollout", "progressing"), ("unit", "health", "Healthy"),
                ("unit", "revision", "c" * 40), ("unit", "target", "other"),
                ("rs", "ready", 1), ("rs", "uid", ""), ("rs", "revision", "e" * 40),
                ("rs", "desired", 2), ("rs", "desired", True),
                ("pod", "uid", ""), ("pod", "owner", "old"), ("pod", "role", "other"),
                ("pod", "node", ""), ("pod", "responding", True), ("pod", "ready", True),
                ("pod", "imageID", "sha256:" + "b" * 64), ("unit", "pods", []),
            ]:
                files, auth, data = observed(key, stall=True)
                unit = data["units"][uid]
                container = {"unit": unit, "rs": unit["replicaSet"], "pod": unit["pods"][0]}[part]
                container[field] = value
                issue(auth, data)
                with self.subTest(uid=uid, field=field, part=part):
                    with self.assertRaises(ValueError):
                        rollout(uid, unit, *decode(files, True), data["infra"])
                    with self.assertRaises(ValueError):
                        judge(files, files, auth, data, True)

    def test_gateway_unavailable_reason_must_match_stalled_pod(self):
        for field in ("reason", "podUid", "replicaSetUid", "infra", "absent", "web", "old-response"):
            files, auth, data = observed("route:001", stall=True)
            checks = data["smoke"]
            if field == "absent":
                del checks["gatewayUnavailable"]
            elif field == "web":
                del checks["web"]
            elif field == "old-response":
                checks["gateway-1"] = dict(podUid="old", ok=True)
            else:
                checks["gatewayUnavailable"][field] = "other"
            issue(auth, data)
            with self.subTest(field=field), self.assertRaises(ValueError):
                judge(files, files, auth, data, True)

    def test_healthy_or_partial_pair_cannot_skip_gateway_probes(self):
        for key, uid in self.cases:
            files, auth, data = observed(key)
            unit = data["units"][uid]
            unit["pods"].pop()
            unit["replicaSet"].update(desired=1, ready=1)
            issue(auth, data)
            with self.assertRaises(ValueError):
                rollout(uid, unit, *decode(files, True), data["infra"])
            with self.assertRaises(ValueError):
                judge(files, files, auth, data, True)
        files, auth, data = observed("route:001", failure=True)
        data["smoke"] = observed("route:001", stall=True)[2]["smoke"]
        issue(auth, data)
        with self.assertRaises(ValueError):
            judge(files, files, auth, data, True)

    def test_duplicate_or_old_pod_and_wrong_counts(self):
        for field in ("duplicate", "old", "ready", "extra"):
            files, auth, data = observed(RENTAL, failure=True)
            unit = data["units"][RENTAL_UID]
            if field == "duplicate":
                unit["pods"][1]["uid"] = unit["pods"][0]["uid"]
            elif field == "old":
                unit["pods"][1].update(owner="old", imageID=deployment(RENTAL)[2]["current"]["digest"])
            elif field == "ready":
                unit["replicaSet"]["ready"] = 1
            else:
                unit["pods"].append(dict(unit["pods"][0], uid="extra"))
            issue(auth, data)
            with self.subTest(field=field), self.assertRaises(ValueError):
                judge(files, files, auth, data, True)

    def test_trusted_digest_mismatch_still_recovers(self):
        files, auth, data = observed(RENTAL, failure=True)
        result, candidate = judge(files, files, auth, data, True)
        self.assertEqual(result["status"], "failed")
        self.assertIsNotNone(candidate)

    def test_stall_respects_recovery_gates(self):
        for case in ("expired", "stop", "revoked", "schema", "initial", "flyway"):
            files, auth, data = observed(RENTAL, stall=True)
            if case == "expired":
                data["expires"] = 1
            elif case == "stop":
                auth["lifecycle"]["001"]["teardowns"] = ["B"]
                data["lease"] = fingerprint(auth["lifecycle"])
            elif case == "revoked":
                auth["approved"][RENTAL]["values"] = []
            elif case == "schema":
                auth["prepared"][RENTAL_UID]["backwardCompatible"] = False
            elif case == "initial":
                records = auth["history"][RENTAL]
                records.pop(0)
                records[0]["seq"] = 1
            else:
                data["units"][RENTAL_UID]["migration"]["result"] = "failed"
            issue(auth, data)
            with self.subTest(case=case), self.assertRaises(ValueError):
                judge(files, files, auth, data, True)

    def test_recovery_stall_cannot_recurse(self):
        for key, _ in self.cases:
            files, auth, data = observed(key, stall=True)
            _, (plan, _, fixed) = judge(files, files, auth, data, True)
            current, evidence = advance(auth, plan, fixed, False, stall=True)
            for verifying in (True, False):
                with self.assertRaises(ValueError):
                    judge(fixed, fixed, current, evidence, True, verifying)


class Handover(unittest.TestCase):
    def test_each_gateway_and_direction(self):
        for tenant, other in (("001", "002"), ("002", "001")):
            key = "route:" + tenant
            files, auth, data = observed(key)
            self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
            failures, failed, bad = observed(key, failure=True)
            _, (back, _, fixed) = judge(failures, failures, failed, bad, True)
            self.assertEqual(back["files"], [ROUTES])
            self.assertEqual(fixed, deployment(key)[0])
            final, restored = advance(failed, back, fixed, False)
            self.assertEqual(judge(fixed, fixed, final, restored, True, True)[0]["status"], "verified")
            for snapshot, central in ((data, True), (restored, False)):
                for name in ("gateway-1", "gateway-2"):
                    sample = snapshot["smoke"][name]
                    rows = sample["history"]
                    self.assertTrue(all(r["podUid"] == sample["podUid"] and r["infra"] == snapshot["infra"]
                                        for r in rows))
                    seen = {(r["tenantId"], r["route"]): (r["status"], r["servedBy"]) for r in rows}
                    self.assertEqual(seen[other, "RT-GWY-06"], (200, f"http://rental.region-{other}:8080"))
                    if central:
                        self.assertEqual(seen[tenant, "RT-GWY-06"], (410, None))
                        self.assertEqual(seen[tenant, "RT-GWY-14"], (200, "http://rental.central:8080"))
                    else:
                        self.assertEqual(seen[tenant, "RT-GWY-06"], (200, f"http://rental.region-{tenant}:8080"))
                        self.assertNotIn((tenant, "RT-GWY-14"), seen)

    def test_insufficient_probe_is_not_a_confirmed_failure(self):
        for field in ("podUid", "infra", "tenantId", "servedBy", "route", "status",
                      "one", "target", "other", "duplicate", "copied", "same-pod", "old", "generic"):
            files, auth, data = observed("route:001", failure=True)
            checks = data["smoke"]
            rows = checks["gateway-1"]["history"]
            if field == "one":
                del checks["gateway-2"]["history"]
            elif field == "generic":
                for name in ("gateway-1", "gateway-2"):
                    del checks[name]["history"]
            elif field == "copied":
                checks["gateway-2"]["history"] = copy.deepcopy(rows)
            elif field == "duplicate":
                rows[2] = rows[0]
            elif field == "same-pod":
                checks["gateway-2"] = checks["gateway-1"]
            elif field == "old":
                checks["gateway-1"]["podUid"] = "older"
                for row in rows:
                    row["podUid"] = "older"
            elif field == "target":
                rows.pop(0)
            elif field == "other":
                rows.pop()
            elif field == "servedBy":
                del rows[0][field]
            else:
                rows[0][field] = {"tenantId": "1", "status": "410"}.get(field, "mismatch")
            issue(auth, data)
            with self.subTest(field=field), self.assertRaises(ValueError):
                judge(files, files, auth, data, True)

    def test_inconsistent_success_history(self):
        for name in ("gateway-1", "gateway-2"):
            for index, changes in [(0, dict(status=200, servedBy="http://rental.region-001:8080")),
                                    (1, dict(servedBy="http://rental.region-001:8080")),
                                    (1, dict(status=503)), (2, dict(status=500))]:
                files, auth, data = observed("route:001")
                data["smoke"][name]["history"][index].update(changes)
                issue(auth, data)
                with self.subTest(gateway=name, index=index), self.assertRaises(ValueError):
                    judge(files, files, auth, data, True)

    def test_one_gateway_still_regional_is_confirmed_failure(self):
        files, auth, data = observed("route:002", failure=True)
        self.assertTrue(all(x["ok"] for x in data["smoke"].values()))
        self.assertTrue(rollout(GATEWAY, data["units"][GATEWAY], *decode(files, True), data["infra"]))
        result, recovery = judge(files, files, auth, data, True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(recovery[0]["key"], "route:002")

    def test_incomplete_or_wrong_restoration(self):
        for change in ("missing", "central", "other", "one-410"):
            files, auth, data = observed("route:002", failure=True)
            _, (plan, _, fixed) = judge(files, files, auth, data, True)
            current, restored = advance(auth, plan, fixed, False)
            checks = restored["smoke"]["gateway-1"]
            if change == "missing":
                del checks["history"]
            elif change == "central":
                checks["history"][1]["servedBy"] = "http://rental.central:8080"
            elif change == "other":
                checks["history"][0]["status"] = 503
            else:
                checks["history"][1].update(status=410, servedBy=None)
            issue(current, restored)
            with self.subTest(change=change), self.assertRaises(ValueError):
                judge(fixed, fixed, current, restored, True, True)

    def test_invalid_fingerprint_rejected_before_smoke(self):
        files, auth, data = observed("route:001")
        data["smoke"]["gateway-1"]["history"][0]["status"] = 200
        with self.assertRaisesRegex(ValueError, "untrusted observation"):
            judge(files, files, auth, data, True)

    def test_other_releases_still_use_general_smoke(self):
        for key in (RENTAL, "image:central/gateway", "model:seoul"):
            files, auth, data = observed(key)
            self.assertNotIn("history", data["smoke"]["gateway-1"])
            self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
