"""Independent operator scenarios for multi-tenant routing, teardown and staged startup."""

import copy
import unittest

from pathlib import Path
from tempfile import TemporaryDirectory

import cli
import test_cli
from manifests import decode, desired, materialize
from policy import fingerprint, read, route
from rehearsal import RENTAL, advance, options, record, state
from release import judge, propose, replay
from test_review import issue

WEB = "image:central/admin-web"
PAYMENT = "image:central/payment"
GATEWAY = "image:central/gateway"
BIKE = "image:daejeon/bike"
CENTRAL = "http://rental.central:8080"


def move(files, auth, key, value, failure=False):
    current = decode(files, True)[0].get(key)
    req = dict(head=auth["head"], key=key, current=current, next=value,
               lease=fingerprint(auth["lifecycle"]))
    plan, patch, after = propose(files, files, auth, req, True)
    if replay(files, files, auth, plan, patch, True) != after:
        raise AssertionError("replay differs")
    updated, data = advance(auth, plan, after, failure)
    return after, updated, data


def retired(key, role="seoul", *, completed=True):
    files, auth, req = state(key)
    number = {"seoul": "001", "daejeon": "002"}[role]
    files, auth, data = move(files, auth, "route:" + number, route(number, True))
    if judge(files, files, auth, data, True)[0]["status"] != "verified":
        raise AssertionError("history handover failed")
    auth["startup"]["operating"] = [u for u in auth["startup"]["operating"] if not u.startswith(role + "/")]
    auth["lifecycle"][number].update(state="RETIRED", teardowns=["A"])
    if completed:
        files, auth, data = move(files, auth, "route:" + number, "REMOVED")
        if judge(files, files, auth, data, True)[0]["status"] != "verified":
            raise AssertionError("removed route verification failed")
    req.update(head=auth["head"], lease=fingerprint(auth["lifecycle"]), current=decode(files, True)[0][key])
    return files, auth, req


def handover():
    files, auth, _ = state("route:001")
    files, auth, first = move(files, auth, "route:001", route("001", True))
    if judge(files, files, auth, first, True)[0]["status"] != "verified":
        raise AssertionError("Seoul handover")
    return files, auth


def observe_again(files, auth, data, verify=False):
    issue(auth, data)
    return judge(files, files, auth, data, True, verify)


class Handover(unittest.TestCase):
    def check_directions(self, data, both):
        expected = {("001", "RT-GWY-06"): (410, None), ("001", "RT-GWY-14"): (200, CENTRAL)}
        if both:
            expected.update({("002", "RT-GWY-06"): (410, None), ("002", "RT-GWY-14"): (200, CENTRAL)})
        else:
            expected["002", "RT-GWY-06"] = (200, "http://rental.region-002:8080")
        for name in ("gateway-1", "gateway-2"):
            probe = data["smoke"][name]
            self.assertEqual(len(probe["history"]), len(expected))
            self.assertEqual({(r["tenantId"], r["route"]): (r["status"], r["servedBy"])
                              for r in probe["history"]}, expected)

    def test_second_handover_keeps_seoul_central(self):
        before, auth = handover()
        files, auth, data = move(before, auth, "route:002", route("002", True))
        self.check_directions(data, True)
        self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
        back, new, data = move(files, auth, "route:002", route("002", False))
        self.check_directions(data, False)
        self.assertEqual(judge(back, back, new, data, True)[0]["status"], "verified")

    def test_only_daejeon_recovers(self):
        before, auth = handover()
        files, auth, data = move(before, auth, "route:002", route("002", True), True)
        result, (plan, _, back) = judge(files, files, auth, data, True)
        self.assertEqual(result["status"], "failed")
        new, data = advance(auth, plan, back, False)
        self.check_directions(data, False)
        self.assertEqual(judge(back, back, new, data, True, True)[0]["status"], "verified")

    def test_old_false_positive_and_misdirection(self):
        before, auth = handover()
        files, auth, original = move(before, auth, "route:002", route("002", True))
        for case in ("old regional", "redirect", "wrong server", "forwarded"):
            data = copy.deepcopy(original)
            rows = data["smoke"]["gateway-2"]["history"]
            if case == "old regional":
                rows[0].update(status=200, servedBy="http://rental.region-001:8080")
                del rows[1]
            elif case == "redirect":
                rows[0].update(status=302, servedBy=CENTRAL)
            elif case == "wrong server":
                rows[1]["servedBy"] = "http://rental.region-002:8080"
            else:
                rows[0]["servedBy"] = CENTRAL
            with self.subTest(case=case), self.assertRaises(ValueError):
                observe_again(files, auth, data)

    def test_missing_duplicate_wrong_tenant_or_stale_sample(self):
        before, auth = handover()
        files, auth, original = move(before, auth, "route:002", route("002", True))
        for case in ("missing", "duplicate", "wrong pod", "old revision", "tenant", "numeric"):
            data = copy.deepcopy(original)
            rows = data["smoke"]["gateway-1"]["history"]
            if case == "missing":
                rows.pop(1)
            elif case == "duplicate":
                rows[1] = rows[0]
            else:
                rows[0].update({"wrong pod": dict(podUid="old-pod"), "old revision": dict(infra="b" * 40),
                                "tenant": dict(tenantId="003"), "numeric": dict(tenantId=1)}[case])
            with self.subTest(case=case), self.assertRaises(ValueError):
                observe_again(files, auth, data)

    def test_other_tenant_approval_may_be_revoked(self):
        files, auth = handover()
        auth["approved"]["route:001"]["values"] = []
        with self.assertRaisesRegex(ValueError, "revoked"):
            move(files, auth, "route:002", route("002", True))


class Retirement(unittest.TestCase):
    def test_web_does_not_touch_retired_seoul(self):
        files, auth, request = retired(WEB)
        plan, _, after = propose(files, files, auth, request, True)
        updated, data = advance(auth, plan, after, False)
        self.assertNotIn("seoul", data["smoke"])
        self.assertEqual(judge(after, after, updated, data, True)[0]["status"], "verified")

    def test_unrelated_deploy_and_recovery_preserve_tombstone(self):
        for key in (WEB, PAYMENT, BIKE, GATEWAY):
            with self.subTest(key=key):
                before, auth, req = retired(key)
                after, success, probes = move(before, auth, key, req["next"])
                self.assertEqual(judge(after, after, success, probes, True)[0]["status"], "verified")
                after, failed, probes = move(before, auth, key, req["next"], True)
                result, (back, patch, fixed) = judge(after, after, failed, probes, True)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(replay(after, after, failed, back, patch, True), fixed)
                final, data = advance(failed, back, fixed, False)
                self.assertEqual(judge(fixed, fixed, final, data, True, True)[0]["status"], "verified")
                self.assertEqual(final["lifecycle"]["001"]["teardowns"], ["A"])
                self.assertNotIn("seoul", data["smoke"])

    def test_retired_no_longer_has_releases(self):
        files, auth, req = retired(PAYMENT)
        values = {k: v for k, v in decode(files, True)[0].items() if not k.startswith("image:seoul/")}
        files = desired(values)
        auth["tree"] = fingerprint(files)
        after, updated, data = move(files, auth, PAYMENT, req["next"])
        self.assertEqual(judge(after, after, updated, data, True)[0]["status"], "verified")

    def test_retired_gateway_probes_on_deploy_and_restore(self):
        before, auth, request = retired(GATEWAY)
        after, failed, data = move(before, auth, GATEWAY, request["next"], True)
        _, (back, _, fixed) = judge(after, after, failed, data, True)
        final, restored = advance(failed, back, fixed, False)
        for files, current, original, verify in ((after, failed, data, False), (fixed, final, restored, True)):
            for name in ("gateway-1", "gateway-2"):
                rows = original["smoke"][name]["history"]
                self.assertEqual([(r["route"], r["status"], r["servedBy"]) for r in rows if r["tenantId"] == "001"],
                                 [("RT-GWY-06", 410, None), ("RT-GWY-14", 200, CENTRAL)])
                forwarded = copy.deepcopy(original)
                forwarded["smoke"][name]["history"][0].update(status=200, servedBy="http://rental.region-001:8080")
                with self.assertRaisesRegex(ValueError, "retired route not confirmed"):
                    observe_again(files, current, forwarded, verify)
                for index in (0, 1):
                    changed = copy.deepcopy(original)
                    del changed["smoke"][name]["history"][index]
                    with self.subTest(name=name, index=index, verify=verify), self.assertRaises(ValueError):
                        observe_again(files, current, changed, verify)

    def test_direct_base_route_ai_and_model_stay_blocked(self):
        for key in (RENTAL, "image:seoul/bike", "base:rental-regional", "route:001",
                    "image:ai/average", "model:seoul"):
            files, auth, request = retired(key)
            if key == "route:001":
                request["next"] = route("001", False)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "retired tenant"):
                propose(files, files, auth, request, True)

    def test_old_deploy_and_recovery_cannot_revive_seoul(self):
        for key in (RENTAL, "route:001", "base:bike"):
            before, auth, req = state(key)
            plan, patch, after = propose(before, before, auth, req, True)
            failed, data = advance(auth, plan, after, True)
            _, (back, inverse, _) = judge(after, after, failed, data, True)
            for files, issuer, summary, diff in ((before, auth, plan, patch), (after, failed, back, inverse)):
                issuer["lifecycle"]["001"].update(state="RETIRED", teardowns=["A"])
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "stale deployment job"):
                    replay(files, files, issuer, summary, diff, True)
                summary["lease"] = fingerprint(issuer["lifecycle"])
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "retired tenant"):
                    replay(files, files, issuer, summary, diff, True)

    def test_incomplete_or_inconsistent_retirement(self):
        before, auth, req = retired(WEB)
        after, failed, data = move(before, auth, WEB, req["next"], True)
        _, (back, inverse, _) = judge(after, after, failed, data, True)
        for change in (dict(state="STOPPED"), dict(state="RETIRING"), dict(state="ACTIVE"),
                       dict(teardowns=[]), dict(teardowns=["old"]), dict(inFlight=["A"]),
                       dict(currentJobId="B"), dict(stops=["A"]), dict(revision="c" * 40)):
            for issuer, request, files in ((auth, req, before), (failed, back, after)):
                current = copy.deepcopy(issuer)
                current["lifecycle"]["001"].update(change)
                updated = dict(request, lease=fingerprint(current["lifecycle"]))
                with self.subTest(change=change), self.assertRaises(ValueError):
                    if issuer is auth:
                        propose(files, files, current, updated, True)
                    else:
                        replay(files, files, current, updated, inverse, True)

    def test_gateway_cannot_reenable_regional_path(self):
        before, auth, req = retired(GATEWAY)
        values = decode(before, True)[0]
        values["route:001"] = route("001", False)
        files = desired(values)
        auth["tree"] = fingerprint(files)
        with self.assertRaisesRegex(ValueError, "retired regional route"):
            propose(files, files, auth, req, True)

    def test_revocation_lease_and_missing_gateway_evidence(self):
        before, auth, req = retired(GATEWAY)
        plan, _, after = propose(before, before, auth, req, True)
        stalled, probes = advance(auth, plan, after, False, stall=True)
        with self.assertRaisesRegex(ValueError, "without both Gateways"):
            judge(after, after, stalled, probes, True)
        failed, data = advance(auth, plan, after, True)
        failed["lifecycle"]["001"]["currentJobId"] = "B"
        with self.assertRaisesRegex(ValueError, "observation job"):
            judge(after, after, failed, data, True)
        failed["lifecycle"]["001"]["currentJobId"] = "A"
        failed["approved"][GATEWAY]["values"].remove(fingerprint(req["current"]))
        with self.assertRaisesRegex(ValueError, "revoked"):
            judge(after, after, failed, data, True)


class Startup(unittest.TestCase):
    def test_first_rental_only(self):
        files, auth, request = state(initial=True)
        plan, _, after = propose(files, files, auth, request, True)
        updated, data = advance(auth, plan, after, False)
        self.assertEqual(set(data["smoke"]), {"seoul"})
        self.assertEqual(judge(after, after, updated, data, True)[0]["status"], "verified")
        data["smoke"]["seoul"]["podUid"] = "unrelated"
        with self.assertRaisesRegex(ValueError, "wrong startup Pod"):
            observe_again(after, updated, data)
        data["smoke"].clear()
        with self.assertRaisesRegex(ValueError, "incomplete smoke"):
            observe_again(after, updated, data)

    def test_initial_cli_and_failure_without_previous(self):
        cmd = test_cli.Commands.cmd
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            seed, bundle = root / "seed", root / "change"
            cmd(0, "example", "--initial", "--out", seed)
            self.assertEqual(read(seed / "authority.json")["history"], {})
            cmd(0, "prepare", "--lab", seed, "--input", seed / "request.json", "--out", bundle)
            cmd(0, "recheck", "--lab", seed, "--input", bundle)
            for case in ("ok", "failure", "stall"):
                lab = root / case
                flags = [] if case == "ok" else ["--" + case]
                cmd(0, "simulate", "--lab", seed, "--input", bundle, "--out", lab, *flags)
                observation = lab / "observation.json"
                self.assertEqual(set(read(observation)["smoke"]), {"seoul"})
                result = cmd(0 if case == "ok" else 2, "judge", "--lab", lab,
                             "--input", observation, "--out", root / "unexpected")
                if case == "ok":
                    self.assertIn("verified", result)
                self.assertFalse((root / "unexpected").exists())

    def test_next_service_requires_existing_rental(self):
        before, auth, req = state(initial=True)
        after, first, data = move(before, auth, RENTAL, req["next"])
        self.assertEqual(judge(after, after, first, data, True)[0]["status"], "verified")
        for key, names in ((WEB, {"web"}), ("image:seoul/bike", {"seoul/bike"}),
                           (GATEWAY, {"gateway-1", "gateway-2", "daejeon"})):
            if key == GATEWAY:
                with self.assertRaisesRegex(ValueError, "destination not ready"):
                    move(after, first, key, options(key)[1])
                other = "image:daejeon/rental-regional"
                after, first, report = move(after, first, other, options(other)[0])
                self.assertEqual(judge(after, after, first, report, True)[0]["status"], "verified")
            files, current, data = move(after, first, key, options(key)[1])
            self.assertEqual(set(data["smoke"]), {"seoul"} | names)
            self.assertEqual(judge(files, files, current, data, True)[0]["status"], "verified")
            del data["smoke"]["seoul"]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "incomplete smoke"):
                observe_again(files, current, data)

    def test_full_operation_cannot_skip_checks(self):
        before, auth, req = state()
        files, current, original = move(before, auth, RENTAL, req["next"])
        for key in ("web", "seoul", "daejeon", "gateway-1", "gateway-2"):
            data = copy.deepcopy(original)
            del data["smoke"][key]
            data["bootstrap"] = True
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "incomplete smoke"):
                observe_again(files, current, data)

    def test_untrusted_first_stage_or_roster(self):
        before, auth, req = state()
        files, current, data = move(before, auth, RENTAL, req["next"])
        for change in (dict(phase="STARTING"), dict(phase="STARTING", firstFull=None),
                       dict(phase="STARTING", operating=[RENTAL[6:]], firstFull=None),
                       dict(phase="UNKNOWN"), dict(revision="e" * 40), dict(operating=[])):
            issuer = copy.deepcopy(current)
            issuer["startup"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                judge(files, files, issuer, data, True)

    def test_missing_history_or_contradictory_approval(self):
        before, auth, req = state(initial=True)
        after, first, data = move(before, auth, RENTAL, req["next"])
        for case in ("no approval", "missing", "unknown", "earlier full", "removed"):
            issuer = copy.deepcopy(first)
            if case == "no approval":
                del issuer["startup"]
            elif case == "missing":
                del issuer["history"][RENTAL]
            elif case == "unknown":
                issuer["history"][RENTAL][0]["verified"] = False
            elif case == "earlier full":
                issuer["startup"]["firstFull"] = "f" * 40
            else:
                issuer["history"][WEB] = [record(WEB, options(WEB)[0], "f" * 40, 1, True, "deploy")]
            with self.subTest(case=case), self.assertRaises(ValueError):
                judge(after, after, issuer, data, True)

    def test_tamper_vs_missing_probe_at_cli(self):
        before, auth, req = state(initial=True)
        files, current, data = move(before, auth, RENTAL, req["next"])
        data["smoke"] = {}
        with self.assertRaisesRegex(ValueError, "untrusted observation"):
            judge(files, files, current, data, True)
        issue(current, data)
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            lab = root / "auth"
            materialize(lab, cli.lab_files(files, current, data=data))
            test_cli.Commands.cmd(2, "judge", "--lab", lab, "--input", lab / "observation.json",
                                  "--out", root / "recovery")
            self.assertFalse((root / "recovery").exists())
