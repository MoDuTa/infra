"""Per-run Gateway results, independent approvals and immutable archival rehearsals."""

from copy import deepcopy
import unittest
from unittest.mock import Mock

from policy import canonical, fingerprint, parse
from tenant_evidence import archive_invalidation, archive_review, object_key, read_record
from tenant_lifecycle import REQUEST, Lifecycle, prerequisites
from test_tenant_checks import attest, gateway_sample
from test_tenant_lifecycle import NEXT, fence, invalidation, request


class GatewayDelivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = gateway_sample()
        cls.evidence = cls.original[0]["evidenceId"]
        cls.run_id = cls.original[2]["gatewayReviews"][cls.evidence]["executionId"]
        cls.text = cls.original[2]["gatewayJobResults"][cls.run_id]
        cls.steps = prerequisites("001", cls.original[0])

    def setUp(self):
        self.flow = Lifecycle("001")
        self.sample = deepcopy(self.original)
        self.receipt = self.sample[2]["gatewayReviews"][self.evidence]
        self.results = self.sample[2]["gatewayJobResults"]

    def reject(self):
        with self.assertRaises(ValueError):
            self.flow.verify(self.sample, self.steps)
        self.assertIsNone(self.flow.state["active"])
        self.assertFalse(self.flow.state["evidence"])

    def replace(self, result):
        # Even a matching digest cannot make another run's evidence a valid original.
        self.results[self.run_id] = canonical(result)
        self.receipt["resultPin"] = fingerprint([self.run_id, result, self.sample[-1]])

    def test_two_direct_targets_and_four_requests_before_teardown_job(self):
        result = parse(self.text)
        self.assertEqual(set(result), {"tenantId", "endAppliedNo", "verifyRound", "evidenceId",
                                       "executionId", "pods", "verificationType", "observationId",
                                       "deploymentEvidenceId"})
        self.assertEqual(len({p["podUid"] for p in result["pods"]}), 2)
        probes = [p[side] for p in result["pods"] for side in ("regional", "central")]
        self.assertEqual(len({p["requestId"] for p in probes}), 4)
        self.assertEqual(len({p["historyRef"] for p in probes}), 1)
        probes.extend(p["other"] for p in result["pods"])
        self.assertEqual(len({p["requestId"] for p in probes}), 6)
        self.flow.verify(self.sample, self.steps)
        proof = self.flow.state["evidence"][self.evidence]
        self.assertEqual(proof["executionId"], self.run_id)
        self.assertEqual(proof["payload"]["verifiedAt"], self.sample[-1]["confirmedAt"])
        self.assertEqual(set(proof["payload"]), {"tenantId", "endAppliedNo", "verifyRound",
                                                 "evidenceId", "gatewayResults", "verifiedAt",
                                                 "verificationType", "observationId", "deploymentEvidenceId"})
        self.assertFalse(self.flow.state["jobs"])

    def test_output_without_successful_job_and_independent_approval_is_rejected(self):
        for key in ("resultPin", "approval", "executionId", "traces", "namespace", "serviceAccount", "exitCode"):
            value = self.receipt.pop(key)
            with self.subTest(missing=key):
                self.reject()
            self.receipt[key] = value
        for change in (dict(exitCode=1), dict(exitCode=False), dict(serviceAccount="infra-deployer"),
                       dict(namespace="central"), dict(resultPin="0" * 64)):
            self.sample[2]["gatewayReviews"][self.evidence] = dict(self.receipt, **change)
            with self.subTest(change=change):
                self.reject()

    def test_all_four_requests_require_independent_citizen_authentication(self):
        check = self.receipt.pop("accessCheck")
        self.reject()
        for change in (dict(role="INFRA"), dict(authenticated=False), dict(authenticated=1),
                       dict(sameCitizen=False), dict(requestIds=check["requestIds"][:-1]),
                       dict(requestIds=["other"] * 6)):
            self.receipt["accessCheck"] = dict(check, **change)
            with self.subTest(change=change):
                self.reject()
        self.assertNotIn("accessCheck", parse(self.text))

    def test_one_valid_ordinary_session_for_both_pods(self):
        original = self.receipt["accessCheck"]
        for change in (dict(ordinarySession=False), dict(approvedLogin=False), dict(validThroughout=False),
                       dict(oneSession=False), dict(oneSession=1), dict(loginPerPod=True),
                       dict(executionId="f" * 64)):
            self.receipt["accessCheck"] = dict(original, **change)
            with self.subTest(fields=list(change)):
                self.reject()

    def test_only_citizen_access_token_may_reach_verifier(self):
        check = self.receipt["accessCheck"]
        del check["credentials"]
        self.reject()
        for kinds in ([], ["Refresh Token"], ["MODUTA_INTERNAL_TOKEN"], ["Access Token", "Password"],
                      ["Access Token", "Refresh Token"], ["Access Token", "X-Internal-Token"]):
            check["credentials"] = kinds
            self.reject()

    def test_unauthorized_probe_never_proves_regional_shutdown_or_central_handover(self):
        for side in ("regional", "central"):
            for status in (401, 403):
                self.sample = deepcopy(self.original)
                receipt = self.sample[2]["gatewayReviews"][self.evidence]
                next(iter(receipt["traces"].values()))[side]["status"] = status
                attest(*self.sample)
                with self.subTest(side=side, status=status):
                    self.reject()

    def test_four_matching_traces_must_use_the_prepared_history(self):
        for trace in self.receipt["traces"].values():
            for side in ("regional", "central"):
                trace[side]["historyRef"] = fingerprint(["simulation", "another-history"])
        attest(*self.sample)
        self.reject()

    def test_missing_truncated_duplicate_key_or_tampered_result(self):
        self.results.clear()
        self.reject()
        for text in (None, self.text[:-1], "[]", '{"tenantId":"001",' + self.text[1:],
                     self.text.replace('"status":410', '"status":200')):
            self.results[self.run_id] = text
            self.reject()

    def test_other_execution_and_wrong_scope_rejected_even_with_new_pin(self):
        self.results["another-run"] = self.text
        self.reject()
        del self.results["another-run"]
        for change in (dict(tenantId="002"), dict(executionId="f" * 64), dict(endAppliedNo=6),
                       dict(verifyRound=True), dict(evidenceId="another"), dict(jobId="A")):
            self.replace(dict(parse(self.text), **change))
            with self.subTest(change=change):
                self.reject()

    def test_distinct_pods_and_current_versions_are_mandatory(self):
        for change in ("missing", "duplicate", "podUid", "configVersion", "otherTenantsPassed"):
            result = parse(self.text)
            pods = result["pods"]
            if change == "missing":
                pods.pop()
            elif change == "duplicate":
                pods[1] = pods[0]
            else:
                pods[1][change] = False if change == "otherTenantsPassed" else "other"
            self.replace(result)
            with self.subTest(change=change):
                self.reject()

    def test_job_results_must_match_independent_traces(self):
        for side, change in (("regional", dict(forwards=["unexpected"])), ("regional", dict(status=200)),
                             ("central", dict(status=410)), ("central", dict(servedBy=None)),
                             ("central", dict(forwarded=False)), ("regional", dict(checkedAt=NEXT)),
                             ("central", dict(requestId="different")), ("central", dict(historyRef="1" * 64))):
            result = parse(self.text)
            result["pods"][0][side].update(change)
            self.replace(result)
            with self.subTest(side=side, change=change):
                self.reject()

    def test_no_credentials_personal_details_or_body_fields_in_result(self):
        for field in ("token", "headers", "userId", "body", "reviewer", "sessionId", "accessCheck",
                      "password", "refreshToken", "accessToken"):
            result = parse(self.text)
            result["pods"][1]["central"][field] = "excluded"
            self.replace(result)
            with self.subTest(field=field):
                self.reject()

    def test_old_result_and_reused_execution_rejected_after_restart(self):
        self.flow.verify(self.sample, self.steps)
        revoked = invalidation(self.sample[0])
        self.flow.invalidate(revoked)
        self.flow.confirm_invalidation(revoked, delivered=True)
        flow = Lifecycle.restart(*self.flow.checkpoint())
        new = gateway_sample("replacement", verify_round=2, verified_at=NEXT)
        steps = prerequisites("001", new[0])
        run = new[2]["gatewayReviews"]["replacement"]["executionId"]
        new[2]["gatewayJobResults"][run] = self.text
        with self.assertRaises(ValueError):
            flow.verify(new, steps)
        new[2]["gatewayReviews"]["replacement"]["executionId"] = self.run_id
        attest(*new)
        with self.assertRaisesRegex(ValueError, "execution already used"):
            flow.verify(new, steps)
        self.assertIsNone(flow.state["active"])
        new[2]["gatewayReviews"]["replacement"]["executionId"] = run
        attest(*new)
        flow.verify(new, steps)
        self.assertEqual(flow.state["active"], "replacement")

    def test_missing_original_or_unavailable_rollout_blocks_removal(self):
        self.flow.verify(self.sample, self.steps)
        self.flow.receive(REQUEST, request("TEARDOWN"))
        for key in ("gatewayJobResults", "gatewayReviews", "observations"):
            proof = deepcopy(self.sample)
            proof[2][key].clear()
            flow = Lifecycle.restart(*self.flow.checkpoint())
            fetch = Mock()
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "gateway proof changed"):
                flow.teardown("A", self.evidence, fetch, NEXT, lambda: proof, lambda: fence(flow, NEXT))
            fetch.assert_not_called()
            self.assertIsNone(flow.state["active"])
            self.assertEqual(flow.state["jobs"]["A"]["phase"], "waiting")


class EvidenceArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = gateway_sample()
        cls.sample[2]["unrelated"] = {"headers": "not-for-preservation"}
        cls.evidence = cls.sample[0]["evidenceId"]
        cls.key = object_key("001", cls.evidence)
        flow = Lifecycle("001")
        flow.verify(cls.sample, prerequisites("001", cls.sample[0]))
        cls.checkpoint = flow.checkpoint()

    def setUp(self):
        self.flow = Lifecycle.restart(*self.checkpoint)
        self.objects = {}

    def test_only_reviewed_projection_is_archived(self):
        pin = archive_review(self.objects, self.flow, self.sample)
        self.assertEqual(list(self.objects), [f"demo/teardown/001/{self.evidence}/verified.json"])
        self.assertNotIn("not-for-preservation", self.objects[self.key])
        doc = read_record(self.objects, "001", self.evidence, pin)
        self.assertEqual(set(doc), {"version", "verification", "review", "requests", "revision",
                                    "replicaSetUid", "executionId", "resultPin"})
        receipt = self.sample[2]["gatewayReviews"][self.evidence]
        self.assertEqual(doc["executionId"], receipt["executionId"])
        self.assertEqual(doc["resultPin"], receipt["resultPin"])
        for key in ("accessCheck", "credentials", "sessionId", "Access Token", "CITIZEN"):
            for text in (self.objects[self.key], self.checkpoint[0],
                         self.sample[2]["gatewayJobResults"][receipt["executionId"]]):
                self.assertNotIn(key, text)
        self.assertEqual(doc["review"], self.sample[-1])
        self.assertEqual(doc["verification"], self.sample[0])
        self.assertEqual(doc["requests"], self.sample[2]["gatewayReviews"][self.evidence]["traces"])
        doc["requests"].clear()
        self.assertEqual(len(read_record(self.objects, "001", self.evidence, pin)["requests"]), 2)

    def test_untrusted_inputs_cannot_enter_archive(self):
        with self.assertRaises(ValueError):
            archive_review(self.objects, Lifecycle("002"), self.sample)
        for field in ("headers", "password", "userId"):
            sample = deepcopy(self.sample)
            trace = next(iter(sample[2]["gatewayReviews"][self.evidence]["traces"].values()))
            trace["central"][field] = "exclude"
            attest(*sample)
            other = Lifecycle("001")
            with self.subTest(field=field), self.assertRaises(ValueError):
                other.verify(sample, prerequisites("001", sample[0]))
            with self.assertRaises(ValueError):
                archive_review(self.objects, other, sample)
        self.assertFalse(self.objects)

    def test_scope_and_content_match_independent_pin(self):
        pin = archive_review(self.objects, self.flow, self.sample)
        for tenant, evidence in (("002", self.evidence), ("001", "other")):
            self.objects[object_key(tenant, evidence)] = self.objects[self.key]
            with self.assertRaises(ValueError):
                read_record(self.objects, tenant, evidence, pin)
        self.objects[self.key] = self.objects[self.key].replace("simulation-operator", "someone-else")
        with self.assertRaises(ValueError):
            read_record(self.objects, "001", self.evidence, pin)
        del self.objects[self.key]
        with self.assertRaises(ValueError):
            read_record(self.objects, "001", self.evidence, pin)

    def test_invalid_path_components_are_not_normalized(self):
        for tenant, evidence in (("1", "id"), ("../002", "id"), ("001", "../002"), ("001", "%2F"),
                                 ("001", "a/b"), ("001", ""), ("001", "bad\n")):
            with self.subTest(tenant=tenant, evidence=evidence), self.assertRaises(ValueError):
                object_key(tenant, evidence)

    def test_invalidation_and_new_review_leave_original_intact(self):
        pin = archive_review(self.objects, self.flow, self.sample)
        with self.assertRaises(ValueError):
            archive_review(self.objects, self.flow, self.sample)
        with self.assertRaises(ValueError):
            archive_invalidation(self.objects, self.flow, self.evidence, pin)
        self.flow.invalidate(invalidation(self.sample[0]))
        revoked = archive_invalidation(self.objects, self.flow, self.evidence, pin)
        with self.assertRaises(ValueError):
            archive_invalidation(self.objects, self.flow, self.evidence, pin)
        self.assertEqual(read_record(self.objects, "001", self.evidence, revoked, invalidated=True)["reviewPin"], pin)
        with self.assertRaises(ValueError):
            self.flow.verify(self.sample, prerequisites("001", self.sample[0]))
        replacement = gateway_sample("replacement", verify_round=2, verified_at=NEXT)
        self.flow.verify(replacement, prerequisites("001", replacement[0]))
        new_pin = archive_review(self.objects, self.flow, replacement)
        self.assertNotEqual(new_pin, pin)
        self.assertEqual(len(self.objects), 3)
        self.assertEqual(read_record(self.objects, "001", self.evidence, pin)["verification"], self.sample[0])

    def test_no_mixed_revisions_or_fabricated_reasons(self):
        pin = archive_review(self.objects, self.flow, self.sample)
        early = Lifecycle("001")
        early.invalidate(invalidation(self.sample[0]))
        with self.assertRaises(ValueError):
            archive_invalidation(self.objects, early, self.evidence, pin)
        self.flow.invalidate(invalidation(self.sample[0]))
        legacy = parse(self.objects[self.key])
        del legacy["executionId"]
        text = canonical(legacy)
        with self.assertRaises(ValueError):
            archive_invalidation({self.key: text}, self.flow, self.evidence, fingerprint([self.key, text]))
        entry = self.flow.state["evidence"][self.evidence]
        run = entry["executionId"]
        entry["executionId"] = fingerprint(["another-run"])
        with self.assertRaises(ValueError):
            archive_invalidation(self.objects, self.flow, self.evidence, pin)
        entry["executionId"] = run
        payload = self.flow.state["invalid"][self.evidence]
        for changes in (dict(verifyRound=2), dict(endAppliedNo=6), dict(tenantId="002"),
                        dict(evidenceId="other"), dict(invalidatedAt="2026-12-28T13:59:59+09:00"), None):
            self.flow.state["invalid"][self.evidence] = dict(payload, **changes) if changes else None
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                archive_invalidation(self.objects, self.flow, self.evidence, pin)
        self.assertEqual(list(self.objects), [self.key])
