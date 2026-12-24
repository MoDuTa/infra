"""Current and archived evidence for explicitly authorized initial rollout retries."""

import copy
import unittest
from unittest.mock import patch

from ledger import attempt_key, failure_pin
from policy import fingerprint
from rehearsal import RENTAL, advance, confirm, options, state
from release import first_success, judge, manual_retry, propose
from test_flyway import restore
from test_operations import WEB, move

SEOUL = RENTAL[6:]
NOW = 1800000000


def initial_failure(key, **scenario):
    files, auth, request = state(key, initial=True)
    plan, _, after = propose(files, files, auth, request, True)
    return after, *advance(auth, plan, after, False, **scenario)


def authorize(files, auth, failure, now):
    failed = auth["history"][failure["key"]][-1]
    auth["manualRetry"] = dict(pin=failure_pin(auth, failed), attempt=failed["attempt"] + 1,
                               previousTerminated=True, reviewed=True, issued=now, expires=now + 30)
    return manual_retry(files, auth, failure, True)


def reissue(auth, report):
    """Recompute the synthetic digest and align the controller before testing inner checks."""
    event = auth["history"][report["key"]][-1]
    uid = report["key"][6:]
    item = auth["controllers"][uid][-1]
    unit = report["units"][uid]
    rs = unit["replicaSet"]
    item.update(status=copy.deepcopy(unit["deployment"]), job=copy.deepcopy(unit["migration"]),
                podUids=[p["uid"] for p in unit["pods"]], report=copy.deepcopy(report),
                replicaSet={k: v for k, v in rs.items() if k not in ("desired", "ready")})
    auth["observations"][attempt_key(event)] = fingerprint(report)


class Resumed(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch("time.time", return_value=NOW))

    def resume(self, key=RENTAL):
        files, auth, first = initial_failure(key, stall=True)
        self.clock.return_value += 1
        plan = authorize(files, auth, first, self.clock.return_value)
        current, report = advance(auth, plan, files, False, resume=True)
        self.assertEqual(judge(files, files, current, report, True)[0]["status"], "verified")
        return files, current, report

    def test_stalled_second_attempt_requires_a_third_ticket_and_independent_resolution(self):
        files, failed, first = initial_failure(RENTAL, stall=True)
        second = authorize(files, failed, first, NOW)
        current, again = advance(failed, second, files, False, resume=True, stall=True)
        self.assertEqual(judge(files, files, current, again, True, observe_only=True)[0]["status"], "failed")
        with self.assertRaises(ValueError):
            manual_retry(files, current, again, True)
        self.clock.return_value += 1
        third = authorize(files, current, again, NOW + 1)
        for field, value in (("pin", second["permission"]["pin"]), ("expires", NOW + 1),
                             ("previousTerminated", False), ("reviewed", False), ("attempt", 2)):
            bad = dict(current, manualRetry={**current["manualRetry"], field: value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                manual_retry(files, bad, again, True)
        latest, report = advance(current, third, files, False, resume=True)
        self.assertEqual([x["phase"] for x in latest["controllers"][SEOUL]], ["Rollout", "Resumed", "Resumed"])
        self.assertEqual([e["result"] for e in latest["history"][RENTAL]], ["failed", "failed", "healthy"])
        self.assertEqual(latest["history"][RENTAL][:-1], current["history"][RENTAL])
        self.assertEqual(first_success(latest, SEOUL)[0]["attempt"], 3)
        self.assertEqual(judge(files, files, latest, report, True)[0]["status"], "verified")
        with self.assertRaisesRegex(ValueError, "independent recovery verification"):
            move(files, latest, WEB, options(WEB)[0])
        closed = confirm(files, latest, report)
        after, live, data = move(files, closed, WEB, options(WEB)[0])
        self.assertEqual(judge(after, after, live, data, True)[0]["status"], "verified")

    def test_identity_changes_with_consistent_outer_evidence(self):
        files, live, data = self.resume()
        for field, value in (("uid", "other-rs"), ("owner", "other-deployment"), ("createdAt", NOW + 1),
                             ("revision", "c" * 40), ("namespace", "other"), ("deployment", "other"),
                             ("target", "daejeon/rental-regional"), ("template", "0" * 64),
                             ("digest", "sha256:" + "1" * 64)):
            auth, report = copy.deepcopy((live, data))
            unit = report["units"][SEOUL]
            rs = unit["replicaSet"]
            rs[field] = value
            unit["deploymentUid"] = rs["owner"]
            for pod in unit["pods"]:
                pod["owner"] = rs["uid"]
            reissue(auth, report)
            with self.subTest(field=field), self.assertRaises(ValueError):
                judge(files, files, auth, report, True)

    def test_attempt_lock_and_controller_must_match_the_original_failure(self):
        files, live, data = self.resume()
        for case in ("attempt", "id", "lease", "head", "digest", "stale", "time", "log", "prior", "pin",
                     "retryOf", "permission", "schema", "stop", "revoked", "phase"):
            auth, report = copy.deepcopy((live, data))
            event = auth["history"][RENTAL][-1]
            old, now = auth["controllers"][SEOUL]
            if case == "attempt":
                report["attempt"] = 3
            elif case == "id":
                report["deploymentId"] = "f" * 64
            elif case == "lease":
                report["lease"] = "c" * 64
            elif case == "head":
                report["infra"] = "d" * 40
            elif case == "digest":
                auth["observations"][attempt_key(event)] = "0" * 64
            elif case == "stale":
                report["expires"] = NOW
            elif case == "time":
                now["observedAt"] -= 1
            elif case == "log":
                old["deploymentId"] = "d" * 64
            elif case == "prior":
                old["report"]["units"][SEOUL]["pods"][0]["uid"] = "changed"
            elif case == "pin":
                event["permission"]["pin"]["observation"] = "b" * 64
            elif case == "retryOf":
                event["retryOf"][-1] = 2
            elif case == "permission":
                event["permission"]["expires"] = NOW
            elif case == "schema":
                auth["prepared"][SEOUL]["currentSchema"] = "different"
            elif case == "stop":
                auth["lifecycle"]["001"]["stops"].append("A")
            elif case == "revoked":
                auth["approved"][RENTAL]["values"] = []
            else:
                now["phase"] = "Rollout"
            if report != data:
                reissue(auth, report)
            with self.subTest(case=case), self.assertRaises(ValueError):
                judge(files, files, auth, report, True)

    def test_generation_can_advance_but_revision_is_stable_and_observed(self):
        files, live, data = self.resume()
        data["units"][SEOUL]["deployment"].update(generation=2, observedGeneration=2)
        reissue(live, data)
        self.assertEqual(judge(files, files, live, data, True)[0]["status"], "verified")
        for change in (dict(rolloutRevision=2), dict(observedGeneration=1),
                       dict(generation=0, observedGeneration=0), dict(failedReplicaSet={})):
            auth, report = copy.deepcopy((live, data))
            report["units"][SEOUL]["deployment"].update(change)
            reissue(auth, report)
            with self.subTest(change=change), self.assertRaises(ValueError):
                judge(files, files, auth, report, True)

    def test_even_a_positive_observed_generation_cannot_move_backwards(self):
        files, failed, first = initial_failure(RENTAL, stall=True)
        first["units"][SEOUL]["deployment"].update(generation=2, observedGeneration=2)
        reissue(failed, first)
        retry = authorize(files, failed, first, NOW)
        live, data = advance(failed, retry, files, False, resume=True)
        data["units"][SEOUL]["deployment"].update(generation=1, observedGeneration=1)
        reissue(live, data)
        with self.assertRaisesRegex(ValueError, "invalid resumed rollout"):
            judge(files, files, live, data, True)

    def test_surviving_pod_needs_fresh_responses_and_two_ready_pods(self):
        for key, name in ((RENTAL, "seoul"), (WEB, "web")):
            files, live, data = self.resume(key)
            uid = key[6:]
            old = live["controllers"][uid][0]["report"]
            self.assertEqual(old["smoke"][name]["podUid"], data["smoke"][name]["podUid"])
            for case in ("one", "duplicate", "not ready", "no response", "old response", "owner",
                         "role", "image", "old sample", "absent", "unhealthy", "sync", "query"):
                auth, report = copy.deepcopy((live, data))
                unit = report["units"][uid]
                pods = unit["pods"]
                if case == "one":
                    pods.pop()
                    unit["replicaSet"].update(desired=1, ready=1)
                elif case == "duplicate":
                    pods[1]["uid"] = pods[0]["uid"]
                elif case == "not ready":
                    pods[1]["ready"] = False
                    unit["replicaSet"]["ready"] = 1
                elif case == "no response":
                    pods[1]["responding"] = False
                elif case == "old response":
                    report["smoke"][name] = dict(old["smoke"][name], ok=True)
                elif case == "old sample":
                    pods[0]["sample"][1] = 1
                elif case == "absent":
                    del report["smoke"][name]
                elif case == "unhealthy":
                    unit["health"] = "Degraded"
                elif case == "sync":
                    unit["sync"] = "OutOfSync"
                elif case == "query":
                    unit["query"] = "incomplete"
                elif case == "image":
                    pods[1]["imageID"] = "sha256:" + "7" * 64
                else:
                    pods[1][case] = "other"
                reissue(auth, report)
                with self.subTest(key=key, case=case), self.assertRaises(ValueError):
                    judge(files, files, auth, report, True)

    def test_new_presync_job_required_for_every_database_attempt_only(self):
        files, live, data = self.resume()
        old = live["controllers"][SEOUL][0]["job"]
        self.assertNotEqual(old["jobUid"], data["units"][SEOUL]["migration"]["jobUid"])
        for change in (None, dict(jobUid=old["jobUid"]), dict(result="failed"), dict(result="timeout"),
                       dict(terminal=False), dict(beforeRollout=False), dict(archived=False), dict(target="other"),
                       dict(revision="c" * 40), dict(digest="sha256:" + "0" * 64)):
            auth, report = copy.deepcopy((live, data))
            unit = report["units"][SEOUL]
            unit["migration"] = None if change is None else {**unit["migration"], **change}
            reissue(auth, report)
            with self.subTest(change=change), self.assertRaises(ValueError):
                judge(files, files, auth, report, True)
        files, live, data = self.resume(WEB)
        data["units"][WEB[6:]]["migration"] = old
        reissue(live, data)
        with self.assertRaisesRegex(ValueError, "unexpected migration"):
            judge(files, files, live, data, True)

    def test_cannot_skip_an_intervening_presync_or_new_rollout(self):
        for stop in (True, False):
            files, live, first = initial_failure(RENTAL, stall=True)
            retry = authorize(files, live, first, NOW)
            second, failed = advance(live, retry, files, False, stall=not stop,
                                     presync={SEOUL: "timeout"} if stop else {})
            third = authorize(files, second, failed, NOW)
            if stop:
                with self.assertRaisesRegex(ValueError, "previous attempt"):
                    advance(second, third, files, False, resume=True)
            latest, report = advance(second, third, files, False, resume=not stop)
            self.assertEqual(judge(files, files, latest, report, True)[0]["status"], "verified")
            # Claim the first attempt's RS instead of the immediate predecessor.
            unit = report["units"][SEOUL]
            prior = latest["controllers"][SEOUL][0]
            latest["controllers"][SEOUL][-1]["phase"] = "Resumed"
            unit["replicaSet"].update(prior["replicaSet"])
            unit["deployment"] = copy.deepcopy(prior["status"])
            for pod in unit["pods"]:
                pod["owner"] = prior["replicaSet"]["uid"]
            for sample in [*unit["pods"], report["smoke"]["seoul"]]:
                sample["sample"] = [report["deploymentId"], 3, NOW]
            reissue(latest, report)
            with self.subTest(stop=stop), self.assertRaisesRegex(ValueError, "immediately preceding"):
                judge(files, files, latest, report, True)

    def test_resumed_label_cannot_authorize_an_ordinary_rollout_or_recovery(self):
        files, auth, _ = state()
        failed, current, report = move(files, auth, RENTAL, options(RENTAL)[1], True)
        restored, final, data = restore(failed, current, report)
        for tree, authority, result, verify in ((failed, current, report, False), (restored, final, data, True)):
            authority["controllers"][SEOUL][-1]["phase"] = "Resumed"
            with self.subTest(verify=verify), self.assertRaises(ValueError):
                judge(tree, tree, authority, result, True, verify)
