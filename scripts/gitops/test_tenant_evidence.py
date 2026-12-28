"""Proposed archival format exercised against an independently verified Gateway rehearsal."""

from copy import deepcopy
import unittest

from tenant_evidence import archive_invalidation, archive_review, object_key, read_record
from tenant_lifecycle import Lifecycle, prerequisites
from test_tenant_checks import attest, gateway_sample
from test_tenant_lifecycle import NEXT, invalidation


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
        self.assertEqual(set(doc), {"version", "verification", "review", "requests", "revision", "replicaSetUid"})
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
        payload = self.flow.state["invalid"][self.evidence]
        for changes in (dict(verifyRound=2), dict(endAppliedNo=6), dict(tenantId="002"),
                        dict(evidenceId="other"), dict(invalidatedAt="2026-12-28T13:59:59+09:00"), None):
            self.flow.state["invalid"][self.evidence] = dict(payload, **changes) if changes else None
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                archive_invalidation(self.objects, self.flow, self.evidence, pin)
        self.assertEqual(list(self.objects), [self.key])
