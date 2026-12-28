"""infra.central 합성 공급, Kustomize 소비자, Vault 교체 증빙 검사."""

from copy import deepcopy
from dataclasses import asdict
import unittest
from unittest.mock import patch

from catalog import dump
from manifests import documents, render
from policy import fingerprint
from rehearsal import state
from test_vault_contract import samples
from test_vault_rotation import envelope, issue
from vault_consumers import render_candidate
from vault_contract import HASH_PATH, SENDERS, TOKEN, bundle, filtered, parse_policy, policy
from vault_infra import (ADDRESS, HASH_FILE, TENANT, Sender, candidate, check,
                         check_projection, check_rotation, receiver)

SENDER = Sender("lab-scope", "lab-auth", "lab-sender")


def added(data, kind):
    item, = [r for r in data["additions"] if r["kind"] == kind]
    return item


def rotation(auth, restore=None):
    auth = deepcopy(auth)
    ticket, report = envelope(auth)
    ticket.update(identity=asdict(SENDER), before=4, version=5, restoreFrom=restore,
                  overlapVersion=21, finalVersion=22)
    auth["vault"] = dict(candidate=fingerprint(candidate(SENDER)), current=4, lastGood=3, revoked=[1],
                         recoveryApproved=restore is not None, hashVersion=20,
                         hashResourceVersion="previous-list", senderResourceVersion="previous-sender")

    def sync(target, version, rv):
        return dict(phase="sync", secrets={target.name: dict(
            namespace=target.namespace, path=target.path, keys=sorted(target.keys), version=version,
            resourceVersion=rv, generation=2, observedGeneration=2, ready=True)})

    def observe(phase, version):
        pods = auth["controllers"][TENANT][-1]["podUids"]
        return dict(phase=phase, address=ADDRESS, version=version, probes={TENANT: {
            p: dict(reloaded=True, newAccepted=True, oldAccepted=phase == "overlap") for p in pods}})

    report["steps"] = [
        dict(phase="prepare", address=ADDRESS, changedKeys=[TOKEN], source=restore,
             restartTargets=[], sourceValid=True),
        sync(receiver(), 21, "both"),
        observe("overlap", 21),
        sync(SENDER, 5, "next"),
        dict(phase="switch", address=ADDRESS, versions={SENDER.name: "next"}, authenticated=True, oldUsers=[]),
        sync(receiver(), 22, "final"),
        observe("withdraw", 22),
        dict(phase="revoke", providerRevoked=True, oldRejected=True, newAccepted=True),
    ]
    return issue(auth, ticket, report)


class InfraIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files, cls.auth, _ = state()
        cls.plan = candidate(SENDER)

    def test_exact_kv_v2_and_authentication(self):
        base = bundle()
        check(SENDER, self.plan)
        self.assertEqual(bundle(), base)
        self.assertFalse(self.plan["enabled"])
        self.assertEqual(self.plan["caller"], {"X-Internal-Service": "infra",
                                               "X-Internal-Token": {"fromEnv": "MODUTA_INTERNAL_TOKEN"}})
        records = self.plan["additions"] + [self.plan["replacement"]]
        self.assertEqual(records, documents("---\n".join(dump(r) for r in records)))
        self.assertEqual({x["kind"] for x in records}, {"Role", "RoleBinding", "ServiceAccount",
                                                       "VaultConnection", "VaultAuth", "VaultStaticSecret"})
        self.assertFalse(added(self.plan, "ServiceAccount")["automountServiceAccountToken"])
        login = added(self.plan, "VaultAuth")["spec"]["kubernetes"]
        self.assertEqual(login["serviceAccount"], SENDER.auth)
        self.assertEqual(self.plan["roles"][login["role"]]["bound_service_account_namespaces"],
                         [SENDER.namespace])
        self.assertEqual(parse_policy(self.plan["policies"][login["role"]]), {"demo/infra.central": "read"})
        spec = added(self.plan, "VaultStaticSecret")["spec"]
        self.assertEqual((spec["mount"], spec["type"], spec["path"]), ("moduta", "kv-v2", "demo/infra.central"))
        self.assertEqual(spec["destination"]["transformation"], {"excludeRaw": True,
                                                                "includes": ["^MODUTA_INTERNAL_TOKEN$"]})

    def test_tenant_directory_and_existing_deployments(self):
        actual = render(self.files, lab=True)
        kinds = [o["kind"] for rows in actual.values() for o in rows]
        self.assertEqual((kinds.count("Deployment"), kinds.count("Job")), (27, 25))
        deployment, = [d for d in render_candidate(self.files, TENANT) if d["kind"] == "Deployment"]
        pod = deployment["spec"]["template"]["spec"]
        container, = pod["containers"]
        mount, = [v for v in container["volumeMounts"] if v["name"] == "hashes"]
        self.assertEqual(mount, dict(name="hashes", mountPath="/etc/moduta/hashes", readOnly=True))
        target = self.plan["replacement"]["spec"]["destination"]["name"]
        self.assertEqual(pod["volumes"][0]["secret"], {"secretName": target})
        self.assertEqual(HASH_FILE, mount["mountPath"] + "/infra.central")
        self.assertNotIn(SENDER.name, dump(actual))
        self.assertEqual([x["valueFrom"]["secretKeyRef"]["name"] for x in container["env"]
                          if x["name"] == TOKEN], ["tenant-secrets"])

    def test_only_tenant_adds_the_new_hash(self):
        shared = samples(receiver())
        check_projection(SENDER, self.plan, samples(SENDER), shared)
        self.assertEqual(set(shared), set(SENDERS) | {"infra.central"})
        self.assertEqual(len(SENDERS), 26)
        spec = self.plan["replacement"]["spec"]
        self.assertEqual(spec["path"], HASH_PATH)
        self.assertEqual(spec["rolloutRestartTargets"], [])
        extra = {**shared, "infraXcentral": "other", TOKEN: "synthetic", "_raw": "discard"}
        self.assertEqual(filtered(spec["destination"]["transformation"], extra), shared)
        for obj in bundle()["resources"]:
            if obj["kind"] == "VaultStaticSecret" and obj["spec"]["path"] == HASH_PATH:
                kept = filtered(obj["spec"]["destination"]["transformation"], extra)
                self.assertEqual(set(kept), set(SENDERS))

    def test_missing_or_mixed_credentials(self):
        shared = samples(receiver())
        missing = shared.copy()
        del missing[SENDERS[0]]
        for raw, hashes in (({}, shared), (shared, shared), ({TOKEN: shared[ADDRESS]}, shared),
                            (samples(SENDER), missing), (samples(SENDER), {**shared, TOKEN: "synthetic"}),
                            (samples(SENDER), {**shared, ADDRESS: "synthetic"})):
            with self.assertRaises(ValueError):
                check_projection(SENDER, self.plan, raw, hashes)

    def test_no_live_account_or_switch(self):
        for field, value in (("namespace", "central"), ("namespace", "region-001"),
                             ("auth", "vso-tenant-app"), ("name", "tenant-secrets"), ("auth", "lab-../x")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                Sender(**{**asdict(SENDER), field: value})
        for change in (dict(enabled=True), dict(enabled=0), dict(environment="demo"),
                       dict(caller={"X-Internal-Service": "tenant"})):
            with self.assertRaises(ValueError):
                check(SENDER, {**self.plan, **change})

    def test_wrong_mount_path_or_auth(self):
        for key, value in (("path", "moduta/demo/infra.central"), ("path", "moduta/data/demo/infra.central"),
                           ("path", HASH_PATH), ("mount", "demo"), ("vaultAuthRef", "vso-tenant-app")):
            copy = deepcopy(self.plan)
            added(copy, "VaultStaticSecret")["spec"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                check(SENDER, copy)

    def test_no_extra_internal_calls(self):
        self.assertEqual([x["method"] for x in self.plan["allowedRequests"]], ["GET", "GET"])
        for method, path in (("POST", self.plan["allowedRequests"][0]["path"]), ("GET", "/internal/**")):
            copy = deepcopy(self.plan)
            copy["allowedRequests"][0] = dict(method=method, path=path)
            with self.assertRaises(ValueError):
                check(SENDER, copy)

    def test_swapped_service_account_and_destination(self):
        for kind in ("VaultAuth", "Role", "VaultStaticSecret"):
            copy = deepcopy(self.plan)
            obj = added(copy, kind)
            if kind == "VaultAuth":
                obj["spec"]["kubernetes"]["serviceAccount"] = "lab-different"
            elif kind == "Role":
                rule, = [r for r in obj["rules"] if "serviceaccounts/token" in r["resources"]]
                rule["resourceNames"].append("vso-tenant-app")
            else:
                obj["spec"]["destination"]["name"] = receiver().name
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                check(SENDER, copy)

    def test_cross_service_or_cross_region_denied(self):
        for name, path in (("central-vso-tenant-app", "demo/tenant.central"),
                           ("region-001-vso-rental-app", "demo/rental.region-001"),
                           ("region-002-vso-rental-app", "demo/rental.region-002")):
            copy = deepcopy(self.plan)
            role, = copy["roles"]
            copy["policies"][role] += policy([path], "read")
            with self.subTest(path=path), self.assertRaises(ValueError):
                check(SENDER, copy)
            base = bundle()
            base["policies"][name] += policy([SENDER.path], "read")
            with patch("vault_infra.bundle", return_value=base), self.assertRaises(ValueError):
                check(SENDER, self.plan)

    def test_dual_then_single_hash_and_revoke(self):
        for source in (None, 3):
            args = rotation(self.auth, source)
            before = deepcopy(args)
            check_rotation(*args)
            self.assertEqual(args, before)

    def test_no_unapproved_or_revoked_restore(self):
        for source in (True, 1, 2, 3, 4, 5):
            auth, ticket, report = rotation(self.auth, source)
            if source == 3:
                auth["vault"]["recoveryApproved"] = False
            if source == 1:
                auth["vault"]["lastGood"] = source
            with self.subTest(source=source), self.assertRaises(ValueError):
                check_rotation(auth, ticket, report)

    def test_require_actual_reload_in_every_pod(self):
        for index, field in ((2, "reloaded"), (2, "newAccepted"), (6, "oldAccepted"), (6, "missing")):
            auth, ticket, report = rotation(self.auth)
            observations = report["steps"][index]["probes"][TENANT]
            pod = next(iter(observations))
            if field == "missing":
                del observations[pod]
            else:
                observations[pod][field] = not observations[pod][field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_rotation(*issue(auth, ticket, report))

    def test_reject_stale_sync_order_or_incomplete_revocation(self):
        for case in ("stale", "early", "old", "revoke", "lease", "identity", "expired", "live"):
            auth, ticket, report = rotation(self.auth)
            steps = report["steps"]
            if case == "stale":
                steps[5]["secrets"][receiver().name]["resourceVersion"] = "both"
            elif case == "early":
                steps[2], steps[4] = steps[4], steps[2]
            elif case == "old":
                steps[4]["oldUsers"] = ["prior"]
            elif case == "revoke":
                steps[7]["providerRevoked"] = False
            elif case == "lease":
                ticket["lease"] = "other"
            elif case == "identity":
                ticket["identity"]["auth"] = "lab-other"
            elif case == "expired":
                ticket["expires"] = 0
            else:
                auth["environment"] = "demo"
            with self.subTest(case=case), self.assertRaises(ValueError):
                check_rotation(*issue(auth, ticket, report))
