"""One uninterrupted cold start, one explicit issuer step, then real configuration changes."""

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import cli
import test_cli
from catalog import REGIONAL, UNITS
from manifests import decode, materialize
from policy import fingerprint
from rehearsal import issue_baselines, options, state
from release import history_for, judge, propose, replay
from test_flyway import restore
from test_operations import move, observe_again

ROUTE = "route:001"
BASE = "base:rental-regional"
GATEWAY = "central/gateway"
SEOUL = "seoul/rental-regional"
DAEJEON = "daejeon/rental-regional"


def request(files, auth, key):
    return dict(head=auth["head"], key=key, current=decode(files, True)[0][key],
                next=options(key)[1], lease=fingerprint(auth["lifecycle"]))


class Commissioning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        files, auth, _ = state(initial=True)
        cls.empty = [auth[k] for k in ("history", "observations", "controllers")]
        cls.stages, cls.reports = [], {}
        for uid in (SEOUL, DAEJEON, *(u for u in UNITS if u not in (SEOUL, DAEJEON))):
            key = "image:" + uid
            files, auth, data = move(files, auth, key, options(key)[0])
            result, candidate = judge(files, files, auth, data, True)
            if result["status"] != "verified" or candidate is not None:
                raise AssertionError(uid)
            cls.stages.append(auth["startup"])
            cls.reports[uid] = data
            if uid == GATEWAY:
                cls.second = files, auth, data
        cls.files, cls.raw = files, auth
        cls.issued = issue_baselines(files, auth, cls.reports)

    def test_starting_to_first_full_once(self):
        self.assertEqual(self.empty, [{}, {}, {}])
        self.assertEqual(len(self.reports), 27)
        self.assertIn("central/admin-web", self.reports)
        for role, count in (("central", 13), ("seoul", 7), ("daejeon", 7)):
            self.assertEqual(sum(uid.startswith(role + "/") for uid in self.reports), count)
        for index, stage in enumerate(self.stages, 1):
            self.assertEqual(stage["operating"], sorted(list(self.reports)[:index]))
            self.assertEqual(stage["phase"], "FULL" if index == 27 else "STARTING")
            self.assertEqual(stage["firstFull"], self.raw["head"] if index == 27 else None)
        auth = copy.deepcopy(self.issued)
        auth["startup"].update(phase="STARTING", firstFull=None)
        with self.assertRaisesRegex(ValueError, "downgrade"):
            move(self.files, auth, BASE, 105)

    def test_existing_service_probe_required_during_start(self):
        files, auth, data = copy.deepcopy(self.second)
        del data["smoke"]["gateway-1"]
        with self.assertRaisesRegex(ValueError, "incomplete smoke"):
            observe_again(files, auth, data)

    def test_explicit_baselines_without_jobs_or_synthetic_deployments(self):
        expected = {"route:001", "route:002"} | {"base:" + name for name in REGIONAL}
        self.assertEqual(set(self.issued["history"]) - set(self.raw["history"]), expected)
        for name in ("consumed", "controllers", "observations", "tree", "head"):
            self.assertEqual(self.raw[name], self.issued[name])
        self.assertEqual(len(self.raw["consumed"]), 27)
        self.assertEqual(sum(bool(log[0]["job"]) for log in self.raw["controllers"].values()), 25)
        for key in expected:
            event, = history_for(self.issued, key)
            self.assertEqual(event["action"], "baseline")
            self.assertEqual(event["revision"], self.raw["head"])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            issue_baselines(self.files, self.issued, self.reports)

    def test_full_and_defaults_alone_cannot_authorize_a_patch(self):
        with TemporaryDirectory() as tmp:
            for key in (ROUTE, BASE):
                root = Path(tmp).resolve() / key
                req = request(self.files, self.raw, key)
                materialize(root, cli.lab_files(self.files, self.raw, req))
                out = root.parent / ("unexpected-" + key)
                test_cli.Commands.cmd(2, "prepare", "--lab", root, "--input", root / "request.json", "--out", out)
                self.assertFalse(out.exists())
                with self.assertRaisesRegex(ValueError, "no verified history"):
                    propose(self.files, self.files, self.raw, req, True)

    def test_issuer_needs_every_applied_and_observed_image(self):
        for uid in (GATEWAY, SEOUL, DAEJEON, "central/admin-web"):
            reports = self.reports.copy()
            del reports[uid]
            with self.subTest(uid=uid), self.assertRaisesRegex(ValueError, "incomplete"):
                issue_baselines(self.files, self.raw, reports)
        auth = copy.deepcopy(self.raw)
        auth["controllers"][DAEJEON][0]["replicaSet"]["template"] = "a" * 64
        with self.assertRaisesRegex(ValueError, "untrusted ReplicaSet"):
            issue_baselines(self.files, auth, self.reports)

    def test_issuer_rejects_stale_or_duplicate_gateway_samples(self):
        for case in ("duplicate", "stale", "wrong"):
            reports, auth = copy.deepcopy((self.reports, self.raw))
            report = reports[GATEWAY]
            sample = report["smoke"]["gateway-2"]
            if case == "duplicate":
                sample["podUid"] = report["smoke"]["gateway-1"]["podUid"]
            elif case == "stale":
                sample["history"][0]["infra"] = self.raw["head"]
            else:
                sample["history"][1]["status"] = 410
            auth["observations"][report["infra"]] = fingerprint(report)
            with self.subTest(case=case), self.assertRaises(ValueError):
                issue_baselines(self.files, auth, reports)

    def test_cross_target_expired_or_reused_receipts_cannot_authorize(self):
        for key, other in ((ROUTE, "route:002"), (BASE, "base:bike")):
            req = request(self.files, self.issued, key)
            plan, patch, _ = propose(self.files, self.files, self.issued, req, True)
            for case in ("other", "duplicate", "omit", "expire", "sha", "original", "hash"):
                auth = copy.deepcopy(self.issued)
                events = auth["history"][key]
                origin = events[0]["origin"]
                uid = next(iter(origin["units"]))
                if case == "other":
                    origin.update(auth["history"][other][0]["origin"])
                elif case == "duplicate":
                    events.append(copy.deepcopy(events[0]))
                elif case == "omit":
                    del origin["units"][uid]
                elif case == "expire":
                    origin["expires"] = 1
                elif case == "sha":
                    origin["units"][uid]["revision"] = self.raw["head"]
                elif case == "original":
                    auth["initialRoutes" if key == ROUTE else "initialBases"][key.split(":")[1]] = req["next"]
                if case == "hash":
                    auth["configurationProofs"][key] = "f" * 64
                else:
                    auth["configurationProofs"][key] = fingerprint(origin)
                with self.subTest(key=key, case=case), self.assertRaises(ValueError):
                    replay(self.files, self.files, auth, plan, patch, True)

    def test_normal_first_changes_separately_and_in_order(self):
        for keys in ((BASE,), (ROUTE, BASE)):
            files, auth = self.files, self.issued
            for key in keys:
                files, auth, data = move(files, auth, key, options(key)[1])
                self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
                self.assertEqual(auth["startup"]["firstFull"], self.raw["head"])
                self.assertEqual(len(history_for(auth, key)), 2)

    def test_lost_regional_or_gateway_evidence_after_failure_blocks_candidate(self):
        for key, uid in ((ROUTE, GATEWAY), (BASE, SEOUL), (BASE, DAEJEON)):
            files, auth, data = move(self.files, self.issued, key, options(key)[1], True)
            del auth["observations"][auth["controllers"][uid][0]["revision"]]
            with self.subTest(uid=uid), self.assertRaisesRegex(ValueError, "initial workload"):
                judge(files, files, auth, data, True)

    def test_cli_first_configuration_failure_candidate_and_separate_verification(self):
        cmd = test_cli.Commands.cmd
        with TemporaryDirectory() as tmp:
            for key in (ROUTE, BASE):
                files, auth, data = move(self.files, self.issued, key, options(key)[1], True)
                root = Path(tmp).resolve() / key
                lab, out, recovered = root / "failed", root / "rollback", root / "recovered"
                materialize(lab, cli.lab_files(files, auth, data=data))
                cmd(3, "judge", "--lab", lab, "--input", lab / "observation.json", "--out", out)
                self.assertTrue((out / "change.patch").stat().st_size)
                cmd(0, "recheck", "--lab", lab, "--input", out)
                cmd(0, "simulate", "--lab", lab, "--input", out, "--out", recovered)
                self.assertIn("verified", cmd(0, "verify", "--lab", recovered,
                                              "--input", recovered / "observation.json"))
                del auth["history"][key][0]
                broken = root / "broken"
                materialize(broken, cli.lab_files(files, auth, data=data))
                cmd(2, "judge", "--lab", broken, "--input", broken / "observation.json", "--out", root / "bad")
                self.assertFalse((root / "bad").exists())

    def test_first_base_recovery_after_route_keeps_handover(self):
        files, auth, data = move(self.files, self.issued, ROUTE, options(ROUTE)[1])
        self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
        failed, current, report = move(files, auth, BASE, 105, True)
        back, final, restored = restore(failed, current, report)
        self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")
        self.assertEqual(decode(back, True)[0][ROUTE], options(ROUTE)[1])
