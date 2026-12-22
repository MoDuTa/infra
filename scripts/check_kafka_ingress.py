"""Compare independent Kafka approval with two complete AWS CLI JSON results offline."""

import argparse
import json
import re
import sys


class Mismatch(Exception):
    """Only fixed diagnostics, never the supplied identifiers or rule contents."""


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def load(stream):
    def invalid_number(_):
        raise ValueError

    return json.load(stream, object_pairs_hook=unique_object, parse_constant=invalid_number)


def complete_list(response, key):
    # AWS CLI JSON after automatic pagination. Never default a failed lookup to [].
    if (not isinstance(response, dict) or response.keys() - {key, "NextToken"}
            or response.get("NextToken") is not None or not isinstance(response[key], list)):
        raise ValueError
    return response[key]


def group_id(value):
    if not re.fullmatch(r"sg-(?:[0-9a-f]{8}|[0-9a-f]{17})", value):
        raise ValueError
    return value


def approval_scope(approval):
    if not isinstance(approval, dict) or set(approval) != {
        "account_id", "region", "security_group_id", "client_security_group_ids"
    }:
        raise ValueError
    owner, region = approval["account_id"], approval["region"]
    target = group_id(approval["security_group_id"])
    clients = approval["client_security_group_ids"]
    if (not re.fullmatch(r"[0-9]{12}", owner)
            or region not in ("ap-southeast-2", "ap-northeast-2")
            or not isinstance(clients, dict)):
        raise ValueError
    allowed = set()
    for name, source in clients.items():
        if (not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
                or group_id(source) == target or source in allowed):
            raise ValueError
        allowed.add(source)
    return owner, region, target, allowed


def check_port(rule):
    start, end = rule["FromPort"], rule["ToPort"]
    if type(start) is not int or type(end) is not int:
        raise ValueError
    if start != 9092 or end != 9092:
        raise Mismatch("Kafka 수신 포트가 9092 단일 포트와 다릅니다.")


def check_ingress(rule, sources, owner, allowed, seen):
    if rule["IpProtocol"] != "tcp":
        raise Mismatch("TCP 이외의 Kafka 수신 규칙이 있습니다.")
    check_port(rule)
    if not isinstance(sources, list) or not sources:
        raise ValueError
    for ref in sources:
        source = group_id(ref["GroupId"])
        if ref["UserId"] != owner or source not in allowed or source in seen:
            raise Mismatch("미승인 또는 중복된 Kafka 수신 소스가 있습니다.")
        seen.add(source)


def permission_sources(permission):
    # DescribeSecurityGroups groups multiple sources under one protocol/port pair.
    fields = ("UserIdGroupPairs", "IpRanges", "Ipv6Ranges", "PrefixListIds")
    if not all(isinstance(permission[key], list) for key in fields):
        raise ValueError
    count = sum(len(permission[key]) for key in fields)
    if not count or not isinstance(permission["IpProtocol"], str) or not permission["IpProtocol"]:
        raise ValueError
    return count


def check(approval, groups, rules):
    owner, region, target, allowed = approval_scope(approval)
    arn = f"arn:aws:ec2:{region}:{owner}:"
    # An empty DescribeSecurityGroupRules response alone does not identify a group.
    group, = complete_list(groups, "SecurityGroups")
    if (group["OwnerId"] != owner or group["GroupId"] != target
            or group["SecurityGroupArn"] != arn + "security-group/" + target
            or not isinstance(group["IpPermissions"], list)
            or not isinstance(group["IpPermissionsEgress"], list)):
        raise ValueError

    actual, rule_ids = set(), set()
    egress_count = 0
    for rule in complete_list(rules, "SecurityGroupRules"):
        rule_id = rule["SecurityGroupRuleId"]
        if (not re.fullmatch(r"sgr-[0-9a-f]{17}", rule_id) or rule_id in rule_ids
                or rule["GroupId"] != target or rule["GroupOwnerId"] != owner
                or rule["SecurityGroupRuleArn"] != arn + "security-group-rule/" + rule_id
                or type(rule["IsEgress"]) is not bool):
            raise ValueError
        rule_ids.add(rule_id)
        if rule["IsEgress"]:
            # Count complete entries only. Egress destinations are not an ingress allowlist.
            destinations = ("ReferencedGroupInfo", "CidrIpv4", "CidrIpv6", "PrefixListId")
            if (not isinstance(rule["IpProtocol"], str) or not rule["IpProtocol"]
                    or sum(bool(rule.get(key)) for key in destinations) != 1):
                raise ValueError
            egress_count += 1
            continue
        if any(key in rule for key in ("CidrIpv4", "CidrIpv6", "PrefixListId")):
            raise Mismatch("Kafka 수신에 CIDR 또는 접두사 목록이 남아 있습니다.")
        check_ingress(rule, [rule["ReferencedGroupInfo"]], owner, allowed, actual)

    # Cross-check the second view even when a partial export has lost its token.
    grouped = set()
    for permission in group["IpPermissions"]:
        if permission_sources(permission) != len(permission["UserIdGroupPairs"]):
            raise Mismatch("전용 SG에 소스 SG 이외의 수신 규칙이 있습니다.")
        check_ingress(permission, permission["UserIdGroupPairs"], owner, allowed, grouped)
    expected_egress = sum(permission_sources(p) for p in group["IpPermissionsEgress"])
    if grouped != actual or egress_count != expected_egress:
        raise ValueError
    if actual != allowed:
        raise Mismatch("승인된 Kafka 수신 규칙이 누락됐습니다.")


def main(approval_stream, group_stream, rules_stream):
    try:
        check(load(approval_stream), load(group_stream), load(rules_stream))
    except Mismatch as error:
        print(error, file=sys.stderr)
        return 1
    except (ValueError, KeyError, TypeError, OSError, RecursionError):
        print("승인 정보, 조회 대상 또는 전체 규칙을 확인할 수 없습니다. 다시 조회하세요.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approval", required=True, help="Independent approval JSON file")
    parser.add_argument("--group", required=True, help="DescribeSecurityGroups JSON file")
    args = parser.parse_args()
    try:
        with open(args.approval, "rb") as approved, open(args.group, "rb") as observed:
            sys.exit(main(approved, observed, sys.stdin.buffer))
    except OSError:
        parser.exit(2, "승인 또는 SG 조회 파일을 읽을 수 없습니다.\n")
