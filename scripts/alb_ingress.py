"""내부 ALB의 두 Ingress와 로컬 Service 계약을 렌더링한 후 대조한다."""

from typing import NamedTuple


class Route(NamedTuple):
    order: str
    path: str
    service: str
    port: int
    target_port: int
    health_path: str


ROUTES = {
    "api": Route("10", "/api", "gateway", 8080, 8080, "/actuator/health/readiness"),
    "web": Route("900", "/", "admin-web", 80, 3000, "/"),
}
ALB = "alb.ingress.kubernetes.io/"


def resources(documents, kind, version, names):
    found = {}
    for doc in documents:
        if not isinstance(doc, dict) or doc.get("kind") != kind or doc.get("apiVersion") != version:
            raise ValueError(f"{version} {kind}만 허용합니다.")
        meta = doc.get("metadata")
        if not isinstance(meta, dict) or meta.get("namespace") != "central":
            raise ValueError(f"{kind} 네임스페이스는 central이어야 합니다.")
        name = meta.get("name")
        if not isinstance(name, str) or name not in names or name in found:
            raise ValueError(f"{kind} 이름이 잘못되었거나 중복됩니다. {name}")
        found[name] = doc
    missing = names - found.keys()
    if missing:
        raise ValueError(f"{kind} 누락 {sorted(missing)}")
    return found


def validate_ingress(documents, services, config):
    """승인된 네트워크 값과 비교하고 임의의 라우팅·인증·SG 주석 추가도 차단한다."""
    ingresses = resources(documents, "Ingress", "networking.k8s.io/v1", set(ROUTES))
    backends = resources(services, "Service", "v1", {route.service for route in ROUTES.values()})
    shared = {
        "group.name": "moduta-demo",
        "scheme": "internal",
        "listen-ports": '[{"HTTP":80}]',
        "target-type": "ip",
        "subnets": ",".join(config["workload_subnet_ids"]),
        "security-groups": config["security_group_id"],
        "manage-backend-security-group-rules": "false",
        "load-balancer-attributes": "idle_timeout.timeout_seconds=75",
        "target-group-attributes": "deregistration_delay.timeout_seconds=75",
        "backend-protocol": "HTTP",
        "healthcheck-protocol": "HTTP",
        "healthcheck-port": "traffic-port",
        "success-codes": "200",
        "healthcheck-interval-seconds": "15",
        "healthcheck-timeout-seconds": "5",
        "healthy-threshold-count": "2",
        "unhealthy-threshold-count": "2",
    }
    for name, route in ROUTES.items():
        ingress = ingresses[name]
        expected = {ALB + key: value for key, value in shared.items()}
        expected[ALB + "group.order"] = route.order
        expected[ALB + "healthcheck-path"] = route.health_path
        annotations = ingress["metadata"].get("annotations")
        if not isinstance(annotations, dict):
            raise ValueError(f"Ingress {name}에 ALB 주석이 필요합니다.")
        changed = set(annotations) - expected.keys()
        changed.update(key for key, value in expected.items() if annotations.get(key) != value)
        if changed:
            raise ValueError(f"Ingress {name}의 ALB 주석을 확인하세요. {sorted(changed)}")

        path = {
            "path": route.path,
            "pathType": "Prefix",
            "backend": {"service": {"name": route.service, "port": {"number": route.port}}},
        }
        if ingress.get("spec") != {"ingressClassName": "alb", "rules": [{"http": {"paths": [path]}}]}:
            raise ValueError(f"Ingress {name}의 클래스, 경로 또는 대상 Service가 다릅니다.")

        # 대상 그룹 설정에는 Service의 ALB 주석이 Ingress의 값보다 우선한다.
        service = backends[route.service]
        if service["metadata"].get("annotations"):
            raise ValueError(f"Service {route.service}에는 별도 주석을 허용하지 않습니다.")
        if service.get("spec") != {
            "type": "ClusterIP",
            "selector": {"app.kubernetes.io/name": route.service},
            "ports": [{"name": "http", "protocol": "TCP", "port": route.port, "targetPort": route.target_port}],
        }:
            raise ValueError(f"Service {route.service}의 유형, Pod 선택자 또는 포트가 다릅니다.")
