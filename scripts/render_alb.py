"""Render one approved demo component offline. Never contact a Kubernetes API."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import yaml

from alb_ingress import ALB, validate_ingress

ROOT = Path(__file__).resolve().parents[1]
DIGESTS = {
    "v3_8_0_full.yaml": "199303facf4bb801414159e11e862dcf22c5084505fa839fe4c106ce59e1fb41",
    "v3_8_0_ingclass.yaml": "90b9750cbab4c65372180c1d5efa46024c1a2f6f0d857eaf6755e512a0078384",
}


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("설정 키가 중복됩니다.")
    return result


def validate_config(config):
    fields = {"cluster_name", "region", "vpc_id", "workload_subnet_ids", "security_group_id", "role_arn"}
    if not isinstance(config, dict) or set(config) != fields:
        raise ValueError("승인된 demo alb_controller 출력 객체가 필요합니다.")

    def valid_id(prefix, value):
        return isinstance(value, str) and re.fullmatch(prefix + r"-([0-9a-f]{8}|[0-9a-f]{17})", value)

    subnets = config["workload_subnet_ids"]
    arn = config["role_arn"]
    if not (
        config["cluster_name"] == "moduta-demo" and config["region"] == "ap-northeast-2"
        and valid_id("vpc", config["vpc_id"]) and valid_id("sg", config["security_group_id"])
        and isinstance(subnets, list) and len(subnets) == 2
        and all(valid_id("subnet", s) for s in subnets) and subnets[0] != subnets[1]
        and isinstance(arn, str) and len(arn) <= 512 and ":role/aws-service-role/" not in arn.lower()
        and re.fullmatch(r"arn:aws:iam::[0-9]{12}:role/([a-zA-Z0-9+=,.@_-]+/)*[a-zA-Z0-9+=,.@_-]{1,64}", arn)
    ):
        raise ValueError("클러스터, 리전, 역할, VPC, 전용 ALB SG와 두 워크로드 서브넷을 확인하세요.")


def verify_upstream(directory):
    for name, digest in DIGESTS.items():
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"공식 매니페스트의 SHA-256이 다릅니다. {name}")


def load_services():
    directory = ROOT / "scripts/fixtures/alb"
    return [yaml.safe_load(p.read_bytes()) for p in sorted(directory.glob("*.yaml"))]


def render(component, config):
    validate_config(config)
    if component not in ("ingress", "controller"):
        raise ValueError("알 수 없는 구성입니다.")
    directory = ROOT / "kubernetes" / component
    if component == "controller":
        verify_upstream(directory / "upstream")

    # 입력값을 YAML 문자열로 이어 붙이지 않고 렌더링된 필드에만 대입한다.
    result = subprocess.run(
        ["kubectl", "kustomize", str(directory)], stdout=subprocess.PIPE,
        check=True, env={**os.environ, "KUBECONFIG": os.devnull},
    )
    documents = list(yaml.safe_load_all(result.stdout))
    if component == "ingress":
        for obj in documents:
            annotations = obj["metadata"]["annotations"]
            if (annotations.get(ALB + "security-groups") != "ALB_SECURITY_GROUP_ID"
                    or annotations.get(ALB + "subnets") != "WORKLOAD_SUBNET_IDS"):
                raise ValueError("고정 SG·서브넷 또는 누락된 자리표시자를 허용하지 않습니다.")
            annotations[ALB + "security-groups"] = config["security_group_id"]
            annotations[ALB + "subnets"] = ",".join(config["workload_subnet_ids"])
        validate_ingress(documents, load_services(), config)
    else:
        deployment, = [d for d in documents if d["kind"] == "Deployment"]
        container, = deployment["spec"]["template"]["spec"]["containers"]
        args = container["args"]
        for flag, placeholder, field in (
            ("--cluster-name", "CLUSTER_NAME", "cluster_name"),
            ("--aws-region", "AWS_REGION", "region"),
            ("--aws-vpc-id", "VPC_ID", "vpc_id"),
        ):
            expected = f"{flag}={placeholder}"
            if [s for s in args if s.split("=")[0] == flag] != [expected]:
                raise ValueError(f"{flag} 인수가 중복되거나 자리표시자가 없습니다.")
            args[args.index(expected)] = f"{flag}={config[field]}"
    return documents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component", required=True, choices=["controller", "ingress"])
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    try:
        config = json.loads(args.config.read_bytes(), object_pairs_hook=unique)
        docs = render(args.component, config)
        sys.stdout.write(yaml.safe_dump_all(docs, sort_keys=False, explicit_start=True, allow_unicode=True))
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError, yaml.YAMLError):
        parser.exit(1, "설정·무결성·Kustomize 검증에 실패해 매니페스트를 출력하지 않습니다.\n")


if __name__ == "__main__":
    main()
