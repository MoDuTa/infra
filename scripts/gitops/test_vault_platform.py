"""고정 Helm 배포물의 실제 렌더링과 CRD를 사용한 오프라인 회귀 검사."""

import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from catalog import dump
from manifests import documents
from vault_contract import bundle
from vault_platform import (API, CHARTS, VSO, VSO_ACCOUNT, archive, render,
                            validate_platform, validate_vso, workload)


class VaultPlatform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = render("server")
        cls.operator = render("operator")
        cls.resources = {r["kind"]: r for r in bundle()["resources"] if r["apiVersion"] == API}

    def test_archives_must_match_even_after_schema_is_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            for component, (name, version, _, _) in CHARTS.items():
                path = Path(tmp) / f"{name}-{version}.tgz"
                path.write_bytes(archive(component) + b"extra")
                with self.subTest(component), patch.dict(os.environ, VAULT_CHART_DIR=tmp):
                    with self.assertRaisesRegex(ValueError, "SHA-256"):
                        if component == "operator":
                            validate_vso(self.resources["VaultAuth"])
                        else:
                            render(component)

    def test_corrupt_chart_never_invokes_helm(self):
        name, version, _, _ = CHARTS["server"]
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / f"{name}-{version}.tgz").write_bytes(b"damaged")
            with patch.dict(os.environ, VAULT_CHART_DIR=tmp), patch("vault_platform.subprocess.check_output") as cli:
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    render("server")
                cli.assert_not_called()

    def test_only_reviewed_platform_objects(self):
        for component, data in (("server", self.server), ("operator", self.operator)):
            validate_platform(component, documents("---\n".join(dump(obj) for obj in data)))
            self.assertFalse({"Secret", "Job", "Ingress", "DaemonSet"} & {x["kind"] for x in data})

    def test_server_privileges(self):
        role, = [item for item in self.server if item["kind"] == "ClusterRole"]
        self.assertEqual(role["rules"], [dict(apiGroups=["authentication.k8s.io"],
                                              resources=["tokenreviews"], verbs=["create"])])

    def test_operator_watch_and_local_cache_boundaries(self):
        role, = [item for item in self.operator if item["kind"] == "ClusterRole"]
        for rule in role["rules"]:
            self.assertLessEqual(set(rule["verbs"]), {"get", "list", "watch"})
            self.assertNotIn("serviceaccounts/token", rule["resources"])
        local, = [item for item in self.operator if item["kind"] == "Role"]
        self.assertEqual(local["metadata"]["namespace"], VSO)
        self.assertTrue(any("deletecollection" in r["verbs"] for r in local["rules"]))
        for item in self.operator:
            if "subjects" in item:
                self.assertEqual(item["subjects"], [dict(kind="ServiceAccount", name=VSO_ACCOUNT, namespace=VSO)])

    def test_no_global_writes_or_restart(self):
        for resource in ("secrets", "serviceaccounts/token", "deployments"):
            data = deepcopy(self.operator)
            role, = [item for item in data if item["kind"] == "ClusterRole"]
            role["rules"].append(dict(apiGroups=[""], resources=[resource], verbs=["create"]))
            with self.subTest(resource), self.assertRaisesRegex(ValueError, "RBAC"):
                validate_platform("operator", data)

    def test_no_external_address(self):
        for service_type in ("LoadBalancer", "NodePort"):
            data = deepcopy(self.server)
            service = next(item for item in data if item["kind"] == "Service")
            service["spec"]["type"] = service_type
            with self.subTest(service_type), self.assertRaisesRegex(ValueError, "외부"):
                validate_platform("server", data)

    def test_network_policy_requires_namespace_and_pod(self):
        data = deepcopy(self.server)
        workload(data, "NetworkPolicy")["ingress"][0]["from"][0].pop("podSelector")
        with self.assertRaisesRegex(ValueError, "수신"):
            validate_platform("server", data)

    def test_tls_checks_include_cli_readiness(self):
        for mode in ("cert", "probe", "mount", "listener"):
            data = deepcopy(self.server)
            container = workload(data, "StatefulSet")["template"]["spec"]["containers"][0]
            if mode == "cert":
                container["env"].append(dict(name="VAULT_SKIP_VERIFY", value="true"))
            elif mode == "probe":
                container["readinessProbe"]["exec"]["command"].append("-tls-skip-verify")
            elif mode == "mount":
                tls = next(m for m in container["volumeMounts"] if m["name"] == "server-tls")
                tls["readOnly"] = False
            else:
                config = next(obj["data"] for obj in data if obj["kind"] == "ConfigMap")
                key = "extraconfig-from-values.hcl"
                config[key] = config[key].replace("tls_disable = 0", "tls_disable = 1")
            with self.subTest(mode), self.assertRaises(ValueError):
                validate_platform("server", data)

    def test_both_pvcs_are_required(self):
        for i in (0, 1):
            data = deepcopy(self.server)
            workload(data, "StatefulSet")["volumeClaimTemplates"][i]["spec"]["storageClassName"] = "standard"
            with self.subTest(i), self.assertRaisesRegex(ValueError, "영속"):
                validate_platform("server", data)

    def test_reject_unpinned_or_over_budget(self):
        for component, original, kind in (("server", self.server, "StatefulSet"),
                                          ("operator", self.operator, "Deployment")):
            for mode in ("image", "placement", "resources"):
                data = deepcopy(original)
                pod = workload(data, kind)["template"]["spec"]
                if mode == "image":
                    pod["containers"][0]["image"] = "invalid.example/image:latest"
                elif mode == "placement":
                    pod["nodeSelector"]["moduta.io/role"] = "central"
                else:
                    pod["containers"][0]["resources"]["requests"]["cpu"] = "900m"
                with self.subTest(component=component, mode=mode), self.assertRaises(ValueError):
                    validate_platform(component, data)

    def test_operator_no_plaintext_cache_or_defaults(self):
        for arg in ("--client-cache-persistence-model=direct-unencrypted",
                    "--global-vault-auth-options=allow-default-globals"):
            data = deepcopy(self.operator)
            workload(data, "Deployment")["template"]["spec"]["containers"][0]["args"].append(arg)
            with self.subTest(arg), self.assertRaisesRegex(ValueError, "캐시"):
                validate_platform("operator", data)

    def test_official_crds_and_contract(self):
        self.assertEqual(len(render("crds")), 8)
        self.assertEqual(set(self.resources), {"VaultAuth", "VaultConnection", "VaultStaticSecret"})
        for document in self.resources.values():
            validate_vso(document)

    def test_reject_unknown_kind_version_status(self):
        for change in (dict(kind="VaultDynamicSecret"), dict(apiVersion="secrets.hashicorp.com/v1"),
                       dict(status={})):
            with self.subTest(change), self.assertRaises(ValueError):
                validate_vso(dict(self.resources["VaultAuth"], **change))

    def test_token_request_minimum_from_crd(self):
        auth = deepcopy(self.resources["VaultAuth"])
        auth["spec"]["kubernetes"]["tokenExpirationSeconds"] = 599
        with self.assertRaisesRegex(ValueError, "CRD"):
            validate_vso(auth)

    def test_tls_field_required_by_crd(self):
        connection = deepcopy(self.resources["VaultConnection"])
        connection["spec"].pop("skipTLSVerify")
        with self.assertRaisesRegex(ValueError, "CRD"):
            validate_vso(connection)

    def test_reject_misplaced_transformation_field(self):
        for level in ("spec", "destination", "transformation"):
            resource = deepcopy(self.resources["VaultStaticSecret"])
            spec = resource["spec"]
            dest = spec["destination"]
            transform = dest["transformation"]
            if level == "transformation":
                transform["excludeRaw"] = "true"
            else:
                target = spec if level == "spec" else dest
                target["excludeRaw"] = transform.pop("excludeRaw")
            with self.subTest(level), self.assertRaisesRegex(ValueError, "CRD"):
                validate_vso(resource)
