"""A change becomes eligible for review only after all independent checks."""

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import AI, RELEASES, ROUTES, TENANTS
from cli import preview, publish_preview
from compare import compare
from manifests import changed, decode, desired, render
from policy import REVIEW, approved, encode, fingerprint, receipt
from rehearsal import RENTAL, advance, state
from release import judge, propose, replay

UNIT = RENTAL.split(":")[1]


class Admission(unittest.TestCase):
    def setUp(self):
        self.f, self.a, self.r = state()
        self.v = self.r["next"]

    def prepare(self):
        return propose(self.f, self.f, self.a, self.r, True)

    def test_initial_deployment(self):
        self.f, self.a, self.r = state(initial=True)
        self.assertEqual(self.f, desired({}))
        self.assertEqual(self.a["history"], {})
        plan, patch, files = self.prepare()
        self.assertEqual(replay(self.f, self.f, self.a, plan, patch, True), files)
        auth, data = advance(self.a, plan, files, False)
        self.assertEqual(set(data["smoke"]), {"seoul"})
        self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
        self.assertEqual(plan["units"], [UNIT])
        self.assertEqual(plan["peak"], 277)
        self.assertEqual(len(render(files, True)[UNIT]), 3)
        self.a["prepared"][UNIT]["registeredDisabled"] = False
        with self.assertRaises(ValueError):
            self.prepare()

    def test_initial_gateway_needs_approved_routes(self):
        f, a, r = state("image:central/gateway", initial=True)
        self.assertEqual(f, desired({}))
        self.assertIsNone(r["current"])
        with self.assertRaisesRegex(ValueError, "destination not ready"):
            propose(f, f, a, r, True)
        from test_operations import move
        from rehearsal import options
        for key in (RENTAL, "image:daejeon/rental-regional"):
            f, a, data = move(f, a, key, options(key)[0])
            self.assertEqual(judge(f, f, a, data, True)[0]["status"], "verified")
        r.update(head=a["head"], lease=fingerprint(a["lifecycle"]))
        plan, _, _ = propose(f, f, a, r, True)
        self.assertIn(ROUTES, plan["files"])
        a["approved"]["route:002"] = a["approved"]["route:001"]
        with self.assertRaises(ValueError):
            propose(f, f, a, r, True)

    def test_reject_invalid_receipt_fields(self):
        for k, v in (("sha", "latest"), ("sha", "0" * 40), ("sha", "a" * 7),
                     ("digest", "sha256:" + "0" * 64), ("digest", "sha256:abc"),
                     ("target", "rental-central"), ("repository", "MoDuTa/admin-web"),
                     ("platform", "linux/arm64"), ("ref", "refs/heads/develop"),
                     ("result", "skipped"), ("protected", False), ("run", True),
                     ("run", 0), ("override", "approved")):
            with self.subTest(k=k, v=v), self.assertRaises(ValueError):
                receipt(UNIT, {**self.v, k: v}, True)

    def test_partial_or_unrelated_batch(self):
        for requested, published in [([], []), (["rental-regional", "station"], ["rental-regional"]),
                                     (["admin-web", "rental-regional"], ["admin-web", "rental-regional"]),
                                     (["rental-regional"] * 2, ["rental-regional"] * 2)]:
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                receipt(UNIT, dict(self.v, requested=requested, published=published), True)

    def test_uri(self):
        uri = self.v["uri"]
        for value in (uri.replace("ap-northeast-2", "us-east-1"), uri + ":latest", uri + "@sha256:bad",
                      uri.replace("demo", "sandbox"), uri.replace("000000000000", "111111111111")):
            with self.subTest(uri=value), self.assertRaises(ValueError):
                receipt(UNIT, dict(self.v, uri=value), True)

    def test_no_caller_supplied_override(self):
        self.r["approved"] = True
        with self.assertRaises(ValueError):
            self.prepare()

    def test_revocation(self):
        self.a["approved"][RENTAL]["values"].remove(fingerprint(self.v))
        with self.assertRaises(ValueError):
            self.prepare()

    def test_wrong_destination_or_key(self):
        for k in ("key", "module", "repository", "destination"):
            a = copy.deepcopy(self.a)
            a["approved"][RENTAL][k] = "wrong"
            with self.subTest(k=k), self.assertRaises(ValueError):
                approved(a, RENTAL, self.v, True)

    def test_account_and_tenant_approval(self):
        for key, val in (("account", "111111111111"), ("region", "us-east-1"), ("tenants", {})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                approved(dict(self.a, **{key: val}), RENTAL, self.v, True)

    def test_collision(self):
        for name in ("image:central/billing", "image:daejeon/rental-regional"):
            a = copy.deepcopy(self.a)
            a["approved"][name]["key"] = ("other" if "daejeon" in name else a["approved"][RENTAL]["key"])
            with self.subTest(name=name), self.assertRaises(ValueError):
                approved(a, RENTAL, self.v, True)

    def test_independent_immutable_availability(self):
        for prop, val in (("available", False), ("immutable", False), ("run", 99), ("sha", "a" * 40),
                          ("uri", "other"), ("digest", "sha256:" + "a" * 64), ("expires", 1)):
            a = copy.deepcopy(self.a)
            a["publications"][fingerprint(self.v)][prop] = val
            with self.subTest(prop=prop), self.assertRaises(ValueError):
                approved(a, RENTAL, self.v, True)

    def test_mixed_develop(self):
        with self.assertRaises(ValueError):
            propose(self.f, {**self.f, "other": "change"}, self.a, self.r, True)

    def test_duplicate_or_stale_request(self):
        p, _, _ = self.prepare()
        self.a["consumed"] = [p["id"]]
        with self.assertRaises(ValueError):
            self.prepare()
        self.r["head"] = "a" * 40
        with self.assertRaises(ValueError):
            self.prepare()

    def test_tampered_patch_or_plan(self):
        plan, patch, _ = self.prepare()
        for meta, diff in [(plan, patch + " "), (dict(plan, units=[]), patch)]:
            with self.subTest(diff=diff[-1]), self.assertRaises(ValueError):
                replay(self.f, self.f, self.a, meta, diff, True)

    def test_stop_before_delayed_request(self):
        for field, value in (("stops", ["A"]), ("currentJobId", "B"), ("teardowns", ["older-job"]),
                             ("state", "RETIRED"), ("inFlight", ["B"]), ("tenantId", "002"),
                             ("revision", "1" * 40)):
            self.a["lifecycle"]["001"][field] = value
            self.r["lease"] = fingerprint(self.a["lifecycle"])
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.prepare()
            self.setUp()

    def test_new_job_cannot_revive_retired_tenant(self):
        gate = self.a["lifecycle"]["001"]
        gate.update(jobId="B", currentJobId="B", stops=["A"])
        self.r["lease"] = fingerprint(self.a["lifecycle"])
        self.prepare()
        gate["teardowns"] = ["A"]
        self.r["lease"] = fingerprint(self.a["lifecycle"])
        with self.assertRaises(ValueError):
            self.prepare()

    def test_stop_between_check_and_write(self):
        plan, patch, _ = self.prepare()
        bundle = preview(plan, patch)

        def delayed():
            self.a["lifecycle"]["001"]["teardowns"] = ["A"]
            replay(self.f, self.f, self.a, plan, patch, True)
            return bundle

        with TemporaryDirectory() as folder:
            dest = Path(folder).resolve() / "change"
            with self.assertRaises(ValueError):
                publish_preview(dest, bundle, delayed)
            self.assertFalse(dest.exists())

    def test_gateway_observes_both_leases(self):
        for tenant in TENANTS.values():
            f, a, r = state("route:001")
            a["lifecycle"][tenant]["stops"] = ["A"]
            r["lease"] = fingerprint(a["lifecycle"])
            with self.assertRaises(ValueError):
                propose(f, f, a, r, True)

    def test_bootstrap_and_exclusion(self):
        for key in ("restrictedBootstrap", "fullSyncOnly", "mainProtected", "accessReviewed",
                    "singleWriter", "serializedThroughMerge"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                propose(self.f, self.f, dict(self.a, **{key: False}), self.r, True)
        self.a["inProgress"] = ["B"]
        with self.assertRaises(ValueError):
            self.prepare()

    def test_prerequisites(self):
        for k, v in (("network", False), ("service", False), ("secretsVerified", False),
                     ("capacity", False), ("serviceAccount", "default"), ("separated", False),
                     ("flywaySecret", "rental-app"), ("pendingJobs", ["failed"]), ("directRDS", False),
                     ("archiveEvidence", False), ("appUser", "root"), ("owner", "root")):
            a = copy.deepcopy(self.a)
            a["prepared"][UNIT][k] = v
            with self.subTest(k=k), self.assertRaises(ValueError):
                propose(self.f, self.f, a, self.r, True)

    def test_connection_limits(self):
        f, a, r = state("base:rental-regional")
        plan, _, _ = propose(f, f, a, r, True)
        self.assertEqual(plan["peak"], 294)
        for k, v in (("management", 17), ("measured", False), ("parallel", 1), ("terminating", 0),
                     ("jobConnections", 0), ("pool", 6), ("surge", 0), ("limit", 301)):
            cap = dict(a["db"], **{k: v})
            with self.subTest(k=k), self.assertRaises(ValueError):
                propose(f, f, dict(a, db=cap), r, True)


class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f, cls.a, cls.r = state()
        cls.p, cls.patch, cls.new = propose(cls.f, cls.f, cls.a, cls.r, True)

    def setUp(self):
        self.auth, self.data = advance(self.a, self.p, self.new, True)
        self.unit = self.data["units"][UNIT]

    def decide(self):
        self.auth["observations"][self.data["infra"]] = fingerprint(self.data)
        return judge(self.new, self.new, self.auth, self.data, True)

    def test_only_seoul(self):
        self.assertEqual(self.p["files"], [RELEASES, "kubernetes/overlays/seoul/rental-regional/kustomization.yaml"])
        self.assertEqual(changed(render(self.f, True), render(self.new, True)), [UNIT])
        self.assertEqual(replay(self.f, self.f, self.a, self.p, self.patch, True), self.new)

    def test_all_scopes_roundtrip(self):
        for key, paths in [("base:rental-regional", ["kubernetes/base/rental-regional/runtime/pods.yaml"]),
                           ("route:001", [ROUTES]), ("image:central/admin-web", None),
                           ("image:central/rental-central", None), ("image:daejeon/report", None),
                           ("model:seoul", [AI]), ("image:ai/average", [AI]), ("image:ai/models", [AI])]:
            with self.subTest(key=key):
                before, auth, req = state(key)
                p, _, after = propose(before, before, auth, req, True)
                if paths:
                    self.assertEqual(p["files"], paths)
                if key.startswith("base:"):
                    self.assertEqual(p["units"], ["daejeon/rental-regional", UNIT])
                self.assertEqual(changed(decode(before, True)[0], decode(after, True)[0]), [key])
                failed, data = advance(auth, p, after, True)
                result, (back, patch, fixed) = judge(after, after, failed, data, True)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(replay(after, after, failed, back, patch, True), fixed)
                self.assertEqual(decode(fixed, True)[0], decode(before, True)[0])
                final, observation = advance(failed, back, fixed, False)
                self.assertEqual(judge(fixed, fixed, final, observation, True, True)[0]["status"], "verified")

    def test_recovery_no_old_job(self):
        result, (p, _, fixed) = self.decide()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(p["approvedHistory"], self.a["head"])
        self.assertEqual(p["next"], self.r["current"])
        self.assertFalse(any(x["kind"] == "Job" for x in render(fixed, True)[UNIT]))
        self.assertEqual(changed(render(self.new, True), render(fixed, True)), [UNIT])

    def test_preapproved_fallback(self):
        _, (back, _, fixed) = self.decide()
        grant = {k: self.a[k] for k in ("issued", "expires", "environment", "account", "region",
                                        "tenants", "approved", "publications", "availableModels")}
        self.assertEqual(self.p["rollbackDelta"], back["delta"])
        grant.update(key=RENTAL, next=self.p["next"], delta=self.p["delta"],
                     rollback=dict(next=back["next"], delta=back["delta"]))
        old, after = [{**f, REVIEW: encode(grant)} for f in (self.new, fixed)]
        self.assertEqual(compare(old, after, old, back["files"], True)["changed"], [UNIT])
        with self.assertRaises(ValueError):
            compare(old, after, old, back["files"] + ["extra"], True)

    def test_success(self):
        auth, data = advance(self.a, self.p, self.new, False)
        status, recovery = judge(self.new, self.new, auth, data, True)
        self.assertEqual(status["status"], "verified")
        self.assertIsNone(recovery)

    def test_rollout_gate(self):
        for field, value in (("sync", "OutOfSync"), ("health", "Degraded"), ("rollout", "timeout")):
            self.setUp()
            self.unit["pods"][1]["imageID"] = self.r["next"]["digest"]
            self.unit[field] = value
            with self.subTest(field=field):
                self.assertEqual(self.decide()[0]["status"], "failed")

    def test_pod_health_owner_node_and_response(self):
        for field, value in (("role", "daejeon"), ("owner", "earlier"), ("ready", False),
                             ("responding", False), ("imageID", self.r["current"]["digest"])):
            self.setUp()
            self.unit["pods"][1]["imageID"] = self.r["next"]["digest"]
            self.unit["pods"][1][field] = value
            with self.subTest(field=field):
                if field == "owner":
                    with self.assertRaisesRegex(ValueError, "outside new ReplicaSet"):
                        self.decide()
                    continue
                if field == "ready":
                    with self.assertRaisesRegex(ValueError, "inconsistent Ready count"):
                        self.decide()
                    self.unit["replicaSet"]["ready"] = 1
                verdict, recovery = self.decide()
                self.assertEqual(verdict["status"], "failed")
                self.assertIsNotNone(recovery)

    def test_migration_failure_timeout(self):
        for outcome in ("failed", "timeout"):
            self.unit["migration"]["result"] = outcome
            with self.assertRaises(ValueError):
                self.decide()
            self.unit["pods"] = []
            with self.assertRaises(ValueError):
                self.decide()  # Empty Pods still conflict with the successful new ReplicaSet.
            auth, data = advance(self.a, self.p, self.new, False, presync={UNIT: outcome})
            verdict, candidate = judge(self.new, self.new, auth, data, True)
            self.assertEqual(verdict["status"], "failed")
            self.assertEqual(candidate[0]["operation"], "restore")
            self.setUp()

    def test_unknown_or_selective_sync(self):
        for field, value in (("sync", "Unknown"), ("mode", "selective"), ("terminal", False),
                             ("target", "daejeon/rental-regional"), ("revision", "a" * 40)):
            self.setUp()
            self.unit[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.decide()

    def test_replayed_or_untrusted_data(self):
        self.data["issued"] -= 100
        with self.assertRaises(ValueError):
            judge(self.new, self.new, self.auth, self.data, True)
        self.data["expires"] = 1
        with self.assertRaises(ValueError):
            self.decide()

    def test_both_gateways_required(self):
        self.data["smoke"]["gateway-2"] = self.data["smoke"]["gateway-1"]
        with self.assertRaises(ValueError):
            self.decide()

    def test_route_evidence(self):
        for k, val in (("tenantMismatch", 200), ("stripCount", 2), ("deviceInternal", False)):
            self.setUp()
            self.data["smoke"]["gateway-2"][k] = val
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.decide()

    def test_smoke_failure(self):
        self.unit["pods"][1]["imageID"] = self.r["next"]["digest"]
        self.data["smoke"]["daejeon"]["ok"] = False
        self.assertEqual(self.decide()[0]["status"], "failed")

    def test_history(self):
        for k, val in (("key", "image:central/billing"), ("seq", 2), ("source", "develop"),
                       ("verified", False), ("evidence", "fake"), ("revision", "a" * 40)):
            self.setUp()
            self.auth["history"][RENTAL][0][k] = val
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.decide()

    def test_no_verified_release(self):
        self.auth["history"][RENTAL].pop(0)
        with self.assertRaises(ValueError):
            self.decide()

    def test_gone_or_revoked_prior_release(self):
        proof = fingerprint(self.r["current"])
        self.auth["publications"][proof]["available"] = False
        with self.assertRaises(ValueError):
            self.decide()
        self.auth["publications"][proof]["available"] = True
        self.auth["approved"][RENTAL]["values"].remove(proof)
        with self.assertRaises(ValueError):
            self.decide()

    def test_backward_compatibility(self):
        for key, val in (("backwardCompatible", False), ("compatibleWith", "other"),
                         ("checkedSchema", "unknown"), ("skipOldMigration", False)):
            self.setUp()
            self.auth["prepared"][UNIT][key] = val
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.decide()

    def test_recovery_provenance(self):
        _, (back, _, fixed) = self.decide()
        auth, data = advance(self.auth, back, fixed, False)
        auth["history"][RENTAL][-1]["fromFailure"] = "a" * 40
        with self.assertRaises(ValueError):
            judge(fixed, fixed, auth, data, True, True)

    def test_failed_recovery_never_recurses(self):
        _, (back, _, fixed) = self.decide()
        auth, data = advance(self.auth, back, fixed, True)
        with self.assertRaises(ValueError):
            judge(fixed, fixed, auth, data, True, True)
        with self.assertRaises(ValueError):
            judge(fixed, fixed, auth, data, True)
