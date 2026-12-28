"""Reordered traffic against the real offline policy and Gateway rehearsal."""

from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from policy import canonical, fingerprint
from rehearsal import state
from tenant_events import check_cancel_reply, validate_event
from tenant_lifecycle import (CANCEL, CANCEL_RESULT, INVALID, RECOVERED, REQUEST, RESEND, RESULT, VERIFIED, WRITERS,
                              Lifecycle, Recovery, prerequisites)
from test_tenant_checks import api_sample, attest, gateway_sample
from test_tenant_events import event
from test_vault_infra import synthetic_inputs
from vault_infra import authenticated_fetch
import test_vault_rotation

NOW = "2026-12-28T14:00:01+09:00"
NEXT = "2026-12-28T14:00:02+09:00"
LATER = "2026-12-28T14:00:03+09:00"


def request(kind="DEPLOY", job="A", tenant="001"):
    return event(REQUEST, dict(tenantId=tenant, jobId=job, jobType=kind))


def outcome(kind, result):
    return dict(tenantId="001", jobId="A", jobType=kind, result=result, checkedAt=NEXT,
                failureReason="simulation failure" if result == "FAILED" else None)


def stop():
    return event(CANCEL, dict(tenantId="001", jobId="A", requestedAt=NOW))


def invalidation(payload, reason="ROLLBACK"):
    scope = {k: payload[k] for k in ("tenantId", "evidenceId", "verifyRound", "endAppliedNo")}
    return event(INVALID, dict(**scope, reason=reason, invalidatedAt=NOW))


def fence(flow):
    return dict(tenantId="001", jobId="A", epoch=flow.state["epoch"], exclusive=True,
                blocked=list(WRITERS), inFlight=[], pendingMerges=[], autoSync=False,
                handoverStillValid=True, tenantRechecked=True)


class Requests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.auth = state()[1]

    def setUp(self):
        self.flow = Lifecycle("001")
        self.api = Mock(return_value=api_sample("DEPLOY", "001", "A", NOW))

    def test_stop_first_survives_restart(self):
        stop_event = stop()
        self.flow.receive(CANCEL, stop_event)
        flow = Lifecycle.restart(*self.flow.checkpoint())
        flow.receive(REQUEST, request())
        with self.assertRaises(ValueError):
            flow.deploy("A", self.api, NOW, self.auth, retry=True)
        self.api.assert_not_called()
        reply = flow.cancellation(stop_event["eventId"], NOW)
        self.assertEqual((reply["result"], reply["requestEventId"]), ("CANCELLED", stop_event["eventId"]))
        self.assertFalse(flow.state["teardowns"])
        with self.assertRaises(ValueError):
            flow.cancellation(stop()["eventId"], NOW)

    def test_checkpoint_requires_independent_pin(self):
        text, pin = self.flow.checkpoint()
        self.flow.receive(CANCEL, stop())
        with self.assertRaises(ValueError):
            Lifecycle.restart(text, self.flow.checkpoint()[1])
        with self.assertRaises(ValueError):
            Lifecycle.restart(self.flow.checkpoint()[0], pin)

    def test_duplicate_job_and_late_cancellation(self):
        for result in ("COMPLETED", "FAILED"):
            flow = Lifecycle("001")
            req = request()
            for item in (req, req, request()):
                flow.receive(REQUEST, item)
            flow.deploy("A", self.api, NOW, self.auth)
            flow.finish(outcome("DEPLOY", result))
            cancel = stop()
            flow.receive(CANCEL, cancel)
            self.assertEqual(flow.cancellation(cancel["eventId"], NEXT)["result"], "ALREADY_" + result)
            self.assertEqual(flow.state["jobs"]["A"]["result"], outcome("DEPLOY", result))
            with self.assertRaises(ValueError):
                flow.deploy("A", self.api, NOW, self.auth)
        self.assertEqual(self.api.call_count, 2)

    def test_conflicting_id_or_misdirected_event(self):
        req = request()
        self.flow.receive(REQUEST, req)
        req["payload"]["jobType"] = "TEARDOWN"
        with self.assertRaises(ValueError):
            self.flow.receive(REQUEST, req)
        with self.assertRaises(ValueError):
            self.flow.receive(REQUEST, request(tenant="002"))
        with self.assertRaises(ValueError):
            self.flow.receive(VERIFIED, req)
        self.assertFalse(self.flow.state["teardowns"])

    def test_retry_requires_new_check_and_unchanged_gitops(self):
        flow = self.flow
        flow.receive(REQUEST, request())
        auth = deepcopy(self.auth)
        auth["prepared"]["seoul/station"]["secretsVerified"] = False
        with self.assertRaises(ValueError):
            flow.deploy("A", self.api, NOW, auth)
        self.api.assert_not_called()
        with self.assertRaises(ValueError):
            flow.deploy("A", Mock(side_effect=TimeoutError()), NOW, self.auth)
        epoch = flow.deploy("A", self.api, NOW, self.auth, retry=True)
        flow.recheck_write("A", "git", epoch, self.auth)
        with self.assertRaises(ValueError):
            flow.recheck_write("A", "git", epoch, auth)
        with self.assertRaises(ValueError):
            flow.deploy("A", self.api, NEXT, self.auth, retry=True)

    def test_stop_while_api_in_flight(self):
        flow = self.flow
        flow.receive(REQUEST, request())

        def fetch(*_):
            flow.receive(CANCEL, stop())
            return self.api()

        with self.assertRaises(ValueError):
            flow.deploy("A", fetch, NOW, self.auth)
        flow.receive(REQUEST, request())
        with self.assertRaises(ValueError):
            flow.deploy("A", fetch, NEXT, self.auth, retry=True)
        self.api.assert_called_once()
        self.assertIsNone(flow.deployment_result("A"))

    def test_authenticated_deploy_and_redeliver_result_without_executing_again(self):
        source, hashes = synthetic_inputs()
        flow = self.flow
        flow.receive(REQUEST, request())
        fetch = authenticated_fetch("DEPLOY", "001", "A", "probe-1", source, hashes, self.api)
        stamp = flow.deploy("A", fetch, NOW, self.auth)
        flow.recheck_write("A", "merge", stamp, self.auth)
        original = outcome("DEPLOY", "COMPLETED")
        flow.finish(original)
        original["result"] = "FAILED"
        result = flow.deployment_result("A")
        validate_event(RESULT, "001", event(RESULT, result, occurred_at=NEXT))
        result.clear()
        self.assertEqual(flow.deployment_result("A"), outcome("DEPLOY", "COMPLETED"))
        self.assertEqual(flow.resend("A"), "reconcile")
        with self.assertRaises(ValueError):
            flow.deploy("A", fetch, NEXT, self.auth)
        self.api.assert_called_once()

    def test_first_cancel_reply_survives_later_completion_failure_and_restart(self):
        for result in ("COMPLETED", "FAILED"):
            with self.subTest(result=result):
                flow = Lifecycle("001")
                flow.receive(REQUEST, request())
                flow.deploy("A", self.api, NOW, self.auth)
                cancel = stop()
                eid = cancel["eventId"]
                flow.receive(CANCEL, cancel)
                first = flow.cancellation(eid, NOW)
                self.assertEqual((first["result"], first["checkedAt"]), ("CANCEL_FAILED", NOW))
                check_cancel_reply("001", cancel, event(CANCEL_RESULT, first, occurred_at=NOW))
                self.assertIsNone(flow.deployment_result("A"))
                saved = deepcopy(first)
                first.clear()
                flow.finish(outcome("DEPLOY", result))
                flow.receive(CANCEL, cancel)
                self.assertEqual(flow.cancellation(eid, NEXT), saved)
                flow = Lifecycle.restart(*flow.checkpoint())
                flow.receive(CANCEL, cancel)
                self.assertEqual(flow.cancellation(eid, LATER), saved)
                self.assertEqual(flow.deployment_result("A"), outcome("DEPLOY", result))
                new = stop()
                flow.receive(CANCEL, new)
                latest = flow.cancellation(new["eventId"], LATER)
                self.assertEqual((latest["result"], latest["checkedAt"]), ("ALREADY_" + result, LATER))
                self.assertEqual(flow.cancellation(eid, LATER), saved)
                with self.assertRaises(ValueError):
                    flow.deploy("A", self.api, LATER, self.auth, retry=True)

    def test_cancel_before_request_preserves_first_answer_and_scope(self):
        msg = stop()
        eid = msg["eventId"]
        self.flow.receive(CANCEL, msg)
        first = self.flow.cancellation(eid, NOW)
        self.assertEqual(first["result"], "CANCELLED")
        self.flow.receive(REQUEST, request())
        self.flow.receive(CANCEL, msg)
        self.assertEqual(self.flow.cancellation(eid, NEXT), first)
        for change in (dict(jobId="B"), dict(tenantId="002"), dict(requestedAt=NEXT)):
            changed = event(CANCEL, dict(msg["payload"], **change), eid)
            with self.assertRaises(ValueError):
                self.flow.receive(CANCEL, changed)
        with self.assertRaises(ValueError):
            self.flow.deploy("A", self.api, NOW, self.auth)
        self.api.assert_not_called()
        self.assertIsNone(self.flow.deployment_result("A"))

    def test_no_reconstruction_of_lost_or_cross_job_cancel_reply(self):
        msg = stop()
        eid = msg["eventId"]
        self.flow.receive(CANCEL, msg)
        self.flow.cancellation(eid, NOW)
        checkpoint = self.flow.checkpoint()
        for key in ("checkedAt", "jobId", "tenantId", "requestEventId", "missing", "pending", "legacy"):
            flow = Lifecycle.restart(*checkpoint)
            s = flow.state
            record = s["messages"][eid]["cancel"]
            if key == "legacy":
                del s["version"]
                del s["messages"][eid]["cancel"]
            elif key == "missing":
                del record["reply"]
            elif key == "pending":
                record["reply"] = None
            else:
                record["reply"][key] = dict(checkedAt=NEXT, jobId="B", tenantId="002",
                                            requestEventId=stop()["eventId"])[key]
                if key != "checkedAt":
                    record["pin"] = fingerprint([s["messages"][eid]["stamp"], record["reply"]])
            with self.subTest(field=key):
                with self.assertRaises(ValueError):
                    flow.cancellation(eid, NEXT)
                with self.assertRaises(ValueError):
                    Lifecycle.restart(canonical(s), fingerprint(s))

    def test_original_terminal_result_must_be_intact(self):
        self.flow.receive(REQUEST, request())
        self.flow.deploy("A", self.api, NOW, self.auth)
        self.flow.finish(outcome("DEPLOY", "FAILED"))
        self.flow.state["jobs"]["A"]["result"]["checkedAt"] = LATER
        with self.assertRaises(ValueError):
            self.flow.deployment_result("A")
        with self.assertRaises(ValueError):
            Lifecycle.restart(*self.flow.checkpoint())

    def test_approval_revoked_or_lease_lost_during_eligibility(self):
        for change in (lambda a: a["approved"]["image:seoul/bike"]["values"].clear(),
                       lambda a: a.update(singleWriter=False), lambda a: a.update(serializedThroughMerge=False)):
            auth = deepcopy(self.auth)
            flow = Lifecycle("001")
            flow.receive(REQUEST, request())

            def fetch(*_):
                change(auth)
                return self.api()

            with self.assertRaises(ValueError):
                flow.deploy("A", fetch, NOW, auth)
            with self.assertRaises(ValueError):
                flow.deploy("A", self.api, NOW, self.auth, retry=True)
            self.assertEqual(flow.state["jobs"]["A"]["phase"], "waiting")
            with self.assertRaises(ValueError):
                flow.deploy("A", self.api, NOW, auth, retry=True)

    def test_failed_authentication_and_transport_never_start_writes(self):
        flow = self.flow
        flow.receive(REQUEST, request())
        before = flow.checkpoint()
        source, _ = synthetic_inputs()
        _, wrong = synthetic_inputs(1)
        denied = authenticated_fetch("DEPLOY", "001", "A", "probe-1", source, wrong, self.api)
        for fetch in (denied, Mock(side_effect=RuntimeError()), Mock(side_effect=TimeoutError())):
            with self.assertRaises(ValueError):
                flow.deploy("A", fetch, NOW, self.auth, retry=True)
            self.assertEqual(flow.checkpoint(), before)
        self.api.assert_not_called()

    def test_teardown_during_lookup_does_not_change_another_tenant(self):
        other = Lifecycle("002")
        other.receive(REQUEST, request(tenant="002"))
        stamp = other.deploy("A", Mock(return_value=api_sample("DEPLOY", "002", "A", NOW)), NOW, self.auth)
        before = other.checkpoint()
        self.flow.receive(REQUEST, request())

        def fetch(*_):
            self.flow.receive(REQUEST, request("TEARDOWN", "T"))
            return self.api()

        with self.assertRaises(ValueError):
            self.flow.deploy("A", fetch, NOW, self.auth)
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")
        self.assertEqual(other.checkpoint(), before)
        other.recheck_write("A", "git", stamp, self.auth)
        other.finish(dict(outcome("DEPLOY", "COMPLETED"), tenantId="002"))
        self.assertEqual(other.deployment_result("A")["tenantId"], "002")

    def test_teardown_before_queued_write_blocks_all_producers(self):
        flow = self.flow
        flow.receive(REQUEST, request())
        stamp = flow.deploy("A", self.api, NOW, self.auth)
        flow.receive(REQUEST, request("TEARDOWN", "T"))
        for writer in WRITERS:
            with self.subTest(writer=writer), self.assertRaises(ValueError):
                flow.recheck_write("A", writer, stamp, self.auth)
            with self.assertRaises(ValueError):
                flow.guard("A", writer, flow.state["epoch"])

    def test_teardown_first_cannot_reactivate_by_reregistering(self):
        self.flow.receive(REQUEST, request("TEARDOWN", "T"))
        flow = Lifecycle.restart(*self.flow.checkpoint())
        for job in ("A", "B"):
            flow.receive(REQUEST, request(job=job))
            with self.assertRaises(ValueError):
                flow.deploy(job, self.api, NOW, self.auth)
        for new_id in ("002", "003"):
            other = Lifecycle(new_id)
            other.receive(REQUEST, request(tenant=new_id))
            other.guard("A", "deploy", 0)
        # New numbers need their own reviewed catalog entry before deployment.
        with self.assertRaises(ValueError):
            other.deploy("A", self.api, NOW, self.auth)


class RecoveryOrder(unittest.TestCase):
    def setUp(self):
        self.failed = event(RESULT, outcome("DEPLOY", "FAILED"))
        self.resolved = event(RECOVERED, dict(tenantId="001", jobId="A", recoveredAt=NEXT))
        self.current = dict(tenantId="001", currentJobId="A", status="FAILED", stopped=False,
                            registrationCancelled=False, ending=False, teardown=False,
                            locked=True, unusedJobId="B")

    def test_recovery_first_or_last_creates_only_one_new_job(self):
        for order in ([(RESULT, self.failed), (RECOVERED, self.resolved)],
                      [(RECOVERED, self.resolved), (RESULT, self.failed)]):
            view = Recovery("001", "A")
            view.receive(*order[0])
            with self.assertRaises(ValueError):
                view.redeploy("B", self.current)
            view.receive(*order[1])
            view.receive(RESULT, self.failed)
            self.assertEqual(view.redeploy("B", self.current), request(job="B")["payload"])
            view.receive(RESULT, event(RESULT, self.failed["payload"]))
            with self.assertRaises(ValueError):
                view.redeploy("C", dict(self.current, unusedJobId="C"))

    def test_job_and_tenant_status_must_still_allow_recovery(self):
        view = Recovery("001", "A")
        view.receive(RESULT, self.failed)
        view.receive(RECOVERED, self.resolved)
        for change in (dict(currentJobId="B"), dict(stopped=True), dict(teardown=True),
                       dict(ending=True), dict(locked=False), dict(registrationCancelled=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                view.redeploy("B", dict(self.current, **change))
        with self.assertRaises(ValueError):
            view.redeploy("A", dict(self.current, unusedJobId="A"))

    def test_unrelated_recovery_or_conflicting_result(self):
        view = Recovery("001", "A")
        view.receive(RESULT, self.failed)
        for change in (dict(tenantId="002"), dict(jobId="C")):
            with self.assertRaises(ValueError):
                view.receive(RECOVERED, event(RECOVERED, dict(self.resolved["payload"], **change)))
        with self.assertRaises(ValueError):
            view.receive(RESULT, event(RESULT, outcome("DEPLOY", "COMPLETED")))

    def test_recovered_before_failure_leads_to_only_one_authorized_new_job(self):
        flow = Lifecycle("001")
        auth = state()[1]
        flow.receive(REQUEST, request())
        flow.deploy("A", Mock(return_value=api_sample("DEPLOY", "001", "A", NOW)), NOW, auth)
        flow.finish(self.failed["payload"])
        view = Recovery("001", "A")
        view.receive(RECOVERED, self.resolved)
        with self.assertRaises(ValueError):
            view.redeploy("B", self.current)
        view.receive(RESULT, event(RESULT, flow.deployment_result("A")))
        fresh = event(REQUEST, view.redeploy("B", self.current))
        flow.receive(REQUEST, fresh)
        lookup = Mock(return_value=api_sample("DEPLOY", "001", "B", LATER))
        with self.assertRaises(ValueError):
            flow.deploy("B", lookup, LATER, auth)
        lookup.assert_not_called()
        auth["lifecycle"]["001"].update(jobId="B", currentJobId="B")
        flow.deploy("B", lookup, LATER, auth)
        flow.receive(REQUEST, fresh)
        with self.assertRaises(ValueError):
            flow.deploy("B", lookup, LATER, auth)
        lookup.assert_called_once()
        self.assertEqual(flow.deployment_result("A"), self.failed["payload"])


class Decommission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = gateway_sample()
        test_vault_rotation.Retirement.setUpClass()
        cls.receipt = test_vault_rotation.Retirement.args

    def setUp(self):
        self.flow = Lifecycle("001")
        self.proof = deepcopy(self.original)
        self.steps = prerequisites("001", self.proof[0])
        self.resend = event(RESEND, dict(tenantId="001", jobId="A", jobType="TEARDOWN", requestedAt=NOW))

    def prepare(self):
        self.flow.verify(self.proof, self.steps)
        self.flow.receive(REQUEST, request("TEARDOWN"))

    def start(self, fetch=None, observe=None, lease=None, now=NOW):
        proof = self.proof[0]
        fetch = fetch or Mock(return_value=api_sample("TEARDOWN", "001", "A", now, proof))
        self.flow.teardown("A", proof["evidenceId"], fetch, now,
                           observe or (lambda: self.proof), lease or (lambda: fence(self.flow)))

    def test_require_preservation_cleanup_handover_and_sequential_changes(self):
        for steps in (self.steps[1:], self.steps[:-1], self.steps[::-1],
                      [dict(self.steps[0], transferred=[]), *self.steps[1:]]):
            with self.assertRaises(ValueError):
                self.flow.verify(self.proof, steps)

    def test_invalidation_before_verification_is_permanent(self):
        self.flow.invalidate(invalidation(self.proof[0]))
        flow = Lifecycle.restart(*self.flow.checkpoint())
        with self.assertRaises(ValueError):
            flow.verify(self.proof, self.steps)
        for field in ("invalid", "messages"):
            damaged = deepcopy(flow.state)
            damaged[field].clear()
            with self.subTest(field=field), self.assertRaises(ValueError):
                Lifecycle.restart(canonical(damaged), fingerprint(damaged))

    def test_only_new_evidence_and_explicit_reapproval_after_change(self):
        self.prepare()
        old = invalidation(self.proof[0])
        self.flow.invalidate(old)
        with self.assertRaises(ValueError):
            self.start()
        with self.assertRaises(ValueError):
            self.flow.verify(self.proof, self.steps)
        self.proof = gateway_sample("new-evidence", verify_round=2, verified_at=NOW)
        self.flow.verify(self.proof, prerequisites("001", self.proof[0]))
        self.flow.invalidate(invalidation(self.original[0]))
        for denied in (api_sample("TEARDOWN", "001", "A", NOW, self.original[0]), (403, {})):
            with self.assertRaises(ValueError):
                self.start(fetch=Mock(return_value=denied))
        self.start(now=NEXT)

    def test_new_evidence_cannot_wrap_old_request_traces(self):
        self.prepare()
        self.flow.invalidate(invalidation(self.proof[0]))
        replay = gateway_sample("other", verify_round=2, verified_at=NEXT)
        old = self.proof[2]["gatewayReviews"][self.proof[0]["evidenceId"]]["traces"]
        for uid, trace in replay[2]["gatewayReviews"]["other"]["traces"].items():
            trace["central"]["requestId"] = old[uid]["central"]["requestId"]
        attest(*replay)
        with self.assertRaisesRegex(ValueError, "already used"):
            self.flow.verify(replay, prerequisites("001", replay[0]))
        stale = gateway_sample("stale", verify_round=2)
        with self.assertRaisesRegex(ValueError, "predates"):
            self.flow.verify(stale, prerequisites("001", stale[0]))

    def test_authority_expiration_during_lookup_blocks_removal(self):
        self.prepare()
        deadline = self.proof[2]["expires"]
        with patch("policy.time.time", return_value=self.proof[2]["issued"]) as clock:
            def fetch(*_):
                clock.return_value = deadline
                return api_sample("TEARDOWN", "001", "A", NOW, self.proof[0])

            with self.assertRaisesRegex(ValueError, "expired"):
                self.start(fetch=fetch)
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")
        with self.assertRaisesRegex(ValueError, "replayed"):
            self.start()

    def test_writer_lock_lost_after_final_observation(self):
        self.prepare()
        lock = fence(self.flow)
        lease = Mock(side_effect=[lock, lock, dict(lock, exclusive=False)])
        with self.assertRaises(ValueError):
            self.start(lease=lease)
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")
        with self.assertRaisesRegex(ValueError, "replayed"):
            self.start()

    def test_approval_expiring_at_last_fence_is_not_consumed_as_permission(self):
        self.prepare()
        with patch("policy.time.time", return_value=self.proof[2]["issued"]) as clock:
            def acquire():
                if lease.call_count == 3:
                    clock.return_value = self.proof[2]["expires"]
                return fence(self.flow)

            lease = Mock(side_effect=acquire)
            with self.assertRaisesRegex(ValueError, "expired"):
                self.start(lease=lease)
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_review_mismatch_in_ledger_blocks_before_lookup(self):
        self.prepare()
        self.flow.state["evidence"][self.proof[0]["evidenceId"]]["review"]["reviewer"] = "other"
        api = Mock()
        with self.assertRaises(ValueError):
            self.start(fetch=api)
        api.assert_not_called()

    def test_restart_preserves_stops_tombstones_and_first_answers(self):
        msg = stop()
        msg["payload"]["jobId"] = "prior"
        self.flow.receive(CANCEL, msg)
        reply = self.flow.cancellation(msg["eventId"], NOW)
        self.prepare()
        stale = self.flow.checkpoint()
        self.flow.invalidate(invalidation(self.proof[0]))
        latest = self.flow.checkpoint()
        with self.assertRaises(ValueError):
            Lifecycle.restart(stale[0], latest[1])
        self.flow = Lifecycle.restart(*latest)
        self.assertEqual(self.flow.cancellation(msg["eventId"], NEXT), reply)
        with self.assertRaises(ValueError):
            self.flow.verify(self.proof, self.steps)
        with self.assertRaises(ValueError):
            self.start(now=NEXT)
        for writer in WRITERS:
            with self.assertRaises(ValueError):
                self.flow.guard("prior", writer, self.flow.state["epoch"])

    def test_final_checks_after_api_catch_concurrent_invalidation(self):
        for reason in ("CONFIG_CHANGED", "ROLLBACK", "POD_REPLACED"):
            self.flow = Lifecycle("001")
            self.prepare()

            def fetch(*_):
                self.flow.invalidate(invalidation(self.proof[0], reason))
                return api_sample("TEARDOWN", "001", "A", NOW, self.proof[0])

            with self.assertRaises(ValueError):
                self.start(fetch=fetch)

    def test_pod_change_during_check_blocks_restored_snapshot(self):
        self.prepare()
        changed = deepcopy(self.proof)
        changed[0]["gatewayResults"][0]["podUid"] = "replacement"
        with self.assertRaises(ValueError):
            self.start(observe=Mock(side_effect=[self.proof, changed]))
        with self.assertRaises(ValueError):
            self.start(now=NEXT)
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        stale = gateway_sample("old-probes", verify_round=2)
        with self.assertRaisesRegex(ValueError, "predates"):
            self.flow.verify(stale, prerequisites("001", stale[0]))
        self.proof = gateway_sample("after-replacement", verify_round=2, verified_at=NEXT)
        self.flow.verify(self.proof, prerequisites("001", self.proof[0]))
        self.start(now=LATER)

    def test_late_git_merge_or_vso_blocks_replay_of_success(self):
        self.prepare()
        lock = fence(self.flow)
        for bad in (dict(lock, pendingMerges=["late"]), dict(lock, blocked=["git"]),
                    dict(lock, autoSync=True), dict(lock, exclusive=False)):
            with self.assertRaises(ValueError):
                self.start(lease=lambda: bad)
        with self.assertRaises(ValueError):
            self.start(lease=Mock(side_effect=[lock, dict(lock, inFlight=["vso"])]))
        with self.assertRaises(ValueError):
            self.start()
        self.start(now=NEXT)

    def test_resend_requires_original_result_and_no_second_teardown(self):
        self.prepare()
        self.start()
        self.assertEqual(self.flow.receive(RESEND, self.resend), "wait")
        with self.assertRaises(ValueError):
            self.start(now=NEXT)
        result = outcome("TEARDOWN", "COMPLETED")
        with self.assertRaises(ValueError):
            self.flow.finish(result)
        self.flow.finish(result, self.receipt)
        returned = self.flow.receive(RESEND, self.resend)
        self.assertEqual(returned, result)
        returned["checkedAt"] = NOW
        self.assertEqual(self.flow.receive(RESEND, self.resend), result)
        restored = Lifecycle.restart(*self.flow.checkpoint())
        self.assertEqual(restored.receive(RESEND, self.resend), result)
        with self.assertRaises(ValueError):
            restored.deployment_result("A")
        restored.state["jobs"]["A"]["result"]["checkedAt"] = LATER
        with self.assertRaises(ValueError):
            restored.resend("A")
        with self.assertRaises(ValueError):
            self.start(now=NEXT)

    def test_failed_teardown_is_still_a_terminal_fence(self):
        self.prepare()
        self.start()
        result = outcome("TEARDOWN", "FAILED")
        self.flow.finish(result)
        flow = Lifecycle.restart(*self.flow.checkpoint())
        self.assertEqual(flow.receive(RESEND, self.resend), result)
        flow.receive(REQUEST, request(job="B"))
        with self.assertRaises(ValueError):
            flow.guard("B", "vso", flow.state["epoch"])

    def test_other_gateway_receipt_cannot_finish_removal(self):
        self.prepare()
        self.start()
        receipt = deepcopy(self.receipt)
        receipt[0]["controllers"]["central/gateway"][-1]["podUids"][0] = "another-pod"
        with self.assertRaises(ValueError):
            self.flow.finish(outcome("TEARDOWN", "COMPLETED"), receipt)
        self.assertEqual(self.flow.receive(RESEND, self.resend), "wait")

    def test_no_record_or_ambiguous_status_requires_reconciliation(self):
        self.assertEqual(self.flow.receive(RESEND, self.resend), "reconcile")
        self.prepare()
        self.start()
        self.flow.state["jobs"]["A"]["phase"] = "uncertain"
        self.assertEqual(self.flow.receive(RESEND, self.resend), "reconcile")
