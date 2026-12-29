"""Synthetic Kafka envelopes. No broker, credentials or operational attestations."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from itertools import count
import unittest
from unittest.mock import patch

from catalog import ROOT
from tenant_events import (CANCEL, CANCEL_RESULT, INVALIDATED, RECOVERED, REQUEST, RESEND, RESULT,
                           TOPICS, VERIFIED, access_contract, check_cancel_reply, check_payload, check_time,
                           simulation_type, topic_table, validate_access, validate_event)

WHEN = "2026-12-28T14:00:00+09:00"
SEQUENCE = count(1)
ORIGINAL = "0193d4e7-1da0-7000-8000-000000000000"


def event(topic, payload, event_id=None, occurred_at=None):
    if occurred_at is None:
        when = {VERIFIED: "verifiedAt", INVALIDATED: "invalidatedAt"}.get(topic)
        occurred_at = payload.get(when, WHEN)
    if event_id is None:
        event_id = f"0193d4e7-1da0-7000-8000-{next(SEQUENCE):012x}"
    return dict(eventId=event_id, eventType=simulation_type(topic), schemaVersion=1,
                occurredAt=occurred_at, tenantId=payload["tenantId"], payload=deepcopy(payload))


def examples():
    work = dict(tenantId="003", jobId="job-1")
    routes = dict(tenantId="003", evidenceId="mock-observation", endAppliedNo=5, verifyRound=1)
    gateway = [dict(podUid=uid, configVersion="mock-version", regionalDetailStatus=410,
                    regionalForwardCount=0, centralDetailStatus=200, centralRouteVerified=True,
                    centralResponseCode=None, otherTenantsPassed=True,
                    checkedAt=WHEN) for uid in ("pod-a", "pod-b")]
    return {
        REQUEST: dict(work, jobType="DEPLOY"),
        CANCEL: dict(work, requestedAt=WHEN),
        RESEND: dict(work, jobType="TEARDOWN", requestedAt=WHEN),
        RESULT: dict(work, jobType="TEARDOWN", result="COMPLETED", failureReason=None, checkedAt=WHEN),
        RECOVERED: dict(work, recoveredAt=WHEN),
        CANCEL_RESULT: dict(work, requestEventId=ORIGINAL, result="CANCELLED", failureReason=None, checkedAt=WHEN),
        VERIFIED: dict(routes, gatewayResults=gateway, verifiedAt=WHEN, verificationType="WITH_HISTORY",
                       deploymentEvidenceId=None, observationId="observer-003"),
        INVALIDATED: dict(routes, reason="CONFIG_CHANGED", invalidatedAt=WHEN),
    }


class TopicContracts(unittest.TestCase):
    def test_assigned_numbers_match_all_eight_topics(self):
        expected = {
            "central.tenant.deployment-requested": "EV-TNT-06",
            "central.tenant.deployment-cancel-requested": "EV-TNT-07",
            "central.tenant.deployment-result-resend-requested": "EV-TNT-08",
            "central.infra.deployment-result": "EV-INF-01",
            "central.infra.deployment-recovered": "EV-INF-02",
            "central.infra.deployment-cancel-result": "EV-INF-03",
            "central.infra.gateway-routes-verified": "EV-INF-04",
            "central.infra.gateway-routes-invalidated": "EV-INF-05",
        }
        topics = access_contract()["topics"]
        self.assertEqual({k: v["reference"] for k, v in topics.items()}, expected)
        for name, number in expected.items():
            self.assertNotIn("proposal", topics[name])
            self.assertEqual(simulation_type(name), number)

    def test_invalid_source_numbers_block_both_review_and_simulation(self):
        for reference in (None, "EV-INF-09", "EV-INF-01", "EV-INF-05", "EV-TNT-09", "EV-INF-2"):
            bad = replace(TOPICS[RECOVERED], reference=reference)
            with self.subTest(reference=reference), patch.dict(TOPICS, {RECOVERED: bad}):
                with self.assertRaises(ValueError):
                    access_contract()
                with self.assertRaises(ValueError):
                    topic_table()
                with self.assertRaises(ValueError):
                    simulation_type(RECOVERED)

    def test_unique_numbers_swapped_within_one_publisher_are_rejected(self):
        with patch.dict(TOPICS, {RECOVERED: replace(TOPICS[RECOVERED], reference="EV-INF-01"),
                                 RESULT: replace(TOPICS[RESULT], reference="EV-INF-02")}):
            with self.assertRaises(ValueError):
                access_contract()

    def test_candidate_cannot_unassign_or_reassign_a_number(self):
        for changes in (dict(reference=None, proposal="EV-INF-02"), dict(proposal="EV-INF-03"),
                        dict(reference="EV-INF-09"), dict(producer="tenant", consumer="infra",
                             operations={"tenant": ["Write"], "infra": ["Read"]})):
            candidate = access_contract()
            candidate["topics"][RECOVERED].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_access(candidate)

    def test_direction_and_approved_topic_inventory(self):
        data = access_contract()
        validate_access(data)
        self.assertIs(data["enabled"], False)
        self.assertEqual((data["protocol"], data["mechanism"]), ("SASL_SSL", "SCRAM-SHA-512"))
        self.assertEqual(data["principals"], {
            "infra": dict(account="infra.central", consumerGroup="infra-central"),
            "tenant": dict(account=None, consumerGroup="tenant-central"),
            "replay": dict(account="kafka-replay.infra-ops", consumerGroup="infra-central-dlt-replay")})
        self.assertEqual(len(data["topics"]), 8)
        for i, (name, row) in enumerate(data["topics"].items()):
            sender, receiver = ("tenant", "infra") if i < 3 else ("infra", "tenant")
            self.assertTrue(name.startswith(f"central.{sender}."))
            self.assertEqual((row["producer"], row["consumer"], row["key"]), (sender, receiver, "tenantId"))
            self.assertEqual(row["operations"], {sender: ["Write"], receiver: ["Read"]})

    def test_only_agreed_accounts_and_groups(self):
        for service in ("tenant", "infra", "replay"):
            wrong_account = "kafka-replay.infra-ops" if service == "infra" else "infra.central"
            for field, value in (("account", "kafka-replay.central"), ("account", "DeadLetterReplayApplication"),
                                 ("account", "OutboxResendApplication"), ("account", wrong_account),
                                 ("account", "MODUTA_INTERNAL_TOKEN"), ("credential", "X-Internal-Token"),
                                 ("consumerGroup", "*"), ("consumerGroup", "unapproved")):
                data = access_contract()
                data["principals"][service][field] = value
                with self.subTest(service=service, value=value), self.assertRaises(ValueError):
                    validate_access(data)

    def test_no_reverse_direction_or_broad_permissions(self):
        for name in TOPICS:
            for extra in ("Create", "Delete", "*", "Write" if name.startswith("central.tenant.") else "Read"):
                data = access_contract()
                data["topics"][name]["operations"]["infra"].append(extra)
                with self.subTest(name=name, extra=extra), self.assertRaises(ValueError):
                    validate_access(data)
        data = access_contract()
        data["topics"]["central.tenant.*"] = data["topics"].pop(RESEND)
        with self.assertRaises(ValueError):
            validate_access(data)

    def test_disabled_and_tls_required(self):
        for key, value in (("enabled", True), ("enabled", 0), ("protocol", "PLAINTEXT"), ("mechanism", "PLAIN")):
            with self.assertRaises(ValueError):
                validate_access({**access_contract(), key: value})

    def test_published_table_matches_review_input(self):
        text = (ROOT / "docs/tenant-topics.md").read_text(encoding="utf-8")
        self.assertEqual("\n".join(line for line in text.splitlines() if line.startswith("|")), topic_table())


class Envelopes(unittest.TestCase):
    def test_all_cross_topic_codes_and_legacy_placeholders_are_rejected(self):
        for name, payload in examples().items():
            message = event(name, payload)
            wrong = [simulation_type(other) for other in TOPICS if other != name]
            for number in [*wrong, "simulation:" + name]:
                with self.subTest(name=name, number=number), self.assertRaises(ValueError):
                    validate_event(name, "003", dict(message, eventType=number))

    def test_allocated_tenant_range_and_city_isolation(self):
        for topic, payload in examples().items():
            for tenant in ("001", "002", "999"):
                message = event(topic, dict(payload, tenantId=tenant))
                validate_event(topic, tenant, message)
                with self.subTest(topic=topic, tenant=tenant), self.assertRaises(ValueError):
                    validate_event(topic, "002" if tenant == "001" else "001", message)
            with self.subTest(topic=topic), self.assertRaises(ValueError):
                validate_event(topic, "000", event(topic, dict(payload, tenantId="000")))

    def test_verified_event_must_follow_both_pod_observations(self):
        for pod in range(2):
            message = event(VERIFIED, examples()[VERIFIED])
            message["payload"]["gatewayResults"][pod]["checkedAt"] = "2026-12-28T14:00:01+09:00"
            with self.subTest(pod=pod), self.assertRaises(ValueError):
                validate_event(VERIFIED, "003", message)

    def test_all_eight_assigned_event_types(self):
        self.assertEqual({rule.reference for rule in TOPICS.values()},
                         {"EV-TNT-06", "EV-TNT-07", "EV-TNT-08", "EV-INF-01",
                          "EV-INF-02", "EV-INF-03", "EV-INF-04", "EV-INF-05"})
        for topic, payload in examples().items():
            with self.subTest(topic=topic):
                message = event(topic, payload)
                before = deepcopy(message)
                self.assertIsNone(validate_event(topic, "003", message))
                self.assertEqual(before, message)

    def test_recovered_at_is_independent_and_cannot_fall_back_to_occurred_at(self):
        payload = examples()[RECOVERED]
        message = event(RECOVERED, payload, occurred_at="2026-12-28T14:01:00+09:00")
        validate_event(RECOVERED, "003", message)
        self.assertNotEqual(message["occurredAt"], message["payload"]["recoveredAt"])
        for when in (None, "", "not a date", "2026-12-28T05:00:00Z"):
            with self.subTest(when=when), self.assertRaises(ValueError):
                validate_event(RECOVERED, "003", event(RECOVERED, dict(payload, recoveredAt=when)))

    def test_tenant_key_envelope_and_payload_must_agree(self):
        for topic, payload in examples().items():
            for wrong in ("3", "００３", "003 ", "002", 3, None):
                message = event(topic, payload)
                with self.assertRaises(ValueError):
                    validate_event(topic, wrong, message)
                with self.assertRaises(ValueError):
                    validate_event(topic, "003", dict(message, tenantId=wrong))
                message["payload"]["tenantId"] = wrong
                with self.assertRaises(ValueError):
                    validate_event(topic, "003", message)
                if wrong != "002":
                    with self.assertRaises(ValueError):
                        validate_event(topic, wrong, dict(message, tenantId=wrong))

    def test_missing_envelope_fields_and_wrong_json_types(self):
        message = event(REQUEST, examples()[REQUEST])
        for name in message:
            missing = message.copy()
            del missing[name]
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_event(REQUEST, "003", missing)
            with self.assertRaises(ValueError):
                validate_event(REQUEST, "003", {**message, name: []})
        for version in (True, 1.0, 0, 2, "1"):
            with self.assertRaises(ValueError):
                validate_event(REQUEST, "003", dict(message, schemaVersion=version))

    def test_wrong_topic_or_assigned_event_type(self):
        for topic, payload in examples().items():
            message = event(topic, payload)
            with self.assertRaises(ValueError):
                validate_event(topic, "003", dict(message, eventType="EV-UNKNOWN"))
            with self.assertRaises(ValueError):
                validate_event(topic + "-dlt", "003", message)
        message = event(REQUEST, examples()[REQUEST])
        with self.assertRaises(ValueError):
            validate_event(REQUEST, "003", dict(message, eventType="EV-INF-01"))

    def test_unapproved_payload_extensions_and_missing_fields(self):
        for topic, payload in examples().items():
            with self.assertRaises(ValueError):
                check_payload(topic, dict(payload, isApproved=True))
            for name in payload:
                missing = payload.copy()
                del missing[name]
                with self.subTest(topic=topic, missing=name), self.assertRaises(ValueError):
                    check_payload(topic, missing)
                with self.subTest(topic=topic, malformed=name), self.assertRaises(ValueError):
                    check_payload(topic, {**payload, name: {}})

    def test_resend_is_a_business_request_for_teardown_only(self):
        payload = examples()[RESEND]
        check_payload(RESEND, payload)
        for kind in ("DEPLOY", "REPLAY", "TEARDOWN ", None):
            with self.assertRaises(ValueError):
                check_payload(RESEND, dict(payload, jobType=kind))

    def test_result_and_failure_reason(self):
        payload = examples()[RESULT]
        check_payload(RESULT, dict(payload, result="FAILED", failureReason="mock failure"))
        for changes in (dict(result="CANCELLED"), dict(result="FAILED"), dict(result="FAILED", failureReason=" "),
                        dict(failureReason="unexpected"), dict(jobType="REDEPLOY")):
            with self.assertRaises(ValueError):
                check_payload(RESULT, {**payload, **changes})

    def test_cancel_request_reference_and_results(self):
        request = event(CANCEL, examples()[CANCEL])
        payload = dict(examples()[CANCEL_RESULT], requestEventId=request["eventId"])
        for outcome in ("CANCELLED", "ALREADY_COMPLETED", "ALREADY_FAILED", "CANCEL_FAILED"):
            cause = "mock failure" if outcome == "CANCEL_FAILED" else None
            reply = event(CANCEL_RESULT, dict(payload, result=outcome, failureReason=cause))
            check_cancel_reply("003", request, reply)
        unrelated = event(CANCEL, examples()[CANCEL])
        for changes in (dict(requestEventId=unrelated["eventId"]), dict(jobId="job-2"), dict(tenantId="002")):
            with self.assertRaises(ValueError):
                check_cancel_reply("003", request, event(CANCEL_RESULT, {**payload, **changes}))
        for changes in (dict(result="FAILED"), dict(result="CANCEL_FAILED"), dict(requestEventId="unknown")):
            with self.assertRaises(ValueError):
                check_payload(CANCEL_RESULT, {**payload, **changes})
        with self.assertRaises(ValueError):
            validate_event(CANCEL_RESULT, "003", event(CANCEL_RESULT, payload, request["eventId"]))

    def test_event_and_business_identifiers(self):
        for event_id in ("", ORIGINAL.upper(), ORIGINAL.replace("-7000-", "-4000-"), 7):
            with self.assertRaises(ValueError):
                validate_event(REQUEST, "003", event(REQUEST, examples()[REQUEST], event_id))
        for job in ("", " ", "a" * 41, "job/1", True):
            with self.assertRaises(ValueError):
                check_payload(REQUEST, dict(examples()[REQUEST], jobId=job))

    def test_gateway_revisions_and_invalidation_causes(self):
        data = examples()[INVALIDATED]
        for reason in ("POD_REPLACED", "CONFIG_CHANGED", "ROLLBACK", "HISTORY_ACCESS_CHANGED"):
            check_payload(INVALIDATED, dict(data, reason=reason))
        for field in ("endAppliedNo", "verifyRound"):
            for value in (True, 1.0, -1, 0, "1", 2**53):
                with self.assertRaises(ValueError):
                    check_payload(INVALIDATED, {**data, field: value})
        for changes in (dict(evidenceId=" "), dict(reason="REPLACED")):
            with self.assertRaises(ValueError):
                check_payload(INVALIDATED, {**data, **changes})

    def test_gateway_event_checks_nested_results(self):
        data = examples()[VERIFIED]
        data["gatewayResults"][1]["regionalForwardCount"] = 1
        with self.assertRaises(ValueError):
            validate_event(VERIFIED, "003", event(VERIFIED, data))

    def test_kst_in_every_timestamp(self):
        self.assertEqual(check_time(WHEN).utcoffset(), timedelta(hours=9))
        self.assertEqual(check_time(WHEN.replace("00+", "00.123+")).microsecond, 123000)
        for invalid in (WHEN.replace("T", " "), WHEN.replace("28T", "32T"), WHEN.replace("+09:00", "+08:00"),
                        WHEN[:-6], WHEN[:-6] + "Z", WHEN[:-6] + "+00:00", None, 0):
            with self.assertRaises(ValueError):
                check_time(invalid)
        for topic, payload in examples().items():
            with self.assertRaises(ValueError):
                validate_event(topic, "003", event(topic, payload, occurred_at=WHEN[:-6] + "Z"))
            for name in payload:
                if name.endswith("At"):
                    with self.assertRaises(ValueError):
                        check_payload(topic, {**payload, name: WHEN[:-6]})
