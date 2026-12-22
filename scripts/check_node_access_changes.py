"""Check a full Terraform show -json plan on stdin, without printing plan data."""

import json
import re
import sys

SOURCE = "referenced_security_group_id"
# Both environments use count on modules and for_each on these resources.
NODE = re.compile(r'module\.eks\[0\]\.aws_security_group\.node_data\["([a-z0-9-]+)"\]')
CLIENT = re.compile(
    r'module\.(?:rds|redis|kafka)\[0\]\.aws_vpc_security_group_ingress_rule\.client\["([a-z0-9-]+)"\]'
)
ACTIONS = (["create"], ["no-op"], ["update"], ["delete"], ["create", "delete"], ["delete", "create"])


def invalid_number(_):
    raise ValueError


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError
        obj[key] = value
    return obj


def list_field(obj, key):
    result = obj.get(key, [])
    if not isinstance(result, list):
        raise ValueError
    return result


def field_for(resource):
    address = resource["address"]
    mode, kind, name = resource["mode"], resource["type"], resource["name"]
    if (not all(isinstance(s, str) and s for s in (address, kind, name))
            or mode not in ("managed", "data")):
        raise ValueError
    node, client = NODE.fullmatch(address), CLIENT.fullmatch(address)
    if not (node or client):
        # A malformed address must not silently remove a target from the check.
        if ((kind, name) in (("aws_security_group", "node_data"),
                             ("aws_vpc_security_group_ingress_rule", "client"))
                or ".aws_security_group.node_data[" in address
                or ".aws_vpc_security_group_ingress_rule.client[" in address):
            raise ValueError
        return None
    module, expected_kind, instance = address.rsplit(".", 2)
    if (mode != "managed" or kind != expected_kind or name != instance.split("[")[0]
            or resource.get("module_address", module) != module
            or resource.get("index") != (node or client).group(1) or "deposed" in resource):
        raise ValueError
    return "id" if node else SOURCE


def snapshot(module):
    """Index only the two relevant fields, including resources in child modules."""
    for resource in list_field(module, "resources"):
        field = field_for(resource)
        if field:
            yield resource["address"], resource["values"].get(field)
    for child in list_field(module, "child_modules"):
        yield from snapshot(child)


def group_id(value):
    if not re.fullmatch(r"sg-(?:[a-f0-9]{8}|[a-f0-9]{17})", value):
        raise ValueError
    return value


def after_id(change, field, expected):
    value = change["after"].get(field)
    unknown = change.get("after_unknown", {}).get(field, False)
    if type(unknown) is not bool or expected != value:
        raise ValueError
    if unknown:
        if value is not None:
            raise ValueError
        return None
    return group_id(value)


def check_plan(plan):
    if (not re.fullmatch(r"1\.[0-9]+", plan["format_version"])
            or plan["complete"] is not True or plan["errored"] is not False
            or "values" in plan or list_field(plan, "deferred_changes")):
        raise ValueError

    # A fresh environment may have no prior state. A full plan still has planned_values.
    state = plan.get("prior_state", {})
    if not isinstance(state, dict):
        raise ValueError
    prior = unique_object(snapshot(state["values"]["root_module"])) if "values" in state else {}
    planned = unique_object(snapshot(plan["planned_values"]["root_module"]))
    retiring = set()
    before_sources = set()
    after_sources = set()
    seen = set()

    for entry in list_field(plan, "resource_changes"):
        field = field_for(entry)
        change = entry["change"]
        actions = change["actions"]
        previous = entry.get("previous_address", entry["address"])
        if not field:
            if (NODE.fullmatch(previous) or CLIENT.fullmatch(previous)
                    or not isinstance(actions, list) or not actions):
                raise ValueError
            continue

        address = entry["address"]
        if (actions not in ACTIONS or address in seen
                or not (NODE if field == "id" else CLIENT).fullmatch(previous)):
            raise ValueError
        seen.add(address)

        before, after = change.get("before"), change.get("after")
        if (before is None) != (actions == ["create"]) or (after is None) != (actions == ["delete"]):
            raise ValueError
        if before is not None:
            old = group_id(before[field])
            # Moved resources may already be indexed under the new address.
            if prior.pop(previous if previous in prior else address) != old:
                raise ValueError
            # Revocation must already be complete when the retirement plan starts.
            if field == SOURCE:
                before_sources.add(old)
            elif "delete" in actions:
                retiring.add(old)
        if after is None:
            continue

        value = after_id(change, field, planned.pop(address))
        if actions == ["no-op"] and before[field] != value:
            raise ValueError
        if field == SOURCE:
            after_sources.add(value)

    # Unmatched addresses mean a change (including a no-op) was omitted.
    if prior or planned or (retiring and None in after_sources):
        raise ValueError
    return bool(retiring & (before_sources | after_sources))


def main(stream):
    try:
        blocked = check_plan(json.load(stream, object_pairs_hook=unique_object, parse_constant=invalid_number))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError):
        print("노드 SG와 수신 규칙을 확인할 수 없습니다. 전체 저장 계획을 확인하세요.", file=sys.stderr)
        return 2
    if blocked:
        print("변경 전 또는 후의 수신 규칙이 삭제·교체할 노드 SG를 참조합니다. "
              "별도 계획으로 접근을 먼저 회수하고 신규 연결 차단을 확인한 뒤 전체 계획을 다시 생성하세요.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin.buffer))
