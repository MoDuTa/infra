"""infra.central 합성 공급, Kustomize 소비자, Vault 교체 증빙 검사."""

import base64
from copy import deepcopy
from dataclasses import asdict
import hashlib
import unittest
from unittest.mock import Mock, patch

from catalog import dump
from manifests import documents, render
from policy import fingerprint
from rehearsal import state
from tenant_checks import check_api
from test_tenant_checks import NOW, api_sample, gateway_sample
from test_vault_contract import samples
from test_vault_rotation import envelope, issue
from vault_consumers import render_candidate
from vault_contract import HASH_PATH, SENDERS, TOKEN, bundle, filtered, parse_policy, policy
from vault_infra import (ADDRESS, HASH_FILE, TENANT, Sender, authenticated_fetch, candidate, check,
                         check_projection, check_request, check_rotation, receiver, request_headers)

SENDER = Sender("lab-scope", "lab-auth", "lab-sender")


def synthetic_inputs(octet=0):
    value = base64.b64encode(bytes([octet]) * 32).decode("ascii")
    shared = samples(receiver())
    shared[ADDRESS] = hashlib.sha256(value.encode("ascii")).hexdigest()
    return {TOKEN: value}, shared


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


class InfraRequests(unittest.TestCase):
    path = "/internal/tenant/tenants/001/deployment-jobs/job-1/eligibility"

    def setUp(self):
        self.source, self.hashes = synthetic_inputs()
        self.headers = request_headers("trace-1", self.source)

    def authenticate(self, headers, digest, *, method="GET", path=None):
        check_request("DEPLOY", "001", "job-1", method, path or self.path, headers, digest)

    def test_exact_central_headers_and_request_id(self):
        self.assertEqual(set(self.headers), {"X-Internal-Service", "X-Internal-Token", "X-Request-ID"})
        self.assertEqual(self.headers["X-Internal-Service"], "infra")
        self.assertEqual(self.headers["X-Request-ID"], "trace-1")
        self.authenticate(self.headers, self.hashes[ADDRESS])
        self.authenticate(request_headers("0._:" * 20, self.source), self.hashes[ADDRESS])
        for value in (None, True, "", " ", "x\r\n", "x y", "x" * 81):
            with self.assertRaises(ValueError):
                request_headers(value, self.source)
            with self.assertRaisesRegex(ValueError, "^403 TNT_CALLER_DENIED$"):
                self.authenticate({**self.headers, "X-Request-ID": value}, self.hashes[ADDRESS])

    def test_reject_missing_and_untrusted_headers(self):
        for key in self.headers:
            with self.subTest(missing=key), self.assertRaisesRegex(ValueError, "^403 TNT_CALLER_DENIED$"):
                self.authenticate({k: v for k, v in self.headers.items() if k != key}, self.hashes[ADDRESS])
        for change in ({"X-Tenant-ID": "001"}, {"X-Internal-Service": ADDRESS},
                       {"X-Internal-Service": "tenant"}, {"x-internal-service": "infra"},
                       {"X-Internal-Token": synthetic_inputs(1)[0][TOKEN]}):
            with self.assertRaisesRegex(ValueError, "^403 TNT_CALLER_DENIED$"):
                self.authenticate({**self.headers, **change}, self.hashes[ADDRESS])

    def test_token_is_canonical_base64_of_32_bytes(self):
        value = self.source[TOKEN]
        for malformed in (None, "", value + "\n", value[:-1], value[:-2] + "B=", value + "=",
                          base64.b64encode(bytes(31)).decode(), base64.b64encode(bytes(33)).decode(),
                          self.hashes[ADDRESS], value.replace("A", "_")):
            with self.assertRaises(ValueError):
                request_headers("trace-1", {TOKEN: malformed})
            # A verifier computed from the same malformed value must not make the request valid.
            digest = hashlib.sha256(str(malformed).encode()).hexdigest()
            with self.assertRaisesRegex(ValueError, "^403 TNT_CALLER_DENIED$"):
                self.authenticate({**self.headers, "X-Internal-Token": malformed}, digest)
        for source in ({}, self.hashes, {**self.source, ADDRESS: self.hashes[ADDRESS]},
                       {**self.source, "kafka": "synthetic"}):
            with self.assertRaises(ValueError):
                request_headers("trace-1", source)

    def test_hash_covers_exact_token_text_and_never_leaks(self):
        value = self.source[TOKEN]
        digest = self.hashes[ADDRESS]
        for malformed in (None, "", digest.upper(), digest[:-1], digest + "0", digest + "," + digest,
                          hashlib.sha256((value + "\n").encode()).hexdigest(),
                          hashlib.sha256(base64.b64decode(value)).hexdigest()):
            with self.assertRaisesRegex(ValueError, "^403 TNT_CALLER_DENIED$"):
                self.authenticate(self.headers, malformed)
        rendered = dump(candidate(SENDER))
        self.assertTrue(value not in rendered and digest not in rendered)

    def test_overlap_then_revocation(self):
        new, shared = synthetic_inputs(1)
        new_headers = request_headers("trace-2", new)
        for headers in (self.headers, new_headers):
            self.authenticate(headers, self.hashes[ADDRESS] + "\n" + shared[ADDRESS])
        self.authenticate(new_headers, shared[ADDRESS])
        with self.assertRaisesRegex(ValueError, "^403 TNT_CALLER_DENIED$"):
            self.authenticate(self.headers, shared[ADDRESS])

    def test_only_matching_tenant_job_and_method(self):
        for method, path in (("POST", self.path), ("GET", self.path.replace("001", "002")),
                             ("GET", self.path.replace("job-1", "job-2")), ("GET", self.path + "?admin=1"),
                             ("GET", "/internal/tenant/tenants/001/teardown-jobs/job-1/approval"),
                             ("GET", "/internal/account")):
            with self.assertRaisesRegex(ValueError, "^403 TNT_CALLER_DENIED$"):
                self.authenticate(self.headers, self.hashes[ADDRESS], method=method, path=path)

    def test_both_gets_deny_after_success_without_reusing_it(self):
        for kind, proof in (("DEPLOY", None), ("TEARDOWN", gateway_sample()[0])):
            respond = Mock(return_value=api_sample(kind, "001", "job-1", NOW, proof))
            hashes = self.hashes.copy()
            fetch = authenticated_fetch(kind, "001", "job-1", "trace-1", self.source, hashes, respond)
            self.assertEqual(check_api(kind, "001", "job-1", fetch, NOW, proof), NOW)
            args = respond.call_args.args
            del hashes[ADDRESS]
            self.assertEqual(fetch(*args), (403, {"code": "TNT_CALLER_DENIED"}))
            with self.assertRaises(ValueError):
                check_api(kind, "001", "job-1", fetch, NOW, proof)
            respond.assert_called_once()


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
                                               "X-Internal-Token": {"fromEnv": "MODUTA_INTERNAL_TOKEN"},
                                               "X-Request-ID": {"fromRequest": "requestId"}})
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
        service, = [r for r in actual[TENANT] if r["kind"] == "Service"]
        port, = service["spec"]["ports"]
        host = service["metadata"]["name"] + "." + service["metadata"]["namespace"]
        self.assertEqual(self.plan["executionProposal"]["tenantPeer"],
                         dict(host=host, protocol=port["protocol"], port=port["port"]))

    def test_proposed_execution_has_no_live_grants(self):
        proposed = self.plan["executionProposal"]
        self.assertEqual((proposed["namespace"], proposed["serviceAccount"]), ("infra-ops", "infra-deployer"))
        self.assertIsNone(proposed["vsoServiceAccount"])
        self.assertEqual(proposed["tenantPeer"], dict(host="tenant.central", protocol="TCP", port=8080))
        for name in ("infra-ops", "infra-deployer"):
            self.assertNotIn(name, dump(self.plan["additions"]))
            with self.assertRaises(ValueError):
                Sender(name, SENDER.auth, SENDER.name)
        for change in (dict(namespace="central"), dict(serviceAccount=SENDER.auth), dict(defaultDeny=False),
                       dict(gitWrite=True), dict(automountServiceAccountToken=True), dict(secretVerbs=["get"]),
                       dict(kafkaGrants=["*"]), dict(tenantPeer=dict(host="*", protocol="TCP", port=8080))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check(SENDER, {**self.plan, "executionProposal": {**proposed, **change}})

    def test_only_tenant_adds_the_new_hash(self):
        raw, shared = synthetic_inputs()
        check_projection(SENDER, self.plan, raw, shared)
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
        source, shared = synthetic_inputs()
        missing = shared.copy()
        del missing[SENDERS[0]]
        for raw, hashes in (({}, shared), (shared, shared), ({TOKEN: shared[ADDRESS]}, shared),
                            (source, missing), (source, {**shared, TOKEN: "synthetic"}),
                            (source, {**shared, ADDRESS: "synthetic"}), (source, synthetic_inputs(1)[1])):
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
