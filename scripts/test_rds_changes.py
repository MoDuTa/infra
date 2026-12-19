"""Synthetic RDS changes only. No provider, backend or AWS account access."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from check_rds_changes import main


def instance(old=None, new=20, maintenance=None, backup=None):
    before = None if old is None else {"allocated_storage": old, "backup_window": backup}
    return {
        "mode": "managed", "type": "aws_db_instance",
        "address": "module.rds[0].aws_db_instance.this",
        "change": {
            "actions": ["create" if old is None else "update"],
            "before": before,
            "after": {"allocated_storage": new, "max_allocated_storage": 0,
                      "maintenance_window": maintenance},
        },
    }


def plan(*resources):
    return {"format_version": "1.2", "resource_changes": list(resources)}


def exit_code(data, environment="sandbox"):
    with redirect_stderr(io.StringIO()):
        return main(io.StringIO(json.dumps(data)), environment)


class RDSChangesTests(unittest.TestCase):
    def test_new_sandbox_capacity(self):
        for size, expected in [(20, 0), (50, 0), (19, 1), (51, 1)]:
            with self.subTest(size=size):
                self.assertEqual(exit_code(plan(instance(new=size))), expected)

    def test_demo_requires_approved_capacity(self):
        self.assertEqual(exit_code(plan(instance(new=50)), "demo"), 0)
        self.assertEqual(exit_code(plan(instance(new=20)), "demo"), 1)

    def test_change_limits(self):
        for old, new, expected in [
            (20, 20, 0), (20, 21, 1), (20, 22, 0), (40, 44, 0),
            (49, 50, 1), (50, 51, 1), (30, 20, 1), (21, 23, 1), (21, 24, 0),
        ]:
            with self.subTest(old=old, new=new):
                self.assertEqual(exit_code(plan(instance(old, new))), expected)

    def test_unknown_capacity_stops_deployment(self):
        for old, new in [(20, None), (True, 22), (20, 22.5), ("20", 22)]:
            with self.subTest(old=old, new=new):
                self.assertEqual(exit_code(plan(instance(old, new))), 2)
        db = instance(20, 22)
        db["change"]["after_unknown"] = {"allocated_storage": True}
        self.assertEqual(exit_code(plan(db)), 2)
        del db["change"]["after"]["allocated_storage"]
        del db["change"]["after_unknown"]
        self.assertEqual(exit_code(plan(db)), 2)

    def test_no_automatic_storage_growth(self):
        db = instance(20, 22)
        db["change"]["after"]["max_allocated_storage"] = 100
        self.assertEqual(exit_code(plan(db)), 1)

    def test_replacement_and_deletion_need_separate_review(self):
        for actions in [["delete", "create"], ["create", "delete"], ["delete"]]:
            with self.subTest(actions=actions):
                db = instance(20, 22)
                db["change"]["actions"] = actions
                self.assertEqual(exit_code(plan(db)), 1)

    def test_invalid_change_is_not_a_create(self):
        db = instance(20, 22)
        del db["change"]["before"]
        self.assertEqual(exit_code(plan(db)), 2)
        db["change"]["actions"] = ["unexpected"]
        self.assertEqual(exit_code(plan(db)), 2)

    def test_empty_unrelated_and_noop_plans(self):
        self.assertEqual(exit_code(plan()), 0)
        self.assertEqual(exit_code({"format_version": "1.2", "planned_values": {"root_module": {}}}), 0)
        network = {"mode": "managed", "type": "aws_vpc"}
        self.assertEqual(exit_code(plan(network)), 0)
        db = instance(20, 20)
        db["change"]["actions"] = ["no-op"]
        self.assertEqual(exit_code(plan(db)), 0)
        self.assertEqual(exit_code(plan(network, instance(20, 21))), 1)

    def test_missing_change_for_planned_db(self):
        db = instance()
        child = {"resources": [{key: db[key] for key in ("address", "type", "mode")}]}
        data = plan(db)
        data["planned_values"] = {"root_module": {"child_modules": [child]}}
        self.assertEqual(exit_code(data), 0)
        data["resource_changes"] = []
        self.assertEqual(exit_code(data), 2)
        del data["resource_changes"]
        self.assertEqual(exit_code(data), 2)

    def test_bad_formats_state_and_incomplete_plans(self):
        for data in [
            {}, {"format_version": "1.2"}, dict(plan(), values={}),
            dict(plan(), complete=False), dict(plan(), errored=True),
            dict(plan(), deferred_changes=[{}]), dict(plan(), resource_changes=None),
            dict(plan(), format_version="2.0"),
        ]:
            with self.subTest(data=data):
                self.assertEqual(exit_code(data), 2)

    def test_plan_values_are_not_printed(self):
        output = io.StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            self.assertEqual(main(io.StringIO("bad_private_input"), "sandbox"), 2)
            db = instance(20, 21)
            db["change"]["after"]["address"] = "private_endpoint"
            self.assertEqual(main(io.StringIO(json.dumps(plan(db))), "sandbox"), 1)
        self.assertNotIn("private", output.getvalue())

    def test_wrong_environment(self):
        db = instance(new=50)
        db["change"]["after"]["region"] = "ap-northeast-2"
        self.assertEqual(exit_code(plan(db), "sandbox"), 1)
        self.assertEqual(exit_code(plan(db), "demo"), 0)

    def test_region_block_is_not_the_assigned_slot(self):
        for env, start, end in [("sandbox", 12, 20), ("demo", 13, 21)]:
            for left, right, expected in [(0, 0, 1), (15, 15, 1), (0, 30, 0), (30, 0, 0)]:
                with self.subTest(env=env, left=left, right=right):
                    stop = end * 60 - right
                    maintenance = f"sun:{start}:{left:02d}-sun:{stop // 60}:{stop % 60:02d}"
                    db = instance(new=50, maintenance=maintenance)
                    db["change"]["after_unknown"] = {"backup_window": True}
                    self.assertEqual(exit_code(plan(db), env), expected)

    def test_region_block_across_week_boundary(self):
        db = instance(maintenance="sun:21:00-mon:19:31")
        self.assertEqual(exit_code(plan(db)), 1)
        db = instance(maintenance="sun:21:00-mon:19:30")
        self.assertEqual(exit_code(plan(db)), 0)

    def test_actual_backup_overrides_regional_candidates(self):
        for backup, expected in [
            ("14:00-14:30", 1), ("14:59-15:29", 1), ("13:31-14:01", 1),
            ("13:30-14:00", 0), ("15:00-15:30", 0),
        ]:
            with self.subTest(backup=backup):
                db = instance(20, 22, "sun:14:00-sun:15:00", backup)
                self.assertEqual(exit_code(plan(db)), expected)

    def test_midnight_and_week_boundaries(self):
        for backup, expected in [
            ("23:50-00:20", 1), ("00:00-00:30", 1),
            ("00:15-00:45", 0), ("23:15-23:45", 0),
        ]:
            with self.subTest(backup=backup):
                db = instance(20, 20, "sun:23:45-mon:00:15", backup)
                self.assertEqual(exit_code(plan(db)), expected)

    def test_proposed_backup_is_checked_too(self):
        db = instance(20, 20, "mon:00:10-mon:01:00", "15:00-15:30")
        db["change"]["after"]["backup_window"] = "23:50-00:20"
        self.assertEqual(exit_code(plan(db)), 1)

    def test_new_db_with_aws_selected_windows(self):
        db = instance()
        del db["change"]["before"]
        db["change"]["after_unknown"] = {"backup_window": True, "maintenance_window": True}
        self.assertEqual(exit_code(plan(db)), 0)

    def test_unknown_existing_actual_or_invalid_times(self):
        db = instance(20, 20, "sun:13:00-sun:14:00")
        self.assertEqual(exit_code(plan(db)), 2)
        db["change"]["before"]["backup_window"] = "08:00-08:30"
        for field in ("backup_window", "maintenance_window"):
            db["change"]["after_unknown"] = {field: True}
            self.assertEqual(exit_code(plan(db)), 2)
        self.assertEqual(exit_code(plan(instance(maintenance="sun:25:00-sun:26:00"))), 2)
        self.assertEqual(exit_code(plan(instance(maintenance="fri:22:30-fri:22:59"))), 1)


if __name__ == "__main__":
    unittest.main()
