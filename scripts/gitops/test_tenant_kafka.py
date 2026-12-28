"""Check the agreed demo inventory and privileges without contacting Kafka."""

from collections import Counter
import unittest

from tenant_events import CANCEL, REQUEST, RESEND, RESULT, access_contract, validate_access
from tenant_kafka import check_replay, failure_destination


TENANT = (REQUEST, CANCEL, RESEND)
REPLAY = "kafka-replay.infra-ops"
GROUP = "infra-central-dlt-replay"


class KafkaInventory(unittest.TestCase):
    def test_all_48_names_are_unique_and_each_has_one_creator(self):
        data = access_contract()
        inventory = data["topicInventory"]
        self.assertEqual(len(inventory), 48)
        self.assertEqual(Counter((row["owner"], row["kind"]) for row in inventory.values()), {
            ("infra", "original"): 5, ("infra", "retry"): 12, ("infra", "dlt"): 3,
            ("tenant", "original"): 3, ("tenant", "retry"): 20, ("tenant", "dlt"): 5})
        for source in data["topics"]:
            producer, receiver = ("tenant", "infra") if source in TENANT else ("infra", "tenant")
            self.assertEqual(inventory[source], dict(owner=producer, kind="original"))
            for suffix in ("retry-1000", "retry-5000", "retry-30000", "retry-300000", "dlt"):
                name = f"{source}.{receiver}-central.{suffix}"
                kind = "dlt" if suffix == "dlt" else "retry"
                self.assertEqual(inventory[name], dict(owner=receiver, kind=kind, source=source))

    def test_demo_defaults_do_not_enable_operations(self):
        data = access_contract()
        self.assertEqual(data["demo"], dict(partitions=3, replicationFactor=1, retentionDays=10,
                                            autoCreateTopics=False))
        self.assertIs(data["enabled"], False)
        for change in (dict(partitions=4), dict(replicationFactor=-1), dict(retentionDays=7),
                       dict(autoCreateTopics=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_access(dict(data, demo={**data["demo"], **change}))

    def test_wrong_creator_extra_or_missing_topics_rejected(self):
        for change in ("creator", "missing", "extra"):
            data = access_contract()
            inventory = data["topicInventory"]
            if change == "creator":
                inventory[REQUEST + ".infra-central.dlt"]["owner"] = "tenant"
            elif change == "missing":
                del inventory[RESULT + ".tenant-central.retry-5000"]
            else:
                inventory[REQUEST + ".infra-central.retry-300000-1"] = inventory[REQUEST].copy()
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_access(data)

    def test_ten_retries_reuse_last_topic_then_go_to_dlt(self):
        data = access_contract()
        delays = [1000, 5000, 30000] + [300000] * 7
        self.assertEqual(data["retryDelaysMs"], delays)
        for source in data["topics"]:
            group = "infra-central" if source in TENANT else "tenant-central"
            for used, delay in enumerate(delays):
                self.assertEqual(failure_destination(source, "transient", used), f"{source}.{group}.retry-{delay}")
            self.assertEqual(failure_destination(source, "transient", 10), f"{source}.{group}.dlt")

    def test_format_and_version_failures_bypass_retries_and_business_refusals_stop(self):
        for source in access_contract()["topics"]:
            group = "infra-central" if source in TENANT else "tenant-central"
            for cause in ("malformed", "unsupported-version"):
                self.assertEqual(failure_destination(source, cause, 0), f"{source}.{group}.dlt")
            self.assertIsNone(failure_destination(source, "business-rejection", 0))

    def test_only_kafka_consumer_failures_use_retry_schedule(self):
        for args in ((REQUEST, "http-503", 0), (REQUEST, "http-timeout", 0),
                     (REQUEST, "http-transport", 0), (RESEND, "result-missing", 0),
                     (REQUEST + ".infra-central.dlt", "transient", 0),
                     (REQUEST, "transient", -1), (REQUEST, "transient", True), (REQUEST, "transient", 11)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                failure_destination(*args)


class KafkaPermissions(unittest.TestCase):
    def test_exact_deployment_and_replay_topic_operations(self):
        data = access_contract()
        deployment, replay = {}, {}
        for source in data["topics"]:
            if source not in TENANT:
                deployment[source] = ["Create", "Write"]
                continue
            deployment[source] = ["Read"]
            for delay in (1000, 5000, 30000, 300000):
                deployment[f"{source}.infra-central.retry-{delay}"] = ["Create", "Read", "Write"]
            dlt = source + ".infra-central.dlt"
            deployment[dlt] = ["Create", "Write"]
            replay[dlt] = ["Read"]
            replay[source] = ["Write"]
        self.assertEqual(data["acl"], {
            "infra": dict(topics=deployment, groupReadLiteral=["infra-central"]),
            "replay": dict(topics=replay, groupReadLiteral=[GROUP])})

    def test_no_normal_dlt_read_original_republish_or_extra_replay_privileges(self):
        for account, name, operation in (
                ("infra", REQUEST + ".infra-central.dlt", "Read"), ("infra", RESEND, "Write"),
                ("infra", RESULT + ".tenant-central.dlt", "Read"), ("infra", "*", "Create"),
                ("replay", RESULT, "Write"), ("replay", CANCEL, "Read"),
                ("replay", REQUEST + ".infra-central.dlt", "Create")):
            data = access_contract()
            data["acl"][account]["topics"].setdefault(name, []).append(operation)
            with self.subTest(account=account, name=name, operation=operation), self.assertRaises(ValueError):
                validate_access(data)

    def test_normal_group_prefix_would_include_replay_and_is_rejected(self):
        self.assertTrue(GROUP.startswith("infra-central"))
        for field, group in (("groupReadPrefix", "infra-central"), ("groupReadLiteral", GROUP),
                             ("groupReadLiteral", "infra-central*"), ("groupReadLiteral", "*"),
                             ("groupReadLiteral", REQUEST + ".infra-central.retry-1000")):
            data = access_contract()
            data["acl"]["infra"].setdefault(field, []).append(group)
            with self.subTest(group=group), self.assertRaises(ValueError):
                validate_access(data)

    def test_infra_group_exception_never_grants_unverified_examples_or_changes_backend(self):
        data = access_contract()
        self.assertEqual(data["groupRegistration"], dict(
            infra="LITERAL", replay="LITERAL", existingBackend="PREFIXED", infraRetryGroupIds=None))
        examples = [f"infra-central.infra-central.retry-{ms}" for ms in (1000, 5000, 30000, 300000)]
        for change in (dict(infra="PREFIXED"), dict(replay="PREFIXED"), dict(existingBackend="LITERAL"),
                       dict(infraRetryGroupIds=examples), dict(infraRetryGroupIds=[])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_access(dict(data, groupRegistration={**data["groupRegistration"], **change}))
        data["acl"]["infra"]["groupReadLiteral"].extend(examples)
        with self.assertRaises(ValueError):
            validate_access(data)

    def test_replay_requires_its_own_identity_and_exact_original_pair(self):
        for source in TENANT:
            dlt = source + ".infra-central.dlt"
            check_replay(REPLAY, GROUP, dlt, source, cause_reviewed=True, approved=True)
            for account, group, destination in (("infra.central", GROUP, source),
                                                ("kafka-replay", GROUP, source),
                                                ("vso-kafka-replay", GROUP, source),
                                                (REPLAY, "infra-central", source),
                                                (REPLAY, GROUP, RESULT),
                                                (REPLAY, GROUP, CANCEL if source == REQUEST else REQUEST)):
                with self.subTest(source=source, destination=destination), self.assertRaises(ValueError):
                    check_replay(account, group, dlt, destination, cause_reviewed=True, approved=True)

    def test_cause_review_and_separate_replay_approval_required(self):
        for reviewed, approved in ((True, False), (False, True), (1, True), (True, "yes")):
            with self.subTest(reviewed=reviewed, approved=approved), self.assertRaises(ValueError):
                check_replay(REPLAY, GROUP, REQUEST + ".infra-central.dlt", REQUEST,
                             cause_reviewed=reviewed, approved=approved)
