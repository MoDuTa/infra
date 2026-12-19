"""Read one complete terraform show -json plan from stdin. Never print plan data."""

import argparse
import json
import re
import sys

# Daily UTC blocks for automatic assignment, not actual backup windows.
REGIONS = {"sandbox": ("ap-southeast-2", 12, 20), "demo": ("ap-northeast-2", 13, 21)}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY = 1440
MIN_WINDOW = 30


class Blocked(Exception):
    """Only fixed, non-sensitive messages may be raised here."""


def minute(value, weekly):
    offset = 0
    if weekly:
        day, value = value.split(":", 1)
        offset = DAYS.index(day.lower()) * DAY
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError
    return offset + 60 * int(value[:2]) + int(value[-2:])


def window(value, weekly=False):
    start, end = value.split("-")
    start = minute(start, weekly)
    duration = (minute(end, weekly) - start) % (7 * DAY if weekly else DAY)
    if not MIN_WINDOW <= duration <= DAY - MIN_WINDOW:
        raise Blocked("백업과 유지보수에 각각 30분 이상을 확보하세요.")
    return start % DAY, duration


def compatible(maintenance, backup):
    # Project the weekly interval onto a daily cycle. Touching endpoints are safe.
    start, length = maintenance
    other, size = backup
    return (other - start) % DAY >= length and (start - other) % DAY >= size


def check_windows(before, after, environment):
    maintenance = after.get("maintenance_window")
    if maintenance is None:
        return  # AWS chooses the maintenance window.
    weekly = window(maintenance, weekly=True)
    if before is not None:
        # For existing DBs check the assigned slot, even when a new one is proposed.
        if not compatible(weekly, window(before["backup_window"])):
            raise Blocked("유지보수 시간이 기존 DB의 실제 백업 시간과 겹칩니다.")
    if after.get("backup_window") is not None:
        if not compatible(weekly, window(after["backup_window"])):
            raise Blocked("유지보수 시간이 계획된 백업 시간과 겹칩니다.")
    elif before is None:
        _, first, last = REGIONS[environment]
        starts = range(first * 60, last * 60 - MIN_WINDOW + 1)
        if not any(compatible(weekly, (start, MIN_WINDOW)) for start in starts):
            raise Blocked("리전의 기본 백업 배정 구간에 연속 30분을 확보하세요.")


def storage(values):
    size = values["allocated_storage"]
    if type(size) is not int or size <= 0:
        raise ValueError
    return size


def check_change(change, environment):
    actions = change["actions"]
    if actions in (["create", "delete"], ["delete", "create"]):
        raise Blocked("RDS 교체 계획입니다. 백업·복원과 스냅샷 회차를 별도 검토하세요.")
    if actions == ["delete"]:
        raise Blocked("RDS 삭제 계획입니다. 승인된 폐기 절차를 확인하세요.")
    if actions not in (["create"], ["update"], ["no-op"]):
        raise ValueError

    before, after = change.get("before"), change["after"]
    creating = actions == ["create"]
    if creating != (before is None):
        raise ValueError
    unknown = change.get("after_unknown", {})
    if (unknown.get("allocated_storage") or unknown.get("max_allocated_storage")
            or not creating and (unknown.get("maintenance_window") or unknown.get("backup_window"))):
        raise ValueError
    if (after.get("region") not in (None, REGIONS[environment][0])
            or after.get("identifier") not in (None, f"moduta-{environment}-postgres")):
        raise Blocked("지정한 환경과 RDS 리전 또는 식별자가 일치하지 않습니다.")

    new = storage(after)
    if not 20 <= new <= 50 or (environment == "demo" and new != 50):
        raise Blocked("sandbox는 20~50GiB, demo는 50GiB만 허용합니다.")
    if after.get("max_allocated_storage") not in (None, 0):
        raise Blocked("RDS 자동 스토리지 증설을 비활성화하세요.")
    if not creating:
        old = storage(before)
        if actions == ["no-op"] and old != new:
            raise ValueError
        if new < old:
            raise Blocked("기존 DB의 스토리지를 축소할 수 없습니다.")
        # Integer comparison avoids floating point errors at exactly 10%.
        if old < new and new * 10 < old * 11:
            raise Blocked("기존 DB의 10% 미만 증설은 AWS가 올림 처리하므로 차단합니다.")
    check_windows(before, after, environment)


def planned_databases(module):
    for resource in module.get("resources", []):
        if resource["type"] == "aws_db_instance" and resource["mode"] == "managed":
            yield resource["address"]
    for child in module.get("child_modules", []):
        yield from planned_databases(child)


def check_plan(plan, environment):
    changes = plan.get("resource_changes", [])
    if (not re.fullmatch(r"1\.[0-9]+", plan["format_version"])
            or plan.get("errored", False) is not False or plan.get("complete", True) is not True
            or plan.get("deferred_changes") or "values" in plan or not isinstance(changes, list)):
        raise ValueError
    # Empty plans can omit resource_changes. A version alone isn't a plan.
    if "resource_changes" not in plan and not isinstance(plan["planned_values"]["root_module"], dict):
        raise ValueError
    checked = set()
    for resource in changes:
        if resource["type"] != "aws_db_instance" or resource["mode"] == "data":
            continue
        if resource["mode"] != "managed":
            raise ValueError
        check_change(resource["change"], environment)
        checked.add(resource["address"])
    # Reject truncated exports even if unrelated changes are still present.
    if "planned_values" in plan:
        expected = planned_databases(plan["planned_values"]["root_module"])
        if not checked.issuperset(expected):
            raise ValueError


def main(stream, environment):
    try:
        check_plan(json.load(stream), environment)
    except Blocked as error:
        print(error, file=sys.stderr)
        return 1
    except (ValueError, KeyError, AttributeError, TypeError):
        print("계획이 불완전하거나 RDS 용량·시간을 확인할 수 없습니다. 전체 계획을 다시 확인하세요.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", required=True, choices=REGIONS)
    sys.exit(main(sys.stdin, parser.parse_args().environment))
