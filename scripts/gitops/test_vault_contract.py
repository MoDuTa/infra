"""Inspect the emitted objects and inject errors into isolated copies only."""

import base64
from copy import deepcopy
import subprocess
import sys
import unittest

from catalog import ROOT, UNITS, dump, project
from manifests import decode, desired, documents, render, resources
from rehearsal import state
import vault_contract as v
from vault_consumers import public_db, render_candidate, verify_consumers
from vault_platform import VSO_ACCOUNT, validate_vso

SEOUL = "seoul/rental-regional"
DAEJEON = "daejeon/rental-regional"


def find(data, name, ns="central", kind="VaultStaticSecret"):
    r, = [o for o in data["resources"] if o["kind"] == kind and
          o["metadata"] == dict(name=name, namespace=ns)]
    return r


def samples(s):
    result = {key: f"{i:064x}" if s.kind == "hashes" else "synthetic" for i, key in enumerate(s.keys)}
    if v.SIMULATOR in result:
        result[v.SIMULATOR] = base64.b64encode(bytes(32)).decode()
    return result


class Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = v.bundle()

    def test_full_bootstrap_and_review_matrix(self):
        v.validate(self.data)
        self.assertEqual((ROOT / "docs/vault-matrix.md").read_text(), v.matrix())
        self.assertEqual(len(self.data["roles"]), 51)
        self.assertEqual(len(self.data["policies"]), 52)
        docs = self.data["resources"]
        self.assertFalse(any(o["kind"] == "Secret" for o in docs))
        self.assertEqual(sum(o["kind"] == "VaultStaticSecret" for o in docs), 78)
        self.assertEqual(documents("---\n".join(dump(o) for o in docs)), docs)

    def test_closed_service_addresses(self):
        addresses = [v.supplies(k)[0].address for k in ("central/rental-central", SEOUL, DAEJEON)]
        self.assertEqual(addresses, ["rental.central", "rental.region-001", "rental.region-002"])
        self.assertEqual(len(set(v.SENDERS)), 26)
        for uid in ("region-1/rental", "seoul/../billing", "seoul/rental", "demo/account", "central/ai"):
            with self.assertRaises(ValueError):
                v.supplies(uid)
        for ns in ("ai", "region-1", "region-003", "*"):
            with self.assertRaises(ValueError):
                v.replay(ns)

    def test_approved_authentication_and_target_scopes(self):
        for ns in v.NAMESPACES:
            connection = find(self.data, "moduta-vault", ns, "VaultConnection")["spec"]
            self.assertFalse(connection["skipTLSVerify"])
            self.assertEqual(connection["caCertSecretRef"], "vault-ca")
            binding = find(self.data, "vso-sync", ns, "RoleBinding")
            self.assertEqual(binding["subjects"], [dict(name=VSO_ACCOUNT, namespace="vault-secrets-operator",
                                                       kind="ServiceAccount")])
            rules = find(self.data, "vso-sync", ns, "Role")["rules"]
            self.assertFalse({"*", "delete", "list", "watch"} & {v for r in rules for v in r["verbs"]})
            mint, = [r for r in rules if "serviceaccounts/token" in r["resources"]]
            self.assertEqual(mint["verbs"], ["create"])
            self.assertEqual(set(mint["resourceNames"]), {o["metadata"]["name"] for o in self.data["resources"]
                                                          if o["metadata"]["namespace"] == ns
                                                          and o["kind"] == "VaultAuth"})
            for sa in mint["resourceNames"]:
                self.assertTrue(sa.startswith("vso-"))
                auth = find(self.data, sa, ns, "VaultAuth")["spec"]
                self.assertEqual(auth["vaultConnectionRef"], "moduta-vault")
                self.assertEqual(auth["kubernetes"], dict(role=ns + "-" + sa, serviceAccount=sa,
                                                         audiences=["vault"], tokenExpirationSeconds=600))
                role = self.data["roles"][ns + "-" + sa]
                self.assertEqual(role["bound_service_account_names"], [sa])
                self.assertEqual(role["bound_service_account_namespaces"], [ns])
                self.assertEqual(role["audience"], "vault")
                self.assertTrue(role["token_no_default_policy"])

    def test_exact_reader_and_flyway_policies(self):
        for u in UNITS.values():
            if u.key == "admin-web":
                continue
            prefix = u.namespace + "-vso-" + u.name
            address = u.name + "." + u.namespace
            paths = {"demo/" + address, "demo/internal-token-hashes"}
            if u.name == "account":
                paths.add("demo/external/account.central")
            acl = self.data["policies"][prefix + "-app"]
            self.assertTrue(acl.startswith(v.SELF))
            self.assertEqual(v.parse_policy(acl), dict.fromkeys(paths, "read"))
            if u.db:
                self.assertEqual(v.parse_policy(self.data["policies"][prefix + "-flyway"]),
                                 {"demo/flyway/" + address: "read"})
            else:
                self.assertNotIn(prefix + "-flyway", self.data["policies"])

    def test_replay_only_after_key_agreement(self):
        lab = v.bundle(lab=True)
        v.validate(lab, lab=True)
        with self.assertRaises(ValueError):
            v.validate(lab)
        for ns in v.NAMESPACES:
            name = ns + "-vso-kafka-replay"
            self.assertNotIn(name, self.data["roles"])
            self.assertNotIn(name, self.data["policies"])
            for rule in find(self.data, "vso-sync", ns, "Role")["rules"]:
                self.assertNotIn("vso-kafka-replay", rule.get("resourceNames", []))
            acl = lab["policies"][name]
            self.assertEqual(v.parse_policy(acl), {"demo/kafka-replay/" + ns: "read"})
            with self.assertRaises(ValueError):
                v.static(v.replay(ns))
            obj = find(lab, "kafka-replay", ns)
            self.assertEqual(obj["spec"]["vaultAuthRef"], "vso-kafka-replay")
            self.assertEqual(obj["spec"]["rolloutRestartTargets"], [])
        for u in UNITS.values():
            keys = {k for s in v.supplies(u.id, lab=True) if s.kind == "app" for k in s.keys}
            self.assertEqual(v.LAB_KEY in keys, u.key not in ("admin-web", "gateway"))

    def test_redis_only_for_six_agreed_services(self):
        users = {s.address for uid in UNITS for s in v.supplies(uid) if v.REDIS in s.keys}
        self.assertEqual(users, {"account.central", "gateway.central", "tenant.central", "policy.central",
                                 "station.region-001", "integration.region-001",
                                 "station.region-002", "integration.region-002"})

    def test_external_writer_cannot_replace_or_reach_runtime(self):
        patch, = [v.parse_policy(p) for name, p in self.data["policies"].items() if name.startswith("patch-")]
        self.assertEqual(patch, {"demo/external/account.central": "patch"})
        self.assertEqual(v.EXTERNAL["notification"], ())
        self.assertFalse(any(s.kind == "external" for s in v.supplies("central/notification")))
        t = find(self.data, "account-external")["spec"]["destination"]["transformation"]
        key = "MODUTA_ACCOUNT_OCTOMO_API_KEY"
        self.assertEqual(t["includes"], ["^" + key + "$"])
        bad = ["_raw", "metadata", key + "_EXTRA", "OCTOMO_API_KEY", v.DB, "SPRING_DATASOURCE_URL",
               "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "SPRING_APPLICATION_JSON", "PATH", "command"]
        self.assertEqual(v.filtered(t, dict.fromkeys([key, *bad], "x")), {key: "x"})

    def test_no_extra_fields_or_unapproved_templates(self):
        for uid in UNITS:
            for s in v.supplies(uid):
                spec = find(self.data, s.name, s.namespace)["spec"]
                self.assertEqual((spec["mount"], spec["path"], spec["type"]), ("moduta", s.path, "kv-v2"))
                self.assertEqual(spec["rolloutRestartTargets"], [])
                self.assertEqual(spec["refreshAfter"], "5m")
                dest = spec["destination"]
                self.assertTrue(dest["create"] and not dest["overwrite"])
                t = dest["transformation"]
                self.assertIs(t["excludeRaw"], True)
                source = samples(s)
                self.assertEqual(v.verify_projection(s, t, source), tuple(sorted(source)))
                for bad in (dict(source, _raw="x"), {}, dict(source, JAVA_TOOL_OPTIONS="x"),
                            {**source, s.keys[0]: ""}):
                    with self.assertRaises(ValueError):
                        v.verify_projection(s, t, bad)
                for tampered in (dict(t, includes=[]), dict(t, excludeRaw=False),
                                 dict(t, templates={"PATH": {"text": "x"}})):
                    with self.assertRaises(ValueError):
                        v.verify_projection(s, tampered, source)

    def test_digest_directory_has_addresses_not_tokens(self):
        s = v.supplies(SEOUL)[1]
        source = samples(s)
        key = "rental.region-002"
        t = v.static(s)["spec"]["destination"]["transformation"]
        self.assertNotIn("rentalXregion-002", v.filtered(t, {"rentalXregion-002": "x"}))
        source[key] += "\n" + "b" * 64
        v.verify_projection(s, t, source)
        for bad in ("plaintext", "B" * 64, "a" * 64 + "," + "a" * 64, "0" * 63,
                    source["rental.region-001"], "a" * 64 + "\u00a0" + "b" * 64):
            with self.assertRaises(ValueError):
                v.verify_projection(s, t, {**source, key: bad})

    def test_simulator_key_encoding(self):
        s = v.supplies("central/simulator")[0]
        t = v.static(s)["spec"]["destination"]["transformation"]
        for value in (base64.b64encode(bytes(31)).decode(), samples(s)[v.SIMULATOR] + "\n", "not_base64"):
            with self.assertRaises(ValueError):
                v.verify_projection(s, t, {**samples(s), v.SIMULATOR: value})

    def test_invalid_acl_syntax_and_path_expansion(self):
        good = v.policy(["demo/account.central"], "read")
        for bad in (good + good, good + "extra", good.replace("read", "sudo"),
                    good.replace("/data/", "/"), good.replace("account.central", "*"),
                    good.replace("account.central", "../other")):
            with self.assertRaises(ValueError):
                v.parse_policy(bad)

    def test_injected_access_grants(self):
        name = "central-vso-account-app"
        for fragment in ('path "*" { capabilities = ["sudo"] }', v.policy(["demo/billing.central"], "read"),
                         v.policy(["demo/external/account.central"], "patch")):
            data = deepcopy(self.data)
            data["policies"][name] += fragment
            with self.assertRaises(ValueError):
                v.validate(data)
        for key, value in (("bound_service_account_names", ["account-app"]),
                           ("bound_service_account_namespaces", ["*"]), ("token_no_default_policy", False)):
            data = deepcopy(self.data)
            data["roles"][name][key] = value
            with self.assertRaises(ValueError):
                v.validate(data)

    def test_wrong_refs_paths_and_restart_bypass(self):
        for key, value in (("mount", "demo"), ("path", "demo/rental.region-001"),
                           ("path", "moduta/demo/rental.region-002"), ("vaultAuthRef", "vso-rental-flyway"),
                           ("rolloutRestartTargets", [dict(kind="Deployment", name="rental")])):
            data = deepcopy(self.data)
            find(data, "rental-secrets", "region-002")["spec"][key] = value
            with self.assertRaises(ValueError):
                v.validate(data)
        data = deepcopy(self.data)
        find(data, "vso-account-app", kind="VaultAuth")["spec"]["vaultConnectionRef"] = "ai/other"
        with self.assertRaises(ValueError):
            v.validate(data)

    def test_duplicate_or_foreign_writer(self):
        for kind in ("duplicate", "foreign", "overwrite", "notification"):
            data = deepcopy(self.data)
            obj = find(data, "account-external")
            if kind == "duplicate":
                data["resources"].append(deepcopy(obj))
            elif kind == "foreign":
                obj["spec"]["destination"]["name"] = "tenant-secrets"
            elif kind == "overwrite":
                obj["spec"]["destination"]["overwrite"] = True
            else:
                obj["spec"]["path"] = "demo/external/notification.central"
            with self.assertRaises(ValueError):
                v.validate(data)

    def test_pinned_crd_checks_exclude_raw_location(self):
        obj = deepcopy(find(self.data, "account-secrets"))
        dest = obj["spec"]["destination"]
        dest["excludeRaw"] = dest["transformation"].pop("excludeRaw")
        with self.assertRaises(ValueError):
            validate_vso(obj)

    def test_unconfirmed_and_live_inputs_stay_disabled(self):
        self.assertEqual(v.supplies("central/admin-web"), [])
        self.assertFalse(any("ai-token" in s.path for uid in UNITS for s in v.supplies(uid)))
        self.assertTrue(all(v.blockers(u) for u in UNITS.values()))
        current = resources(ROOT)
        decode(current)
        v.bundle()
        self.assertEqual(resources(ROOT), current)
        for role in ("central", "seoul", "daejeon"):
            allowed = project(role)["spec"]["namespaceResourceWhitelist"]
            self.assertFalse(any("Secret" in r["kind"] or r["kind"].startswith("Vault") for r in allowed))
        proc = subprocess.run([sys.executable, str(ROOT / "scripts/gitops/vault_contract.py"), "activation"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("운영 전환 차단", proc.stderr)


class Consumers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = state()[0]
        cls.baseline = render(cls.files, True)
        cls.candidates = {uid: render_candidate(cls.files, uid) for uid in UNITS}

    def test_all_workloads_consume_exact_keys(self):
        jobs = deployments = 0
        for uid, u in UNITS.items():
            supplied = {s.name: set(s.keys) for s in v.supplies(uid)}
            for obj in self.candidates[uid]:
                if obj["kind"] not in ("Deployment", "Job"):
                    continue
                job = obj["kind"] == "Job"
                jobs += int(job)
                deployments += int(not job)
                pod = obj["spec"]["template"]["spec"]
                c, = pod["containers"]
                self.assertNotIn("envFrom", c)
                consumed = {}
                for var in c.get("env", []):
                    ref = var.get("valueFrom", {}).get("secretKeyRef")
                    if ref:
                        self.assertEqual(var["name"], ref["key"])
                        consumed.setdefault(ref["name"], set()).add(ref["key"])
                if job:
                    self.assertEqual(consumed, {u.name + "-flyway": {v.FLYWAY}})
                    self.assertEqual(obj["metadata"]["annotations"]["argocd.argoproj.io/hook"], "PreSync")
                else:
                    self.assertEqual(consumed, {s.name: set(s.keys) for s in v.supplies(uid)
                                                if s.kind in {"app", "external"}})
                    if u.key != "admin-web":
                        self.assertEqual(pod["volumes"][0]["secret"]["secretName"], u.name + "-token-hashes")
                self.assertTrue(all(supplied[name] == keys for name, keys in consumed.items()))
        self.assertEqual((deployments, jobs), (27, 25))

    def test_recovery_never_recreates_flyway(self):
        values, _ = decode(self.files, True)
        restores = {u.id for u in UNITS.values() if u.db}
        files = desired(values, restores)
        self.assertEqual(len(restores), 25)
        for uid in restores:
            docs = render_candidate(files, uid)
            self.assertEqual({obj["kind"] for obj in docs}, {"Deployment", "Service"})

    def test_public_rds_config(self):
        host = "moduta-demo-postgres.synthetic.ap-northeast-2.rds.amazonaws.com"
        for uid, u in UNITS.items():
            if not u.db:
                with self.assertRaises(ValueError):
                    public_db(uid, host, host)
                continue
            cm = public_db(uid, host, host)
            v.validate_documents([cm], v.schemas())
            self.assertEqual(cm["metadata"]["namespace"], u.namespace)
            self.assertEqual(set(cm["data"]), {"SPRING_DATASOURCE_URL", "SPRING_FLYWAY_URL"})
            for url in cm["data"].values():
                self.assertEqual(url, f"jdbc:postgresql://{host}:5432/moduta?sslmode=verify-full"
                                 "&sslrootcert=/etc/moduta/ca/rds.pem")
        for bad in ("user@" + host, host + "?password=x", "proxy." + host, host.replace("demo", "sandbox")):
            with self.assertRaises(ValueError):
                public_db(SEOUL, bad, bad)
        with self.assertRaises(ValueError):
            public_db(SEOUL, host.replace("synthetic", "another"), host)

    def test_synthetic_kafka_consumer(self):
        for uid in (SEOUL, DAEJEON, "central/gateway"):
            after = render_candidate(self.files, uid, lab=True)
            for doc in after:
                if doc["kind"] in ("Deployment", "Job"):
                    names = {e["name"] for e in doc["spec"]["template"]["spec"]["containers"][0]["env"]}
                    self.assertEqual(v.LAB_KEY in names, doc["kind"] == "Deployment" and uid != "central/gateway")

    def reject(self, mutate, uid=SEOUL, kind="Deployment"):
        changed = deepcopy(self.candidates[uid])
        obj, = [doc for doc in changed if doc["kind"] == kind]
        pod = obj["spec"]["template"]["spec"]
        mutate(obj, pod, pod["containers"][0])
        with self.assertRaises(ValueError):
            verify_consumers(UNITS[uid], self.baseline[uid], changed)

    def test_no_other_tenant_or_service(self):
        self.reject(lambda o, p, c: o["metadata"].update(namespace="region-002"))
        self.reject(lambda o, p, c: p["volumes"][0]["secret"].update(secretName="station-token-hashes"))
        self.reject(lambda o, p, c: p.update(serviceAccountName="vso-rental-app"))
        self.reject(lambda o, p, c: p.update(automountServiceAccountToken=0))

    def test_no_flyway_swap_or_env_precedence(self):
        self.reject(lambda o, p, c: c["env"].append(dict(name=v.FLYWAY, valueFrom=dict(
            secretKeyRef=dict(key=v.FLYWAY, name="rental-flyway")))))
        self.reject(lambda o, p, c: c.update(envFrom=[dict(secretRef=dict(name="rental-secrets"))]), kind="Job")
        self.reject(lambda o, p, c: c["env"][1]["valueFrom"]["secretKeyRef"].update(name="rental-secrets"), kind="Job")
        self.reject(lambda o, p, c: c["env"].append(dict(name=v.TOKEN, value="override")))
        self.reject(lambda o, p, c: c["env"].append(dict(name=v.DB, value="x")), uid="central/gateway")

    def test_no_hash_mount_drift(self):
        for change in (dict(subPath="old"), dict(readOnly=False), dict(mountPath="/tmp")):
            self.reject(lambda o, p, c: c["volumeMounts"][0].update(change))
