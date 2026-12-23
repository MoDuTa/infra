"""실제 Kustomize 렌더링 결과와 합성 오설정에 대한 회귀 검사."""

import unittest
from copy import deepcopy

from alb_ingress import ALB, validate_ingress
from render_alb import load_services, render
from test_alb_controller import CONFIG


def destination(ingresses, path):
    """검증을 통과한 단일 Prefix 규칙들을 IngressGroup 우선순위로 평가한다."""
    def order(ingress):
        return int(ingress["metadata"]["annotations"][ALB + "group.order"])

    for ingress in sorted(ingresses, key=order):
        rule = ingress["spec"]["rules"][0]["http"]["paths"][0]
        prefix = rule["path"].rstrip("/")
        if path == prefix or path.startswith(prefix + "/"):
            return rule["backend"]["service"]["name"]
    raise AssertionError(f"대상 Service 없음 {path}")


class IngressTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rendered = render("ingress", CONFIG)
        cls.services = load_services()

    def setUp(self):
        self.docs = deepcopy(self.rendered)
        self.fixtures = deepcopy(self.services)
        self.api, self.web = sorted(self.docs, key=lambda doc: doc["metadata"]["name"])

    def reject(self):
        with self.assertRaises(ValueError):
            validate_ingress(self.docs, self.fixtures, CONFIG)

    def reject_annotations(self, changes, name=None):
        for key, value in changes.items():
            with self.subTest(key=key):
                self.docs = deepcopy(self.rendered)
                for doc in self.docs:
                    if name is None or doc["metadata"]["name"] == name:
                        doc["metadata"]["annotations"][ALB + key] = value
                self.reject()

    def test_routing(self):
        validate_ingress(self.docs, self.fixtures, CONFIG)
        routes = {
            "gateway": ["/api", "/api/", "/api/me/rental/", "/api/device/"],
            "admin-web": ["/", "/login", "/seoul", "/seoul/inventory", "/_next/static/", "/apiary", "/apix"],
        }
        for service, paths in routes.items():
            for path in paths:
                with self.subTest(path=path):
                    self.assertEqual(destination([self.web, self.api], path), service)

    def test_no_extra_group_member(self):
        other = deepcopy(self.api)
        other["metadata"]["name"] = "other"
        other["metadata"]["annotations"][ALB + "group.order"] = "1"
        self.docs.append(other)
        self.reject()

    def test_no_missing_web(self):
        self.docs.remove(self.web)
        self.reject()

    def test_different_listener_or_group(self):
        self.reject_annotations({
            "group.name": "other",
            "group.order": "9",
            "listen-ports": '[{"HTTP":81}]',
        }, name="web")

    def test_no_ingress_rewrite(self):
        self.api["metadata"]["annotations"][ALB + "transforms.gateway"] = "[]"
        self.reject()

    def test_no_extra_route(self):
        self.web["spec"]["rules"].extend(deepcopy(self.api["spec"]["rules"]))
        self.reject()

    def test_no_wildcard_api(self):
        self.api["spec"]["rules"][0]["http"]["paths"][0]["path"] = "/api*"
        self.reject()

    def test_no_implicit_security_group(self):
        for doc in self.docs:
            del doc["metadata"]["annotations"][ALB + "security-groups"]
        self.reject()

    def test_no_unapproved_network_or_listener(self):
        self.reject_annotations({
            "subnets": CONFIG["workload_subnet_ids"][0],
            "security-groups": "ALB_SECURITY_GROUP_ID",
            "scheme": "internet-facing",
            "manage-backend-security-group-rules": "true",
            "target-type": "instance",
            "enable-frontend-nlb": "true",
            "inbound-cidrs": "0.0.0.0/0",
        })

    def test_health_check(self):
        self.reject_annotations({
            "healthcheck-path": "/actuator/health/liveness",
            "healthcheck-port": "80",
            "success-codes": "200-399",
            "healthcheck-timeout-seconds": "16",
            "target-group-attributes": "deregistration_delay.timeout_seconds=0",
        }, name="api")

    def test_service_does_not_override_ingress(self):
        self.fixtures[0]["metadata"]["annotations"] = {ALB + "healthcheck-port": "80"}
        self.reject()

    def test_service_namespace(self):
        self.fixtures[0]["metadata"]["namespace"] = "other"
        self.reject()

    def test_no_additional_load_balancer(self):
        self.fixtures[0]["spec"]["type"] = "LoadBalancer"
        self.reject()

    def test_web_ingress_uses_service_port(self):
        self.web["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]["port"]["number"] = 3000
        self.reject()

    def test_web_service_uses_container_port(self):
        web = next(s for s in self.fixtures if s["metadata"]["name"] == "admin-web")
        web["spec"]["ports"][0]["targetPort"] = 80
        self.reject()


if __name__ == "__main__":
    unittest.main()
