"""Synthetic approvals and complete EC2 JSON responses only. No AWS calls."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from check_kafka_ingress import main


OWNER = "111111111111"
OTHER_OWNER = "222222222222"
BROKER = "sg-00000000000000001"
RENTAL = "sg-00000000000000002"
STATION = "sg-00000000000000003"
OTHER = "sg-00000000000000004"


def snapshot(*sources, approved=None, region="ap-northeast-2"):
    """Keep the approval independent of the observed, possibly empty, source list."""
    arn = f"arn:aws:ec2:{region}:{OWNER}:"
    approval = {
        "account_id": OWNER, "region": region, "security_group_id": BROKER,
        "client_security_group_ids": {} if approved is None else approved,
    }
    ports = {"IpProtocol": "tcp", "FromPort": 9092, "ToPort": 9092}
    pairs = [{"GroupId": source, "UserId": OWNER} for source in sources]
    permission = dict(ports, UserIdGroupPairs=pairs, IpRanges=[], Ipv6Ranges=[], PrefixListIds=[])
    group = {
        "GroupId": BROKER, "OwnerId": OWNER, "SecurityGroupArn": arn + "security-group/" + BROKER,
        "IpPermissions": [permission] if pairs else [], "IpPermissionsEgress": [],
    }
    rules = []
    for i, pair in enumerate(pairs, 1):
        rule_id = f"sgr-{i:017x}"
        rules.append(dict(
            ports, GroupId=BROKER, GroupOwnerId=OWNER, IsEgress=False,
            SecurityGroupRuleId=rule_id, SecurityGroupRuleArn=arn + "security-group-rule/" + rule_id,
            ReferencedGroupInfo=pair.copy(),
        ))
    return approval, {"SecurityGroups": [group]}, {"SecurityGroupRules": rules}


def single():
    return snapshot(RENTAL, approved={"rental": RENTAL})


def replace_source(data, rule_key, value, list_key, item_key):
    _, groups, rules = data
    permission = groups["SecurityGroups"][0]["IpPermissions"][0]
    permission["UserIdGroupPairs"].pop()
    permission[list_key].append({item_key: value})
    rule = rules["SecurityGroupRules"][-1]
    del rule["ReferencedGroupInfo"]
    rule[rule_key] = value


def exit_code(*inputs):
    streams = [io.StringIO(item if isinstance(item, str) else json.dumps(item)) for item in inputs]
    with redirect_stderr(io.StringIO()):
        return main(*streams)


class KafkaIngressTests(unittest.TestCase):
    def test_empty_approval_and_confirmed_empty_group(self):
        self.assertEqual(exit_code(*snapshot()), 0)

    def test_one_approved_source_in_each_region(self):
        for region in ("ap-southeast-2", "ap-northeast-2"):
            with self.subTest(region=region):
                self.assertEqual(exit_code(*snapshot(RENTAL, approved={"rental": RENTAL}, region=region)), 0)

    def test_grouped_sources_and_flat_rules_in_different_order(self):
        data = snapshot(STATION, RENTAL, approved={"rental": RENTAL, "station": STATION})
        data[2]["SecurityGroupRules"].reverse()
        self.assertEqual(exit_code(*data), 0)

    def test_empty_approval_rejects_vpc_cidr(self):
        data = snapshot(OTHER)
        replace_source(data, "CidrIpv4", "10.42.0.0/16", "IpRanges", "CidrIp")
        self.assertEqual(exit_code(*data), 1)

    def test_extra_non_sg_source_alongside_approved_sg(self):
        for source in [
            ("CidrIpv4", "0.0.0.0/0", "IpRanges", "CidrIp"),
            ("CidrIpv4", "10.42.0.0/16", "IpRanges", "CidrIp"),
            ("CidrIpv6", "::/0", "Ipv6Ranges", "CidrIpv6"),
            ("PrefixListId", "pl-00000000000000001", "PrefixListIds", "PrefixListId"),
        ]:
            with self.subTest(source=source):
                data = snapshot(RENTAL, OTHER, approved={"rental": RENTAL})
                replace_source(data, *source)
                self.assertEqual(exit_code(*data), 1)

    def test_unauthorized_sg_even_when_count_matches(self):
        self.assertEqual(exit_code(*snapshot(OTHER, approved={"rental": RENTAL})), 1)

    def test_extra_sg_and_self_reference(self):
        for source in (OTHER, BROKER):
            with self.subTest(source=source):
                self.assertEqual(exit_code(*snapshot(RENTAL, source, approved={"rental": RENTAL})), 1)

    def test_missing_approved_source(self):
        self.assertEqual(exit_code(*snapshot(approved={"rental": RENTAL})), 1)
        self.assertEqual(exit_code(*snapshot(RENTAL, approved={"rental": RENTAL, "station": STATION})), 1)

    def test_repeated_source_with_distinct_rule_ids(self):
        self.assertEqual(exit_code(*snapshot(RENTAL, RENTAL, approved={"rental": RENTAL})), 1)

    def test_same_source_id_with_foreign_owner(self):
        approval, groups, rules = single()
        groups["SecurityGroups"][0]["IpPermissions"][0]["UserIdGroupPairs"][0]["UserId"] = OTHER_OWNER
        rules["SecurityGroupRules"][0]["ReferencedGroupInfo"]["UserId"] = OTHER_OWNER
        self.assertEqual(exit_code(approval, groups, rules), 1)

    def test_wrong_port_range_and_protocol(self):
        for change in [
            {"FromPort": 22, "ToPort": 22}, {"FromPort": 9093, "ToPort": 9093},
            {"FromPort": 9091}, {"ToPort": 9094}, {"IpProtocol": "udp"}, {"IpProtocol": "-1"},
        ]:
            with self.subTest(change=change):
                approval, groups, rules = single()
                groups["SecurityGroups"][0]["IpPermissions"][0].update(change)
                rules["SecurityGroupRules"][0].update(change)
                self.assertEqual(exit_code(approval, groups, rules), 1)

    def test_egress_is_not_ingress_but_must_be_accounted_for(self):
        data = snapshot(OTHER)
        replace_source(data, "CidrIpv4", "0.0.0.0/0", "IpRanges", "CidrIp")
        group = data[1]["SecurityGroups"][0]
        group["IpPermissionsEgress"].append(group["IpPermissions"].pop())
        data[2]["SecurityGroupRules"][0]["IsEgress"] = True
        self.assertEqual(exit_code(*data), 0)
        address = data[2]["SecurityGroupRules"][0].pop("CidrIpv4")
        self.assertEqual(exit_code(*data), 2)
        data[2]["SecurityGroupRules"][0]["CidrIpv4"] = address
        data[2]["SecurityGroupRules"].clear()
        self.assertEqual(exit_code(*data), 2)

    def test_group_view_required_even_without_rules(self):
        for groups in ([], [None], [snapshot()[1]["SecurityGroups"][0]] * 2):
            with self.subTest(groups=groups):
                approval, _, rules = snapshot()
                self.assertEqual(exit_code(approval, {"SecurityGroups": groups}, rules), 2)

    def test_wrong_target_even_without_rules(self):
        for change in [
            {"GroupId": OTHER}, {"OwnerId": OTHER_OWNER},
            {"SecurityGroupArn": f"arn:aws:ec2:ap-southeast-2:{OWNER}:security-group/{BROKER}"},
        ]:
            with self.subTest(change=change):
                approval, groups, rules = snapshot()
                groups["SecurityGroups"][0].update(change)
                self.assertEqual(exit_code(approval, groups, rules), 2)

    def test_wrong_rule_scope(self):
        for change in [
            {"GroupId": OTHER}, {"GroupOwnerId": OTHER_OWNER},
            {"SecurityGroupRuleArn": f"arn:aws:ec2:ap-southeast-2:{OWNER}:security-group-rule/sgr-00000000000000001"},
            {"SecurityGroupRuleId": "sgr-00000000000000002"},
        ]:
            with self.subTest(change=change):
                data = single()
                data[2]["SecurityGroupRules"][0].update(change)
                self.assertEqual(exit_code(*data), 2)

    def test_pagination_token_in_either_view(self):
        for index in (1, 2):
            with self.subTest(index=index):
                data = snapshot()
                data[index]["NextToken"] = "more-results"
                self.assertEqual(exit_code(*data), 2)

    def test_failed_or_truncated_lookup_is_never_empty_success(self):
        for index in (1, 2):
            for extra in ({"Error": {"Code": "AccessDenied"}}, {"IsTruncated": True}):
                with self.subTest(index=index, extra=extra):
                    data = snapshot()
                    data[index].update(extra)
                    self.assertEqual(exit_code(*data), 2)

    def test_partial_response_without_token(self):
        for index in (1, 2):
            with self.subTest(index=index):
                data = list(single())
                data[index] = snapshot()[index]
                self.assertEqual(exit_code(*data), 2)

    def test_missing_or_mistyped_result_arrays(self):
        for index, key in ((1, "SecurityGroups"), (2, "SecurityGroupRules")):
            for invalid in ({}, {key: None}, {key: {}}, {key: "[]"}):
                with self.subTest(index=index, invalid=invalid):
                    data = list(snapshot())
                    data[index] = invalid
                    self.assertEqual(exit_code(*data), 2)

    def test_permission_shape_must_be_complete(self):
        for key in ("IpRanges", "Ipv6Ranges", "PrefixListIds", "UserIdGroupPairs"):
            with self.subTest(key=key):
                data = single()
                del data[1]["SecurityGroups"][0]["IpPermissions"][0][key]
                self.assertEqual(exit_code(*data), 2)

    def test_duplicate_rule_id_with_two_different_sources(self):
        data = snapshot(RENTAL, STATION, approved={"rental": RENTAL, "station": STATION})
        first, second = data[2]["SecurityGroupRules"]
        for field in ("SecurityGroupRuleId", "SecurityGroupRuleArn"):
            second[field] = first[field]
        self.assertEqual(exit_code(*data), 2)

    def test_missing_rule_identity_or_reference(self):
        for key in ("SecurityGroupRuleId", "SecurityGroupRuleArn", "ReferencedGroupInfo", "IsEgress"):
            with self.subTest(key=key):
                data = single()
                del data[2]["SecurityGroupRules"][0][key]
                self.assertEqual(exit_code(*data), 2)

    def test_strict_port_and_direction_types(self):
        for field, value in (("IsEgress", 0), ("IsEgress", "false"), ("FromPort", "9092"), ("ToPort", 9092.0)):
            with self.subTest(field=field, value=value):
                data = single()
                data[2]["SecurityGroupRules"][0][field] = value
                self.assertEqual(exit_code(*data), 2)

    def test_approval_scope_is_required(self):
        for change in [
            {"account_id": 111111111111}, {"account_id": "11111111111"}, {"region": "us-east-1"},
            {"security_group_id": "sg-invalid"}, {"client_security_group_ids": []},
            {"client_security_group_ids": None},
        ]:
            with self.subTest(change=change):
                approval, groups, rules = snapshot()
                approval.update(change)
                self.assertEqual(exit_code(approval, groups, rules), 2)
        approval, groups, rules = snapshot()
        del approval["client_security_group_ids"]
        self.assertEqual(exit_code(approval, groups, rules), 2)

    def test_invalid_approval_sources(self):
        for clients in [
            {"rental": BROKER}, {"rental": RENTAL, "station": RENTAL},
            {"rental": None}, {"rental": "10.42.0.0/16"}, {"bad name": RENTAL},
        ]:
            with self.subTest(clients=clients):
                self.assertEqual(exit_code(*snapshot(approved=clients)), 2)

    def test_duplicate_json_keys_are_not_overwritten(self):
        for index, field in ((0, "rental"), (1, "IpPermissions"), (2, "IsEgress")):
            with self.subTest(index=index, field=field):
                data = list(single())
                key = json.dumps(field) + ":"
                data[index] = json.dumps(data[index]).replace(key, key + " null, " + key, 1)
                self.assertEqual(exit_code(*data), 2)

    def test_malformed_json_and_trailing_documents(self):
        for index in (0, 1, 2):
            for invalid in ("", "{", "null", "{} {}", "[]"):
                with self.subTest(index=index, invalid=invalid):
                    data = list(snapshot())
                    data[index] = invalid
                    self.assertEqual(exit_code(*data), 2)

    def test_no_sensitive_values_in_diagnostics(self):
        capture = io.StringIO()
        with redirect_stderr(capture), redirect_stdout(capture):
            data = snapshot(OTHER)
            self.assertEqual(main(*(io.StringIO(json.dumps(item)) for item in data)), 1)
            self.assertEqual(main(io.StringIO("private-input"), io.StringIO("{}"), io.StringIO("{}")), 2)
        for value in (OWNER, BROKER, OTHER, "private-input"):
            self.assertNotIn(value, capture.getvalue())


if __name__ == "__main__":
    unittest.main()
