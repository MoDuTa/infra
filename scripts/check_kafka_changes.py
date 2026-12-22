"""Check a complete terraform show -json plan on stdin without printing its values."""

import argparse
import json
import re
import sys

REGIONS = {"sandbox": "ap-southeast-2", "demo": "ap-northeast-2"}
# Both environments use count on the Kafka module, not on the EC2 instance.
KAFKA = {"module.kafka[0].aws_instance.this", "module.kafka.aws_instance.this"}


class Blocked(Exception):
    """Only fixed, non-sensitive messages may be raised here."""


def is_broker(resource):
    if resource["type"] != "aws_instance" or resource["mode"] == "data":
        return False
    address = resource["address"]
    if resource["mode"] != "managed" or not isinstance(address, str) or not address:
        raise ValueError
    return address in KAFKA or resource.get("previous_address") in KAFKA


def broker_addresses(module):
    for resource in module.get("resources", []):
        if is_broker(resource):
            yield resource["address"]
    for child in module.get("child_modules", []):
        yield from broker_addresses(child)


def root_size(values):
    devices = values["root_block_device"]
    if not isinstance(devices, list) or len(devices) != 1:
        raise ValueError
    size = devices[0]["volume_size"]
    if type(size) is not int or size <= 0:
        raise ValueError
    return size


def check_change(change, environment):
    actions = change["actions"]
    if actions in (["delete", "create"], ["create", "delete"]):
        raise Blocked("Kafka EC2 교체를 중단합니다. 로그와 KRaft 메타데이터 이전을 검토하세요.")
    if actions == ["delete"]:
        raise Blocked("Kafka EC2 삭제를 감지했습니다. 보존 및 복구 절차를 확인하세요.")
    if actions not in (["create"], ["update"], ["no-op"]):
        raise ValueError

    before, after = change.get("before"), change["after"]
    if (actions == ["create"]) != (before is None):
        raise ValueError
    # Computed fields such as volume_id can be unknown even with a known size.
    unknown = change.get("after_unknown", {}).get("root_block_device", False)
    if unknown is not False and (
        not isinstance(unknown, list) or len(unknown) != 1
        or unknown[0].get("volume_size", False) is not False
    ):
        raise ValueError

    new = root_size(after)
    if before is not None:
        old = root_size(before)
        if actions == ["no-op"] and old != new:
            raise ValueError
        if new < old:
            raise Blocked("Kafka 루트 볼륨을 축소할 수 없습니다. 별도 이전 및 복구 절차를 확인하세요.")
    if after.get("region") not in (None, REGIONS[environment]):
        raise Blocked("지정한 환경과 Kafka 리전이 일치하지 않습니다.")
    if new > 30 or (environment == "demo" and new != 30):
        raise Blocked("Kafka 루트 볼륨은 sandbox 30GiB 이하, demo 30GiB만 허용합니다.")


def check_plan(plan, environment):
    changes = plan.get("resource_changes", [])
    drift = plan.get("resource_drift", [])
    if (not re.fullmatch(r"1\.[0-9]+", plan["format_version"])
            or plan.get("errored", False) is not False or plan.get("complete", True) is not True
            or plan.get("deferred_changes") or "values" in plan
            or not isinstance(changes, list) or not isinstance(drift, list)):
        raise ValueError

    # An external deletion can leave only a create action in resource_changes.
    prior = set(broker_addresses(plan.get("prior_state", {}).get("values", {}).get("root_module", {})))
    for resource in drift:
        if is_broker(resource):
            check_change(resource["change"], environment)
            prior.add(resource["address"])

    checked = set()
    for resource in changes:
        if not is_broker(resource):
            continue
        check_change(resource["change"], environment)
        address = resource["address"]
        previous = resource.get("previous_address", address)
        if resource["change"]["actions"] == ["create"] and (address in prior or previous in prior):
            raise ValueError
        checked.update((address, previous))

    # Empty plans can omit resource_changes. Reject truncated plans on either side.
    if "planned_values" in plan or "resource_changes" not in plan:
        if not checked.issuperset(broker_addresses(plan["planned_values"]["root_module"])):
            raise ValueError
    if not checked.issuperset(prior):
        raise ValueError


def main(stream, environment):
    try:
        check_plan(json.load(stream), environment)
    except Blocked as error:
        print(error, file=sys.stderr)
        return 1
    except (ValueError, KeyError, AttributeError, TypeError):
        print("계획이 불완전하거나 Kafka 루트 용량을 확인할 수 없습니다. 전체 계획을 확인하세요.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", required=True, choices=REGIONS)
    sys.exit(main(sys.stdin, parser.parse_args().environment))
