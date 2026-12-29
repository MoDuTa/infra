"""Continuous recovery exercises on immutable Git trees and a fixed simulation clock."""

import copy
from unittest.mock import patch

import cli
import compare
import test_cli
from catalog import TENANTS, UNITS
from ledger import attempt_key, failure_pin, identity
from manifests import decode, desired, materialize
from policy import REVIEW, encode, fingerprint, parse, route
from rehearsal import RENTAL, advance, confirm, history_samples, issue_baselines, options, state
from release import history_for, judge, manual_retry, propose, replay
from test_final import GitObjects
from test_flyway import template
from test_operations import GATEWAY, PAYMENT, WEB, observe_again
from test_subscriptions import SIM, tenants

NOW = 1800000000
SEOUL = RENTAL[6:]
DAEJEON = "daejeon/rental-regional"


def request(files, auth, key, value):
    return dict(head=auth["head"], lease=fingerprint(auth["lifecycle"]), key=key,
                current=decode(files, True)[0].get(key), next=value)


class Sequences(GitObjects):
    def setUp(self):
        self.clock = self.enterContext(patch("time.time", return_value=NOW))
        super().setUp()

    def commit_files(self, files):
        head = self.install("main", files, refresh=False)
        actual, _, contents = compare.snapshot("origin/main")
        self.assertEqual((actual, contents), (head, files))
        return head

    def bind_head(self, files, auth):
        sha = self.commit_files(files)
        auth.update(head=sha, tree=fingerprint(files))
        auth["startup"]["revision"] = sha
        for gate in auth["lifecycle"].values():
            gate["revision"] = sha

    def deploy(self, files, auth, key, value=None, failure=False, *, renew_waiting=None, **scenario):
        # Draft first. The synthetic reviewer installs a separate, scoped approval commit.
        value = options(key)[1] if value is None else value
        draft = propose(files, files, auth, request(files, auth, key, value), True)[0]
        active = copy.deepcopy(auth)
        grant = {k: active[k] for k in ("environment", "region", "tenants", "account", "issued", "expires",
                                        "approved", "publications", "availableModels")}
        fallback = None if draft["rollbackDelta"] is None else dict(next=draft["current"], delta=draft["rollbackDelta"])
        grant.update(key=key, next=value, delta=draft["delta"], rollback=fallback)
        baseline = {**files, REVIEW: encode(grant)}
        self.bind_head(baseline, active)
        if renew_waiting:
            renew_waiting(baseline, active)
        fresh = request(baseline, active, key, value)
        plan, diff, after = propose(baseline, baseline, active, fresh, True)
        self.assertEqual(replay(baseline, baseline, active, plan, diff, True), after)
        compare.compare(baseline, after, baseline, plan["files"], True)
        return after, *advance(active, plan, after, failure, head=self.commit_files(after), **scenario)

    def restore(self, files, auth, failure, **scenario):
        result, (plan, diff, back) = judge(files, files, auth, failure, True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(replay(files, files, auth, plan, diff, True), back)
        compare.compare(files, back, files, plan["files"], True)
        return back, *advance(auth, plan, back, False, head=self.commit_files(back), **scenario)

    def verified(self, files, auth, data, restoring=False):
        result, bundle = judge(files, files, auth, data, True, restoring)
        self.assertEqual(result["status"], "verified")
        self.assertIsNone(bundle)
        return confirm(files, auth, data) if restoring or data["attempt"] > 1 else auth

    def initial_retry(self, files, auth, data):
        key = data["key"]
        with self.assertRaisesRegex(ValueError, "no previous release"):
            judge(files, files, auth, data, True)
        failed = copy.deepcopy(auth["history"][key][0])
        with self.assertRaises((ValueError, KeyError)):
            manual_retry(files, auth, data, True)
        ticket = dict(issued=NOW, expires=NOW+60, pin=failure_pin(auth, failed), reviewed=True,
                      previousTerminated=True, attempt=2)
        auth["manualRetry"] = ticket
        for name, value in (("reviewed", False), ("previousTerminated", False), ("attempt", 3), ("expires", NOW)):
            stale = dict(auth, manualRetry={**ticket, name: value})
            with self.assertRaises(ValueError):
                manual_retry(files, stale, data, True)
        lab = self.root / "first-attempt"
        materialize(lab, cli.lab_files(files, auth, data=data))
        test_cli.Commands.cmd(0, "retry", "--lab", lab, "--input", lab / "observation.json")
        plan = manual_retry(files, auth, data, True)
        current, report = advance(auth, plan, files, False)
        self.assertEqual(current["history"][key][0], failed)
        self.assertEqual(current["head"], data["infra"])
        self.assertEqual((report["deploymentId"], report["attempt"]), (data["deploymentId"], 2))
        for item in current["history"][key]:
            self.assertIn(attempt_key(item), current["observations"])
        for field, value in (("reviewed", False), ("expires", NOW), ("attempt", 1)):
            bad = copy.deepcopy(current)
            bad["history"][key][-1]["permission"][field] = value
            with self.assertRaises(ValueError):
                judge(files, files, bad, report, True)
        with self.assertRaises(ValueError):
            judge(files, files, current, data, True)
        with self.assertRaises(ValueError):
            manual_retry(files, current, report, True)
        return current, report

    def startup(self, retry, *, stop_after_baseline=False):
        files, auth, _ = state(initial=True)
        self.bind_head(files, auth)
        reports = {}
        order = [SEOUL, DAEJEON, *(uid for uid in UNITS if uid not in (SEOUL, DAEJEON))]
        for uid in order:
            key = "image:" + uid
            stop = {SEOUL: "failed"} if retry and uid == SEOUL else {}
            files, auth, report = self.deploy(files, auth, key, options(key)[0], presync=stop)
            if stop:
                auth, report = self.initial_retry(files, auth, report)
            auth = self.verified(files, auth, report)
            reports[uid] = report
            if uid == SEOUL:
                with self.assertRaisesRegex(ValueError, "initial startup"):
                    self.deploy(files, auth, key)
                with self.assertRaisesRegex(ValueError, "destination not ready"):
                    self.deploy(files, auth, GATEWAY)
        self.assertEqual(auth["startup"]["firstFull"], auth["head"])
        self.assertEqual(len(auth["consumed"]), 27)
        with self.assertRaisesRegex(ValueError, "no verified history"):
            self.deploy(files, auth, "route:001")
        with self.assertRaisesRegex(ValueError, "no verified history"):
            self.deploy(files, auth, RENTAL)
        auth = issue_baselines(files, auth, reports)
        self.assertEqual(len(auth["configurationProofs"]), 9)
        base = auth["history"]["base:rental-regional"][0]["origin"]["units"][SEOUL]
        self.assertEqual(base["applied"], identity(auth["history"][RENTAL][-1]))
        self.assertEqual(base["applied"][-1], 2 if retry else 1)
        if stop_after_baseline:
            return files, auth
        for change in ("route:001", "base:rental-regional"):
            files, auth, report = self.deploy(files, auth, change, failure=True)
            files, auth, report = self.restore(files, auth, report)
            auth = self.verified(files, auth, report, True)

    def test_every_unit_resumes_through_first_full_and_both_configuration_recoveries(self):
        files, auth, _ = state(initial=True)
        self.bind_head(files, auth)
        order = [SEOUL, DAEJEON, *(u for u in UNITS if u not in (SEOUL, DAEJEON))]
        reports = {}
        for uid in order:
            key = "image:" + uid
            with self.subTest(uid=uid):
                files, failed, first = self.deploy(files, auth, key, options(key)[0], stall=True)
                self.assertEqual(failed["startup"]["phase"], "STARTING")
                previous = failed["history"][key][-1]
                self.clock.return_value += 1
                now = self.clock.return_value
                if uid == order[-1]:
                    # The last unit crosses into FULL on the original SHA under a different approval HEAD.
                    grant = parse(files[REVIEW])
                    grant.update(issued=now, expires=now + 3600)
                    files = {**files, REVIEW: encode(grant)}
                    self.bind_head(files, failed)
                    failed["renewal"] = dict(issued=now, expires=now + 30, authorized=True,
                                             approvalOnly=True, pin=failure_pin(failed, previous))
                failed["manualRetry"] = dict(issued=now, expires=now + 30, reviewed=True, previousTerminated=True,
                                             pin=failure_pin(failed, previous), attempt=2)
                retry = manual_retry(files, failed, first, True)
                latest, report = advance(failed, retry, files, False, resume=True)
                a, b = latest["controllers"][uid]
                self.assertEqual((a["phase"], b["phase"]), ("Rollout", "Resumed"))
                self.assertEqual(a, failed["controllers"][uid][0])
                self.assertEqual(a["replicaSet"], b["replicaSet"])
                self.assertEqual(a["status"], b["status"])
                self.assertEqual(b["podUids"][0], a["podUids"][0])
                if UNITS[uid].db:
                    self.assertNotEqual(a["job"]["jobUid"], b["job"]["jobUid"])
                    self.assertEqual((a["job"]["result"], b["job"]["result"]), ("success", "success"))
                else:
                    self.assertIsNone(b["job"])
                self.assertEqual(latest["observations"][attempt_key(previous)], fingerprint(first))
                auth = self.verified(files, latest, report)
                reports[uid] = report
        self.assertEqual((len(reports), len(auth["observations"]), len(auth["resolutions"])), (27, 54, 27))
        self.assertEqual(auth["startup"]["phase"], "FULL")
        last = order[-1]
        applied = reports[last]["infra"]
        self.assertNotEqual(auth["head"], applied)
        self.assertEqual(auth["startup"]["firstFull"], applied)
        self.assertEqual(auth["firstFullKey"], applied + "/2")
        self.assertIn(last, reports[last]["smoke"])
        for invalid in (dict(auth, firstFullKey=applied),
                        dict(auth, startup=dict(auth["startup"], firstFull="1" * 40))):
            with self.assertRaises(ValueError):
                judge(files, files, invalid, reports[last], True)
        # Historical retry permits have expired. The current authority and reports remain fresh.
        self.clock.return_value += 60
        with self.assertRaisesRegex(ValueError, "wrong final commissioning"):
            issue_baselines(files, dict(auth, firstFullKey=applied), reports)
        auth = issue_baselines(files, auth, reports)
        self.assertEqual(len(auth["configurationProofs"]), 9)
        for change in ("route:001", "base:rental-regional"):
            forged = copy.deepcopy(auth)
            proof = forged["history"][change][0]["origin"]
            target = next(iter(proof["units"]))
            control = forged["controllers"][target][-1]
            control["status"]["rolloutRevision"] += 1
            proof["units"][target]["controller"] = fingerprint(control)
            forged["configurationProofs"][change] = fingerprint(proof)
            with self.assertRaisesRegex(ValueError, "differs from observation"):
                history_for(forged, change)
            for receipt in auth["history"][change][0]["origin"]["units"].values():
                self.assertEqual(receipt["applied"][-1], 2)
            files, auth, report = self.deploy(files, auth, change, failure=True)
            files, auth, report = self.restore(files, auth, report)
            auth = self.verified(files, auth, report, True)
            self.assertTrue(all(unit["migration"] is None for unit in report["units"].values()))

        # Web has no route/base origin receipt. Its own recovery must still verify the preceding resume.
        files, auth, report = self.deploy(files, auth, WEB, failure=True)
        forged = copy.deepcopy(auth)
        forged["controllers"][WEB[6:]][-2]["observedAt"] += 1
        with self.assertRaisesRegex(ValueError, "unconfirmed retry observation"):
            judge(files, files, forged, report, True)
        files, auth, report = self.restore(files, auth, report)
        self.verified(files, auth, report, True)

    def test_clean_start_to_first_configuration_failures(self):
        self.startup(False)

    def test_same_commit_first_retry_to_first_configuration_failures(self):
        self.startup(True)

    def test_gateway_cannot_invent_regional_or_central_rental(self):
        files, auth, _ = state(initial=True)
        for key in (RENTAL, "image:" + DAEJEON):
            with self.assertRaisesRegex(ValueError, "destination not ready"):
                self.deploy(files, auth, GATEWAY)
            files, auth, data = self.deploy(files, auth, key, options(key)[0])
            self.verified(files, auth, data)
        auth["initialRoutes"]["001"] = route("001", True)
        with self.assertRaisesRegex(ValueError, "destination not ready"):
            self.deploy(files, auth, GATEWAY)
        sample = {**decode(files, True)[0], **{"route:" + k: v for k, v in auth["initialRoutes"].items()}}
        with self.assertRaisesRegex(ValueError, "destination not ready"):
            history_samples(sample, auth["head"], "pod", None)
        for key in ("image:central/rental-central", GATEWAY):
            files, auth, data = self.deploy(files, auth, key, options(key)[0])
            self.verified(files, auth, data)
        self.assertEqual([r["status"] for r in data["smoke"]["gateway-1"]["history"]], [410, 200, 200])
        auth["prepared"]["central/rental-central"]["service"] = False
        with self.assertRaisesRegex(ValueError, "unverified Gateway destination"):
            judge(files, files, auth, data, True)

    def test_flyway_stop_then_stall_then_rollout_failure_recover_in_order(self):
        files, auth, _ = state()
        for scenario, expected in ((dict(presync={SEOUL: "failed"}), "Retained"),
                                   (dict(stall=True), "Reused"), (dict(failure=True), "Reused")):
            files, auth, data = self.deploy(files, auth, RENTAL, **scenario)
            self.assertEqual(data["units"][SEOUL]["migration"]["result"],
                             "failed" if "presync" in scenario else "success")
            files, auth, data = self.restore(files, auth, data)
            auth = self.verified(files, auth, data, True)
            self.assertEqual(auth["controllers"][SEOUL][-1]["phase"], expected)
            self.assertIsNone(data["units"][SEOUL]["migration"])
        self.assertEqual(len(auth["resolutions"]), 3)

    def test_same_v2_fresh_and_reactivated_with_second_failure_and_drain(self):
        files, live, _ = state()
        after, failed, timeout = self.deploy(files, live, RENTAL, stall=True)
        old = timeout["units"][SEOUL]["replicaSet"]
        back, final, report = self.restore(after, failed, timeout)
        auth = self.verified(back, final, report, True)
        for fresh in (False, True):
            for fail in (False, True):
                tree, current, data = self.deploy(back, auth, RENTAL, stall=fail, fresh_rs={SEOUL} if fresh else set())
                unit = data["units"][SEOUL]
                self.assertEqual(unit["replicaSet"]["uid"] == old["uid"], not fresh)
                self.assertEqual(current["controllers"][SEOUL][-1]["phase"], "Rollout" if fresh else "Reactivated")
                self.assertEqual(template(after), template(tree))
                if fail:
                    restored, latest, verified = self.restore(tree, current, data)
                    self.verified(restored, latest, verified, True)
                    drain = verified["units"][SEOUL]["deployment"]["failedReplicaSet"]
                    self.assertEqual((drain["replicas"], drain["pods"], drain["serving"]), (0, [], []))
                    drain["serving"].append(unit["pods"][0]["uid"])
                    latest["controllers"][SEOUL][-1]["status"]["failedReplicaSet"] = drain
                    with self.assertRaisesRegex(ValueError, "still active"):
                        observe_again(restored, latest, verified, True)
                else:
                    self.verified(tree, current, data)

    def test_reactivation_needs_creation_owner_template_and_fresh_probes(self):
        before, auth, _ = state()
        failed, issuer, data = self.deploy(before, auth, RENTAL, stall=True)
        back, final, recovered = self.restore(failed, issuer, data)
        live = self.verified(back, final, recovered, True)
        after, original, report = self.deploy(back, live, RENTAL)
        for part in ("owner", "namespace", "digest", "template", "missing", "old response", "stale", "revision"):
            current, observed = copy.deepcopy((original, report))
            unit = observed["units"][SEOUL]
            log = current["controllers"][SEOUL]
            if part == "missing":
                del log[1]
            elif part == "old response":
                observed["smoke"]["seoul"] = data["smoke"]["seoul"]
            elif part in ("stale", "revision"):
                status = unit["deployment"]
                field = "observedGeneration" if part == "stale" else "rolloutRevision"
                status[field] -= 1
                log[-1]["status"] = status
            else:
                unit["replicaSet"][part] = "wrong"
                log[-1]["replicaSet"][part] = "wrong"
            with self.subTest(part=part), self.assertRaises(ValueError):
                observe_again(after, current, observed)

    def test_seoul_stays_central_when_daejeon_reactivates_old_gateway(self):
        files, auth, _ = state()
        responses = []
        for n, central in (("001", True), ("002", True), ("002", False)):
            files, auth, data = self.deploy(files, auth, "route:" + n, route(n, central))
            self.verified(files, auth, data)
            responses.append(data)
            for name in ("gateway-1", "gateway-2"):
                by_number = data["smoke"][name]["history"]
                self.assertEqual([r["status"] for r in by_number if r["tenantId"] == "001"], [410, 200])
                expected = [410, 200] if n == "002" and central else [200]
                self.assertEqual([r["status"] for r in by_number if r["tenantId"] == "002"], expected)
        log = auth["controllers"][GATEWAY[6:]]
        self.assertEqual(log[-1]["phase"], "Reactivated")
        self.assertEqual(log[-1]["replicaSet"], log[-3]["replicaSet"])
        stale = copy.deepcopy(data)
        stale["smoke"] = responses[0]["smoke"]
        with self.assertRaises(ValueError):
            observe_again(files, auth, stale)

    def test_no_web_release_until_configuration_rollback_is_verified(self):
        for key in ("route:001", "base:bike"):
            before, auth, _ = state(key)
            failed, live, report = self.deploy(before, auth, key, failure=True)
            with self.assertRaisesRegex(ValueError, "unresolved"):
                self.deploy(failed, live, WEB)
            files, final, recovery = self.restore(failed, live, report)
            with self.assertRaisesRegex(ValueError, "independent recovery verification"):
                self.deploy(files, final, WEB)
            verified = self.verified(files, final, recovery, True)
            after, current, data = self.deploy(files, verified, WEB)
            self.verified(after, current, data)

    def test_renewal_rechecks_schema_subscription_and_job_before_recovery(self):
        for key in (RENTAL, SIM):
            files, auth, _ = state(key)
            files, auth, report = self.deploy(files, auth, key, failure=True)
            grant = parse(files[REVIEW])
            grant["expires"] += 60
            renewed = {**files, REVIEW: encode(grant)}
            self.bind_head(renewed, auth)
            failure = auth["history"][key][-1]
            auth["renewal"] = dict(pin=failure_pin(auth, failure), authorized=True, approvalOnly=True,
                                   issued=NOW, expires=NOW + 60)
            for reason in ("expired", "job", "target"):
                stale = copy.deepcopy(auth)
                if reason == "expired":
                    stale["renewal"]["expires"] = NOW
                elif reason == "job":
                    stale["lifecycle"]["001"].update(jobId="B", currentJobId="B")
                elif key == RENTAL:
                    stale["prepared"][SEOUL].update(currentSchema="other", checkedSchema="other")
                else:
                    stale["approved"][key]["subscription"]["tenants"] = ["001"]
                with self.subTest(key=key, reason=reason), self.assertRaises(ValueError):
                    judge(renewed, renewed, stale, report, True)
            back, current, data = self.restore(renewed, auth, report)
            self.verified(back, current, data, True)

    def test_first_pod_nonresponse_contradiction_missing_or_old_response(self):
        for key, name in ((WEB, "web"), (RENTAL, "seoul")):
            files, auth, _ = state(key)
            after, current, data = self.deploy(files, auth, key, stall=True)
            probe = data["smoke"][name]
            pod, = data["units"][key[6:]]["pods"]
            self.assertEqual((pod["uid"], False, False), (probe["podUid"], pod["responding"], probe["ok"]))
            self.assertIsNotNone(judge(after, after, current, data, True)[1])
            for case in ("contradiction", "missing", "old"):
                issuer, bad = copy.deepcopy((current, data))
                if case == "missing":
                    del bad["smoke"][name]
                elif case == "old":
                    old = auth["controllers"][key[6:]][-1]["podUids"][0]
                    bad["smoke"][name].update(podUid=old, ok=True)
                else:
                    bad["smoke"][name]["ok"] = True
                with self.subTest(key=key, case=case), self.assertRaises(ValueError):
                    observe_again(after, issuer, bad)

    def test_stop_new_job_handover_retirement_and_other_services_both_directions(self):
        for retired, active in (("seoul", "daejeon"), ("daejeon", "seoul")):
            number = TENANTS[retired]
            files, auth, _ = state()
            key = "image:" + retired + "/bike"
            files, auth, original = self.deploy(files, auth, key, failure=True)
            files, auth, verified = self.restore(files, auth, original)
            auth = self.verified(files, auth, verified, True)
            delayed = request(files, auth, key, options(key)[1])
            gate = auth["lifecycle"][number]
            gate["stops"].append("A")
            for target in (key, WEB, SIM, "image:" + active + "/bike"):
                with self.assertRaises(ValueError):
                    self.deploy(files, auth, target)
            gate.update(jobId="B", currentJobId="B", inFlight=["A"])
            with self.assertRaises(ValueError):
                self.deploy(files, auth, WEB)
            gate["inFlight"] = []
            with self.assertRaises(ValueError):
                propose(files, files, auth, delayed, True)
            files, auth, report = self.deploy(files, auth, PAYMENT)
            self.verified(files, auth, report)
            files, auth, report = self.deploy(files, auth, "route:" + number)
            self.verified(files, auth, report)
            # Independent teardown completes B. Keep the tombstone, requests and rollout history.
            auth["lifecycle"][number].update(state="RETIRED", teardowns=["B"])
            auth["startup"]["operating"] = [u for u in auth["startup"]["operating"]
                                             if not u.startswith(retired + "/")]
            files, auth, report = self.deploy(files, auth, "route:" + number, "REMOVED")
            self.verified(files, auth, report)
            values, restores = decode(files, True)
            remaining = {k: v for k, v in values.items() if not k.startswith("image:" + retired + "/")}
            files = desired(remaining, restores, parse(files[REVIEW]))
            self.bind_head(files, auth)
            with self.assertRaises(ValueError):
                propose(files, files, auth, delayed, True)
            with self.assertRaises((ValueError, KeyError)):
                judge(files, files, auth, original, True)
            for target in (key, SIM):
                with self.assertRaises(ValueError):
                    self.deploy(files, auth, target)
            for target in ("image:" + active + "/bike", WEB):
                files, auth, data = self.deploy(files, auth, target)
                self.verified(files, auth, data)
            auth["approved"][SIM]["subscription"]["tenants"] = [TENANTS[active]]
            files, auth, data = self.deploy(files, auth, SIM, failure=True)
            back, final, report = self.restore(files, auth, data)
            self.verified(back, final, report, True)
            self.assertEqual(tenants(back, SIM[6:]), TENANTS[active])
            self.assertNotIn(key, decode(back, True)[0])
            self.assertEqual(final["lifecycle"][number]["stops"], ["A"])
            for name in ("gateway-1", "gateway-2"):
                self.assertEqual([r["status"] for r in report["smoke"][name]["history"]
                                  if r["tenantId"] == number], [410, 200])

    def test_gateway_second_pod_stalls_then_both_restore_on_git(self):
        files, auth, _ = state("route:001")
        failed, issuer, report = self.deploy(files, auth, "route:001", second_stall=True)
        unit = report["units"]["central/gateway"]
        self.assertEqual([p["ready"] for p in unit["pods"]], [True, False])
        self.assertEqual(len(unit["replacement"]["remaining"]), 1)
        self.assertEqual(len(unit["replacement"]["serving"]), 2)
        self.assertEqual(report["smoke"]["gatewayUnavailable"]["reason"], "second-pod-not-ready")
        with self.assertRaises(ValueError):
            self.deploy(failed, issuer, WEB)
        fixed, current, proof = self.restore(failed, issuer, report)
        self.verified(fixed, current, proof, True)
        self.assertEqual(decode(fixed, True)[0]["route:001"], "ACTIVE")
        for probe in ("gateway-1", "gateway-2"):
            row = proof["smoke"][probe]["history"][0]
            self.assertEqual((row["status"], row["servedBy"]), (200, "http://rental.region-001:8080"))

    def test_removed_survives_unrelated_git_rollback_and_subscription_refresh(self):
        files, auth, _ = state()
        files, auth, report = self.deploy(files, auth, "route:001")
        self.verified(files, auth, report)
        auth["lifecycle"]["001"].update(state="RETIRED", teardowns=["A"])
        auth["startup"]["operating"] = [uid for uid in auth["startup"]["operating"] if not uid.startswith("seoul/")]
        files, auth, removed = self.deploy(files, auth, "route:001", "REMOVED")
        self.verified(files, auth, removed)
        self.assertIsNone(parse(files[REVIEW])["rollback"])
        with self.assertRaises(ValueError):
            self.deploy(files, auth, "route:001", "ACTIVE")
        auth["approved"][SIM]["subscription"]["tenants"] = ["002"]
        failed, current, report = self.deploy(files, auth, SIM, failure=True)
        fixed, final, restored = self.restore(failed, current, report)
        self.verified(fixed, final, restored, True)
        for tree in (failed, fixed):
            self.assertEqual(decode(tree, True)[0]["route:001"], "REMOVED")
            self.assertEqual(tenants(tree, SIM[6:]), "002")
