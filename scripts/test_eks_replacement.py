"""Synthetic Terraform plan JSON. No account, provider, backend or state access."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from check_eks_replacement import main, replacements


NAME = "moduta-demo"
GROUPS = ("central", "seoul", "daejeon", "ai", "platform")
CLUSTER = "module.eks[0].aws_eks_cluster.this"


def cluster(actions=("delete", "create"), new_name=NAME):
    return {
        "address": CLUSTER, "mode": "managed", "type": "aws_eks_cluster",
        "change": {
            "actions": list(actions),
            "before": {"name": NAME, "role_arn": "old-role"},
            "after": {"name": new_name, "role_arn": "new-role"},
        },
    }


def group(name, actions=("update",), owner=NAME, desired=1):
    before = {"cluster_name": owner, "node_group_name": name,
              "scaling_config": [{"min_size": desired, "desired_size": desired, "max_size": 2}],
              "launch_template": [{"version": "1"}]}
    after = dict(before)
    if actions == ("update",):
        after["launch_template"] = [{"version": "2"}]
    return {
        "address": f'module.eks[0].aws_eks_node_group.this["{name}"]',
        "mode": "managed", "type": "aws_eks_node_group",
        "change": {"actions": list(actions), "before": before,
                   "after": None if actions == ("delete",) else after},
    }


def plan(*resources):
    return {"format_version": "1.2", "resource_changes": list(resources)}


def exit_code(data):
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        return main(io.StringIO(json.dumps(data)))


class ReplacementTests(unittest.TestCase):
    def test_same_name_role_change_retains_all_five_groups(self):
        groups = [group(name) for name in GROUPS]
        data = plan(cluster(), *groups)
        finding, = replacements(data)
        self.assertTrue(finding.same_name)
        self.assertFalse(finding.create_first)
        self.assertCountEqual(finding.remaining_groups, [g["address"] for g in groups])
        self.assertEqual(exit_code(data), 1)

    def test_create_before_delete_conflicts_even_without_groups(self):
        data = plan(cluster(("create", "delete")))
        finding, = replacements(data)
        self.assertTrue(finding.same_name and finding.create_first)
        self.assertEqual(exit_code(data), 1)

    def test_zero_workers_do_not_remove_group(self):
        zero = group("ai", ("no-op",), desired=0)
        for order in [("delete", "create"), ("create", "delete")]:
            with self.subTest(order=order):
                data = plan(zero, cluster(order))
                self.assertEqual(replacements(data)[0].remaining_groups, [zero["address"]])
                self.assertEqual(exit_code(data), 1)

    def test_only_existing_groups_on_old_cluster_are_counted(self):
        retained = group("central", ("no-op",))
        data = plan(group("seoul", ("delete",)), retained, cluster(),
                    group("platform", owner="unrelated"))
        self.assertEqual(replacements(data)[0].remaining_groups, [retained["address"]])

    def test_deletes_in_plan_are_not_proof_of_completed_deletion(self):
        data = plan(cluster(), *(group(name, ("delete",)) for name in GROUPS))
        self.assertEqual(replacements(data)[0].remaining_groups, [])
        self.assertEqual(exit_code(data), 1)

    def test_prior_group_missing_from_change_list(self):
        data = plan(cluster())
        existing = group("daejeon")
        existing["values"] = existing.pop("change")["before"]
        root = {"child_modules": [{"resources": [existing]}]}
        data["prior_state"] = {"values": {"root_module": root}}
        self.assertEqual(replacements(data)[0].remaining_groups, [existing["address"]])

    def test_renamed_replacement_is_not_same_name(self):
        data = plan(cluster(new_name="moduta-next"))
        self.assertFalse(replacements(data)[0].same_name)
        self.assertEqual(exit_code(data), 1)

    def test_in_place_cluster_upgrade(self):
        upgrade = cluster(("update",))
        upgrade["change"]["before"] = {"name": NAME, "version": "1.35"}
        upgrade["change"]["after"] = {"name": NAME, "version": "1.36"}
        self.assertEqual(exit_code(plan(upgrade, group("central", ("no-op",)))), 0)

    def test_node_scaling(self):
        scaled = group("platform")
        before = scaled["change"]["before"]
        scaled["change"]["after"] = dict(before, scaling_config=[
            {"min_size": 1, "desired_size": 1, "max_size": 1}
        ])
        self.assertEqual(exit_code(plan(scaled)), 0)

    def test_new_cluster_and_groups(self):
        new = cluster(("create",))
        new["change"]["before"] = None
        added = group("ai", ("create",))
        added["change"]["before"] = None
        self.assertEqual(exit_code(plan(new, added)), 0)

    def test_empty_plan_with_omitted_changes(self):
        data = {"format_version": "1.2", "complete": True, "errored": False,
                "planned_values": {"root_module": {}}}
        self.assertEqual(exit_code(data), 0)
        self.assertEqual(exit_code(plan()), 0)

    def test_malformed_or_incomplete_empty_plan(self):
        for changes in (None, {}, "invalid"):
            with self.subTest(changes=changes):
                self.assertEqual(exit_code(dict(plan(), resource_changes=changes)), 2)
        self.assertEqual(exit_code({"format_version": "1.2", "complete": False}), 2)

    def test_state_json_is_not_a_plan(self):
        self.assertEqual(exit_code({"format_version": "1.0", "values": {}}), 2)

    def test_invalid_actions_are_not_a_pass(self):
        broken = cluster()
        broken["change"]["actions"] = "delete,create"
        self.assertEqual(exit_code(plan(broken)), 2)

    def test_incomplete_plan_is_not_a_pass(self):
        data = plan(cluster())
        data["complete"] = False
        self.assertEqual(exit_code(data), 2)

    def test_missing_replacement_name_is_not_a_pass(self):
        unknown = cluster()
        unknown["change"]["after"] = {}
        self.assertEqual(exit_code(plan(unknown)), 2)


if __name__ == "__main__":
    unittest.main()
