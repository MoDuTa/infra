"""Inspect Terraform show -json on stdin without invoking Terraform or AWS."""

import json
import sys
from dataclasses import dataclass


@dataclass
class Replacement:
    address: str
    same_name: bool
    create_first: bool
    remaining_groups: list


def prior_groups(module):
    for resource in module.get("resources", []):
        if resource["mode"] == "managed" and resource["type"] == "aws_eks_node_group":
            yield resource["address"], resource["values"]["cluster_name"]
    for child in module.get("child_modules", []):
        yield from prior_groups(child)


def replacements(plan):
    """Classify replacements within one environment (one AWS account and Region)."""
    # Terraform may omit resource_changes for an empty plan. State JSON uses
    # the same format_version but has a top-level values object instead.
    changes = plan.get("resource_changes", [])
    if (not plan["format_version"].startswith("1.") or plan.get("errored")
            or plan.get("complete") is False or plan.get("deferred_changes")
            or "values" in plan or not isinstance(changes, list)):
        raise ValueError("Unsupported or incomplete plan")

    root = plan.get("prior_state", {}).get("values", {}).get("root_module", {})
    groups = dict(prior_groups(root))
    clusters = []
    for resource in changes:
        if resource["mode"] != "managed":
            continue
        if resource["type"] not in ("aws_eks_cluster", "aws_eks_node_group"):
            continue
        change = resource["change"]
        actions = change["actions"]
        if not isinstance(actions, list) or not actions:
            raise ValueError("Missing actions")
        address = resource["address"]
        if resource["type"] == "aws_eks_cluster" and actions in (
            ["delete", "create"], ["create", "delete"]
        ):
            clusters.append(resource)
        elif resource["type"] == "aws_eks_node_group" and change["before"] is not None:
            # A zero desired size still leaves the group attached. A move may
            # change its Terraform address without changing its AWS identity.
            groups.pop(resource.get("previous_address", address), None)
            if actions[0] != "delete":
                groups[address] = change["before"]["cluster_name"]

    results = []
    for resource in clusters:
        change = resource["change"]
        old = change["before"]["name"]
        new = change["after"]["name"]
        if not old or not new:
            raise ValueError("Unknown cluster name")
        results.append(Replacement(
            address=resource["address"],
            same_name=old == new,
            create_first=change["actions"][0] == "create",
            remaining_groups=sorted(addr for addr, name in groups.items() if name == old),
        ))
    return results


def main(stream):
    try:
        findings = replacements(json.load(stream))
    except (ValueError, KeyError, AttributeError, TypeError, IndexError):
        print("계획 형식이나 교체 대상을 확인할 수 없습니다. 전체 JSON 계획을 확인하세요.", file=sys.stderr)
        return 2

    for finding in findings:
        print(f"{finding.address} 교체 감지. 일반 배포를 중단하고 EKS 교체 절차를 확인하세요.")
        if finding.same_name and finding.create_first:
            print("동일 이름의 클러스터를 먼저 만들 수 없습니다.")
        if finding.remaining_groups:
            print("선삭제가 확인되지 않은 기존 노드 그룹")
            for address in finding.remaining_groups:
                print(f"  {address}")
        else:
            print("실제 노드 그룹 삭제 완료 여부는 별도로 확인하세요.")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin))
