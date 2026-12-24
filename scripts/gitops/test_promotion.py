"""Exercise CLI merge gates, real Git objects and a fixed, independent test clock."""

import copy
import os
from unittest.mock import patch

import cli
import compare
import test_cli
from ledger import attempt_key, check_open_failures, failure_pin, resolution
from manifests import decode, desired, materialize
from policy import REVIEW, encode, fingerprint, parse, read
from rehearsal import RENTAL, advance
from release import manual_retry, propose
from test_final import GitFixture, WEB

NOW = 1800000000
cmd = test_cli.Commands.cmd


class ProtectedRefs(GitFixture):
    def setUp(self):
        self.clock = self.enterContext(patch("time.time", return_value=NOW))
        super().setUp()

    def commit(self, tree, parents, message):
        args = ["commit-tree", tree]
        for parent in parents:
            args.extend(["-p", parent])
        env = {"GIT_" + role + "_" + k: v for role in ("AUTHOR", "COMMITTER")
               for k, v in (("NAME", "Fixture"), ("EMAIL", "test@example.invalid"), ("DATE", "1800000000 +0000"))}
        with patch.dict(os.environ, env):
            return compare.git(*args, "-m", message).decode().strip()

    def ci(self, code, files, trailer="propose", target="develop", doc="100644"):
        # Exercise the same two-parent PR event and checked-out files that validate_pr reads in CI.
        base = compare.resolve("origin/" + target)
        tree = self.install("contents", files, doc=doc)
        tree = compare.git("rev-parse", tree + "^{tree}").decode().strip()
        branch = self.commit(tree, [base], trailer)
        merge = self.commit(tree, [base, branch], "temporary merge")
        compare.git("update-ref", "--no-deref", "HEAD", merge)
        materialize(self.repo, files)
        event = dict(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="pull_request", GITHUB_SHA=merge,
                     PR_HEAD=branch, PR_BASE=target)
        with patch.dict(os.environ, event):
            cmd(code, "validate")
        return branch

    def short_approval(self):
        grant = parse(self.main[REVIEW])
        grant["expires"] = NOW + 5
        self.main = {**self.main, REVIEW: encode(grant)}
        self.install("main", self.main)
        self.install("develop", self.main)
        self.plan, self.diff, self.after = propose(self.main, self.main, self.auth, self.req)
        self.bundle = self.root / "pending"
        materialize(self.bundle, cli.preview(self.plan, self.diff))

    def pending(self, expired=True):
        self.short_approval()
        cmd(0, "recheck", "--input", self.bundle)
        self.ci(0, self.after)
        self.install("develop", self.after)
        self.final(0)
        if expired:
            self.clock.return_value += 10
            self.final(2)
        return self.authorize_cancel(expired)

    def authorize_cancel(self, expired=True):
        pin = compare.cancellation(compare.snapshot("origin/main"), compare.snapshot("origin/develop"))
        self.auth["cancellation"] = dict(authorized=True, undeployed=True, pin=pin, issued=NOW,
                                         previouslyApproved=True, admittedAt=NOW,
                                         expires=NOW + 60, lease=fingerprint(self.auth["lifecycle"]),
                                         reason="expired" if expired else "revoked")
        return "MoDuTa-Cancel: " + fingerprint(pin)

    def pending_restore(self):
        self.short_approval()
        report = self.fail_release()
        self.bundle = self.root / "pending-restore"
        cmd(3, "judge", "--input", report, "--out", self.bundle)
        cmd(0, "recheck", "--input", self.bundle)
        plan = read(self.bundle / "summary.json")
        pending = cli.applied(self.after, (self.bundle / "change.patch").read_text())
        self.ci(0, pending)
        self.install("develop", pending)
        self.final(0)
        self.clock.return_value = NOW + 10
        self.final(2)
        trailer = self.authorize_cancel()
        ticket = self.auth["cancellation"]
        ticket["failedAttempt"] = plan["failedAttempt"]
        self.assertEqual(ticket["pin"]["operation"], "restore")
        self.assertEqual(ticket["pin"]["deploymentId"], plan["id"])
        self.assertEqual(ticket["pin"]["delta"], plan["delta"])
        return report, trailer, pending

    def fail_release(self):
        self.install("develop", self.after)
        self.final(0)
        failed = self.install("main", self.after, refresh=False)
        self.auth, data = advance(self.auth, self.plan, self.after, True, head=failed)
        self.issuer.return_value = self.auth
        report = self.root / "observed.json"
        report.write_text(encode(data))
        return report

    def recover_web(self, report):
        out = self.root / "recovery"
        cmd(3, "judge", "--input", report, "--out", out)
        cmd(0, "recheck", "--input", out)
        self.bundle = out
        plan = read(out / "summary.json")
        self.assertEqual(plan["failedAttempt"][1], read(report)["infra"])
        self.assertEqual(plan["head"], compare.resolve("origin/main"))
        restored = {**self.main, REVIEW: compare.snapshot("origin/main")[2][REVIEW]}
        self.install("develop", restored)
        self.final(0)
        sha = self.install("main", restored, refresh=False)
        current, data = advance(self.auth, plan, restored, False, head=sha)
        self.issuer.return_value = current
        report.write_text(encode(data))
        self.assertIn("verified", cmd(0, "verify", "--input", report))


class Promotion(ProtectedRefs):
    def test_expired_pending_restore_cancel_then_renew_and_verify(self):
        report, trailer, pending = self.pending_restore()
        failure = copy.deepcopy(self.auth["history"][WEB][-1])
        ticket = self.auth["cancellation"]
        for change in ({"consumed": [*self.auth["consumed"], ticket["pin"]["deploymentId"]]},
                       {"cancellation": dict(ticket, failedAttempt=["wrong"])},
                       {"cancellation": dict(ticket, undeployed=False)}):
            with patch.object(cli, "authority", return_value={**self.auth, **change}):
                cmd(2, "cancel")
        cancel = self.root / "cancel"
        cmd(0, "cancel", "--out", cancel)
        self.assertEqual(cli.applied(pending, (cancel / "change.patch").read_text()), self.after)
        self.ci(2, {**self.after, "docs/unrelated.md": "extra"}, trailer)
        branch = self.ci(0, self.after, trailer)
        cmd(0, "cancel", "--input", cancel, "--candidate", branch)
        self.install("develop", self.after)
        self.assertEqual(self.auth["history"][WEB][-1], failure)
        grant = parse(self.after[REVIEW])
        grant.update(issued=NOW + 10, expires=NOW + 600)
        renewed = {**self.after, REVIEW: encode(grant)}
        self.ci(0, renewed)
        self.install("develop", renewed)
        self.install("main", renewed)
        self.auth["renewal"] = dict(pin=failure_pin(self.auth, failure), approvalOnly=True,
                                    authorized=True, issued=NOW + 10, expires=NOW + 100)
        self.recover_web(report)

    def test_missing_wrong_or_unrelated_inverse_rejected_at_all_three_gates(self):
        for field in ("empty", "next", "delta", "forward"):
            grant = parse(self.main[REVIEW])
            if field == "empty":
                grant["rollback"] = None
            elif field == "forward":
                grant["delta"] = "1" * 64
            else:
                grant["rollback"][field] = grant["next"] if field == "next" else "0" * 64
            before = {**self.main, REVIEW: encode(grant)}
            self.install("main", before)
            self.install("develop", before)
            plan, diff, after = propose(before, before, self.auth, self.req)
            self.bundle = self.root / field
            materialize(self.bundle, cli.preview(plan, diff))
            cmd(2, "recheck", "--input", self.bundle)
            self.ci(2, after)
            self.install("develop", after)
            self.final(2)

    def first_release(self):
        auth = self.auth
        auth.update(history={}, controllers={}, observations={}, configurationProofs={})
        auth["startup"].update(operating=[], phase="STARTING", firstFull=None)
        self.req["current"] = None
        grant = parse(self.main[REVIEW])
        before = desired({})
        auth["tree"] = fingerprint(before)
        draft = propose(before, before, auth, self.req)[0]
        self.assertIsNone(draft["rollbackDelta"])
        grant.update(delta=draft["delta"], rollback=None)
        before = desired({}, review=grant)
        self.install("main", before)
        self.install("develop", before)
        plan, diff, after = propose(before, before, auth, self.req)
        self.bundle = self.root / "first"
        materialize(self.bundle, cli.preview(plan, diff))
        cmd(0, "recheck", "--input", self.bundle)
        self.ci(0, after)
        self.install("develop", after)
        self.final(0)
        return plan, after

    def test_first_release_allows_no_inverse_only_with_no_previous_history(self):
        self.first_release()

    def test_manual_same_commit_retry_uses_the_protected_cli(self):
        plan, after = self.first_release()
        sha = self.install("main", after, refresh=False)
        live, report = advance(self.auth, plan, after, False, stall=True, head=sha)
        self.issuer.return_value = live
        path = self.root / "initial.json"
        path.write_text(encode(report))
        cmd(2, "judge", "--input", path, "--out", self.root / "none")
        self.assertFalse((self.root / "none").exists())
        cmd(2, "retry", "--input", path)
        failure = live["history"][WEB][0]
        live["manualRetry"] = dict(issued=NOW, expires=NOW + 60, reviewed=True, previousTerminated=True,
                                   pin=failure_pin(live, failure), attempt=2)
        self.assertIn("retry reviewed", cmd(0, "retry", "--input", path))
        retry = manual_retry(after, live, report)
        current, result = advance(live, retry, after, False)
        self.issuer.return_value = current
        cmd(2, "judge", "--input", path)
        path.write_text(encode(result))
        self.assertIn("verified", cmd(0, "judge", "--input", path))
        self.assertEqual(current["head"], sha)
        self.assertEqual(current["history"][WEB][0], failure)

    def review_renewed_retry(self):
        self.short_approval()
        plan, after = self.first_release()
        applied = self.install("main", after, refresh=False)
        self.auth, report = advance(self.auth, plan, after, False, stall=True, head=applied)
        self.issuer.return_value = self.auth
        path = self.root / "initial.json"
        path.write_text(encode(report))
        failed = self.auth["history"][WEB][-1]
        ticket = dict(issued=NOW, expires=NOW + 120, reviewed=True, previousTerminated=True,
                      pin=failure_pin(self.auth, failed), attempt=2)
        self.auth["manualRetry"] = ticket
        self.clock.return_value = NOW + 10
        cmd(2, "retry", "--input", path)
        grant = parse(after[REVIEW])
        grant.update(issued=NOW + 10, expires=NOW + 600)
        renewed = {**after, REVIEW: encode(grant)}
        self.ci(0, renewed)
        for files in ({**renewed, "docs/other-change": "extra"}, {**self.main, REVIEW: encode(grant)}, renewed):
            self.install("develop", files)
            head = self.install("main", files)
            pin = failure_pin(self.auth, failed)
            self.auth["manualRetry"] = dict(ticket, pin=pin)
            self.auth["renewal"] = dict(pin=pin, approvalOnly=True, authorized=True,
                                        issued=NOW + 10, expires=NOW + 60)
            if files != renewed:
                cmd(2, "retry", "--input", path)
        self.assertNotEqual(applied, head)
        for change in ({"manualRetry": ticket}, {"renewal": None},
                       {"renewal": dict(self.auth["renewal"], authorized=False)},
                       {"renewal": dict(self.auth["renewal"], expires=NOW + 10)}):
            with patch.object(cli, "authority", return_value={**self.auth, **change}):
                cmd(2, "retry", "--input", path)
        revoked = copy.deepcopy(self.auth)
        revoked["approved"][WEB]["values"] = []
        with patch.object(cli, "authority", return_value=revoked):
            cmd(2, "retry", "--input", path)
        reviewed = parse(cmd(0, "retry", "--input", path))
        self.assertEqual((reviewed["appliedRevision"], reviewed["approvalHead"]), (applied, head))
        return applied, head, path, renewed, report, failed, ticket

    def test_expired_first_approval_retry_keeps_original_attempt_and_rechecks_renewal(self):
        applied, head, path, renewed, report, failed, ticket = self.review_renewed_retry()
        retry = manual_retry(renewed, self.auth, report)
        current, result = advance(self.auth, retry, renewed, False, fresh_rs={WEB[6:]})
        old, new = current["controllers"][WEB[6:]]
        self.assertEqual(new["phase"], "Rollout")
        self.assertNotEqual(old["replicaSet"]["uid"], new["replicaSet"]["uid"])
        self.assertEqual((current["head"], result["infra"], result["attempt"]), (head, applied, 2))
        self.assertEqual(current["history"][WEB][0], failed)
        self.assertEqual(current["observations"][applied], fingerprint(report))
        self.assertEqual(current["observations"][applied + "/2"], fingerprint(result))
        path.write_text(encode(result))
        self.issuer.return_value = current
        self.assertIn("verified", cmd(0, "judge", "--input", path))
        success = current["history"][WEB][-1]
        current.setdefault("resolutions", {})[attempt_key(failed)] = resolution(current, failed, success)
        check_open_failures(current)
        for field, value in (("authorized", False), ("expires", NOW + 10), ("pin", ticket["pin"])):
            stale = copy.deepcopy(current)
            stale["history"][WEB][-1]["renewal"][field] = value
            with patch.object(cli, "authority", return_value=stale):
                cmd(2, "judge", "--input", path)

    def test_renewed_web_resumes_original_rollout_then_unlocks_the_next_service(self):
        applied, head, path, renewed, report, failed, _ = self.review_renewed_retry()
        retry = manual_retry(renewed, self.auth, report)
        self.clock.return_value += 1
        self.auth, result = advance(self.auth, retry, renewed, False, resume=True)
        self.issuer.return_value = self.auth
        old, new = self.auth["controllers"][WEB[6:]]
        self.assertEqual((old["replicaSet"], old["status"]), (new["replicaSet"], new["status"]))
        self.assertEqual((new["phase"], new["job"]), ("Resumed", None))
        self.assertEqual((self.auth["head"], result["infra"]), (head, applied))
        self.assertEqual(self.auth["history"][WEB][0], failed)
        cmd(2, "judge", "--input", path)
        path.write_text(encode(result))
        self.assertIn("verified", cmd(0, "judge", "--input", path))
        self.assertEqual(self.auth["observations"][applied], fingerprint(report))

        # Only the external issuer may close the incident after judgment.
        next_image = decode(self.main)[0][RENTAL]
        request = dict(head=head, key=RENTAL, current=None, next=next_image,
                       lease=fingerprint(self.auth["lifecycle"]))
        path.write_text(encode(request))
        cmd(2, "prepare", "--input", path)
        success = self.auth["history"][WEB][-1]
        self.auth.setdefault("resolutions", {})[attempt_key(failed)] = resolution(self.auth, failed, success)
        draft = parse(cmd(0, "prepare", "--input", path))
        grant = parse(renewed[REVIEW])
        grant.update(key=RENTAL, next=next_image, delta=draft["delta"], rollback=None)
        baseline = {**renewed, REVIEW: encode(grant)}
        self.ci(0, baseline)
        self.install("develop", baseline)
        next_head = self.install("main", baseline)
        request.update(head=next_head, lease=fingerprint(self.auth["lifecycle"]))
        path.write_text(encode(request))
        self.bundle = self.root / "next"
        plan = parse(cmd(0, "prepare", "--input", path, "--out", self.bundle))
        cmd(0, "recheck", "--input", self.bundle)
        after = cli.applied(baseline, (self.bundle / "change.patch").read_text())
        self.ci(0, after)
        self.install("develop", after)
        self.final(0)
        sha = self.install("main", after, refresh=False)
        live, result = advance(self.auth, plan, after, False, head=sha)
        self.issuer.return_value = live
        path.write_text(encode(result))
        self.assertIn("verified", cmd(0, "judge", "--input", path))

    def test_expire_cancel_exact_change_then_new_approval_and_promotion(self):
        trailer = self.pending()
        cancel = self.root / "cancel"
        cmd(0, "cancel", "--out", cancel)
        self.assertEqual(read(cancel / "summary.json")["trailer"], trailer)
        self.assertEqual(cli.applied(self.after, (cancel / "change.patch").read_text()), self.main)
        branch = self.ci(0, self.main, trailer)
        cmd(0, "cancel", "--input", cancel, "--candidate", branch)
        self.install("develop", self.main)
        self.assertEqual(compare.snapshot("origin/main")[1], compare.snapshot("origin/develop")[1])
        cmd(2, "cancel", "--input", cancel, "--candidate", branch)
        grant = parse(self.main[REVIEW])
        grant.update(issued=NOW + 10, expires=NOW + 600)
        renewed = {**self.main, REVIEW: encode(grant)}
        self.ci(0, renewed)
        self.install("develop", renewed)
        self.install("main", renewed)
        request = self.root / "request.json"
        request.write_text(encode(self.req))
        self.bundle = self.root / "renewed"
        cmd(0, "prepare", "--input", request, "--out", self.bundle)
        cmd(0, "recheck", "--input", self.bundle)
        approved = cli.applied(renewed, (self.bundle / "change.patch").read_text())
        self.ci(0, approved)
        self.install("develop", approved)
        self.final(0)
        sha = self.install("main", approved, refresh=False)
        self.auth, data = advance(self.auth, read(self.bundle / "summary.json"), approved, False, head=sha)
        self.issuer.return_value = self.auth
        request.write_text(encode(data))
        self.assertIn("verified", cmd(0, "judge", "--input", request))

    def test_cancel_rejects_partial_extra_mode_change_direct_main_and_moved_refs(self):
        trailer = self.pending(False)
        self.final(2)
        cmd(0, "cancel")
        self.ci(2, self.main, trailer, target="main")
        self.ci(2, self.main, "unknown")
        self.ci(2, self.main, trailer, doc="100755")
        self.ci(2, {**self.main, "docs/unrelated.md": "extra"}, trailer)
        self.ci(2, {**self.main, REVIEW: encode({})}, trailer)
        path = self.plan["files"][0]
        self.ci(2, {**self.main, path: self.after[path]}, trailer)
        self.install("develop", self.after)
        self.ci(2, self.main, trailer)
        cmd(2, "cancel")
        self.install("main", self.main)
        cmd(2, "cancel")

    def test_cancel_needs_independent_authorization_and_no_applied_event(self):
        self.pending()
        for case in ("revoked proof", "deployed", "consumed", "expired", "missing", "lease", "writer"):
            bad = copy.deepcopy(self.auth)
            ticket = bad["cancellation"]
            if case == "revoked proof":
                ticket["authorized"] = False
            elif case == "deployed":
                ticket["undeployed"] = False
            elif case == "consumed":
                bad["consumed"].append(self.plan["id"])
            elif case == "expired":
                ticket["expires"] = NOW
            elif case == "missing":
                del bad["cancellation"]
            elif case == "lease":
                ticket["lease"] = "0" * 64
            else:
                bad["singleWriter"] = False
            out = self.root / case
            with patch.object(cli, "authority", return_value=bad):
                cmd(2, "cancel", "--out", out)
            self.assertFalse(out.exists())
        with patch.object(cli, "authority", side_effect=[self.auth, bad]):
            cmd(2, "cancel")
        self.auth["cancellation"]["reason"] = "expired"
        self.clock.return_value = NOW
        cmd(2, "cancel")

    def test_observe_document_drift_then_resume_original_failure(self):
        report = self.fail_release()
        self.install("develop", {**self.after, "docs/pending.md": "pending"})
        out = self.root / "should-not-exist"
        self.assertIn("failed", cmd(2, "judge", "--input", report, "--out", out))
        self.assertFalse(out.exists())
        self.assertIn("docs/pending.md", compare.snapshot("origin/develop")[1])
        self.install("develop", self.after)
        self.recover_web(report)

    def test_approval_refresh_keeps_failed_deployment_and_original_observation(self):
        report = self.fail_release()
        grant = parse(self.after[REVIEW])
        grant["expires"] += 100
        current = {**self.after, REVIEW: encode(grant)}
        self.install("develop", current)
        self.install("main", current)
        cmd(2, "judge", "--input", report)
        failed = self.auth["history"][WEB][-1]
        self.auth["renewal"] = dict(pin=failure_pin(self.auth, failed), approvalOnly=True,
                                    authorized=True, issued=NOW, expires=NOW + 100)
        self.assertNotEqual(failed["revision"], self.auth["head"])
        for field in ("runtime", "observation", "constraints", "lease", "applied"):
            incorrect = copy.deepcopy(self.auth)
            incorrect["renewal"]["pin"][field] = "stale"
            with patch.object(cli, "authority", return_value=incorrect):
                cmd(2, "judge", "--input", report)
        self.recover_web(report)

    def test_approval_renewal_cannot_include_runtime_or_document_edits(self):
        report = self.fail_release()
        grant = parse(self.after[REVIEW])
        grant["expires"] += 100
        for modified in (self.main, {**self.after, "docs/other-change": "extra"}):
            new = {**modified, REVIEW: encode(grant)}
            self.install("develop", new)
            self.install("main", new)
            event = self.auth["history"][WEB][-1]
            self.auth["renewal"] = dict(pin=failure_pin(self.auth, event), approvalOnly=True,
                                        authorized=True, issued=NOW, expires=NOW + 100)
            cmd(2, "judge", "--input", report)


class DatabaseCancellation(ProtectedRefs):
    service = RENTAL

    def test_pending_restore_cancellation_restores_the_exact_flyway_job(self):
        _, _, pending = self.pending_restore()
        self.assertIn(RENTAL[6:], decode(pending)[1])
        dest = self.root / "cancel"
        cmd(0, "cancel", "--out", dest)
        self.assertEqual(cli.applied(pending, (dest / "change.patch").read_text()), self.after)
        self.assertNotIn(RENTAL[6:], decode(self.after)[1])

    def test_undeployed_database_change_keeps_original_job_on_cancellation(self):
        self.pending()
        dest = self.root / "cancel"
        cmd(0, "cancel", "--out", dest)
        summary = read(dest / "summary.json")
        self.assertNotEqual(summary["pin"]["inverse"], self.plan["rollbackDelta"])
        original = cli.applied(self.after, (dest / "change.patch").read_text())
        self.assertEqual(decode(original)[1], set())
