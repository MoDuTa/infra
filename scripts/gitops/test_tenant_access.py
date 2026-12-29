"""Offline access changes, same-round Gateway revalidation and last-writer checks."""

from copy import deepcopy
import unittest
from unittest.mock import Mock

from policy import fingerprint
from tenant_access import scope
from tenant_checks import LookupPolicy
from tenant_handover import check_handover, simulation_handover
from tenant_lifecycle import Lifecycle, REQUEST, VERIFIED, prerequisites
from test_tenant_checks import api_sample, attest, gateway_sample
from test_tenant_events import event
from test_tenant_lifecycle import NOW, NEXT, LATER, fence, invalidation, reapproval, request
from test_tenant_revalidation import moment


class Waiting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = gateway_sample()

    def setUp(self):
        self.flow = Lifecycle("001")
        self.complete(self.sample)
        self.flow.receive(REQUEST, request("TEARDOWN"))
        self.key = self.sample[0]["evidenceId"]

    def complete(self, sample):
        payload = sample[0]
        return self.flow.completion(event(VERIFIED, payload), sample, prerequisites("001", payload))

    def begin_change(self):
        notice = invalidation(self.sample[0], "HISTORY_ACCESS_CHANGED")
        self.flow.invalidate(notice)
        self.flow.confirm_invalidation(notice, delivered=True)
        return notice

    def decision(self, when, candidate, **changes):
        record = dict(scope(self.sample[0]), checkedAt=when, independentlyConfirmed=True,
                      jobId="A", hasLinkedRides=candidate != "ALL_WITHDRAWN",
                      hasViewableRides=candidate not in ("ALL_WITHDRAWN", "EXPIRED_ONLY"))
        if candidate in ("ALL_WITHDRAWN", "EXPIRED_ONLY"):
            record.update(finding=candidate)
            if candidate == "EXPIRED_ONLY":
                record.update(existingSwitchValid=True)
        else:
            record.update(finding="OTHER_LINKED", replacementHistory=fingerprint(candidate),
                          differentCitizen=True, queryable=True, existingSwitchValid=True)
        return dict(record, **changes)

    def choose_b(self):
        self.begin_change()
        initial = self.decision(NEXT, "B")
        initial.pop("jobId")  # Original collector relied on the only pending job.
        self.flow.record_access(self.key, initial)

    def start(self, sample, before, after, *leases, on_get=None, tolerance=1):
        def lookup(method, path):
            if on_get:
                on_get()
            return api_sample("TEARDOWN", "001", "A", after, sample[0])

        lock = Mock(side_effect=leases or [fence(self.flow, t) for t in (before, after, after)])
        self.flow.teardown("A", sample[0]["evidenceId"], lookup, before, lambda: sample, lock,
                           policy=LookupPolicy(skew_seconds=tolerance))
        self.assertEqual(lock.call_count, 3)
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "running")


class LastFence(Waiting):
    def test_response_one_second_later_requires_fresh_lock(self):
        self.start(self.sample, NOW, NEXT)

    def test_previous_second_no_longer_suffices(self):
        old = fence(self.flow, NOW)
        with self.assertRaisesRegex(ValueError, "writer fence"):
            self.start(self.sample, NOW, NEXT, old, old, old)
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_same_instant_still_works(self):
        self.start(self.sample, NOW, NOW, tolerance=0)

    def test_new_basis_within_explicit_tolerance(self):
        self.start(self.sample, NOW, LATER, tolerance=2)

    def test_out_of_window_response_holds(self):
        with self.assertRaises(ValueError):
            self.start(self.sample, NOW, LATER)

    def test_clock_regression_cannot_consume_an_earlier_grant(self):
        old = fence(self.flow, NEXT)
        with self.assertRaises(ValueError):
            self.start(self.sample, NEXT, NOW, old, old, old)

    def test_new_timestamp_does_not_rebind_lock_or_approval(self):
        for i, field in enumerate(("jobId", "tenantId", "epoch", "exclusive", "evidenceId", "endAppliedNo",
                                   "verifyRound", "historyRef", "observationId", "checkedAt")):
            before, after = moment(i + 1), moment(i + 2)
            lease = fence(self.flow, after)
            changed = deepcopy(lease)
            owner = changed if field in lease else changed["currentBasis"]
            owner[field] = before if field == "checkedAt" else "changed"
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.start(self.sample, before, after, fence(self.flow, before), lease, changed)
            self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_epoch_change_during_get(self):
        with self.assertRaises(ValueError):
            self.start(self.sample, NOW, NEXT, on_get=lambda: self.flow.state.update(epoch=20))

    def test_invalidation_during_get(self):
        with self.assertRaises(ValueError):
            self.start(self.sample, NOW, NEXT, on_get=self.begin_change)
        self.assertIsNone(self.flow.state["active"])

    def test_new_job_during_get(self):
        with self.assertRaises(ValueError):
            self.start(self.sample, NOW, NEXT, on_get=lambda: self.flow.receive(REQUEST, request("TEARDOWN", "other")))


class Decisions(Waiting):
    def test_a_b_restart_then_c_same_job(self):
        self.choose_b()
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        latest = self.decision(LATER, "C")
        self.flow.record_access(self.key, latest)
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        history = self.flow.state["accessChanges"][self.key]["decisions"]
        self.assertEqual([item["replacementHistory"] for item in history], [fingerprint("B"), fingerprint("C")])
        self.assertEqual(history[-1], latest)
        with self.assertRaises(ValueError):
            self.complete(gateway_sample("stale", history_ref=fingerprint("B"), verified_at=moment(4)))
        new = gateway_sample("valid", history_ref=fingerprint("C"), verified_at=moment(4))
        self.assertEqual(self.complete(new), "verified")
        with self.assertRaises(ValueError):
            self.flow.record_access(self.key, self.decision(moment(5), "D"))
        self.flow.reapprove("A", reapproval(new[0], moment(5)))
        self.start(new, moment(6), moment(7))

    def test_a_b_then_no_linked_rides_requires_recovery(self):
        self.choose_b()
        self.flow.record_access(self.key, self.decision(LATER, "ALL_WITHDRAWN"))
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        change = self.flow.state["accessChanges"][self.key]
        self.assertEqual([item["finding"] for item in change["decisions"]], ["OTHER_LINKED", "ALL_WITHDRAWN"])
        with self.assertRaises(ValueError):
            self.complete(gateway_sample("stale", history_ref=fingerprint("B"), verified_at=moment(4)))
        self.assertIsNone(self.flow.state["active"])
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_b_expires_without_reversing_the_rental_switch(self):
        self.choose_b()
        self.flow.record_access(self.key, self.decision(LATER, "EXPIRED_ONLY"))
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        change = self.flow.state["accessChanges"][self.key]
        self.assertEqual([d["finding"] for d in change["decisions"]], ["OTHER_LINKED", "EXPIRED_ONLY"])
        self.assertNotIn("restored", change)
        with self.assertRaises(ValueError):
            self.complete(gateway_sample("obsolete", history_ref=fingerprint("B"), verified_at=moment(4)))
        with self.assertRaises(ValueError):
            self.complete(gateway_sample("wrong-round", 2, verification_type="EXPIRED_ONLY", verified_at=moment(4)))
        new = gateway_sample("expired", verification_type="EXPIRED_ONLY", history_ref=fingerprint("B"),
                             verified_at=moment(4), rollout=self.sample[1:4])
        self.assertEqual(self.complete(new), "verified")
        self.assertEqual(new[2]["routeApprovals"], self.sample[2]["routeApprovals"])
        self.assertEqual(new[3], self.sample[3])
        self.assertEqual(new[0]["verifyRound"], self.sample[0]["verifyRound"])
        self.assertEqual(self.flow.state["teardowns"], ["A"])
        with self.assertRaisesRegex(ValueError, "reapproval"):
            self.start(new, moment(5), moment(5))
        self.flow.reapprove("A", reapproval(new[0], moment(5)))
        self.start(new, moment(6), moment(6))

    def test_expiry_cannot_replace_the_original_rollout_or_handover_samples(self):
        self.begin_change()
        self.flow.record_access(self.key, self.decision(NEXT, "EXPIRED_ONLY"))
        rewritten = gateway_sample("rewritten", verification_type="EXPIRED_ONLY", verified_at=LATER)
        with self.assertRaisesRegex(ValueError, "intact rollout history"):
            self.complete(rewritten)
        for field in ("queryResults", "sourceCount", "verifiedAt"):
            comparison = simulation_handover("001", "EXPIRED_ONLY")
            row = comparison["handover"]
            if field == "queryResults":
                row["queryResults"]["citizen"]["checkedCount"] = 2
            elif field == "sourceCount":
                row.update(sourceCount=3, receivedCount=3)
            else:
                row["verifiedAt"] = "2026-12-28T13:59:56+09:00"
            changed = gateway_sample("changed", verification_type="EXPIRED_ONLY", verified_at=LATER,
                                     rollout=self.sample[1:4], comparison=comparison)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Tenant comparison"):
                self.complete(changed)
        self.assertIsNone(self.flow.state["active"])

    def test_expiry_requires_current_processing_on_both_original_pods(self):
        self.begin_change()
        self.flow.record_access(self.key, self.decision(NEXT, "EXPIRED_ONLY"))
        new = gateway_sample("expired", verification_type="EXPIRED_ONLY", verified_at=LATER,
                             rollout=self.sample[1:4])
        for row in new[0]["gatewayResults"]:
            for field in ("processing", "status", "checkedAt"):
                changed = deepcopy(new)
                trace = changed[2]["gatewayReviews"]["expired"]["traces"][row["podUid"]]["central"]
                if field == "processing":
                    del trace[field]
                elif field == "status":
                    trace.update(status=200)
                    trace["processing"].update(status=200, code=None)
                else:
                    trace[field] = NOW
                attest(*changed)
                with self.subTest(pod=row["podUid"], field=field), self.assertRaises(ValueError):
                    self.complete(changed)
        self.assertEqual(self.complete(new), "verified")

    def test_stale_duplicate_and_misdirected_decisions_preserve_history(self):
        self.choose_b()
        snapshot = self.flow.checkpoint()
        missing = self.decision(LATER, "C")
        del missing["jobId"]
        for bad in (self.decision(NOW, "C"), self.decision(NEXT, "B"), self.decision(NEXT, "C"),
                    self.decision(LATER, "B"), missing, self.decision(LATER, "C", independentlyConfirmed=False),
                    self.decision(LATER, "C", tenantId="002"), self.decision(LATER, "C", jobId="wrong"),
                    self.decision(LATER, "C", endAppliedNo=99), self.decision(LATER, "C", verifyRound=2),
                    self.decision(LATER, "C", evidenceId="other"), self.decision(LATER, "C", extra="untrusted")):
            with self.assertRaises(ValueError):
                self.flow.record_access(self.key, bad)
            self.assertEqual(snapshot, self.flow.checkpoint())

    def test_replacement_cannot_return_to_an_older_citizen(self):
        self.choose_b()
        self.flow.record_access(self.key, self.decision(LATER, "C"))
        with self.assertRaises(ValueError):
            self.flow.record_access(self.key, self.decision(moment(4), "B"))

    def test_pending_or_finished_regional_recovery_freezes_decisions(self):
        self.choose_b()
        self.flow.record_access(self.key, self.decision(LATER, "ALL_WITHDRAWN"))
        change = self.flow.state["accessChanges"][self.key]
        for field in ("recoveryStarted", "restored", "roundInvalidatedAt"):
            change[field] = moment(4)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.flow.record_access(self.key, self.decision(moment(5), "C"))
            del change[field]

    def test_restart_checks_the_entire_decision_chain(self):
        self.choose_b()
        self.flow.record_access(self.key, self.decision(LATER, "C"))
        change = self.flow.state["accessChanges"][self.key]
        change["decisions"][0]["jobId"] = "other"
        with self.assertRaises(ValueError):
            Lifecycle.restart(*self.flow.checkpoint())


class CurrentAccess(unittest.TestCase):
    def test_historical_samples_do_not_replace_current_flags(self):
        for linked, viewable in ((False, True), (None, None), (1, 0), (True, None), (None, False)):
            for kind in ("WITH_HISTORY", "ZERO_HISTORY", "WITHDRAWN_ONLY", "EXPIRED_ONLY"):
                proof = simulation_handover("001", kind)
                proof["handover"].update(hasLinkedRides=linked, hasViewableRides=viewable)
                with self.subTest(kind=kind, linked=linked, viewable=viewable), self.assertRaises(ValueError):
                    check_handover(proof, "001", kind, 5, 1, None, NOW)

    def test_expired_still_needs_original_inventory_switch_and_admin_queries(self):
        proof = simulation_handover("001", "EXPIRED_ONLY")
        self.assertGreater(proof["handover"]["queryResults"]["citizen"]["checkedCount"], 0)
        check_handover(proof, "001", "EXPIRED_ONLY", 5, 1, None, NOW)
        for k, v in (("sourceCount", 0), ("receivedCount", 0), ("missingCount", 1), ("mismatchCount", 1),
                     ("endAppliedNo", 6), ("verifyRound", 2), ("isPassed", False), ("invalidatedAt", NOW),
                     ("isSwitched", False), ("switchedAt", None), ("hasLinkedRides", False),
                     ("hasViewableRides", True), ("queryResults", None)):
            with self.subTest(k=k), self.assertRaises(ValueError):
                check_handover(dict(proof, handover={**proof["handover"], k: v}),
                               "001", "EXPIRED_ONLY", 5, 1, None, NOW)
        for role in ("centralAdmin", "tenantAdmin"):
            for wrong in (dict(isSuccess=False), dict(checkedCount=0)):
                changed = deepcopy(proof)
                changed["handover"]["queryResults"][role].update(wrong)
                with self.subTest(role=role), self.assertRaises(ValueError):
                    check_handover(changed, "001", "EXPIRED_ONLY", 5, 1, None, NOW)

    def test_expired_both_pods_need_independent_central_processing(self):
        sample = gateway_sample(verification_type="EXPIRED_ONLY")
        for row in sample[0]["gatewayResults"]:
            self.assertEqual((row["centralDetailStatus"], row["centralResponseCode"]),
                             (404, "RNT_RIDE_NOT_FOUND"))
            changed = deepcopy(sample)
            receipt = changed[2]["gatewayReviews"][sample[0]["evidenceId"]]
            del receipt["traces"][row["podUid"]]["central"]["processing"]
            attest(*changed)
            with self.assertRaises(ValueError):
                Lifecycle("001").verify(changed, prerequisites("001", changed[0]))

    def test_expired_evidence_revoked_when_last_link_disappears(self):
        sample = gateway_sample(verification_type="EXPIRED_ONLY")
        flow = Lifecycle("001")
        flow.verify(sample, prerequisites("001", sample[0]))
        flow.receive(REQUEST, request("TEARDOWN"))
        old = fence(flow)
        old["currentBasis"]["hasLinkedRides"] = False
        fetch = Mock()
        with self.assertRaisesRegex(ValueError, "citizen access changed"):
            flow.teardown("A", sample[0]["evidenceId"], fetch, NOW, lambda: sample, lambda: old)
        self.assertIsNone(flow.state["active"])
        fetch.assert_not_called()

    def test_candidate_tenant_snapshot_has_no_default_freshness_or_extra_request(self):
        from tenant_handover import check_stored_verification

        data = dict(verificationType="EXPIRED_ONLY", rentalCheckedAt=NOW,
                    comparison=simulation_handover("001", "EXPIRED_ONLY"))
        valid = lambda checked, now: checked == now
        self.assertEqual(check_stored_verification(data, "001", 5, 1, NOW, is_fresh=valid), "EXPIRED_ONLY")
        for bad, policy in ((None, valid), (dict(data, rentalCheckedAt=None), valid),
                            (dict(data, rentalCheckedAt=NEXT), valid), (data, None), (data, lambda *_: False),
                            (dict(data, verificationType="WITHDRAWN_ONLY"), valid)):
            with self.assertRaises(ValueError):
                check_stored_verification(bad, "001", 5, 1, NOW, is_fresh=policy)
        for tenant, end, revision in (("002", 5, 1), ("001", 6, 1), ("001", 5, 9)):
            with self.assertRaises(ValueError):
                check_stored_verification(data, tenant, end, revision, NOW, is_fresh=valid)


class CitizenRecheck(Waiting):
    def result(self, status, code=None, when=NOW, **changes):
        proof = self.flow.state["evidence"][self.key]
        observed = dict(scope(self.sample[0]), checkedAt=when, sameCitizen=True, historyRef=proof["historyRef"],
                        centralProcessed=status in (200, 404, 409), tenantDataMixed=False, status=status, code=code)
        return dict(observed, **changes)

    def test_actual_central_success_retains_evidence(self):
        self.assertEqual(self.flow.recheck_detail(self.key, self.result(200)), "KEEP")
        self.start(self.sample, NEXT, NEXT)

    def test_wrong_history_or_processing_cannot_clear_a_hold(self):
        for change in (dict(historyRef=fingerprint("other")), dict(tenantDataMixed=True),
                       dict(centralProcessed=False), dict(sameCitizen=False), dict(extra="untrusted"),
                       dict(tenantId="002"), dict(verifyRound=2)):
            with self.assertRaises(ValueError):
                self.flow.recheck_detail(self.key, self.result(200, **change))
            with self.assertRaisesRegex(ValueError, "recheck pending"):
                self.start(self.sample, NEXT, NEXT)
        self.assertNotIn("untrusted", self.flow.checkpoint()[0])

    def test_not_found_invalidates_only_old_evidence_same_round_revalidated(self):
        result = self.result(404, "RNT_RIDE_NOT_FOUND")
        self.assertEqual(self.flow.recheck_detail(self.key, result), "HISTORY_ACCESS_CHANGED")
        self.assertIsNone(self.flow.state["active"])
        notice = self.begin_change()
        self.flow.record_access(self.key, self.decision(NEXT, "EXPIRED_ONLY"))
        new = gateway_sample("expired", verification_type="EXPIRED_ONLY", verified_at=LATER,
                             rollout=self.sample[1:4])
        self.assertEqual(self.complete(new), "verified")
        self.flow.invalidate(notice)
        self.assertEqual(self.complete(self.sample), "invalidated-before-completion")
        self.assertEqual(self.flow.state["active"], "expired")
        self.flow.reapprove("A", reapproval(new[0], moment(4)))
        self.start(new, moment(5), moment(5))

    def test_switch_absent_holds_without_classifying_as_withdrawal(self):
        result = self.result(409, "RNT_DETAIL_NOT_SWITCHED")
        self.assertEqual(self.flow.recheck_detail(self.key, result), "CHECK_SWITCH")
        self.assertNotIn(self.key, self.flow.state["invalid"])
        with self.assertRaisesRegex(ValueError, "recheck pending"):
            self.start(self.sample, NEXT, NEXT)

    def test_auth_failure_needs_operator_confirmation_before_invalidation(self):
        self.assertEqual(self.flow.recheck_detail(self.key, self.result(401)), "CHECK_AUTH")
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        self.assertNotIn(self.key, self.flow.state["invalid"])
        with self.assertRaisesRegex(ValueError, "recheck pending"):
            self.start(self.sample, NEXT, NEXT)
        self.flow.recheck_detail(self.key, self.result(403, when=NEXT), confirmed_unavailable=True)
        self.assertIsNone(self.flow.state["active"])

    def test_transient_auth_error_allows_fresh_recheck(self):
        self.flow.recheck_detail(self.key, self.result(401))
        self.assertEqual(self.flow.recheck_detail(self.key, self.result(200, when=NEXT)), "KEEP")
        self.start(self.sample, LATER, LATER)

    def test_timeout_and_server_error_hold_until_new_observation(self):
        for status, when in ((None, NOW), (503, NEXT)):
            self.assertEqual(self.flow.recheck_detail(self.key, self.result(status, when=when)), "RECHECK")
            with self.assertRaisesRegex(ValueError, "recheck pending"):
                self.start(self.sample, LATER, LATER)
            with self.assertRaisesRegex(ValueError, "stale"):
                self.flow.recheck_detail(self.key, self.result(200, when=when))
        self.assertEqual(self.flow.recheck_detail(self.key, self.result(200, when=LATER)), "KEEP")
        self.start(self.sample, moment(4), moment(4))
