"""Irreversible Gateway removal and rollback with one surviving healthy Pod."""

from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cli
import test_cli
from gateway import GATEWAY
from ledger import check_open_failures
from manifests import materialize
from policy import canonical, fingerprint, parse
from rehearsal import advance, confirm, confirm_removal, options, record, state
from release import judge, propose, removal_pin, revalidate_removed
from test_operations import WEB, move, retired
from test_review import issue
from test_vault_rotation import retirement
from vault_rotation import check_retirement

KEY = "route:001"
NOW = 1800000000


@lru_cache(maxsize=1)
def _degraded_removal():
    files, auth, _ = retired(WEB, completed=False)
    files, auth, data = move(files, auth, KEY, "REMOVED")
    data["units"][GATEWAY]["health"] = "Degraded"
    auth["history"][KEY][-1].update(verified=False, result="failed")
    issue(auth, data)
    return files, auth, data


def degraded_removal():
    # The clock and the failed rollout are identical. Never share mutable issuer state.
    return deepcopy(_degraded_removal())


def partial_rollback():
    files, auth, req = state(KEY)
    plan, _, files = propose(files, files, auth, req, True)
    auth, data = advance(auth, plan, files, False, second_stall=True)
    _, (restore, _, back) = judge(files, files, auth, data, True)
    final, proof = advance(auth, restore, back, False, retain_gateway=True)
    return back, final, proof


def new_observation():
    files, auth, failed = degraded_removal()
    assert judge(files, files, auth, failed, True)[0]["status"] == "failed"
    event = auth["history"][KEY][-1]
    ticket = dict(issued=NOW+1, expires=NOW+60, reviewed=True, pin=removal_pin(auth, event))
    original = auth["controllers"][GATEWAY][-1]
    data = dict(deepcopy(failed), issued=NOW+2, authorization=fingerprint(ticket),
                controller=dict(deepcopy(original), observedAt=NOW+2))
    unit = data["units"][GATEWAY]
    unit["health"] = "Healthy"
    del unit["replacement"]
    for i, pod in enumerate(unit["pods"], 1):
        probe = data["smoke"][f"gateway-{i}"]
        probe["regionalForwards"] = {"001": 0}
        pod["sample"] = [data["authorization"], data["issued"]]
        probe["sample"] = pod["sample"].copy()
    auth["issued"] = data["issued"]
    auth["removalChecks"] = {event["revision"]: dict(authorization=ticket, appliedController=deepcopy(original),
                                                   report=deepcopy(data))}
    return files, auth, data


def incomplete_installations(auth):
    missing = deepcopy(auth)
    del missing["installationEvidence"]
    yield "installationEvidence", missing
    missing = deepcopy(auth)
    del missing["controllers"]["central/billing"]
    yield "central/billing", missing


class GatewayRecovery(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch("time.time", return_value=NOW))

    def test_retirement_requires_original_installation_receipts(self):
        _, issuer, _ = retired(WEB, completed=False)
        auth, ticket, report = retirement(issuer)
        check_retirement(auth, ticket, report)
        for path, damaged in incomplete_installations(auth):
            with self.subTest(missing=path), self.assertRaises(ValueError):
                check_retirement(damaged, ticket, report)

    def test_removal_recheck_requires_original_installation_receipts(self):
        files, auth, proof = new_observation()
        self.clock.return_value = NOW+2
        for path, damaged in incomplete_installations(auth):
            with self.subTest(missing=path), self.assertRaises(ValueError):
                revalidate_removed(files, damaged, proof, True)

    def test_remove_degraded_has_no_reverse_patch(self):
        files, auth, data = degraded_removal()
        result, patch_data = judge(files, files, auth, data, True)
        self.assertEqual((result["status"], result["recovery"], patch_data), ("failed", "revalidate-removed", None))
        with self.assertRaises(ValueError):
            move(files, auth, WEB, options(WEB)[1])

    def test_retained_pair_recovery(self):
        files, auth, proof = partial_rollback()
        trace = proof["units"][GATEWAY]["replacement"]
        self.assertEqual(trace["remaining"], [trace["previous"][1]])
        self.assertEqual(len(trace["steps"]), 1)
        self.assertEqual(trace["steps"][0]["servingBefore"], trace["previous"])
        self.assertEqual(trace["steps"][0]["servingAfter"], trace["serving"])
        issued = confirm(files, auth, proof)
        check_open_failures(issued)

    def test_recheck_after_restart_then_web_and_gateway_rollback(self):
        files, auth, proof = new_observation()
        self.clock.return_value = NOW+2
        slot = proof["infra"]
        with TemporaryDirectory() as temp:
            lab = Path(temp).resolve() / "incident"
            materialize(lab, cli.lab_files(files, auth, data=proof))
            result = test_cli.Commands.cmd(0, "revalidate-removed", "--lab", lab,
                                          "--input", lab / "observation.json")
            self.assertEqual(parse(result), revalidate_removed(files, auth, proof, True))
        # A checked proposal alone never closes an incident. Emulate the independent
        # issuer saving the receipt after a restart and reject duplicate consumption.
        with self.assertRaises(ValueError):
            move(files, auth, WEB, options(WEB)[1])
        resolved = confirm_removal(files, parse(canonical(auth)), proof)
        self.assertEqual(resolved["resolutions"][slot], parse(result)["resolution"])
        self.assertEqual(resolved["history"], auth["history"])
        self.assertEqual(resolved["observations"], auth["observations"])
        with self.assertRaisesRegex(ValueError, "not an unresolved removal"):
            confirm_removal(files, parse(canonical(resolved)), proof)
        for state_name in ("ACTIVE", "BLOCKED", "REMOVED"):
            with self.assertRaises(ValueError):
                move(files, resolved, KEY, state_name)
        files, live, report = move(files, resolved, WEB, options(WEB)[1])
        self.assertEqual(judge(files, files, live, report, True)[0]["status"], "verified")
        image = "image:" + GATEWAY
        files, current, failed = move(files, live, image, options(image)[1], True)
        _, (restore, _, back) = judge(files, files, current, failed, True)
        final, restored = advance(current, restore, back, False)
        confirm(back, final, restored)
        for data in (proof, report, failed, restored):
            for name in ("gateway-1", "gateway-2"):
                row, = [r for r in data["smoke"][name]["history"]
                        if r["tenantId"] == "001" and r["route"] == "RT-GWY-06"]
                self.assertEqual((row["status"], row["servedBy"]), (410, None))

    def test_removal_rejects_wrong_ticket_or_failed_application(self):
        files, auth, proof = new_observation()
        self.clock.return_value = NOW+2
        slot = proof["infra"]
        for field in ("tenantId", "jobId", "lease", "applied", "tree", "controller", "history",
                      "observation", "configVersion", "approvals", "runtime", "head"):
            other = deepcopy(auth)
            ticket = other["removalChecks"][slot]["authorization"]
            ticket["pin"][field] = "unrelated"
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "unapproved"):
                revalidate_removed(files, other, proof, True)
        for update in (dict(reviewed=False), dict(expires=NOW+2), dict(issued=NOW)):
            other = deepcopy(auth)
            other["removalChecks"][slot]["authorization"].update(update)
            with self.subTest(change=update), self.assertRaises(ValueError):
                revalidate_removed(files, other, proof, True)
        del auth["removalChecks"]
        with self.assertRaises(ValueError):
            revalidate_removed(files, auth, proof, True)

    def test_recheck_uses_current_pod_inventory_without_losing_failure(self):
        files, auth, data = new_observation()
        self.clock.return_value = NOW+2
        control = data["controller"]
        old = control["podUids"][1]
        uid = "replacement"
        data["units"][GATEWAY]["pods"][1]["uid"] = uid
        data["smoke"]["gateway-2"]["podUid"] = uid
        for row in data["smoke"]["gateway-2"]["history"]:
            row["podUid"] = uid
        control["podUids"][1] = control["serving"][1] = uid
        control["mountedVersions"][uid] = control["mountedVersions"].pop(old)
        slot = data["infra"]
        auth["removalChecks"][slot]["report"] = deepcopy(data)
        final = confirm_removal(files, auth, data)
        self.assertIn(old, final["removalChecks"][slot]["appliedController"]["serving"])
        self.assertIn(uid, final["controllers"][GATEWAY][-1]["serving"])
        for change in ("erased", "flipped", "stale"):
            damaged = deepcopy(final)
            if change == "erased":
                damaged["history"][KEY].pop()
            elif change == "flipped":
                damaged["history"][KEY][-1].update(verified=True, result="healthy")
            else:
                damaged["controllers"][GATEWAY][-1]["serving"][1] = old
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_open_failures(damaged)
        files, live, report = move(files, final, WEB, options(WEB)[1])
        self.assertEqual(judge(files, files, live, report, True)[0]["status"], "verified")

    def test_removal_needs_current_healthy_gateway_and_isolation(self):
        files, auth, proof = new_observation()
        self.clock.return_value = NOW+2
        for case in ("degraded", "unsynced", "old-sample", "one", "central", "leak", "forward",
                     "cross-tenant", "timeout", "old-config", "unknown-owner", "wrong-hash", "wrong-history"):
            current, data = deepcopy(auth), deepcopy(proof)
            unit = data["units"][GATEWAY]
            second = data["smoke"]["gateway-2"]
            if case == "degraded":
                unit["health"] = "Degraded"
            elif case == "unsynced":
                unit["sync"] = "OutOfSync"
            elif case == "old-sample":
                second["sample"][-1] -= 1
            elif case == "one":
                unit["pods"].pop()
            elif case == "central":
                second["history"][1]["servedBy"] = None
            elif case == "leak":
                second["history"][0].update(status=200, servedBy="http://rental.region-001:8080")
            elif case == "forward":
                second["regionalForwards"]["001"] = 1
            elif case == "cross-tenant":
                second["history"][-1]["servedBy"] = "http://rental.region-001:8080"
            elif case == "timeout":
                unit["pods"][1]["responding"] = False
            elif case == "old-config":
                unit["pods"][1]["configVersion"] = "other"
            elif case == "unknown-owner":
                unit["deploymentUid"] = "other"
            elif case == "wrong-hash":
                current["tree"] = "different"
            else:
                current["observations"][data["infra"]] = "0"*64
            current["removalChecks"][data["infra"]]["report"] = data
            with self.subTest(case=case), self.assertRaises(ValueError):
                revalidate_removed(files, current, data, True)

    def test_preserve_other_failure_and_detect_lost_recheck(self):
        files, auth, proof = new_observation()
        self.clock.return_value = NOW+2
        other = "base:bike"
        extra = record(other, options(other)[1], "d"*40, 2, False, "deploy")
        auth["history"][other].append(extra)
        final = confirm_removal(files, auth, proof)
        self.assertEqual(final["history"][other][-1], extra)
        with self.assertRaisesRegex(ValueError, "unresolved deployment"):
            check_open_failures(final)
        check_open_failures(final, other)
        for kind in ("resolutions", "removalChecks"):
            damaged = deepcopy(final)
            del damaged[kind][proof["infra"]]
            with self.assertRaises(ValueError):
                check_open_failures(damaged, other)
        final["removalChecks"][proof["infra"]]["report"]["controller"]["serving"] = []
        with self.assertRaises(ValueError):
            check_open_failures(final, other)

    def test_retention_requires_live_pair_current_samples_and_drain(self):
        files, auth, proof = partial_rollback()
        for case in ("old", "same", "stale", "wrong-rs", "unready", "unresponsive", "image", "stale-health",
                     "owner", "traffic", "drain", "one", "trace", "missing-step", "forged"):
            current, data = deepcopy(auth), deepcopy(proof)
            unit = data["units"][GATEWAY]
            survivor = unit["pods"][1]
            if case == "old":
                survivor["configVersion"] = "old"
            elif case == "same":
                survivor["uid"] = unit["pods"][0]["uid"]
            elif case == "stale":
                data["smoke"]["gateway-2"]["sample"] = ["unrelated", 1, NOW]
            elif case == "wrong-rs":
                survivor["owner"] = "unknown"
            elif case == "unready":
                survivor["ready"] = False
                unit["replicaSet"]["ready"] = 1
            elif case == "unresponsive":
                survivor["responding"] = False
            elif case == "image":
                survivor["imageID"] = "sha256:" + "c"*64
            elif case == "stale-health":
                data["expires"] = NOW
            elif case == "owner":
                unit["deploymentUid"] = "different"
            elif case == "traffic":
                unit["replacement"]["serving"] = unit["replacement"]["previous"]
            elif case == "drain":
                unit["deployment"]["failedReplicaSet"]["serving"] = unit["replacement"]["previous"][:1]
                current["controllers"][GATEWAY][-1]["status"] = unit["deployment"]
            elif case == "one":
                unit["pods"].pop()
            elif case == "trace":
                unit["replacement"]["remaining"] = []
            elif case == "missing-step":
                unit["replacement"]["steps"] = []
            else:
                data["smoke"]["gateway-2"]["history"][0]["infra"] = "a"*40
            issue(current, data)
            with self.subTest(case=case), self.assertRaises(ValueError):
                confirm(files, current, data)
