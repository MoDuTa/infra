"""Synthetic Kafka plans only. No provider, backend or AWS account access."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from check_kafka_changes import main


def instance(old=None, new=20, module="module.kafka[0]"):
    return {
        "mode": "managed", "type": "aws_instance", "name": "this",
        "module_address": module, "address": f"{module}.aws_instance.this",
        "change": {
            "actions": ["create" if old is None else "update"],
            "before": None if old is None else {"root_block_device": [{"volume_size": old}]},
            "after": {"root_block_device": [{"volume_size": new}]},
        },
    }


def plan(*resources):
    return {"format_version": "1.2", "resource_changes": list(resources)}


def exit_code(data, environment="sandbox"):
    with redirect_stderr(io.StringIO()):
        return main(io.StringIO(json.dumps(data)), environment)


class KafkaChangesTests(unittest.TestCase):
    def test_reject_shrink(self):
        self.assertEqual(exit_code(plan(instance(30, 20))), 1)

    def test_allow_growth_and_unchanged_size(self):
        self.assertEqual(exit_code(plan(instance(20, 30))), 0)
        self.assertEqual(exit_code(plan(instance(20, 20))), 0)

    def test_noop_requires_same_size(self):
        broker = instance(20, 20)
        broker["change"]["actions"] = ["no-op"]
        self.assertEqual(exit_code(plan(broker)), 0)
        broker["change"]["after"]["root_block_device"][0]["volume_size"] = 30
        self.assertEqual(exit_code(plan(broker)), 2)

    def test_new_instance_with_computed_fields(self):
        broker = instance()
        broker["change"]["after_unknown"] = {"id": True, "root_block_device": [{"volume_id": True}]}
        self.assertEqual(exit_code(plan(broker)), 0)
        del broker["change"]["before"]
        self.assertEqual(exit_code(plan(broker)), 0)

    def test_approved_capacity(self):
        self.assertEqual(exit_code(plan(instance(new=31))), 1)
        self.assertEqual(exit_code(plan(instance(new=30)), "demo"), 0)
        self.assertEqual(exit_code(plan(instance(new=20)), "demo"), 1)

    def test_wrong_region(self):
        broker = instance(new=30)
        broker["change"]["after"]["region"] = "ap-northeast-2"
        self.assertEqual(exit_code(plan(broker)), 1)
        self.assertEqual(exit_code(plan(broker), "demo"), 0)

    def test_delete_and_both_replacement_orders(self):
        for actions in [["delete"], ["delete", "create"], ["create", "delete"]]:
            with self.subTest(actions=actions):
                broker = instance(20, 20)
                broker["change"]["actions"] = actions
                if actions == ["delete"]:
                    broker["change"]["after"] = None
                self.assertEqual(exit_code(plan(broker)), 1)

    def test_uncertain_sizes(self):
        for side in ("before", "after"):
            for size in (None, 0, -1, True, "20", 20.5):
                with self.subTest(side=side, size=size):
                    broker = instance(20, 30)
                    broker["change"][side]["root_block_device"][0]["volume_size"] = size
                    self.assertEqual(exit_code(plan(broker)), 2)

    def test_missing_or_ambiguous_root(self):
        for side in ("before", "after"):
            for devices in (None, [], [{}], [{"volume_size": 20}] * 2):
                with self.subTest(side=side, devices=devices):
                    broker = instance(20, 30)
                    broker["change"][side]["root_block_device"] = devices
                    self.assertEqual(exit_code(plan(broker)), 2)

    def test_unknown_block_or_volume_size(self):
        for unknown in (True, [True], [{"volume_size": True}]):
            with self.subTest(unknown=unknown):
                broker = instance(20, 30)
                broker["change"]["after_unknown"] = {"root_block_device": unknown}
                self.assertEqual(exit_code(plan(broker)), 2)

    def test_invalid_action_or_before(self):
        broker = instance(20, 30)
        for actions in (["create"], ["forget"], []):
            broker["change"]["actions"] = actions
            self.assertEqual(exit_code(plan(broker)), 2)
        broker["change"]["actions"] = ["update"]
        del broker["change"]["before"]
        self.assertEqual(exit_code(plan(broker)), 2)

    def test_previous_address_still_protected(self):
        moved = instance(30, 20, "module.renamed")
        moved["previous_address"] = instance()["address"]
        self.assertEqual(exit_code(plan(moved)), 1)
        self.assertEqual(exit_code(plan(instance(30, 20, "module.kafka"))), 1)

    def test_unrelated_resources(self):
        other = instance(30, 20, "module.kafka_metrics[0]")
        helper = dict(instance(30, 20), name="helper", address="module.kafka[0].aws_instance.helper")
        lookup = {"mode": "data", "type": "aws_instance", "address": "data.aws_instance.this"}
        self.assertEqual(exit_code(plan(other, helper, lookup, instance(20, 30))), 0)
        self.assertEqual(exit_code(plan(other, helper, lookup, instance(30, 20))), 1)

    def test_drift_deletion_before_recreation(self):
        deleted = instance(30)
        deleted["change"].update(actions=["delete"], after=None)
        self.assertEqual(exit_code(dict(plan(instance()), resource_drift=[deleted])), 1)
        self.assertEqual(exit_code(dict(plan(), resource_drift=[deleted])), 1)

    def test_unrelated_drift_deletion_does_not_block_growth(self):
        deleted = instance(30, module="module.worker")
        deleted["change"].update(actions=["delete"], after=None)
        self.assertEqual(exit_code(dict(plan(instance(20, 30)), resource_drift=[deleted])), 0)

    def test_drift_and_planned_update(self):
        drift = instance(20, 30)
        self.assertEqual(exit_code(dict(plan(instance(30, 20)), resource_drift=[drift])), 1)
        self.assertEqual(exit_code(dict(plan(instance(30, 30)), resource_drift=[drift])), 0)

    def test_missing_changes_in_nested_modules(self):
        broker = instance(20, 30)
        reference = {key: broker[key] for key in ("address", "type", "mode")}
        values = {"root_module": {"child_modules": [{"resources": [reference]}]}}
        self.assertEqual(exit_code(dict(plan(broker), planned_values=values)), 0)
        self.assertEqual(exit_code(dict(plan(), planned_values=values)), 2)
        self.assertEqual(exit_code(dict(plan(), prior_state={"values": values})), 2)
        self.assertEqual(exit_code(dict(plan(instance()), prior_state={"values": values})), 2)

    def test_empty_plans(self):
        self.assertEqual(exit_code(plan()), 0)
        self.assertEqual(exit_code({"format_version": "1.2", "planned_values": {"root_module": {}}}), 0)

    def test_incomplete_plans_and_state(self):
        for data in [
            {}, {"format_version": "1.2"}, dict(plan(), values={}), dict(plan(), complete=False),
            dict(plan(), errored=True), dict(plan(), deferred_changes=[{}]), dict(plan(), format_version="2.0"),
            dict(plan(), resource_changes=None), dict(plan(), resource_drift={}),
        ]:
            with self.subTest(data=data):
                self.assertEqual(exit_code(data), 2)

    def test_no_input_echo(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(main(io.StringIO("private_invalid_json"), "sandbox"), 2)
            broker = instance(30, 20)
            broker["change"]["before"]["private_ip"] = "private_value"
            self.assertEqual(main(io.StringIO(json.dumps(plan(broker))), "sandbox"), 1)
        self.assertNotIn("private", output.getvalue())


if __name__ == "__main__":
    unittest.main()
