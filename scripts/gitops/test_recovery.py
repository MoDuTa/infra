"""Restore a rendered Deployment using a reactivated, retained, or newly created RS."""

import copy
import unittest

from manifests import decode, render
from policy import fingerprint
from rehearsal import RENTAL, advance, options, state
from release import judge, propose, replay
from test_flyway import restore, template
from test_operations import GATEWAY, WEB, move, observe_again
from test_rollout_evidence import SEOUL, stopped

BASE = "base:rental-regional"
OTHER = "daejeon/rental-regional"


def stalled():
    before, live, req = state()
    plan, _, after = propose(before, before, live, req, True)
    failed, data = advance(live, plan, after, False, stall=True)
    return before, live, after, failed, data


class ReplicaSetRecovery(unittest.TestCase):
    def test_v1_pods_survive_v2_first_pod_deadline(self):
        before, live, after, failed, data = stalled()
        unit = data["units"][SEOUL]
        self.assertEqual(unit["migration"]["result"], "success")
        self.assertEqual((unit["rollout"], len(unit["pods"]), unit["pods"][0]["ready"]), ("timeout", 1, False))
        back, final, restored = restore(after, failed, data)
        self.assertEqual(template(before), template(back))
        self.assertNotIn("Job", [d["kind"] for d in render(back, True)[SEOUL]])
        current = restored["units"][SEOUL]
        prior = live["controllers"][SEOUL][-1]
        self.assertEqual(final["controllers"][SEOUL][-1]["phase"], "Reused")
        for k in ("revision", "uid", "createdAt", "owner", "template", "digest"):
            self.assertEqual(current["replicaSet"][k], prior["replicaSet"][k])
        self.assertEqual([p["uid"] for p in current["pods"]], prior["podUids"])
        self.assertNotEqual(restored["infra"], prior["revision"])
        self.assertEqual(current["revision"], restored["infra"])
        self.assertGreater(current["deployment"]["rolloutRevision"], unit["deployment"]["rolloutRevision"])
        self.assertEqual(current["deployment"]["failedReplicaSet"]["uid"], unit["replicaSet"]["uid"])
        self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")

    def test_failed_rs_must_be_scaled_down_and_out_of_traffic(self):
        _, _, files, failed, data = stalled()
        for fresh in (set(), {SEOUL}):
            back, final, original = restore(files, failed, data, fresh_rs=fresh)
            self.assertEqual(judge(back, back, final, original, True, True)[0]["status"], "verified")
            for field, value in (("replicas", 1), ("desired", 1), ("ready", 1), ("pods", ["failed-pod"]),
                                 ("serving", ["failed-pod"]), ("uid", "other"), ("owner", "another"),
                                 ("infra", data["infra"]), ("query", "partial"), ("query", "timeout")):
                report, issuer = copy.deepcopy((original, final))
                status = report["units"][SEOUL]["deployment"]
                status["failedReplicaSet"][field] = value
                issuer["controllers"][SEOUL][-1]["status"] = copy.deepcopy(status)
                with self.subTest(field=field, new=bool(fresh)), self.assertRaisesRegex(ValueError, "failed ReplicaSet"):
                    observe_again(back, issuer, report, True)

    def test_generation_and_revision_are_independent_of_git_and_creation(self):
        _, _, files, failed, data = stalled()
        back, final, original = restore(files, failed, data)
        for change in (dict(generation=3, observedGeneration=2), dict(generation=2, observedGeneration=2),
                       dict(rolloutRevision=2), dict(rolloutRevision=original["infra"])):
            report, issuer = copy.deepcopy((original, final))
            status = report["units"][SEOUL]["deployment"]
            status.update(change)
            issuer["controllers"][SEOUL][-1]["status"] = copy.deepcopy(status)
            with self.subTest(change=change), self.assertRaises(ValueError):
                observe_again(back, issuer, report, True)
        report = copy.deepcopy(original)
        report["units"][SEOUL]["deployment"]["generation"] += 1
        with self.assertRaisesRegex(ValueError, "untrusted observation"):
            judge(back, back, final, report, True, True)

    def test_unknown_rs_or_old_response_cannot_prove_reactivation(self):
        _, _, files, failed, data = stalled()
        back, final, original = restore(files, failed, data)
        for case in ("failed rs", "creation", "owner", "template", "digest", "old response",
                     "failed pod", "stale", "missing drain", "missing status", "missing controller"):
            report, issuer = copy.deepcopy((original, final))
            unit = report["units"][SEOUL]
            if case == "failed rs":
                unit["replicaSet"] = data["units"][SEOUL]["replicaSet"]
            elif case in ("creation", "owner", "template", "digest"):
                unit["replicaSet"]["createdAt" if case == "creation" else case] = "other"
            elif case == "old response":
                report["smoke"]["seoul"]["infra"] = unit["replicaSet"]["revision"]
            elif case == "stale":
                report["issued"] -= 10
            elif case == "failed pod":
                unit["pods"][1]["uid"] = data["units"][SEOUL]["pods"][0]["uid"]
            elif case == "missing drain":
                del unit["deployment"]["failedReplicaSet"]
            elif case == "missing status":
                del unit["deployment"]
            else:
                issuer["controllers"][SEOUL].pop()
            with self.subTest(case=case), self.assertRaises((ValueError, KeyError)):
                observe_again(back, issuer, report, True)

    def test_bike_web_gateway_image_and_route_reactivate_or_replace(self):
        for key in ("image:seoul/bike", WEB, GATEWAY, "route:001"):
            before, live, req = state(key)
            after, failed, data = move(before, live, key, req["next"], True)
            uid, = data["units"]
            for fresh in (False, True):
                back, final, report = restore(after, failed, data, {uid} if fresh else ())
                self.assertEqual(template(before, uid), template(back, uid))
                rs = report["units"][uid]["replicaSet"]
                self.assertEqual(rs["revision"], report["infra"] if fresh else live["head"])
                self.assertEqual(judge(back, back, final, report, True, True)[0]["status"], "verified")
                if uid == "central/gateway":
                    config = next(doc for doc in render(back, True)[uid] if doc["kind"] == "ConfigMap")
                    mounted = template(back, uid)["spec"]["volumes"][-1]["configMap"]["name"]
                    self.assertEqual(config["metadata"]["name"], mounted)
                    if not fresh or key.startswith("route:"):
                        del report["smoke"]["gateway-2"]["history"]
                        with self.assertRaisesRegex(ValueError, "Gateway history"):
                            observe_again(back, final, report, True)
                elif not fresh:
                    name = "web" if key == WEB else uid
                    report["smoke"][name]["podUid"] = "someone-else"
                    with self.assertRaises(ValueError):
                        observe_again(back, final, report, True)

    def test_common_base_separates_presync_stop_from_rollout_and_new_rs(self):
        files, auth, _ = state(BASE)
        for left, right in ((SEOUL, OTHER), (OTHER, SEOUL)):
            after, failed, data = stopped(files, auth, BASE, {left: "timeout"})
            for fresh in (False, True):
                back, final, report = restore(after, failed, data, {right} if fresh else ())
                self.assertEqual(final["controllers"][left][-1]["phase"], "Retained")
                self.assertEqual(final["controllers"][right][-1]["phase"], "Rollout" if fresh else "Reused")
                self.assertIsNone(report["units"][left]["deployment"]["failedReplicaSet"])
                self.assertIsNotNone(report["units"][right]["deployment"]["failedReplicaSet"])
                self.assertEqual(judge(back, back, final, report, True, True)[0]["status"], "verified")


class RegionalCompatibility(unittest.TestCase):
    def test_reject_grace_and_accept_actual_per_region_images(self):
        files, auth, _ = state(BASE)
        after, failed, data = stopped(files, auth, BASE, {SEOUL: "failed"})
        values = decode(files, True)[0]
        self.assertEqual(values[BASE], 90)
        self.assertEqual(data["value"], 105)
        for uid in (SEOUL, OTHER):
            failed["prepared"][uid]["compatibleWith"] = fingerprint(90)
        with self.assertRaisesRegex(ValueError, "compatibility proof"):
            judge(after, after, failed, data, True)
        for uid in (SEOUL, OTHER):
            failed["prepared"][uid]["compatibleWith"] = fingerprint(values["image:" + uid])
        back, final, restored = restore(after, failed, data)
        self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")
        final["prepared"][OTHER]["compatibleWith"] = fingerprint(90)
        with self.assertRaisesRegex(ValueError, "compatibility proof"):
            judge(back, back, final, restored, True, True)

    def test_distinct_regions_cannot_swap_compatibility(self):
        before, live, _ = state(BASE)
        key = "image:" + OTHER
        files, auth, initial = move(before, live, key, options(key)[1])
        self.assertEqual(judge(files, files, auth, initial, True)[0]["status"], "verified")
        values = decode(files, True)[0]
        image = {uid: fingerprint(values["image:" + uid]) for uid in (SEOUL, OTHER)}
        self.assertNotEqual(image[SEOUL], image[OTHER])
        auth["prepared"][OTHER]["compatibleWith"] = image[OTHER]
        after, failed, data = stopped(files, auth, BASE, {SEOUL: "failed"})
        back, final, restored = restore(after, failed, data)
        self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")
        for uid, other in ((SEOUL, OTHER), (OTHER, SEOUL)):
            bad = copy.deepcopy(failed)
            bad["prepared"][uid]["compatibleWith"] = image[other]
            with self.assertRaisesRegex(ValueError, "compatibility proof"):
                judge(after, after, bad, data, True)

    def test_recheck_blocks_independent_schema_image_and_approval_changes(self):
        before, live, _ = state(BASE)
        files, auth, data = stopped(before, live, BASE, {SEOUL: "failed"})
        _, (plan, patch, _) = judge(files, files, auth, data, True)
        for uid in (SEOUL, OTHER):
            for case in ("schema", "other", "missing", "revoked", "expired", "availability"):
                issuer = copy.deepcopy(auth)
                ready = issuer["prepared"][uid]
                image = "image:" + uid
                if case == "schema":
                    ready.update(checkedSchema="other", currentSchema="other")
                elif case == "other":
                    issuer["prepared"][uid] = issuer["prepared"][OTHER if uid == SEOUL else SEOUL]
                elif case == "missing":
                    del ready["compatibleWith"]
                elif case == "revoked":
                    issuer["approved"][image]["values"] = []
                elif case == "expired":
                    issuer["expires"] = 1
                else:
                    issuer["publications"][ready["compatibleWith"]]["available"] = False
                with self.subTest(uid=uid, case=case), self.assertRaises((ValueError, KeyError)):
                    replay(files, files, issuer, plan, patch, True)

    def test_single_image_compatibility_uses_prior_image(self):
        files, auth, _ = state()
        after, failed, data = move(files, auth, RENTAL, options(RENTAL)[1], True)
        failed["prepared"][SEOUL]["compatibleWith"] = fingerprint(data["value"])
        with self.assertRaisesRegex(ValueError, "compatibility proof"):
            judge(after, after, failed, data, True)
