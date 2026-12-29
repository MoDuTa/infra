"""Offline cross-service journeys. Local Git and manifests are real, actors and requests synthetic."""

from copy import deepcopy
import unittest
from unittest.mock import Mock

from manifests import decode
from policy import fingerprint
from rehearsal import options, route_approval
from tenant_access import scope
from tenant_lifecycle import CANCEL, Lifecycle, REQUEST, VERIFIED, prerequisites
from test_operations import GATEWAY, move
import test_sequences
from test_tenant_checks import api_sample, attest, gateway_sample
from test_tenant_events import event
from test_tenant_lifecycle import NOW, NEXT, LATER, fence, invalidation, outcome, reapproval, request
from test_vault_rotation import retirement
from waiting import bind_waiting, waiting_pin


def grant_route(flow, auth, target, baseline=None):
    gate = auth["lifecycle"]["001"]
    gate["teardowns"] = list(flow.state["teardowns"])
    auth["waitingApprovals"] = {"001": dict(pin=waiting_pin(flow, auth, "A", target, baseline),
                                             issued=auth["issued"], expires=auth["expires"], approved=True)}
    bind_waiting(flow, auth, "A", target, baseline)


def moment(second):
    return f"2026-12-28T14:00:{second:02d}+09:00"


class HoldFixture:
    def setUp(self):
        self.flow = Lifecycle("001")

    def complete(self, sample):
        payload = sample[0]
        return self.flow.completion(event(VERIFIED, payload), sample, prerequisites("001", payload))

    def prepare(self, sample):
        self.assertEqual(self.complete(sample), "verified")
        self.flow.receive(REQUEST, request("TEARDOWN"))
        return sample[0]["evidenceId"]

    def check(self, sample, when=NOW, *, lease=None, response=None):
        payload = sample[0]
        fetch = Mock(return_value=api_sample("TEARDOWN", "001", "A", when, response or payload))
        self.flow.teardown("A", payload["evidenceId"], fetch, when, lambda: sample,
                           lease or (lambda: fence(self.flow, when)))
        fetch.assert_called_once()
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "running")

    def revoke(self, sample, reason="HISTORY_ACCESS_CHANGED"):
        msg = invalidation(sample[0], reason)
        self.flow.invalidate(msg)
        self.flow.confirm_invalidation(msg, delivered=True)
        return msg


class Revalidation(HoldFixture, unittest.TestCase):
    def test_registration_through_block_approval_retirement_and_removed_on_git(self):
        git = test_sequences.Sequences()
        self.addCleanup(git.doCleanups)
        git.setUp()
        files, auth = git.startup(False, stop_after_baseline=True)
        self.assertEqual(decode(files, True)[0]["route:001"], "ACTIVE")
        blocked = git.deploy(files, auth, "route:001", "BLOCKED")
        files, auth, _ = blocked
        git.verified(*blocked)
        sample = gateway_sample(rollout=blocked)
        self.prepare(sample)
        with self.assertRaises(ValueError):
            git.deploy(files, auth, "route:001", "REMOVED")
        self.check(sample)
        auth["startup"]["operating"] = [u for u in auth["startup"]["operating"] if not u.startswith("seoul/")]
        auth["lifecycle"]["001"].update(state="RETIRED", teardowns=["A"])
        self.flow.finish(outcome("TEARDOWN", "COMPLETED"), retirement(deepcopy(auth)))
        removed = git.deploy(files, auth, "route:001", "REMOVED")
        git.verified(*removed)
        self.assertEqual(decode(removed[0], True)[0]["route:001"], "REMOVED")
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "done")

    def test_pod_replacement_needs_new_pair_probes_and_reapproval(self):
        sample = gateway_sample()
        self.prepare(sample)
        changed = move(*sample[1:3], GATEWAY, options(GATEWAY)[1])
        self.revoke(sample, "POD_REPLACED")
        with self.assertRaisesRegex(ValueError, "replaced Pod"):
            self.complete(gateway_sample("same-pods", verified_at=NEXT, rollout=sample[1:4]))
        renewed = gateway_sample("new-pods", verified_at=NEXT, rollout=changed)
        self.complete(renewed)
        with self.assertRaisesRegex(ValueError, "explicit"):
            self.check(renewed, LATER)
        self.flow.reapprove("A", reapproval(renewed[0], LATER))
        self.check(renewed, moment(4))

    def test_zero_real_round_switched_and_both_central_not_found(self):
        sample = gateway_sample(verification_type="ZERO_HISTORY")
        self.prepare(sample)
        self.check(sample)

    def test_withdrawn_only_independent_nonempty_handover_and_both_not_found(self):
        sample = gateway_sample(verification_type="WITHDRAWN_ONLY")
        self.prepare(sample)
        self.check(sample)

    def test_cancelled_never_deployed_no_handover_and_both_not_switched(self):
        self.flow.receive(REQUEST, request(job="registration"))
        stop = event(CANCEL, dict(tenantId="001", jobId="registration", requestedAt="2026-12-28T13:59:54+09:00"))
        self.flow.receive(CANCEL, stop)
        self.flow.cancellation(stop["eventId"], "2026-12-28T13:59:55+09:00")
        sample = gateway_sample(verify_round=None, verification_type="NEVER_DEPLOYED")
        self.prepare(sample)
        self.check(sample)

    def test_unknown_deployment_delivered_after_absence_blocks_execution(self):
        sample = gateway_sample(verify_round=None, verification_type="NEVER_DEPLOYED")
        self.prepare(sample)
        self.flow.receive(REQUEST, request(job="unaccounted"))
        with self.assertRaisesRegex(ValueError, "unreconciled local deployment"):
            self.check(sample)
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_deployment_arriving_in_final_fence_blocks_absence_exception(self):
        sample = gateway_sample(verify_round=None, verification_type="NEVER_DEPLOYED")
        self.prepare(sample)

        def lease():
            if checks.call_count == 3:
                self.flow.receive(REQUEST, request(job="late"))
            return fence(self.flow)

        checks = Mock(side_effect=lease)
        with self.assertRaisesRegex(ValueError, "unreconciled local deployment"):
            self.check(sample, lease=checks)
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_late_access_reason_after_local_revocation_requires_independent_linkage(self):
        sample = gateway_sample()
        self.prepare(sample)
        changed = deepcopy(sample)
        changed[0]["gatewayResults"][0]["centralDetailStatus"] = 404
        with self.assertRaisesRegex(ValueError, "proof changed"):
            self.check(changed)
        self.revoke(sample)
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        with self.assertRaisesRegex(ValueError, "unresolved history access"):
            self.complete(gateway_sample("unchanged", verified_at=NEXT))
        self.assertIsNone(self.flow.state["active"])

    def test_partial_resources_override_a_cancelled_job(self):
        sample = gateway_sample(verify_round=None, verification_type="NEVER_DEPLOYED")
        receipt = sample[2]["gatewayReviews"][sample[0]["evidenceId"]]
        receipt["comparison"]["deployment"]["inventory"]["schema"].append("partial")
        with self.assertRaises(ValueError):
            self.complete(sample)
        self.assertIsNone(self.flow.state["active"])

    def test_event_idempotence_and_late_completion_cannot_reverse_tombstone(self):
        sample = gateway_sample()
        finished = event(VERIFIED, sample[0])
        steps = prerequisites("001", sample[0])
        self.assertEqual(self.flow.completion(finished, sample, steps), "verified")
        self.assertEqual(self.flow.completion(finished, sample, steps), "duplicate")
        self.assertEqual(self.complete(sample), "duplicate")
        msg = self.revoke(sample, "CONFIG_CHANGED")
        self.flow.invalidate(msg)
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        self.assertEqual(self.flow.completion(finished, sample, steps), "invalidated-before-completion")
        self.assertIsNone(self.flow.state["active"])

    def test_revocation_first_survives_restart_and_event_id_collision(self):
        sample = gateway_sample()
        msg = self.revoke(sample, "ROLLBACK")
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        self.assertEqual(self.complete(sample), "invalidated-before-completion")
        with self.assertRaisesRegex(ValueError, "collision"):
            self.flow.completion(event(VERIFIED, sample[0], msg["eventId"]), sample, [])
        self.assertIsNone(self.flow.state["active"])

    def test_missing_current_linkage_or_expired_observation_holds_before_get(self):
        sample = gateway_sample()
        self.prepare(sample)
        for field in ("historyRef", "independentlyRechecked", "observationId", "checkedAt",
                      "hasLinkedRides", "hasViewableRides"):
            lock = fence(self.flow)
            del lock["currentBasis"][field]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "fence"):
                self.check(sample, lease=lambda: lock)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.check(sample, "2026-12-28T14:05:00+09:00")
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_currently_expired_at_final_fence_holds_without_automatic_reversal(self):
        sample = gateway_sample()
        key = self.prepare(sample)
        expired = fence(self.flow)
        expired["currentBasis"]["hasViewableRides"] = False
        with self.assertRaisesRegex(ValueError, "citizen access changed"):
            self.check(sample, lease=Mock(side_effect=[fence(self.flow), fence(self.flow), expired]))
        self.assertIsNone(self.flow.state["active"])
        self.assertIsNone(self.flow.state["invalid"][key])
        self.assertEqual(self.flow.state["accessChanges"][key], {})
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_unexpected_not_found_during_last_check_immediately_blocks_and_never_reclassifies(self):
        sample = gateway_sample()
        key = self.prepare(sample)
        checks = Mock(side_effect=[fence(self.flow), {"historyAccessChanged": True}])
        with self.assertRaisesRegex(ValueError, "citizen access changed"):
            self.check(sample, lease=checks)
        self.assertIsNone(self.flow.state["active"])
        self.assertIsNone(self.flow.state["invalid"][key])
        with self.assertRaises(ValueError):
            self.check(sample, NEXT)
        with self.assertRaises(ValueError):
            self.revoke(sample, "ROLLBACK")
        self.revoke(sample)
        for kind in ("WITH_HISTORY", "WITHDRAWN_ONLY", "ZERO_HISTORY"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.complete(gateway_sample("unproven", verified_at=NEXT, verification_type=kind))
        self.assertEqual(self.flow.state["jobs"]["A"]["phase"], "waiting")

    def test_other_citizen_same_round_new_probes_old_notice_and_fresh_get(self):
        sample = gateway_sample()
        key = self.prepare(sample)
        self.flow.access_changed(key, NOW)
        old = self.revoke(sample)
        ref = fingerprint("another synthetic history")
        current = dict(scope(sample[0]), finding="OTHER_LINKED", checkedAt=NEXT, replacementHistory=ref,
                       independentlyConfirmed=True, hasLinkedRides=True, hasViewableRides=True,
                       differentCitizen=True, queryable=True, existingSwitchValid=True)
        for field in ("independentlyConfirmed", "differentCitizen", "queryable", "existingSwitchValid"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.flow.record_access(key, {**current, field: False})
        self.flow.record_access(key, current)
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        with self.assertRaises(ValueError):
            self.complete(gateway_sample("same-citizen", verified_at=LATER))
        with self.assertRaises(ValueError):
            self.complete(gateway_sample("changed", verified_at=LATER, history_ref=ref,
                                         times=(moment(0), NOW, NEXT)))
        early = gateway_sample("early", verified_at=NOW, history_ref=ref, rollout=sample[1:4])
        early[0]["verifiedAt"] = early[4]["confirmedAt"] = LATER
        attest(*early)
        with self.assertRaisesRegex(ValueError, "predates"):
            self.complete(early)
        renewed = gateway_sample("replacement", verified_at=LATER, history_ref=ref, rollout=sample[1:4])
        self.assertEqual(self.complete(renewed), "verified")
        self.flow.invalidate(old)
        self.assertEqual(self.complete(sample), "invalidated-before-completion")
        self.assertEqual(self.flow.state["active"], "replacement")
        with self.assertRaises(ValueError):
            self.flow.reapprove("A", reapproval(sample[0], LATER))
        with self.assertRaises(ValueError):
            self.check(renewed, moment(4))
        self.flow.reapprove("A", reapproval(renewed[0], moment(4)))
        with self.assertRaises(ValueError):
            self.check(renewed, moment(5), response=sample[0])
        self.check(renewed, moment(6))
        self.assertEqual(self.flow.state["teardowns"], ["A"])

    def test_final_withdrawal_restore_both_before_reversal_then_new_round_reblock_and_reapprove(self):
        sample = gateway_sample()
        key = self.prepare(sample)
        self.revoke(sample)
        ids = scope(sample[0])
        decision = dict(ids, finding="ALL_WITHDRAWN", checkedAt=NEXT, independentlyConfirmed=True,
                        hasLinkedRides=False, hasViewableRides=False)
        with self.assertRaises(ValueError):
            self.flow.record_access(key, dict(decision, hasLinkedRides=True))
        self.flow.record_access(key, decision)
        reversal = dict(ids, invalidatedAt=moment(4), isSwitched=False)
        with self.assertRaises(ValueError):
            self.flow.record_round_invalidation(key, reversal)
        files, auth = deepcopy(sample[1:3])
        auth["routeApprovals"]["001"]["allWithdrawn"] = dict(
            tenantId="001", endAppliedNo=5, verifyRound=1, independentlyConfirmed=True,
            hasLinkedRides=False, hasViewableRides=False)
        grant_route(self.flow, auth, "ACTIVE")
        active = move(files, auth, "route:001", "ACTIVE")
        for field, value in (("tenantDataMixed", True), ("processed", False),
                             ("requestId", active[2]["smoke"]["gateway-1"]["history"][1]["requestId"])):
            invalid = deepcopy(active)
            invalid[2]["smoke"]["gateway-2"]["history"][1][field] = value
            invalid[1]["observations"][invalid[2]["infra"]] = fingerprint(invalid[2])
            with self.subTest(other=field), self.assertRaises(ValueError):
                self.flow.regional_recovery(key, invalid, dict(ids, rollout=fingerprint(invalid[2]), checkedAt=LATER))
        for name in ("gateway-1", "gateway-2"):
            missing = deepcopy(active)
            row = next(row for row in missing[2]["smoke"][name]["history"]
                       if row["route"] == "RT-GWY-06" and row["tenantId"] == "001")
            row["processed"] = False
            missing[1]["observations"][missing[2]["infra"]] = fingerprint(missing[2])
            with self.assertRaises(ValueError):
                self.flow.regional_recovery(key, missing, dict(ids, rollout=fingerprint(missing[2]), checkedAt=LATER))
        self.flow.regional_recovery(key, active, dict(ids, rollout=fingerprint(active[2]), checkedAt=LATER))
        with self.assertRaises(ValueError):
            self.flow.record_round_invalidation(key, dict(reversal, isSwitched=True))
        self.flow.record_round_invalidation(key, reversal)
        self.flow = Lifecycle.restart(*self.flow.checkpoint())
        times = (moment(5), moment(6), moment(7))
        for revision in (1, 2):
            with self.assertRaises(ValueError):
                self.complete(gateway_sample("old-pair", revision, verified_at=moment(8),
                                             verification_type="WITHDRAWN_ONLY", times=times))
        separate = gateway_sample("separate", 2, verified_at=moment(8),
                                  verification_type="WITHDRAWN_ONLY", times=times)
        unrelated = move(*separate[1:3], GATEWAY, options(GATEWAY)[1])
        with self.assertRaisesRegex(ValueError, "recovery history"):
            self.complete(gateway_sample("unrelated", 2, verified_at=moment(8), times=times,
                                         verification_type="WITHDRAWN_ONLY", rollout=unrelated))
        active[1]["routeApprovals"]["001"] = route_approval("001", "WITHDRAWN_ONLY", 2, times=times)
        grant_route(self.flow, active[1], "BLOCKED")
        blocked = move(*active[:2], "route:001", "BLOCKED")
        renewed = gateway_sample("reblocked", 2, verified_at=moment(8), verification_type="WITHDRAWN_ONLY",
                                 rollout=blocked, times=times)
        self.complete(renewed)
        self.flow.reapprove("A", reapproval(renewed[0], moment(9)))
        self.check(renewed, moment(10))
