"""Synthetic saved plans only. No Terraform state, providers, or network access."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from check_node_access_changes import main


CENTRAL = "sg-00000011"
SEOUL = "sg-00000012"
MANUAL = "sg-0123456789abcdef0"
SOURCE = "referenced_security_group_id"


def resource(module, kind, name, key, actions, before, after, unknown=None):
    path = f"module.{module}[0]"
    return {
        "address": f'{path}.{kind}.{name}["{key}"]',
        "mode": "managed", "type": kind, "name": name, "index": key, "module_address": path,
        "change": {"actions": actions, "before": before, "after": after, "after_unknown": unknown or {}},
    }


def node(role="central", old=CENTRAL, actions=("delete",)):
    before = {"id": old} if old else None
    if actions == ("no-op",):
        return resource("eks", "aws_security_group", "node_data", role, list(actions), before, before.copy())
    after = None if actions == ("delete",) else {}
    return resource("eks", "aws_security_group", "node_data", role, list(actions), before, after,
                    {"id": True} if after is not None else {})


def rule(service="rds", key="eks-node-central", old=CENTRAL, new=CENTRAL, actions=("no-op",)):
    return resource(service, "aws_vpc_security_group_ingress_rule", "client", key, list(actions),
                    {SOURCE: old} if old else None, {SOURCE: new} if new else None)


def plan(*entries):
    def snapshot(side):
        modules = {}
        for entry in entries:
            values = entry["change"][side]
            if values is not None:
                item = {k: entry[k] for k in ("mode", "type", "name", "index", "address")}
                item["values"] = values.copy()
                modules.setdefault(entry["module_address"], []).append(item)
        return {"root_module": {"child_modules": [
            {"address": path, "resources": items} for path, items in modules.items()
        ]}}

    return {
        "format_version": "1.2", "complete": True, "errored": False,
        "prior_state": {"values": snapshot("before")}, "planned_values": snapshot("after"),
        "resource_changes": list(entries),
    }


def exit_code(data):
    raw = data if isinstance(data, str) else json.dumps(data)
    with redirect_stderr(io.StringIO()):
        return main(io.StringIO(raw))


class NodeAccessChangesTests(unittest.TestCase):
    def test_retained_rule_with_original_key(self):
        self.assertEqual(exit_code(plan(node(), rule())), 1)

    def test_renamed_create_even_when_first(self):
        renamed = rule(key="billing", old=None, actions=("create",))
        self.assertEqual(exit_code(plan(renamed, node(), rule(new=None, actions=("delete",)))), 1)

    def test_cross_service_update(self):
        for service in ("rds", "redis", "kafka"):
            with self.subTest(service=service):
                update = rule(service, "billing", MANUAL, CENTRAL, ("update",))
                self.assertEqual(exit_code(plan(node(), update)), 1)

    def test_node_replacement_both_orders(self):
        for actions in (("delete", "create"), ("create", "delete")):
            with self.subTest(actions=actions):
                self.assertEqual(exit_code(plan(node(actions=actions), rule())), 1)

    def test_rule_replacement_checks_both_sources(self):
        for actions in (("delete", "create"), ("create", "delete")):
            with self.subTest(actions=actions):
                self.assertEqual(exit_code(plan(node(), rule(old=MANUAL, actions=actions))), 1)
                self.assertEqual(exit_code(plan(node(), rule(new=MANUAL, actions=actions))), 1)

    def test_block_rule_and_node_deletion_in_either_order(self):
        for service in ("rds", "redis", "kafka"):
            with self.subTest(service=service):
                deleted = rule(service, new=None, actions=("delete",))
                self.assertEqual(exit_code(plan(node(), deleted)), 1)
                self.assertEqual(exit_code(plan(deleted, node())), 1)

    def test_block_source_change_during_node_deletion(self):
        self.assertEqual(exit_code(plan(rule(new=MANUAL, actions=("update",)), node())), 1)

    def test_block_rule_deletion_during_node_replacement(self):
        for actions in (("delete", "create"), ("create", "delete")):
            with self.subTest(actions=actions):
                deleted = rule("redis", new=None, actions=("delete",))
                self.assertEqual(exit_code(plan(deleted, node(actions=actions))), 1)

    def test_block_simultaneous_node_and_rule_replacement(self):
        replacement = rule("kafka", new=MANUAL, actions=("create", "delete"))
        self.assertEqual(exit_code(plan(node(actions=("delete", "create")), replacement)), 1)

    def test_block_new_rule_referencing_retiring_node(self):
        added = rule("redis", "billing", old=None, actions=("create",))
        self.assertEqual(exit_code(plan(added, node())), 1)

    def test_moved_manual_rule_still_requires_prior_revocation(self):
        client = rule("rds", "billing", new=MANUAL, actions=("update",))
        client["previous_address"] = rule(key="payments")["address"]
        self.assertEqual(exit_code(plan(client, node())), 1)

    def test_retained_reference_on_another_service(self):
        deleted = rule("rds", "reports", old=MANUAL, new=None, actions=("delete",))
        self.assertEqual(exit_code(plan(deleted, node(), rule("kafka", "billing"))), 1)

    def test_revoke_before_detaching(self):
        revoked = [rule(service, new=None, actions=("delete",)) for service in ("rds", "redis", "kafka")]
        self.assertEqual(exit_code(plan(node(actions=("no-op",)), *revoked)), 0)
        self.assertEqual(exit_code(plan(node())), 0)
        self.assertEqual(exit_code(plan(*revoked, node())), 1)

    def test_grant_update_and_keep_without_retirement(self):
        kept = node(actions=("no-op",))
        added = rule(old=None, actions=("create",))
        update = rule("redis", "billing", old=MANUAL, actions=("update",))
        self.assertEqual(exit_code(plan(kept, added, update)), 0)
        self.assertEqual(exit_code(plan(kept, rule())), 0)

    def test_keep_unrelated_manual_source(self):
        self.assertEqual(exit_code(plan(node(), rule("redis", "billing", MANUAL, MANUAL))), 0)

    def test_remove_one_of_two_roles(self):
        kept = node("seoul", SEOUL, ("no-op",))
        client = rule("kafka", "eks-node-seoul", SEOUL, SEOUL)
        self.assertEqual(exit_code(plan(kept, client, node())), 0)
        self.assertEqual(exit_code(plan(kept, client, node(), rule())), 1)

    def test_multiple_candidates_checked_independently_of_order(self):
        self.assertEqual(exit_code(plan(node(), rule(), node("seoul", SEOUL))), 1)
        self.assertEqual(exit_code(plan(node("seoul", SEOUL), rule(), node())), 1)

    def test_unknown_new_id_on_first_creation(self):
        client = rule(old=None, actions=("create",))
        client["change"].update(after={}, after_unknown={SOURCE: True})
        data = plan(node(old=None, actions=("create",)), client)
        del data["prior_state"]
        self.assertEqual(exit_code(data), 0)

    def test_moved_rule_still_references_retiring_id(self):
        data = plan(node(), rule(key="billing"))
        previous = rule()
        data["resource_changes"][1]["previous_address"] = previous["address"]
        prior = data["prior_state"]["values"]["root_module"]["child_modules"][1]["resources"][0]
        prior.update(address=previous["address"], index=previous["index"])
        self.assertEqual(exit_code(data), 1)

    def test_missing_noop_among_unrelated_changes(self):
        data = plan(node(), rule())
        data["resource_changes"][1] = resource(
            "eks", "aws_launch_template", "this", "central", ["update"], {}, {}
        )
        self.assertEqual(exit_code(data), 2)

    def test_unrelated_resources_are_not_sources(self):
        entry = resource("eks", "aws_launch_template", "this", "central", ["update"],
                         {"security_groups": [CENTRAL]}, {"security_groups": [MANUAL]})
        self.assertEqual(exit_code(plan(entry, node())), 0)

    def test_unknown_source_during_removal(self):
        for after in ({}, {SOURCE: None}, {SOURCE: MANUAL}):
            client = rule(old=None, actions=("create",))
            client["change"].update(after=after, after_unknown={SOURCE: True})
            self.assertEqual(exit_code(plan(node(), client)), 2)

    def test_unrelated_unknown_field_is_allowed(self):
        client = rule(key="billing", old=None, new=MANUAL, actions=("create",))
        client["change"]["after_unknown"] = {"id": True}
        self.assertEqual(exit_code(plan(node(), client)), 0)

    def test_missing_or_invalid_old_id(self):
        for value in ({}, {"id": None}, {"id": True}, {"id": "invalid"}):
            entry = node()
            entry["change"]["before"] = value
            self.assertEqual(exit_code(plan(entry)), 2)

    def test_missing_or_corrupt_before_on_deleted_rule(self):
        for before in (None, {}, {SOURCE: None}, {SOURCE: "invalid"}, {SOURCE: MANUAL}):
            with self.subTest(before=before):
                deleted = rule(new=None, actions=("delete",))
                data = plan(node(), deleted)
                if before is None:
                    del deleted["change"]["before"]
                else:
                    deleted["change"]["before"] = before
                self.assertEqual(exit_code(data), 2)

    def test_incomplete_plan_takes_precedence_over_prior_reference(self):
        deleted = rule(new=None, actions=("delete",))
        unknown = rule("kafka", old=None, actions=("create",))
        unknown["change"].update(after={}, after_unknown={SOURCE: True})
        self.assertEqual(exit_code(plan(node(), deleted, unknown)), 2)
        data = plan(node(), deleted, rule("redis"))
        data["resource_changes"].pop()
        self.assertEqual(exit_code(data), 2)

    def test_invalid_client_reference(self):
        for value in ({}, {SOURCE: None}, {SOURCE: []}, {SOURCE: "sg-xyz"}):
            client = rule(actions=("update",))
            client["change"]["after"] = value
            self.assertEqual(exit_code(plan(node(), client)), 2)

    def test_malformed_after_unknown(self):
        for unknown in (True, None, [], {SOURCE: "false"}, {SOURCE: 0}):
            data = plan(node(), rule())
            data["resource_changes"][1]["change"]["after_unknown"] = unknown
            self.assertEqual(exit_code(data), 2)

    def test_missing_change_from_prior_or_planned_modules(self):
        for index in (0, 1):
            data = plan(node(), rule())
            del data["resource_changes"][index]
            self.assertEqual(exit_code(data), 2)
        data = plan(node(), rule(old=None, actions=("create",)))
        data["resource_changes"].pop()
        self.assertEqual(exit_code(data), 2)

    def test_omitted_changes_only_for_empty_plan(self):
        for data, expected in [(plan(), 0), (plan(node()), 2), (plan(rule()), 2)]:
            del data["resource_changes"]
            self.assertEqual(exit_code(data), expected)
        self.assertEqual(exit_code({"format_version": "1.2"}), 2)

    def test_inconsistent_snapshots(self):
        data = plan(node(), rule())
        data["prior_state"]["values"]["root_module"]["child_modules"][0]["resources"][0]["values"]["id"] = SEOUL
        self.assertEqual(exit_code(data), 2)
        data = plan(node(), rule())
        data["planned_values"]["root_module"]["child_modules"][0]["resources"][0]["values"][SOURCE] = MANUAL
        self.assertEqual(exit_code(data), 2)

    def test_truncated_or_malformed_module_tree(self):
        for key in ("planned_values", "prior_state"):
            data = plan(node())
            del data[key]
            self.assertEqual(exit_code(data), 2)
        for root in (None, [], {"child_modules": {}}, {"resources": "bad"}):
            data = plan()
            data["planned_values"]["root_module"] = root
            self.assertEqual(exit_code(data), 2)

    def test_bad_action_or_duplicate_address(self):
        for actions in ([], ["read"], ["forget"], ["delete", "update"], "delete"):
            data = plan(node())
            data["resource_changes"][0]["change"]["actions"] = actions
            self.assertEqual(exit_code(data), 2)
        self.assertEqual(exit_code(plan(node(), node())), 2)

    def test_inconsistent_resource_identity(self):
        for field, value in (("type", "unknown"), ("mode", "data"), ("address", ""),
                             ("name", "other"), ("module_address", "module.redis[0]")):
            data = plan(node(), rule())
            data["resource_changes"][0][field] = value
            self.assertEqual(exit_code(data), 2)

    def test_reject_false_noop_and_false_delete(self):
        self.assertEqual(exit_code(plan(node(), rule(new=MANUAL))), 2)
        self.assertEqual(exit_code(plan(node(), rule(actions=("delete",)))), 2)

    def test_error_partial_deferred_or_state(self):
        for change in ({"errored": True}, {"complete": False}, {"complete": 1},
                       {"deferred_changes": [{}]}, {"values": {}}, {"resource_changes": {}},
                       {"resource_changes": [None]}, {"format_version": "2.0"}):
            self.assertEqual(exit_code(dict(plan(), **change)), 2)

    def test_invalid_json_and_duplicate_keys(self):
        for raw in ("", "null", "[]", "{", "{} {}", '{"complete":false,' + json.dumps(plan())[1:],
                    '{"invalid":NaN,' + json.dumps(plan())[1:]):
            self.assertEqual(exit_code(raw), 2)

    def test_no_plan_values_in_diagnostics(self):
        output = io.StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            self.assertEqual(main(io.StringIO(json.dumps(plan(node(), rule())))), 1)
            self.assertEqual(main(io.StringIO("private-input")), 2)
        for text in (CENTRAL, "private-input", "eks-node-central"):
            self.assertNotIn(text, output.getvalue())


if __name__ == "__main__":
    unittest.main()
