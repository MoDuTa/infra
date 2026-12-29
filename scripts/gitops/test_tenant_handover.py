"""Regional teardown contracts. All scopes, observers and transports are synthetic."""

from copy import deepcopy
import unittest
from unittest.mock import Mock

from policy import canonical, fingerprint, parse
from tenant_checks import TenantDenied, check_api, check_gateway
from tenant_events import INVALIDATED, VERIFIED, check_payload, validate_event
from tenant_evidence import check_delivery
from tenant_handover import check_handover, simulation_handover
from test_tenant_checks import NOW, attest, api_sample, gateway_sample
from test_tenant_events import event


WITH = "WITH_HISTORY"
ZERO = "ZERO_HISTORY"
WITHDRAWN = "WITHDRAWN_ONLY"
NEVER = "NEVER_DEPLOYED"
KINDS = (WITH, ZERO, WITHDRAWN, NEVER)
BEFORE = "2026-12-28T13:59:58+09:00"


def scope(kind):
    return "001", kind, 5, None if kind == NEVER else 1, "deployment-001" if kind == NEVER else None


class RentalHandover(unittest.TestCase):
    def reject(self, kind, proof):
        with self.assertRaises(ValueError):
            check_handover(proof, *scope(kind), NOW)

    def test_tenant_lookup_matches_only_one_kind(self):
        for kind in KINDS:
            proof = simulation_handover(*scope(kind))
            check_handover(proof, *scope(kind), NOW)
            for wrong in set(KINDS) - {kind}:
                with self.subTest(actual=kind, claimed=wrong):
                    self.reject(wrong, proof)

    def test_no_rental_record_cannot_classify_empty_or_absent(self):
        for kind in KINDS:
            proof = simulation_handover(*scope(kind))
            proof["handover"] = simulation_handover(*scope(NEVER))["handover"]
            if kind == NEVER:
                proof["deployment"] = None
            self.reject(kind, proof)

    def test_current_access_is_mandatory_even_with_valid_saved_query_results(self):
        for kind in KINDS:
            for field in ("hasLinkedRides", "hasViewableRides"):
                proof = simulation_handover(*scope(kind))
                old = proof["handover"].pop(field)
                self.reject(kind, proof)
                for wrong in (not old, int(bool(old))):
                    proof["handover"][field] = wrong
                    self.reject(kind, proof)

    def test_linked_but_expired_rides_never_substitute_for_a_confirmed_type(self):
        for kind in KINDS:
            proof = simulation_handover(*scope(kind))
            proof["handover"].update(hasLinkedRides=True, hasViewableRides=False)
            self.reject(kind, proof)
        with self.assertRaises(ValueError):
            check_payload(VERIFIED, dict(gateway_sample()[0], verificationType="EXPIRED_ONLY"))

    def test_handover_requires_current_passed_switched_round(self):
        for key, value in (("prevTenantId", "002"), ("endAppliedNo", 6), ("verifyRound", 2),
                           ("isSwitched", False), ("isPassed", 1), ("invalidatedAt", BEFORE),
                           ("verifiedAt", NOW), ("switchedAt", "2026-12-28T14:01:00+09:00")):
            proof = simulation_handover(*scope(WITH))
            proof["handover"][key] = value
            with self.subTest(key=key):
                self.reject(WITH, proof)

    def test_counts_cannot_coerce_flags_or_hide_missing_rides(self):
        for field, value in (("sourceCount", 1), ("receivedCount", 1), ("missingCount", 1),
                             ("mismatchCount", 1), ("missingCount", False), ("sourceCount", 2.0)):
            proof = simulation_handover(*scope(WITH))
            proof["handover"][field] = value
            with self.subTest(field=field):
                self.reject(WITH, proof)

    def test_zero_history_still_requires_real_deployment_and_three_queries(self):
        proof = simulation_handover(*scope(ZERO))
        self.reject(ZERO, dict(proof, deployment={"tenantId": "001", "rentalDeployed": False}))
        for role in ("citizen", "tenantAdmin", "centralAdmin"):
            for bad in (None, {"isSuccess": False, "checkedCount": 0},
                        {"isSuccess": True, "checkedCount": 1}, {"isSuccess": True}):
                changed = deepcopy(proof)
                changed["handover"]["queryResults"][role] = bad
                with self.subTest(role=role, bad=bad):
                    self.reject(ZERO, changed)

    def test_withdrawn_only_requires_citizen_success_and_both_actual_admin_queries(self):
        for role, count in (("citizen", 1), ("tenantAdmin", 0), ("centralAdmin", 0)):
            for bad in (dict(checkedCount=count), dict(isSuccess=False), dict(checkedCount=False)):
                proof = simulation_handover(*scope(WITHDRAWN))
                proof["handover"]["queryResults"][role].update(bad)
                with self.subTest(role=role, bad=bad):
                    self.reject(WITHDRAWN, proof)

    def test_stored_checked_count_is_a_sample_not_a_current_citizen_count(self):
        proof = simulation_handover(*scope(WITH))
        proof["handover"].update(sourceCount=40, receivedCount=40)
        check_handover(proof, *scope(WITH), NOW)
        proof["handover"]["queryResults"]["citizen"]["checkedCount"] = 0
        self.reject(WITH, proof)

    def test_never_deployed_requires_cancellation_and_complete_resource_history(self):
        for key in ("cancellation", "complete", "jobs", "checkedAt", "inventory", "deploymentEvidenceId"):
            proof = simulation_handover(*scope(NEVER))
            del proof["deployment"][key]
            with self.subTest(missing=key):
                self.reject(NEVER, proof)
        proof = simulation_handover(*scope(NEVER))
        proof["deployment"]["cancellation"]["tenantId"] = "002"
        self.reject(NEVER, proof)

    def test_no_failed_or_inflight_job_can_substitute_for_cancellation(self):
        for status in ("WAITING", "DEPLOYING", "COMPLETED", "FAILED", "CANCEL_FAILED", "PARTIAL", None):
            proof = simulation_handover(*scope(NEVER))
            proof["deployment"]["jobs"][0]["result"] = status
            with self.subTest(status=status):
                self.reject(NEVER, proof)

    def test_unobserved_resources_and_late_ev_rnt_13_contradict_non_deployment(self):
        proof = simulation_handover(*scope(NEVER))
        self.assertIn("evRnt13", proof["deployment"]["inventory"])
        for source in proof["deployment"]["inventory"]:
            for records in (None, ["contradiction"]):
                wrong = deepcopy(proof)
                wrong["deployment"]["inventory"][source] = records
                with self.subTest(source=source, records=records):
                    self.reject(NEVER, wrong)


class GatewayEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = {kind: gateway_sample("test-" + kind, verification_type=kind, verify_round=scope(kind)[3])
                       for kind in KINDS}

    def sample(self, kind=WITH):
        args = deepcopy(self.samples[kind])
        return args, args[2]["gatewayReviews"][args[0]["evidenceId"]]

    def reject(self, args):
        attest(*args)
        with self.assertRaises(ValueError):
            check_gateway(*args)

    def test_four_types_match_rollout_job_observer_and_tenant_get(self):
        for kind, expected in ((WITH, (200, None)), (ZERO, (404, "RNT_RIDE_NOT_FOUND")),
                               (WITHDRAWN, (404, "RNT_RIDE_NOT_FOUND")),
                               (NEVER, (409, "RNT_DETAIL_NOT_SWITCHED"))):
            with self.subTest(kind=kind):
                args, receipt = self.sample(kind)
                payload, _, auth, _, review = args
                validate_event(VERIFIED, "001", event(VERIFIED, payload))
                self.assertEqual(len(set(check_gateway(*args))), 6)
                self.assertEqual(check_delivery(payload, auth, review), receipt["executionId"])
                for pod in payload["gatewayResults"]:
                    self.assertEqual((pod["centralDetailStatus"], pod["centralResponseCode"]), expected)
                    self.assertIs(pod["centralRouteVerified"], True)
                fetch = Mock(return_value=api_sample("TEARDOWN", "001", "job", NOW, payload))
                self.assertEqual(check_api("TEARDOWN", "001", "job", fetch, NOW, payload), NOW)
                fetch.assert_called_once_with("GET", "/internal/tenant/tenants/001/teardown-jobs/job/approval")

    def test_ev_inf_04_round_and_deployment_keys_are_always_present(self):
        for kind in KINDS:
            payload = self.samples[kind][0]
            for key in ("verificationType", "verifyRound", "observationId", "deploymentEvidenceId"):
                missing = dict(payload)
                del missing[key]
                with self.subTest(kind=kind, key=key), self.assertRaises(ValueError):
                    check_payload(VERIFIED, missing)
            for change in (dict(verifyRound=1 if kind == NEVER else None),
                           dict(deploymentEvidenceId=None if kind == NEVER else "unrelated")):
                with self.subTest(kind=kind, change=change), self.assertRaises(ValueError):
                    check_payload(VERIFIED, dict(payload, **change))

    def test_no_legacy_or_wrong_response_fields_in_gateway_event(self):
        for kind in KINDS:
            for key, value in (("centralRouteVerified", 1), ("centralResponseCode", "unknown"),
                               ("centralDetailStatus", 200 if kind != WITH else 404)):
                payload = deepcopy(self.samples[kind][0])
                row = payload["gatewayResults"][1]
                del row[key]
                with self.subTest(kind=kind, missing=key), self.assertRaises(ValueError):
                    check_payload(VERIFIED, payload)
                row[key] = value
                with self.subTest(kind=kind, changed=key), self.assertRaises(ValueError):
                    check_payload(VERIFIED, payload)

    def test_neither_404_nor_409_determines_the_verification_type(self):
        for kind, substitute in ((ZERO, WITHDRAWN), (WITHDRAWN, ZERO), (NEVER, ZERO)):
            args, receipt = self.sample(kind)
            receipt["comparison"] = simulation_handover(*scope(substitute))
            with self.subTest(kind=kind):
                self.reject(args)

    def test_observer_must_match_revision_tenant_and_observation_id(self):
        for key, value in (("infra", "f" * 40), ("tenantId", "002"), ("observationId", None),
                           ("observationId", "another"), ("configVersion", "previous")):
            args, receipt = self.sample()
            receipt["observation"][key] = value
            with self.subTest(key=key):
                self.reject(args)

    def test_approval_is_not_valid_outside_the_observation_window(self):
        args, receipt = self.sample()
        deadline = receipt["observation"]["expiresAt"]
        for now in (deadline, BEFORE):
            with self.subTest(now=now), self.assertRaises(ValueError):
                check_gateway(*args, as_of=now)
        receipt["observation"]["checkedAt"] = BEFORE
        self.reject(args)

    def test_service_repetition_and_unready_or_replaced_pod_cannot_prove_two_targets(self):
        for change in (dict(ready=False), dict(configVersion="wrong"), dict(port=8081),
                       dict(address="gateway.central"), dict(address="192.0.2.1"),
                       dict(address="::ffff:192.0.2.1"), dict(address="::ffff:127.0.0.1")):
            args, receipt = self.sample()
            second = list(receipt["observation"]["targets"].values())[1]
            second.update(change)
            if "address" in change:
                list(receipt["traces"].values())[1].update(change)
            with self.subTest(change=change):
                self.reject(args)

    def test_central_processing_required_even_for_expected_errors(self):
        for kind in (ZERO, WITHDRAWN, NEVER):
            for change in (None, dict(code="missing"), dict(handler="gateway.central"),
                           dict(requestId="other"), dict(tenantId="002"), dict(status=200)):
                args, receipt = self.sample(kind)
                probe = next(iter(receipt["traces"].values()))["central"]
                if change is None:
                    del probe["processing"]
                else:
                    probe["processing"].update(change)
                with self.subTest(kind=kind, change=change):
                    self.reject(args)

    def test_other_tenant_must_handle_a_distinct_request_without_mixing(self):
        for change in (dict(tenantDataMixed=True), dict(podUid="other-pod"), dict(tenantId="001"),
                       dict(requestId="other"), dict(status=404), dict(handler="gateway.central")):
            args, receipt = self.sample()
            next(iter(receipt["traces"].values()))["other"]["processing"].update(change)
            with self.subTest(change=change):
                self.reject(args)

    def test_job_json_cannot_swap_other_history_or_hide_the_central_error_code(self):
        for side, change in (("other", dict(historyRef="0" * 64)), ("other", dict(tenantId="001")),
                             ("central", dict(code=None)), ("central", dict(forwarded=False))):
            args, receipt = self.sample(ZERO)
            payload, _, auth, _, review = args
            run = receipt["executionId"]
            result = parse(auth["gatewayJobResults"][run])
            result["pods"][0][side].update(change)
            auth["gatewayJobResults"][run] = canonical(result)
            receipt["resultPin"] = fingerprint([run, result, review])
            with self.subTest(side=side, change=change), self.assertRaises(ValueError):
                check_delivery(payload, auth, review)

    def test_verifier_job_cannot_assume_deployer_identity_or_receive_kafka_rights(self):
        for field, value in (("labels", {"app.kubernetes.io/name": "infra-deployer"}),
                             ("kafkaGrants", ["Write"]), ("publishEvents", ["EV-INF-04"]),
                             ("egress", [{"target": "kafka", "protocol": "TCP", "port": 9092}])):
            args, receipt = self.sample()
            receipt[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_delivery(args[0], args[2], args[-1])

    def test_api_tnt_34_denials_require_all_three_nulls_even_after_prior_approval(self):
        for kind in (WITH, NEVER):
            payload = self.samples[kind][0]
            for field in ("verifyRound", "endAppliedNo", "evidenceId"):
                ok, data = api_sample("TEARDOWN", "001", "job", NOW, payload)
                denial = dict(data["data"], reasonCode="JOB_MISMATCH", isApproved=False,
                              evidenceId=None, endAppliedNo=None, verifyRound=None)
                with self.assertRaises(TenantDenied):
                    check_api("TEARDOWN", "001", "job", Mock(return_value=(ok, {"data": denial})), NOW, payload)
                denial[field] = data["data"][field] or 1
                with self.subTest(kind=kind, field=field), self.assertRaisesRegex(ValueError, "inconsistent"):
                    check_api("TEARDOWN", "001", "job", Mock(return_value=(ok, {"data": denial})), NOW, payload)

    def test_api_tnt_34_round_null_is_only_valid_for_never_deployed(self):
        for kind in KINDS:
            payload = self.samples[kind][0]
            ok, data = api_sample("TEARDOWN", "001", "job", NOW, payload)
            data["data"]["verifyRound"] = 1 if kind == NEVER else None
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                check_api("TEARDOWN", "001", "job", Mock(return_value=(ok, data)), NOW, payload)

    def test_gateway_event_must_not_predate_its_decision(self):
        payload = self.samples[WITH][0]
        invalid = dict(tenantId="001", evidenceId=payload["evidenceId"], endAppliedNo=5,
                       verifyRound=1, reason="HISTORY_ACCESS_CHANGED", invalidatedAt=NOW)
        for topic, data in ((VERIFIED, payload), (INVALIDATED, invalid)):
            with self.subTest(topic=topic), self.assertRaises(ValueError):
                validate_event(topic, "001", event(topic, data, occurred_at=BEFORE))
