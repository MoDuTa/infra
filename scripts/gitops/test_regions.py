"""Approved tenants and observed namespaces must come from independent sources."""
import json
import unittest

import regions as r
from manifests import schemas, validate_documents


def observed(name, scope=None):
    labels = {r.NAME: name}
    if scope:
        labels[r.SCOPE] = scope
    return dict(metadata=dict(name=name, labels=labels), status=dict(phase="Active"))


class Inventory(unittest.TestCase):
    def setUp(self):
        self.rows = [observed("region-001", "region"), observed("region-002", "region"), observed("central")]
        self.data = dict(apiVersion="v1", kind="NamespaceList", metadata={"resourceVersion": "10"}, items=self.rows)

    def test_bootstrap_without_collector(self):
        docs = r.candidates()
        validate_documents(docs, schemas())
        self.assertEqual([d["metadata"] for d in docs],
                         [dict(name=n, labels={r.SCOPE: "region"}) for n in ("region-001", "region-002")])
        r.check_inventory(self.data)

    def test_conflicting_approvals(self):
        for pair in [("seoul", "003"), ("example", "001"), ("central", "003"),
                     ("example", "000"), ("example", "03"), ("example", 3)]:
            with self.subTest(pair), self.assertRaises(ValueError):
                r.approvals([("seoul", "001"), pair])

    def test_removed_or_missing(self):
        self.rows.pop(0)
        with self.assertRaises(ValueError):
            r.check_inventory(self.data)
        r.check_inventory(self.data, {"daejeon": "002"})

    def test_missing_or_wrong_label(self):
        for scope in (None, "central", "Region"):
            self.rows[0] = observed("region-001", scope)
            with self.assertRaises(ValueError):
                r.check_inventory(self.data)

    def test_mislabelled_non_region(self):
        for name in ("central", "monitoring", "ai", "default", "region-003"):
            self.rows[2] = observed(name, "region")
            with self.subTest(name), self.assertRaises(ValueError):
                r.check_inventory(self.data)

    def test_extension_needs_independent_approval(self):
        self.rows.append(observed("region-003", "region"))
        with self.assertRaises(ValueError):
            r.check_inventory(self.data)
        r.check_inventory(self.data, dict(r.TENANTS, example="003"))

    def test_identity_conflict(self):
        with self.assertRaises(ValueError):
            r.check_inventory(dict(self.data, items=self.rows * 2))
        self.rows[0]["metadata"]["labels"][r.NAME] = "region-002"
        with self.assertRaises(ValueError):
            r.check_inventory(self.data)
        with self.assertRaises(ValueError):
            json.loads('{"label":"region","label":"other"}', object_pairs_hook=r.unique)

    def test_recovery_requires_active_namespace(self):
        self.rows[0]["metadata"]["deletionTimestamp"] = "pending"
        with self.assertRaises(ValueError):
            r.check_inventory(self.data)
        self.rows[0] = observed("region-001", "region")
        self.rows[0]["status"]["phase"] = "Terminating"
        with self.assertRaises(ValueError):
            r.check_inventory(self.data)

    def test_reject_partial_inventory_or_rendered_list(self):
        for metadata in ({}, {"resourceVersion": "1", "continue": "next"},
                         {"resourceVersion": "1", "remainingItemCount": 1}):
            with self.assertRaises(ValueError):
                r.check_inventory(dict(self.data, metadata=metadata))
        with self.assertRaises(ValueError):
            r.check_inventory(dict(self.data, kind="List"))
