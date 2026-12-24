"""Gateway image replacement, service probe provenance and terminal Flyway failures."""

import copy
import unittest
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import cli
import test_cli
from catalog import UNITS
from manifests import decode, materialize
from policy import fingerprint, read, route
from rehearsal import RENTAL, advance, issue_baselines, options, state
from release import judge, propose
from test_operations import GATEWAY, WEB, handover, move, observe_again
from test_review import issue

SEOUL = "seoul/rental-regional"
DAEJEON = "image:daejeon/rental-regional"
PROBES = ((WEB, "web"), (RENTAL, "seoul"), (DAEJEON, "daejeon"))
GATEWAYS = ("gateway-1", "gateway-2")


@lru_cache(maxsize=1)
def cold_install():
    """Finish the real initial sequence once before testing ordinary version changes."""
    files, auth, _ = state(initial=True)
    return complete_startup(files, auth, {})


def complete_startup(files, auth, reports):
    for uid in (SEOUL, DAEJEON[6:], *(u for u in UNITS if u not in (SEOUL, DAEJEON[6:]))):
        if uid in reports:
            continue
        image = "image:" + uid
        files, auth, data = move(files, auth, image, options(image)[0])
        if judge(files, files, auth, data, True)[0]["status"] != "verified":
            raise AssertionError("initial deployment failed")
        reports[uid] = data
    return files, issue_baselines(files, auth, reports), reports


def start(key, peers=()):
    files, auth, reports = cold_install()
    if not all(image[6:] in reports for image in (key, *peers)):
        raise AssertionError("required peer was not started")
    return files, copy.deepcopy(auth)


def stopped(files, auth, key, stops):
    req = dict(head=auth["head"], key=key, lease=fingerprint(auth["lifecycle"]),
               current=decode(files, True)[0].get(key), next=options(key)[1])
    plan, _, after = propose(files, files, auth, req, True)
    return after, *advance(auth, plan, after, False, presync=stops)


def presync(result="failed", full=False, peers=(), first=False):
    if full or first:
        files, auth, _ = state(RENTAL, initial=first)
    else:
        files, auth = start(RENTAL, peers)
    return stopped(files, auth, RENTAL, {SEOUL: result})


def central_probes(data, numbers=("001",)):
    # Expected requests are independent of the generator and the observed responses.
    expected = []
    for number in ("001", "002"):
        if number in numbers:
            expected.extend([(number, "RT-GWY-06", 410, None),
                             (number, "RT-GWY-14", 200, "http://rental.central:8080")])
        else:
            expected.append((number, "RT-GWY-06", 200, f"http://rental.region-{number}:8080"))
    return {name: [dict(tenantId=number, route=path, status=code, servedBy=server,
                        podUid=data["smoke"][name]["podUid"], infra=data["infra"])
                   for number, path, code, server in expected] for name in GATEWAYS}


class GatewayReplacement(unittest.TestCase):
    def test_both_histories_missing_before_retirement(self):
        files, auth, data = move(*handover(), GATEWAY, options(GATEWAY)[1])
        self.assertTrue(all(gate["state"] == "ACTIVE" for gate in auth["lifecycle"].values()))
        for name in GATEWAYS:
            data["smoke"][name].pop("history", None)
        with self.assertRaisesRegex(ValueError, "missing Gateway history"):
            observe_again(files, auth, data)

    def test_second_gateway_silently_forwards_to_seoul(self):
        files, auth, data = move(*handover(), GATEWAY, options(GATEWAY)[1])
        for name, rows in central_probes(data).items():
            data["smoke"][name]["history"] = rows
        data["smoke"]["gateway-2"]["history"][0].update(status=200, servedBy="http://rental.region-001:8080")
        with self.assertRaisesRegex(ValueError, "wrong failure"):
            observe_again(files, auth, data)

    def test_one_or_both_regions_on_deploy_and_recovery(self):
        for numbers in (("001",), ("002",), ("001", "002")):
            files, auth, _ = state(GATEWAY)
            for number in numbers:
                files, auth, probes = move(files, auth, "route:" + number, route(number, True))
                self.assertEqual(judge(files, files, auth, probes, True)[0]["status"], "verified")
            after, current, data = move(files, auth, GATEWAY, options(GATEWAY)[1])
            self.assertEqual(judge(after, after, current, data, True)[0]["status"], "verified")
            after, failed, failure = move(files, auth, GATEWAY, options(GATEWAY)[1], True)
            _, (plan, _, restored) = judge(after, after, failed, failure, True)
            final, recovery = advance(failed, plan, restored, False)
            self.assertEqual(judge(restored, restored, final, recovery, True, True)[0]["status"], "verified")
            for report in (data, recovery):
                for name, expected in central_probes(report, numbers).items():
                    with self.subTest(regions=numbers, gateway=name, infra=report["infra"]):
                        self.assertCountEqual(report["smoke"][name]["history"], expected)

    def test_incomplete_or_stale_history_blocks_deploy_and_recovery(self):
        files, auth, data = move(*handover(), GATEWAY, options(GATEWAY)[1], True)
        _, (plan, _, restored) = judge(files, files, auth, data, True)
        final, recovery = advance(auth, plan, restored, False)
        for tree, issuer, original, verify in ((files, auth, data, False), (restored, final, recovery, True)):
            for case in ("missing", "duplicate", "old pod", "other pod", "revision", "number", "path"):
                report = copy.deepcopy(original)
                rows = report["smoke"]["gateway-2"]["history"]
                if case == "missing":
                    del report["smoke"]["gateway-2"]["history"]
                elif case == "duplicate":
                    rows[1] = rows[0]
                else:
                    rows[0].update({"old pod": dict(podUid="previous"),
                                    "other pod": dict(podUid=report["smoke"]["gateway-1"]["podUid"]),
                                    "revision": dict(infra="e" * 40), "number": dict(tenantId="1"),
                                    "path": dict(route="RT-GWY-15")}[case])
                with self.subTest(verify=verify, case=case), self.assertRaises(ValueError):
                    observe_again(tree, issuer, report, verify)

    def test_confirmed_routing_failure_needs_fallback_approval(self):
        files, auth, data = move(*handover(), GATEWAY, options(GATEWAY)[1], True)
        unit = data["units"]["central/gateway"]
        unit["pods"][1]["imageID"] = data["value"]["digest"]
        data["smoke"]["gateway-2"]["history"][1]["servedBy"] = "http://rental.region-001:8080"
        with self.assertRaisesRegex(ValueError, "untrusted observation"):
            judge(files, files, auth, data, True)
        verdict, candidate = observe_again(files, auth, data)
        self.assertEqual(verdict["status"], "failed")
        self.assertEqual(candidate[0]["next"], options(GATEWAY)[0])
        auth["approved"][GATEWAY]["values"].remove(fingerprint(options(GATEWAY)[0]))
        with self.assertRaisesRegex(ValueError, "revoked"):
            judge(files, files, auth, data, True)

    def test_regional_image_and_unrelated_service_still_use_general_probes(self):
        regional, auth, _ = state(GATEWAY)
        for files, current, key in ((regional, auth, GATEWAY), (*handover(), WEB)):
            after, updated, data = move(files, current, key, options(key)[1])
            for name in GATEWAYS:
                self.assertNotIn("history", data["smoke"][name])
            self.assertEqual(judge(after, after, updated, data, True)[0]["status"], "verified")

    def test_central_image_stall_lacks_both_histories(self):
        files, auth = handover()
        request = dict(key=GATEWAY, head=auth["head"], current=options(GATEWAY)[0],
                       next=options(GATEWAY)[1], lease=fingerprint(auth["lifecycle"]))
        plan, _, after = propose(files, files, auth, request, True)
        current, data = advance(auth, plan, after, False, stall=True)
        with self.assertRaisesRegex(ValueError, "without both Gateways"):
            judge(after, after, current, data, True)


class ResponseOrigin(unittest.TestCase):
    def test_full_rejects_old_pod(self):
        for key, name in PROBES:
            before, auth, req = state(key)
            files, updated, data = move(before, auth, key, req["next"])
            data["smoke"][name]["podUid"] = "previous-service-pod"
            with self.subTest(service=key), self.assertRaises(ValueError):
                observe_again(files, updated, data)

    def test_each_service_accepts_either_new_pod_in_both_phases(self):
        for key, name in PROBES:
            for before, auth in (state(key)[:2], state(key, initial=True)[:2]):
                files, new, data = move(before, auth, key, options(key)[1])
                self.assertEqual(judge(files, files, new, data, True)[0]["status"], "verified")
                for pod in data["units"][key[6:]]["pods"]:
                    data["smoke"][name]["podUid"] = pod["uid"]
                    self.assertEqual(observe_again(files, new, data)[0]["status"], "verified")
                for invalid in ("old", "", "  ", None, "unrelated"):
                    data["smoke"][name]["podUid"] = invalid
                    with self.subTest(key=key, invalid=invalid), self.assertRaises(ValueError):
                        observe_again(files, new, data)

    def test_recovery_rejects_pre_restore_uid(self):
        for key, name in PROBES:
            for before, auth in (state(key)[:2], start(key)):
                files, failed, data = move(before, auth, key, options(key)[1], True)
                _, (plan, _, back) = judge(files, files, failed, data, True)
                final, restored = advance(failed, plan, back, False)
                self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")
                restored["smoke"][name]["podUid"] = data["units"][key[6:]]["pods"][0]["uid"]
                with self.subTest(key=key), self.assertRaises(ValueError):
                    observe_again(back, final, restored, True)

    def test_shared_base_rejects_other_new_rental_pod(self):
        key = "base:rental-regional"
        before, auth, request = state(key)
        files, new, data = move(before, auth, key, request["next"])
        self.assertEqual(judge(files, files, new, data, True)[0]["status"], "verified")
        data["smoke"]["seoul"]["podUid"] = data["units"][DAEJEON[6:]]["pods"][1]["uid"]
        with self.assertRaisesRegex(ValueError, "wrong .*Pod"):
            observe_again(files, new, data)

    def test_payment_has_no_extra_full_probe(self):
        key = "image:central/payment"
        before, auth, request = state(key)
        files, new, data = move(before, auth, key, request["next"])
        self.assertEqual(set(data["smoke"]), {"web", "seoul", "daejeon", *GATEWAYS})
        self.assertEqual(set(data["units"]), {"central/payment"})
        self.assertEqual(judge(files, files, new, data, True)[0]["status"], "verified")


class PreSyncFailure(unittest.TestCase):
    def test_starting_redeploy_without_new_pods(self):
        for result in ("failed", "timeout"):
            with self.subTest(result=result):
                files, auth, data = presync(result)
                verdict, candidate = judge(files, files, auth, data, True)
                self.assertEqual(verdict["status"], "failed")
                self.assertEqual(candidate[0]["next"], options(RENTAL)[0])

    def test_old_response_is_not_a_successful_new_pod(self):
        files, auth, data = presync()
        data["smoke"]["seoul"] = dict(infra=data["infra"], podUid="old", ok=True)
        verdict, candidate = observe_again(files, auth, data)
        self.assertEqual(verdict["status"], "failed")
        self.assertEqual(candidate[0]["operation"], "restore")

    def test_failed_and_timed_out_jobs_restore_without_flyway(self):
        for full in (False, True):
            for result in ("failed", "timeout"):
                with self.subTest(full=full, result=result):
                    files, auth, data = presync(result, full=full)
                    verdict, (plan, _, back) = judge(files, files, auth, data, True)
                    self.assertEqual(verdict["status"], "failed")
                    self.assertEqual(plan["approvedHistory"], auth["history"][RENTAL][-2]["revision"])
                    self.assertIn(SEOUL, decode(back, True)[1])
                    final, restored = advance(auth, plan, back, False)
                    self.assertIsNone(restored["units"][SEOUL]["migration"])
                    self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")
                    restored["units"][SEOUL]["migration"] = data["units"][SEOUL]["migration"]
                    with self.assertRaisesRegex(ValueError, "unexpected migration"):
                        observe_again(back, final, restored, True)

    def test_job_and_query_evidence_cannot_be_inferred(self):
        files, auth, original = presync("timeout")
        for change in (dict(jobUid=""), dict(jobUid="  "), dict(jobUid=123), dict(archived=False),
                       dict(beforeRollout=False), dict(digest="sha256:" + "a" * 64),
                       dict(revision="b" * 40), dict(result="running"), dict(result=None)):
            data = copy.deepcopy(original)
            data["units"][SEOUL]["migration"].update(change)
            with self.subTest(job=change), self.assertRaises(ValueError):
                observe_again(files, auth, data)
        for change in (dict(query="timeout"), dict(query="partial"), dict(terminal=False), dict(mode="selective"),
                       dict(target=DAEJEON[6:]), dict(revision="b" * 40), dict(pods=[{}]), dict(migration=None)):
            data = copy.deepcopy(original)
            data["units"][SEOUL].update(change)
            with self.subTest(unit=change), self.assertRaises(ValueError):
                observe_again(files, auth, data)

    def test_empty_pods_alone_do_not_waive_smoke(self):
        before, auth = start(RENTAL)
        files, new, data = move(before, auth, RENTAL, options(RENTAL)[1], True)
        data["smoke"].clear()
        with self.assertRaisesRegex(ValueError, "incomplete smoke"):
            observe_again(files, new, data)
        data["units"][SEOUL]["pods"] = []
        with self.assertRaisesRegex(ValueError, "bad Pod sample"):
            observe_again(files, new, data)

    def test_other_probes_remain_required_in_both_phases(self):
        for full in (False, True):
            files, auth, original = presync(full=full, peers=(WEB, GATEWAY, DAEJEON))
            self.assertEqual(judge(files, files, auth, original, True)[0]["status"], "failed")
            for name in ("web", "daejeon", *GATEWAYS):
                data = copy.deepcopy(original)
                del data["smoke"][name]
                with self.subTest(full=full, name=name), self.assertRaisesRegex(ValueError, "incomplete smoke"):
                    observe_again(files, auth, data)
            data = copy.deepcopy(original)
            data["smoke"]["gateway-1"]["tenantMismatch"] = 200
            with self.assertRaisesRegex(ValueError, "Gateway contract"):
                observe_again(files, auth, data)

    def test_one_failed_job_does_not_exempt_the_other_new_rental(self):
        key = "base:rental-regional"
        before, auth, _ = state(key)
        files, new, data = stopped(before, auth, key, {SEOUL: "failed"})
        self.assertEqual(observe_again(files, new, data)[0]["status"], "failed")
        data["smoke"]["daejeon"]["podUid"] = "previous-pod"
        with self.assertRaisesRegex(ValueError, "wrong .*Pod"):
            observe_again(files, new, data)

    def test_recovery_gates_are_still_required(self):
        files, auth, data = presync()
        for case in ("compatibility", "schema", "lease", "revoked", "failure record", "no good version"):
            issuer = copy.deepcopy(auth)
            if case == "compatibility":
                issuer["prepared"][SEOUL]["backwardCompatible"] = False
            elif case == "schema":
                issuer["prepared"][SEOUL]["checkedSchema"] = "old"
            elif case == "lease":
                issuer["lifecycle"]["001"]["currentJobId"] = "B"
            elif case == "revoked":
                issuer["approved"][RENTAL]["values"].remove(fingerprint(options(RENTAL)[0]))
            elif case == "failure record":
                issuer["history"][RENTAL][-1].update(result="healthy", verified=True)
            else:
                issuer["history"][RENTAL][0].update(result="failed", verified=False)
            with self.subTest(case=case), self.assertRaises(ValueError):
                judge(files, files, issuer, data, True)

    def test_cli_blocks_first_failure_and_incomplete_job_without_patch(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for case in ("first", "no job", "missing UID", "query timeout", "partial"):
                files, auth, data = presync("timeout", first=case == "first")
                unit = data["units"][SEOUL]
                if case == "no job":
                    del unit["migration"]
                elif case == "missing UID":
                    del unit["migration"]["jobUid"]
                elif case == "query timeout":
                    unit["query"] = "timeout"
                elif case == "partial":
                    del unit["pods"]
                issue(auth, data)
                lab = root / case
                materialize(lab, cli.lab_files(files, auth, data=data))
                test_cli.Commands.cmd(2, "judge", "--lab", lab, "--input", lab / "observation.json",
                                      "--out", root / "candidate")
                self.assertFalse((root / "candidate").exists())

    def test_cli_candidate_then_verify_without_recursive_recovery(self):
        cmd = test_cli.Commands.cmd
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            lab, out = root / "failed", root / "candidate"
            files, auth, data = presync()
            materialize(lab, cli.lab_files(files, auth, data=data))
            cmd(3, "judge", "--lab", lab, "--input", lab / "observation.json", "--out", out)
            self.assertEqual(read(out / "summary.json")["operation"], "restore")
            self.assertTrue((out / "change.patch").is_file())
            cmd(0, "recheck", "--lab", lab, "--input", out)
            for name, flags, code in (("restored", [], 0), ("failed-again", ["--failure"], 2)):
                new = root / name
                cmd(0, "simulate", "--lab", lab, "--input", out, "--out", new, *flags)
                cmd(code, "verify", "--lab", new, "--input", new / "observation.json", "--out", root / "again")
                self.assertFalse((root / "again").exists())
