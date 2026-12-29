"""A waiting teardown grants no general deployment rights."""

from copy import deepcopy
import unittest

from policy import fingerprint
import test_sequences
from rehearsal import options, route_approval, state
from tenant_access import scope
from tenant_lifecycle import Lifecycle
from test_operations import move
from test_tenant_checks import gateway_sample
from test_tenant_lifecycle import NEXT, LATER, reapproval
from test_tenant_revalidation import HoldFixture, grant_route, moment
from waiting import bind_waiting


class Waiting(HoldFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        sample = gateway_sample()
        self.files, self.auth = sample[1:3]
        self.key = self.prepare(sample)
        self.revoke(sample)
        self.flow.record_access(self.key, dict(scope(sample[0]), jobId="A", finding="ALL_WITHDRAWN",
                                               checkedAt=NEXT, independentlyConfirmed=True,
                                               hasLinkedRides=False, hasViewableRides=False))
        self.auth["routeApprovals"]["001"]["allWithdrawn"] = dict(
            tenantId="001", endAppliedNo=5, verifyRound=1, independentlyConfirmed=True,
            hasLinkedRides=False, hasViewableRides=False)
        grant_route(self.flow, self.auth, "ACTIVE")

    def reject(self, auth, key="route:001", value="ACTIVE"):
        with self.assertRaises(ValueError):
            move(self.files, auth, key, value)

    def test_waiting_approval_never_opens_another_route_or_image(self):
        self.reject(self.auth, "route:002", "BLOCKED")
        for key in ["image:seoul/station", "image:central/gateway"]:
            self.reject(self.auth, key, options(key)[1])

    def test_current_waiting_grant_is_mandatory(self):
        for patch in (dict(phase="RUNNING"), dict(state="RETIRED"), dict(jobId="B", currentJobId="B"),
                      dict(teardowns=[]), dict(teardowns=["A", "B"]), dict(inFlight=["A"]), dict(epoch=-1)):
            a = deepcopy(self.auth)
            a["lifecycle"]["001"].update(patch)
            with self.subTest(patch=patch):
                self.reject(a)

    def test_stale_wrong_or_revoked_grant(self):
        for field, value in [("tenantId", "002"), ("jobId", "B"), ("endAppliedNo", 6),
                             ("verifyRound", 3), ("evidenceId", "other"), ("target", "BLOCKED"),
                             ("epoch", 0), ("decision", "old")]:
            a = deepcopy(self.auth)
            a["waitingApprovals"]["001"]["pin"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                bind_waiting(self.flow, a, "A", "ACTIVE")
        for patch in [dict(approved=False), dict(expires=0)]:
            a = deepcopy(self.auth)
            grant = a["waitingApprovals"]["001"]
            grant.update(patch)
            a["lifecycle"]["001"]["waitingRecovery"] = fingerprint(grant)
            self.reject(a)
        self.auth["waitingApprovals"].clear()
        self.reject(self.auth)

    def test_lifecycle_hold_rechecked_before_grant(self):
        for patch in [dict(phase="running"), dict(needsReapproval=False), dict(superseded=True)]:
            flow = deepcopy(self.flow)
            flow.state["jobs"]["A"].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                grant_route(flow, self.auth, "ACTIVE")
        self.flow.state["notices"][self.key]["confirmed"] = False
        with self.assertRaises(ValueError):
            grant_route(self.flow, self.auth, "ACTIVE")

    def test_prior_permission_cannot_authorize_reblock_or_survive_restart(self):
        restarted = Lifecycle.restart(*self.flow.checkpoint())
        with self.assertRaises(ValueError):
            bind_waiting(restarted, self.auth, "A", "ACTIVE")
        files, auth, _ = move(self.files, self.auth, "route:001", "ACTIVE")
        with self.assertRaises(ValueError):
            move(files, auth, "route:001", "BLOCKED")
        with self.assertRaises(ValueError):
            grant_route(self.flow, auth, "BLOCKED")

    def test_separate_review_commits_require_fresh_waiting_grants(self):
        git = test_sequences.Sequences()
        self.addCleanup(git.doCleanups)
        git.setUp()
        files, auth, _ = state("route:001")
        git.bind_head(files, auth)
        blocked = git.deploy(files, auth, "route:001", "BLOCKED")
        git.verified(*blocked)
        self.flow = Lifecycle("001")
        sample = gateway_sample(rollout=blocked)
        key = self.prepare(sample)
        self.revoke(sample)
        ids = scope(sample[0])
        self.flow.record_access(key, dict(ids, jobId="A", finding="ALL_WITHDRAWN", checkedAt=NEXT,
                                          independentlyConfirmed=True, hasLinkedRides=False, hasViewableRides=False))
        files, auth = sample[1:3]
        auth["routeApprovals"]["001"]["allWithdrawn"] = dict(
            tenantId="001", endAppliedNo=5, verifyRound=1, independentlyConfirmed=True,
            hasLinkedRides=False, hasViewableRides=False)

        def deploy(files, auth, target):
            grant_route(self.flow, auth, target)

            def renew(baseline, current):
                with self.assertRaises(ValueError):
                    move(baseline, current, "route:001", target)
                altered = dict(baseline, unexpected="runtime change")
                with self.assertRaisesRegex(ValueError, "isolated route approval"):
                    grant_route(self.flow, dict(current, tree=fingerprint(altered)), target, altered)
                grant_route(self.flow, current, target, baseline)

            result = git.deploy(files, auth, "route:001", target, renew_waiting=renew)
            git.verified(*result)
            return result

        active = deploy(files, auth, "ACTIVE")
        self.flow.regional_recovery(key, active, dict(ids, rollout=fingerprint(active[2]), checkedAt=LATER))
        self.flow.record_round_invalidation(key, dict(ids, invalidatedAt=moment(4), isSwitched=False))
        times = (moment(5), moment(6), moment(7))
        active[1]["routeApprovals"]["001"] = route_approval("001", "WITHDRAWN_ONLY", 2, times=times)
        reblocked = deploy(*active[:2], "BLOCKED")
        renewed = gateway_sample("after-review", 2, verified_at=moment(8), verification_type="WITHDRAWN_ONLY",
                                 rollout=reblocked, times=times)
        self.assertEqual(self.complete(renewed), "verified")
        self.flow.reapprove("A", reapproval(renewed[0], moment(9)))
        self.check(renewed, moment(10))
