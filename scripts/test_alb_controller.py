"""Offline checks for the controller, its installation and rendering inputs."""

import json
import tempfile
import unittest
from pathlib import Path

import yaml
from jsonschema import ValidationError

from alb_schema import validate_documents, validators
from render_alb import load_services, render, unique, validate_config, verify_upstream

CONFIG = {
    "cluster_name": "moduta-demo",
    "region": "ap-northeast-2",
    "vpc_id": "vpc-00000001",
    "workload_subnet_ids": ["subnet-00000002", "subnet-00000001"],
    "security_group_id": "sg-00000031",
    "role_arn": "arn:aws:iam::000000000000:role/ops/lbc",
}
NAME = "aws-load-balancer-controller"


class ControllerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifests = render("controller", CONFIG)
        cls.docs = {doc["kind"]: doc for doc in cls.manifests}
        cls.deployment = cls.docs["Deployment"]["spec"]
        cls.pod = cls.deployment["template"]["spec"]
        cls.container, = cls.pod["containers"]

    def test_official_dependencies(self):
        self.assertCountEqual([doc["kind"] for doc in self.manifests], [
            "CustomResourceDefinition", "CustomResourceDefinition", "Deployment", "Service",
            "Role", "ClusterRole", "RoleBinding", "ClusterRoleBinding", "ServiceAccount",
            "Certificate", "Issuer", "IngressClassParams", "IngressClass",
            "MutatingWebhookConfiguration", "ValidatingWebhookConfiguration",
        ])
        self.assertEqual({doc["metadata"]["name"] for doc in self.manifests
                          if doc["kind"] == "CustomResourceDefinition"}, {
            "ingressclassparams.elbv2.k8s.aws", "targetgroupbindings.elbv2.k8s.aws",
        })
        self.assertEqual(self.container["image"], f"public.ecr.aws/eks/{NAME}:v3.8.0")

    def test_pod_identity_and_rbac(self):
        sa = self.docs["ServiceAccount"]["metadata"]
        self.assertEqual((sa["namespace"], sa["name"]), ("kube-system", NAME))
        self.assertNotIn("eks.amazonaws.com/role-arn", sa.get("annotations", {}))
        self.assertEqual(self.pod["serviceAccountName"], NAME)
        for kind in ["Role", "ClusterRole"]:
            binding = self.docs[kind + "Binding"]
            self.assertEqual(binding["subjects"], [
                {"kind": "ServiceAccount", "name": NAME, "namespace": "kube-system"}
            ])
            self.assertEqual(binding["roleRef"]["kind"], kind)
            self.assertEqual(binding["roleRef"]["name"], self.docs[kind]["metadata"]["name"])
            for rule in self.docs[kind]["rules"]:
                self.assertNotIn("*", rule["verbs"] + rule["apiGroups"] + rule["resources"])
                self.assertFalse({"secrets", "configmaps"} & set(rule["resources"]))
        upstream = Path(__file__).resolve().parents[1] / "kubernetes/controller/upstream/v3_8_0_full.yaml"
        original = next(d for d in yaml.safe_load_all(upstream.read_bytes()) if d["kind"] == "ClusterRole")
        self.assertLess(permissions(self.docs["ClusterRole"]), permissions(original))

    def test_network_and_feature_flags(self):
        self.assertCountEqual(self.container["args"], [
            "--cluster-name=moduta-demo", "--aws-region=ap-northeast-2", "--aws-vpc-id=vpc-00000001",
            "--ingress-class=alb", "--disable-ingress-class-annotation=true",
            "--enable-backend-security-group=false", "--enable-manage-backend-security-group-rules=false",
            "--enable-waf=false", "--enable-wafv2=false", "--enable-shield=false",
            "--feature-gates=EnableServiceController=false,ALBGatewayAPI=false,NLBGatewayAPI=false,LBCapacityReservation=false",
        ])
        self.assertEqual(self.container["env"], [{"name": "AWS_EC2_METADATA_DISABLED", "value": "true"}])

    def test_single_worker_and_rolling_update(self):
        self.assertEqual(self.deployment["replicas"], 2)
        self.assertEqual(self.deployment["strategy"]["rollingUpdate"], {"maxUnavailable": 0, "maxSurge": 1})
        self.assertEqual(self.pod["nodeSelector"], {"moduta.io/role": "platform"})
        affinity = self.pod["affinity"]["podAntiAffinity"]
        self.assertEqual(list(affinity), ["preferredDuringSchedulingIgnoredDuringExecution"])
        self.assertEqual(affinity["preferredDuringSchedulingIgnoredDuringExecution"][0]["podAffinityTerm"]
                         ["topologyKey"], "kubernetes.io/hostname")
        for field in ["requests", "limits"]:
            self.assertEqual(set(self.container["resources"][field]), {"cpu", "memory"})
        for probe, path in [("livenessProbe", "/healthz"), ("readinessProbe", "/readyz")]:
            get = self.container[probe]["httpGet"]
            self.assertEqual((get["port"], get["path"]), (61779, path))

    def test_webhook_tls_and_ports(self):
        service = self.docs["Service"]
        name = service["metadata"]["name"]
        self.assertEqual(service["spec"].get("type", "ClusterIP"), "ClusterIP")
        self.assertEqual(service["spec"]["selector"], self.deployment["template"]["metadata"]["labels"])
        self.assertEqual(service["spec"]["ports"], [{"port": 443, "targetPort": 9443}])
        self.assertEqual(self.container["ports"][0]["containerPort"], 9443)
        cert = self.docs["Certificate"]
        self.assertIn(name + ".kube-system.svc", cert["spec"]["dnsNames"])
        self.assertEqual(cert["spec"]["issuerRef"]["name"], self.docs["Issuer"]["metadata"]["name"])
        self.assertEqual(cert["spec"]["secretName"], self.pod["volumes"][0]["secret"]["secretName"])
        self.assertEqual(self.container["volumeMounts"][0]["name"], self.pod["volumes"][0]["name"])
        for kind, handlers in [
            ("MutatingWebhookConfiguration", {"mpod", "mtargetgroupbinding"}),
            ("ValidatingWebhookConfiguration", {"vingressclassparams", "vtargetgroupbinding", "vingress"}),
        ]:
            doc = self.docs[kind]
            self.assertEqual(doc["metadata"]["annotations"]["cert-manager.io/inject-ca-from"],
                             "kube-system/" + cert["metadata"]["name"])
            self.assertEqual({h["name"].split(".")[0] for h in doc["webhooks"]}, handlers)
            for hook in doc["webhooks"]:
                target = hook["clientConfig"]["service"]
                self.assertEqual((target["namespace"], target["name"], target.get("port", 443)),
                                 ("kube-system", name, 443))

    def test_ingress_webhook_namespace_scope(self):
        name = "vingress.elbv2.k8s.aws"
        validating = [doc for doc in self.manifests if doc["kind"] == "ValidatingWebhookConfiguration"]
        self.assertEqual(len(validating), 1)
        matches = [hook for hook in validating[0]["webhooks"] if hook["name"] == name]
        self.assertEqual(len(matches), 1)
        selector = matches[0].get("namespaceSelector")
        label = "kubernetes.io/metadata.name"
        self.assertEqual(selector, {"matchLabels": {label: "central"}})
        self.assertEqual(selector, self.docs["IngressClassParams"]["spec"]["namespaceSelector"])
        for namespace in ("central", "region-001", "region-002", "kube-system", "default", "region-999"):
            with self.subTest(namespace=namespace):
                labels = {label: namespace}
                selected = selector["matchLabels"].items() <= labels.items()
                self.assertEqual(selected, namespace == "central")

        # 고정된 공식 원본과 대조해 선택자 외의 규칙, 실패 정책, 서비스 연결 변경을 탐지한다.
        upstream = Path(__file__).resolve().parents[1] / "kubernetes/controller/upstream/v3_8_0_full.yaml"
        retained = {
            "ValidatingWebhookConfiguration": {
                name, "vingressclassparams.elbv2.k8s.aws", "vtargetgroupbinding.elbv2.k8s.aws",
            },
            "MutatingWebhookConfiguration": {"mpod.elbv2.k8s.aws", "mtargetgroupbinding.elbv2.k8s.aws"},
        }
        for doc in yaml.safe_load_all(upstream.read_bytes()):
            kind = doc["kind"]
            if kind in retained:
                expected = [hook for hook in doc["webhooks"] if hook["name"] in retained[kind]]
                for hook in expected:
                    if hook["name"] == name:
                        hook["namespaceSelector"] = selector
                self.assertCountEqual(self.docs[kind]["webhooks"], expected)

    def test_private_ingress_class(self):
        spec = self.docs["IngressClass"]["spec"]
        self.assertEqual((self.docs["IngressClass"]["metadata"]["name"], spec["controller"]),
                         ("alb", "ingress.k8s.aws/alb"))
        params = self.docs["IngressClassParams"]
        self.assertEqual(spec["parameters"]["name"], params["metadata"]["name"])
        self.assertEqual(params["spec"], {
            "scheme": "internal", "targetType": "ip",
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "central"}},
        })

    def test_schema_validation(self):
        docs = self.manifests + render("ingress", CONFIG) + load_services()
        schemas = validators(self.manifests)
        validate_documents(docs, schemas)
        # 검증기가 잘못된 기본 리소스와 CRD 입력을 모두 거부하는지 확인한다.
        for kind, bad in [("Deployment", {"replicas": "two"}), ("IngressClassParams", {"scheme": "external"})]:
            obj = self.docs[kind]
            with self.subTest(kind=kind), self.assertRaises(ValidationError):
                validate_documents([dict(obj, spec={**obj["spec"], **bad})], schemas)

    def test_missing_or_invalid_config(self):
        for key in CONFIG:
            for invalid in [{k: v for k, v in CONFIG.items() if k != key}, {**CONFIG, key: None}]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    validate_config(invalid)
        for field, invalid in [
            ("region", "ap-southeast-2"), ("cluster_name", "moduta-sandbox"),
            ("vpc_id", "vpc-REQUIRED"), ("security_group_id", "sg-00000001,sg-00000002"),
            ("security_group_id", ""), ("security_group_id", "default"),
            ("workload_subnet_ids", ["subnet-00000001"] * 2),
            ("workload_subnet_ids", ["subnet-00000001"]), ("role_arn", "not-an-arn"),
        ]:
            with self.subTest(key=field), self.assertRaises(ValueError):
                validate_config({**CONFIG, field: invalid})
        with self.assertRaises(ValueError):
            json.loads('{"security_group_id":null,"security_group_id":"sg-00000001"}', object_pairs_hook=unique)

    def test_tampered_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "v3_8_0_full.yaml").write_text("kind: Secret")
            with self.assertRaises(ValueError):
                verify_upstream(path)


def permissions(role):
    return {(group, resource, verb) for rule in role["rules"] for group in rule["apiGroups"]
            for resource in rule["resources"] for verb in rule["verbs"]}


if __name__ == "__main__":
    unittest.main()
