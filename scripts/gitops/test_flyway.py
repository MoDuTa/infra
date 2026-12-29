"""End-to-end Flyway reviews with real Kustomize and synthetic controller observations."""

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cli
import test_cli
from manifests import materialize, render
from policy import encode, fingerprint
from rehearsal import RENTAL, advance, confirm, mock_image, options, replica, state
from release import judge, propose, replay
from test_operations import PAYMENT, move, observe_again
from test_review import issue
from test_rollout_evidence import DAEJEON, SEOUL, cold_install, complete_startup, presync, start, stopped


def template(files, uid=SEOUL):
    return next(doc for doc in render(files, True)[uid] if doc["kind"] == "Deployment")["spec"]["template"]


def restore(files, auth, data, fresh_rs=()):
    _, (plan, patch, back) = judge(files, files, auth, data, True)
    if replay(files, files, auth, plan, patch, True) != back:
        raise AssertionError("wrong recovery tree")
    return back, *advance(auth, plan, back, False, fresh_rs=fresh_rs)


class FlywayReview(unittest.TestCase):
    def test_presync_restore_keeps_the_verified_v1_replicaset(self):
        v1, live, reports = cold_install()
        first = reports[SEOUL]
        self.assertEqual(live["history"][RENTAL][0]["revision"], first["infra"])
        for outcome in ("failed", "timeout"):
            with self.subTest(outcome=outcome):
                v2, failed, data = stopped(v1, live, RENTAL, {SEOUL: outcome})
                _, (plan, patch, back) = judge(v2, v2, failed, data, True)
                self.assertEqual(plan["approvedHistory"], first["infra"])
                self.assertEqual(replay(v2, v2, failed, plan, patch, True), back)
                self.assertEqual(template(v1), template(back))
                self.assertNotIn("Job", {d["kind"] for d in render(back, True)[SEOUL]})
                final, restored = advance(failed, plan, back, False)
                unit = restored["units"][SEOUL]
                for field in ("replicaSet", "pods"):
                    self.assertEqual(unit[field], first["units"][SEOUL][field])
                    unit[field] = copy.deepcopy(first["units"][SEOUL][field])
                restored["smoke"]["seoul"]["podUid"] = unit["pods"][0]["uid"]
                self.assertNotEqual(restored["infra"], first["infra"])
                self.assertEqual(observe_again(back, final, restored, True)[0]["status"], "verified")

    def test_presync_failure_conflicts_with_successful_new_rollout(self):
        for outcome in ("failed", "timeout"):
            files, auth, data = presync(outcome)
            data["units"][SEOUL].update(rollout="success", replicaSet=dict(
                uid="new-rs", revision=data["infra"], desired=2, ready=2))
            with self.subTest(outcome=outcome), self.assertRaises(ValueError):
                observe_again(files, auth, data)

    def test_recheck_requires_the_failed_attempt_evidence(self):
        files, auth, data = presync()
        _, (plan, patch, _) = judge(files, files, auth, data, True)
        del auth["observations"][data["infra"]]
        with self.assertRaises(ValueError):
            replay(files, files, auth, plan, patch, True)

    def test_no_forward_retry_after_pending_db_failure(self):
        files, auth, data = presync()
        req = dict(head=auth["head"], lease=data["lease"], key=RENTAL,
                   current=data["value"], next=options(RENTAL)[0])
        with self.assertRaises(ValueError):
            propose(files, files, auth, req, True)

    def test_cli_first_attempt_cannot_recover(self):
        for result in ("failed", "timeout"):
            with self.subTest(result=result), TemporaryDirectory() as tmp:
                files, auth, data = presync(result, first=True)
                self.assertEqual(len(auth["history"][RENTAL]), 1)
                lab = Path(tmp).resolve() / "lab"
                materialize(lab, cli.lab_files(files, auth, data=data))
                out = lab.parent / "out"
                output = test_cli.Commands.cmd(2, "judge", "--lab", lab, "--input",
                                               lab / "observation.json", "--out", out)
                self.assertNotIn("rollback", output)
                self.assertFalse(out.exists())

    def test_cli_conflicts_never_emit_rollback_or_patch(self):
        for result in ("failed", "timeout"):
            files, auth, original = presync(result)
            rs = dict(uid="new", revision=original["infra"], desired=2, ready=2)
            changes = [dict(rollout="success"), dict(replicaSet=dict(rs, ready=0)),
                       dict(ready=1), dict(pods=[dict(uid="new-pod")]), dict(replicaSet=rs),
                       dict(replicaSet=rs, rollout="success"), dict(rollout="timeout")]
            with TemporaryDirectory() as tmp:
                lab = Path(tmp).resolve() / "lab"
                materialize(lab, cli.lab_files(files, auth))
                for change in [*changes, "replicaSet", "rollout", "pods"]:
                    data = copy.deepcopy(original)
                    unit = data["units"][SEOUL]
                    if isinstance(change, str):
                        del unit[change]
                    else:
                        unit.update(change)
                    issue(auth, data)
                    (lab / "authority.json").write_text(encode(auth))
                    (lab / "observation.json").write_text(encode(data))
                    out = lab.parent / "out"
                    with self.subTest(result=result, change=change):
                        output = test_cli.Commands.cmd(2, "judge", "--lab", lab, "--input",
                                                       lab / "observation.json", "--out", out)
                        self.assertNotIn("rollback", output)
                        self.assertFalse(out.exists())

    def test_archived_job_must_match_this_attempt(self):
        files, auth, original = presync("timeout", full=True)
        for change in (dict(namespace="region-002"), dict(target=DAEJEON[6:]), dict(name="other"),
                       dict(terminal=False), dict(jobUid="another-valid-uid"), dict(result="failed")):
            data = copy.deepcopy(original)
            data["units"][SEOUL]["migration"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                observe_again(files, auth, data)
        for field, value in (("phase", "Rollout"), ("replicaSet", {"uid": "new"}), ("evidence", "other")):
            issuer = copy.deepcopy(auth)
            issuer["controllers"][SEOUL][-1][field] = value
            with self.subTest(proof=field), self.assertRaises(ValueError):
                observe_again(files, issuer, original)

    def test_recovery_gates_rechecked_after_candidate(self):
        files, auth, data = presync()
        _, (plan, patch, _) = judge(files, files, auth, data, True)
        for case in ("expiry", "stop", "teardown", "availability", "changed job", "archive", "schema", "db"):
            issuer = copy.deepcopy(auth)
            gate = issuer["lifecycle"]["001"]
            if case == "expiry":
                issuer["expires"] = 1
            elif case == "stop":
                gate["stops"].append(gate["jobId"])
            elif case == "teardown":
                gate["teardowns"].append("B")
            elif case == "availability":
                issuer["publications"][fingerprint(plan["next"])]["available"] = False
            elif case == "changed job":
                gate.update(jobId="B", currentJobId="B")
            elif case == "archive":
                issuer["controllers"][SEOUL][-1]["job"]["jobUid"] = "replacement"
            elif case == "schema":
                issuer["prepared"][SEOUL]["currentSchema"] = "partial"
            else:
                issuer["db"]["management"] = 50
            with self.subTest(case=case), self.assertRaises(ValueError):
                replay(files, files, issuer, plan, patch, True)

    def test_retained_owner_creation_and_rendered_template(self):
        files, auth, original = restore(*presync())
        for field, value in (("owner", "another-deployment"), ("namespace", "region-002"),
                             ("deployment", "payment"), ("target", DAEJEON[6:]), ("uid", "new"),
                             ("template", "0" * 64), ("createdAt", 1), ("revision", original["infra"]),
                             ("digest", "sha256:" + "1" * 64)):
            data = copy.deepcopy(original)
            unit = data["units"][SEOUL]
            unit["replicaSet"][field] = value
            if field == "uid":
                for pod in unit["pods"]:
                    pod["owner"] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                observe_again(files, auth, data, True)
        data = copy.deepcopy(original)
        data["units"][SEOUL]["deploymentUid"] = "new-deployment"
        with self.assertRaises(ValueError):
            observe_again(files, auth, data, True)

    def test_recovery_needs_current_pods_and_fresh_service_response(self):
        for full in (True, False):
            files, auth, original = restore(*presync(full=full))
            unit = original["units"][SEOUL]
            old = unit["pods"][0]["uid"]
            unit["pods"][0]["uid"] = "replacement"
            original["smoke"]["seoul"]["podUid"] = "replacement"
            with self.assertRaisesRegex(ValueError, "controller Pod mismatch"):
                observe_again(files, auth, original, True)
            auth["controllers"][SEOUL][-1]["podUids"][0] = "replacement"
            self.assertEqual(observe_again(files, auth, original, True)[0]["status"], "verified")
            for part, change in (("pod", dict(uid=unit["pods"][1]["uid"])), ("pod", dict(owner="other")),
                                 ("pod", dict(ready=False)), ("pod", dict(responding=False)),
                                 ("pod", dict(imageID="sha256:" + "1" * 64)), ("smoke", dict(ok=False)),
                                 ("smoke", dict(infra=unit["replicaSet"]["revision"])), ("smoke", dict(podUid=old)),
                                 ("unit", dict(mode="selective")), ("unit", dict(query="partial")),
                                 ("unit", dict(sync="OutOfSync")), ("data", dict(expires=1))):
                data = copy.deepcopy(original)
                current = data["units"][SEOUL]
                {"pod": current["pods"][0], "smoke": data["smoke"]["seoul"],
                 "unit": current, "data": data}[part].update(change)
                with self.subTest(full=full, change=change), self.assertRaises(ValueError):
                    observe_again(files, auth, data, True)

    def test_missing_or_substituted_history_cannot_authorize_reuse(self):
        files, auth, data = restore(*presync())
        for case in ("previous", "attempt", "current", "source", "missing", "job", "observation", "jobId"):
            issuer = copy.deepcopy(auth)
            log = issuer["controllers"][SEOUL]
            if case in ("previous", "attempt", "current"):
                del log[("previous", "attempt", "current").index(case)]
            elif case == "source":
                log[0]["revision"] = "b" * 40
            elif case == "missing":
                del issuer["controllers"]
            elif case == "job":
                log[1]["job"]["archived"] = False
            elif case == "observation":
                issuer["observations"][log[1]["revision"]] = "e" * 64
            else:
                issuer["lifecycle"]["001"].update(jobId="C", currentJobId="C")
            report = dict(data, lease=fingerprint(issuer["lifecycle"]))
            with self.subTest(case=case), self.assertRaises(ValueError):
                observe_again(files, issuer, report, True)

    def test_first_then_successful_redeploy_requires_one_new_job_and_rs(self):
        files, auth, _ = state(initial=True)
        previous = None
        for version in options(RENTAL):
            if previous:
                with self.assertRaisesRegex(ValueError, "initial startup"):
                    move(files, auth, RENTAL, version)
                files, auth, reports = complete_startup(files, auth, {SEOUL: data})
                self.assertEqual(previous["replicaSet"], reports[SEOUL]["units"][SEOUL]["replicaSet"])
            files, auth, data = move(files, auth, RENTAL, version)
            unit = data["units"][SEOUL]
            job = unit["migration"]
            self.assertEqual(sum(doc["kind"] == "Job" for doc in render(files, True)[SEOUL]), 1)
            self.assertEqual((job["result"], job["digest"], job["revision"], job["beforeRollout"]),
                             ("success", version["digest"], data["infra"], True))
            self.assertEqual(unit["replicaSet"]["revision"], data["infra"])
            self.assertEqual(len({pod["uid"] for pod in unit["pods"]}), 2)
            self.assertIn(data["smoke"]["seoul"]["podUid"], {p["uid"] for p in unit["pods"]})
            self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
            if previous:
                self.assertNotEqual(unit["replicaSet"]["uid"], previous["replicaSet"]["uid"])
                self.assertNotEqual(job["jobUid"], previous["migration"]["jobUid"])
                old = copy.deepcopy(data)
                old["units"][SEOUL]["replicaSet"] = previous["replicaSet"]
                with self.assertRaisesRegex(ValueError, "unknown ReplicaSet"):
                    observe_again(files, auth, old)
                job["jobUid"] = previous["migration"]["jobUid"]
                auth["controllers"][SEOUL][-1]["job"] = copy.deepcopy(job)
                with self.assertRaisesRegex(ValueError, "reused Flyway Job"):
                    observe_again(files, auth, data)
            previous = unit

    def test_forward_after_retained_recovery_restores_flyway(self):
        for full in (False, True):
            for result in ("failed", "timeout"):
                with self.subTest(full=full, result=result):
                    files, auth, data = restore(*presync(result, full=full))
                    self.assertEqual(judge(files, files, auth, data, True, True)[0]["status"], "verified")
                    auth = confirm(files, auth, data)
                    old = data["units"][SEOUL]["replicaSet"]
                    self.assertNotEqual(old["revision"], data["infra"])
                    self.assertIsNone(data["units"][SEOUL]["migration"])
                    image = mock_image(SEOUL, 3)
                    with self.assertRaises(ValueError):
                        move(files, auth, RENTAL, image)
                    auth["approved"][RENTAL]["values"].append(fingerprint(image))
                    proof = {k: image[k] for k in ("uri", "sha", "run", "digest")}
                    auth["publications"][fingerprint(image)] = dict(
                        proof, available=True, immutable=True, issued=auth["issued"], expires=auth["expires"])
                    after, updated, report = move(files, auth, RENTAL, image)
                    docs = render(after, True)[SEOUL]
                    self.assertEqual([d["metadata"]["name"] for d in docs if d["kind"] == "Job"],
                                     ["rental-flyway"])
                    unit = report["units"][SEOUL]
                    self.assertEqual(unit["migration"]["digest"], image["digest"])
                    self.assertNotEqual(unit["replicaSet"]["uid"], old["uid"])
                    self.assertEqual(judge(after, after, updated, report, True)[0]["status"], "verified")

    def test_new_rs_recovery_rejects_unproven_reuse_after_rollout_failure(self):
        for full in (False, True):
            before, auth = state()[:2] if full else start(RENTAL)
            files, failed, data = move(before, auth, RENTAL, options(RENTAL)[1], True)
            self.assertEqual(data["units"][SEOUL]["migration"]["result"], "success")
            for cause in ("image", "readiness", "response"):
                report = copy.deepcopy(data)
                unit = report["units"][SEOUL]
                if cause != "image":
                    unit["pods"][1]["imageID"] = report["value"]["digest"]
                if cause == "readiness":
                    unit["pods"][1]["ready"] = False
                    unit["replicaSet"]["ready"] = 1
                if cause == "response":
                    report["smoke"]["seoul"]["ok"] = False
                issue(failed, report)
                back, final, restored = restore(files, failed, report, fresh_rs={SEOUL})
                self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")
                rs = restored["units"][SEOUL]["replicaSet"]
                self.assertEqual(rs["revision"], restored["infra"])
                old = auth["controllers"][SEOUL][-1]["replicaSet"]
                rs.update(old)
                with self.subTest(full=full, cause=cause), self.assertRaisesRegex(ValueError, "unknown ReplicaSet"):
                    observe_again(back, final, restored, True)

    def test_shared_base_retention_and_new_rollout_are_independent(self):
        key = "base:rental-regional"
        before, auth, _ = state(key)
        files, failed, data = stopped(before, auth, key, {SEOUL: "timeout"})
        self.assertNotEqual(template(before), template(files))
        self.assertEqual(data["units"][DAEJEON[6:]]["migration"]["result"], "success")
        with self.assertRaises(ValueError):
            move(files, failed, RENTAL, options(RENTAL)[1])
        back, final, restored = restore(files, failed, data, fresh_rs={DAEJEON[6:]})
        self.assertEqual(template(before), template(back))
        self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")
        for uid, revision in ((SEOUL, auth["head"]), (DAEJEON[6:], restored["infra"])):
            self.assertEqual(restored["units"][uid]["replicaSet"]["revision"], revision)
            self.assertIsNone(restored["units"][uid]["migration"])
        restored["units"][DAEJEON[6:]]["replicaSet"].update(auth["controllers"][DAEJEON[6:]][0]["replicaSet"])
        with self.assertRaisesRegex(ValueError, "unknown ReplicaSet"):
            observe_again(back, final, restored, True)

    def test_daejeon_and_central_retained_recovery_require_their_own_probe(self):
        for key, probe in ((DAEJEON, "daejeon"), (PAYMENT, "central/payment")):
            before, auth, _ = state(key)
            uid = key[6:]
            back, final, data = restore(*stopped(before, auth, key, {uid: "failed"}))
            self.assertEqual(judge(back, back, final, data, True, True)[0]["status"], "verified")
            self.assertEqual(data["units"][uid]["replicaSet"]["revision"], auth["head"])
            data["smoke"][probe]["podUid"] = data["smoke"]["web"]["podUid"]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "wrong service Pod"):
                observe_again(back, final, data, True)

    def test_pre_sync_again_after_a_retained_restore_uses_original_creation(self):
        files, auth, first = restore(*presync())
        self.assertEqual(judge(files, files, auth, first, True, True)[0]["status"], "verified")
        auth = confirm(files, auth, first)
        after, failed, data = stopped(files, auth, RENTAL, {SEOUL: "timeout"})
        self.assertNotEqual(data["infra"], first["infra"])
        back, restored, second = restore(after, failed, data)
        self.assertEqual(second["units"][SEOUL]["replicaSet"], first["units"][SEOUL]["replicaSet"])
        self.assertEqual(judge(back, back, restored, second, True, True)[0]["status"], "verified")

    def test_retained_observation_predating_failure_is_not_current(self):
        # The older ReplicaSet must already exist when the issuer seals its initial evidence.
        def original(uid, docs, head, digest, now):
            return replica(uid, docs, head, digest, now - 3600 if uid == SEOUL else now)

        with patch("rehearsal.replica", original):
            before, live, _ = state()
        files, auth, report = restore(*stopped(before, live, RENTAL, {SEOUL: "failed"}))
        report["issued"] -= 60
        with self.assertRaises(ValueError):
            observe_again(files, auth, report, True)

    def test_one_job_uid_cannot_certify_both_sides_of_a_base_change(self):
        key = "base:rental-regional"
        files, auth, _ = state(key)
        after, current, report = stopped(files, auth, key, {SEOUL: "failed"})
        other = report["units"][DAEJEON[6:]]["migration"]["jobUid"]
        report["units"][SEOUL]["migration"]["jobUid"] = other
        current["controllers"][SEOUL][-1]["job"]["jobUid"] = other
        with self.assertRaises(ValueError):
            observe_again(after, current, report)

    def test_blank_schema_identifiers_do_not_prove_compatibility(self):
        files, auth, data = presync()
        auth["prepared"][SEOUL].update(currentSchema=" ", checkedSchema=" ")
        with self.assertRaises(ValueError):
            judge(files, files, auth, data, True)
