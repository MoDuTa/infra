"""Simulated Tenant checks bound to an actual rendered GitOps rehearsal."""

import unittest
from copy import deepcopy
from unittest.mock import Mock

from policy import canonical, fingerprint
from tenant_checks import LookupPolicy, TenantDenied, check_api, check_gateway, check_results, first_denial
from test_review import config_map, issue, observed

NOW = "2026-12-28T14:00:00+09:00"
LATER = "2026-12-28T14:00:01+09:00"


def api_sample(job_type, tenant_id, job_id, now, verified=None):
    data = dict(tenantId=tenant_id, jobId=job_id, checkedAt=now, reasonCode=None)
    if job_type == "DEPLOY":
        data.update(isExecutable=True, currentJobId=job_id)
    elif job_type == "TEARDOWN":
        data.update(isApproved=True, evidenceId=verified["evidenceId"], endAppliedNo=verified["endAppliedNo"],
                    verifyRound=verified["verifyRound"])
    else:
        raise ValueError("wrong job type")
    return 200, dict(data=data)


def attest(payload, files, auth, data, review):
    # Reissue the review to test semantic failures independently of fingerprint mismatches.
    receipt = auth["gatewayReviews"][payload["evidenceId"]]
    review.update(payload=fingerprint(payload), rollout=fingerprint(data), traces=fingerprint(receipt["traces"]))
    receipt["approval"] = fingerprint(review)
    # Synthetic Job output travels separately from the independent collector's receipt.
    run = receipt["executionId"]
    result = dict(executionId=run, tenantId=payload["tenantId"], evidenceId=payload["evidenceId"],
                  endAppliedNo=payload["endAppliedNo"], verifyRound=payload["verifyRound"], pods=[])
    for trace in receipt["traces"].values():
        pod = deepcopy(trace)
        pod.pop("tenantId", None)
        pod["otherTenantsPassed"] = True
        pod["central"]["forwarded"] = True
        result["pods"].append(pod)
    auth["gatewayJobResults"] = {run: canonical(result)}
    receipt["resultPin"] = fingerprint([run, result, review])
    ids = [t[side]["requestId"] for t in receipt["traces"].values() for side in ("regional", "central")]
    receipt["accessCheck"] = dict(
        role="CITIZEN", ordinarySession=True, approvedLogin=True, authenticated=True, validThroughout=True,
        oneSession=True, loginPerPod=False, credentials=["Access Token"], sameCitizen=True,
        executionId=run, historyRef=fingerprint(["simulation", "same-history", "001"]), requestIds=sorted(ids))


def gateway_sample(evidence_id="evidence-example-001", verify_round=1, end_applied_no=5, verified_at=NOW):
    files, auth, data = deepcopy(observed("route:001"))
    version = config_map(files)["metadata"]["name"]
    rows, traces = [], {}
    for pod in data["units"]["central/gateway"]["pods"]:
        uid = pod["uid"]
        info = dict(podUid=uid, configVersion=version, checkedAt=verified_at)
        rows.append(dict(**info, regionalDetailStatus=410, regionalForwardCount=0,
                         centralDetailStatus=200, otherTenantsPassed=True))
        probe = dict(checkedAt=verified_at, historyRef=fingerprint(["simulation", "same-history", "001"]))
        traces[uid] = dict(**info, tenantId="001", captureComplete=True,
                           regional=dict(**probe, requestId=fingerprint([evidence_id, uid, "regional"]),
                                         route="RT-GWY-06", status=410, servedBy=None, forwards=[]),
                           central=dict(**probe, requestId=fingerprint([evidence_id, uid, "central"]),
                                        route="RT-GWY-14", status=200, servedBy="http://rental.central:8080"))
    payload = dict(tenantId="001", gatewayResults=rows, evidenceId=evidence_id, verifyRound=verify_round,
                   endAppliedNo=end_applied_no, verifiedAt=verified_at)
    review = dict(evidenceId=evidence_id, reviewer="simulation-operator", confirmed=True, confirmedAt=verified_at)
    auth["gatewayReviews"] = {evidence_id: dict(reviewer=review["reviewer"], traces=traces,
                                                executionId=fingerprint(["simulation-run", evidence_id]),
                                                namespace="infra-ops", serviceAccount="infra-gateway-verifier",
                                                exitCode=0)}
    args = payload, files, auth, data, review
    attest(*args)
    return args


class TenantChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.verified = gateway_sample()[0]

    def check(self, job, fetch, now=NOW):
        return check_api(job, "001", "job-1", fetch, now, self.verified if job == "TEARDOWN" else None)

    def test_exact_two_get_contracts(self):
        for job, suffix in (("DEPLOY", "deployment-jobs/job-1/eligibility"),
                            ("TEARDOWN", "teardown-jobs/job-1/approval")):
            fetch = Mock(return_value=api_sample(job, "001", "job-1", NOW, self.verified))
            self.assertEqual(self.check(job, fetch), NOW)
            fetch.assert_called_once_with("GET", "/internal/tenant/tenants/001/" + suffix)

    def test_invalid_identity_does_not_issue_request(self):
        for job, tenant, uid in (("DELETE", "001", "job"), ("DEPLOY", "1", "job"),
                                 ("DEPLOY", "001", "../other"), ("DEPLOY", "001", "job?admin=1"),
                                 ("DEPLOY", "001", "j" * 41), ("DEPLOY", 1, "job")):
            fetch = Mock()
            with self.subTest(uid=uid), self.assertRaises(ValueError):
                check_api(job, tenant, uid, fetch, NOW)
            fetch.assert_not_called()

    def test_failed_transport_never_reuses_success(self):
        for job in ("DEPLOY", "TEARDOWN"):
            ok = api_sample(job, "001", "job-1", NOW, self.verified)
            for failure in (None, TimeoutError(), ConnectionError(), (401, ok[1]), (403, ok[1]), (503, ok[1]), ok):
                fetch = Mock(side_effect=[ok, failure])
                self.check(job, fetch)
                with self.subTest(job=job, failure=str(failure)), self.assertRaises(ValueError):
                    self.check(job, fetch, LATER)
                self.assertEqual(fetch.call_count, 2)

    def test_job_types_never_share_an_approval(self):
        for job, other in (("DEPLOY", "TEARDOWN"), ("TEARDOWN", "DEPLOY")):
            with self.subTest(job=job), self.assertRaises(ValueError):
                self.check(job, Mock(return_value=api_sample(other, "001", "job-1", NOW, self.verified)))

    def test_missing_fields_and_wrong_response_types(self):
        for job in ("DEPLOY", "TEARDOWN"):
            status, body = api_sample(job, "001", "job-1", NOW, self.verified)
            for key in body["data"]:
                malformed = deepcopy(body)
                del malformed["data"][key]
                with self.subTest(key=key), self.assertRaises(ValueError):
                    self.check(job, Mock(return_value=(status, malformed)))
            for wrong in (dict(tenantId="002"), dict(jobId="other"), dict(checkedAt="2026-12-28T05:00:00Z"),
                          dict(tenantId=1), dict(reasonCode="hold")):
                malformed = deepcopy(body)
                malformed["data"].update(wrong)
                with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                    self.check(job, Mock(return_value=(status, malformed)))

    def test_only_current_waiting_deployment(self):
        for change in (dict(currentJobId="old"), dict(jobStatus="FAILED"), dict(isExecutable=False),
                       dict(isExecutable=1)):
            response = api_sample("DEPLOY", "001", "job-1", NOW)
            response[1]["data"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check("DEPLOY", Mock(return_value=response))

    def test_six_fields_without_tenant_internal_status(self):
        data = dict(tenantId="001", jobId="job-1", currentJobId="job-1",
                    isExecutable=True, reasonCode=None, checkedAt=NOW)
        self.assertEqual(self.check("DEPLOY", Mock(return_value=(200, {"data": data}))), NOW)
        for changed in (dict(data, jobStatus="WAITING"), dict(data, isExecutable="true"),
                        dict(data, reasonCode=""), dict(data, checkedAt=LATER)):
            with self.subTest(keys=list(changed)), self.assertRaises(ValueError):
                self.check("DEPLOY", Mock(return_value=(200, {"data": changed})))

    def test_denial_codes_never_authorize_an_attempt(self):
        for reason in ("JOB_MISMATCH", "JOB_NOT_WAITING", "TENANT_ENDED", "DEPLOYMENT_CANCELLED",
                       "unknown", 1, [], {}):
            for flag in (True, False):
                status, body = api_sample("DEPLOY", "001", "job-1", NOW)
                body["data"].update(reasonCode=reason, isExecutable=flag)
                with self.subTest(reason=reason, flag=flag), self.assertRaises(ValueError):
                    self.check("DEPLOY", Mock(return_value=(status, body)))

    def test_malformed_transport_and_unexpected_failure(self):
        ok = api_sample("DEPLOY", "001", "job-1", NOW)
        for response in ((200.0, ok[1]), (200, dict(ok[1], extra={})), (200, {"data": []}),
                         (403, {"code": "TNT_CALLER_DENIED"}), RuntimeError("private diagnostic")):
            fetch = Mock(side_effect=[ok, response])
            self.check("DEPLOY", fetch)
            with self.assertRaises(ValueError) as caught:
                self.check("DEPLOY", fetch)
            self.assertNotIn("private diagnostic", str(caught.exception))
            self.assertEqual(fetch.call_count, 2)

    def test_teardown_reasons_in_tenant_priority_order(self):
        reasons = ("JOB_MISMATCH", "JOB_NOT_WAITING", "REAPPROVAL_REQUIRED",
                   "EVIDENCE_INVALIDATED", "EVIDENCE_MISSING", "TEARDOWN_CONDITIONS_NOT_MET")
        self.assertIsNone(first_denial(()))
        for index, code in enumerate(reasons):
            with self.subTest(code=code):
                self.assertEqual(first_denial(reasons[index:][::-1]), code)
                response = api_sample("TEARDOWN", "001", "job-1", NOW, self.verified)
                response[1]["data"].update(isApproved=False, reasonCode=code)
                fetch = Mock(return_value=response)
                with self.assertRaises(TenantDenied) as err:
                    check_api("TEARDOWN", "001", "job-1", fetch, NOW, self.verified)
                self.assertEqual(err.exception.reason, code)
                self.assertEqual(err.exception.action, "stop" if index == 0 else "hold")
                fetch.assert_called_once()

    def test_reapproval_takes_priority_over_previous_invalidation(self):
        self.assertEqual(first_denial(["EVIDENCE_INVALIDATED", "EVIDENCE_MISSING"]), "EVIDENCE_INVALIDATED")
        self.assertEqual(first_denial(["EVIDENCE_INVALIDATED", "REAPPROVAL_REQUIRED"]), "REAPPROVAL_REQUIRED")
        with self.assertRaises(ValueError):
            first_denial(["UNKNOWN", "REAPPROVAL_REQUIRED"])

    def test_unknown_teardown_reason_or_null_evidence_never_grants_access(self):
        for reason in ("OTHER", None, [], "EVIDENCE_MISSING"):
            for flag in (False, True):
                data = api_sample("TEARDOWN", "001", "job-1", NOW, self.verified)
                data[1]["data"].update(reasonCode=reason, isApproved=flag, evidenceId=None,
                                       endAppliedNo=None, verifyRound=None)
                with self.subTest(reason=reason, flag=flag), self.assertRaises(ValueError):
                    self.check("TEARDOWN", Mock(return_value=data))

    def test_only_separate_get_can_recover_from_transport_or_server_error(self):
        for job in ("DEPLOY", "TEARDOWN"):
            ok = api_sample(job, "001", "job-1", LATER, self.verified)
            for error in ((403, {"code": "TNT_CALLER_DENIED"}), (429, {}), (200, {}), None,
                          RuntimeError(), (500, {}), (599, {}), TimeoutError(), ConnectionError()):
                with self.subTest(job=job, error=type(error)):
                    fetch = Mock(side_effect=[error, ok])
                    with self.assertRaises(ValueError):
                        self.check(job, fetch)
                    fetch.assert_called_once()
                    self.assertEqual(self.check(job, fetch, LATER), LATER)
                    self.assertEqual(fetch.call_count, 2)

    def test_three_second_deadline_is_identical_for_both_gets(self):
        for job in ("DEPLOY", "TEARDOWN"):
            proof = self.verified if job == "TEARDOWN" else None
            for elapsed in (0.05, 3, 3.001, -1, float("nan")):
                with self.subTest(job=job, elapsed=elapsed):
                    ok = api_sample(job, "001", "job-1", NOW, proof)
                    fetch = Mock(return_value=ok)
                    policy = LookupPolicy(clock=Mock(side_effect=[10, 10 + elapsed]))
                    if 0 <= elapsed <= 3:
                        self.assertEqual(check_api(job, "001", "job-1", fetch, NOW, proof, policy=policy), NOW)
                    else:
                        with self.assertRaisesRegex(ValueError, "deadline"):
                            check_api(job, "001", "job-1", fetch, NOW, proof, policy=policy)
                    fetch.assert_called_once()

    def test_kafka_retry_schedule_cannot_trigger_http_retries(self):
        from tenant_kafka import RETRY_MS
        self.assertEqual(len(RETRY_MS), 10)
        fetch = Mock(return_value=(503, {}))
        with self.assertRaises(ValueError):
            self.check("TEARDOWN", fetch)
        fetch.assert_called_once()
        with self.assertRaises(TypeError):
            LookupPolicy(delays=RETRY_MS)

    def test_clock_tolerance_requires_explicit_simulation_input(self):
        for kwargs in (dict(clock=None), dict(clock=False), dict(skew_seconds=-1), dict(skew_seconds=True)):
            with self.assertRaises(ValueError):
                LookupPolicy(**kwargs)
        fetch = Mock(return_value=api_sample("TEARDOWN", "001", "job-1", NOW, self.verified))
        with self.assertRaises(ValueError):
            self.check("TEARDOWN", fetch, LATER)
        self.assertEqual(check_api("TEARDOWN", "001", "job-1", fetch, LATER, self.verified,
                                   policy=LookupPolicy(skew_seconds=1)), NOW)

    def test_latest_teardown_approval_must_match_all_fields(self):
        for change in (dict(isApproved=False), dict(isApproved=1), dict(evidenceId="new"),
                       dict(endAppliedNo=6), dict(verifyRound=2), dict(verifyRound=True)):
            response = api_sample("TEARDOWN", "001", "job-1", NOW, self.verified)
            response[1]["data"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check("TEARDOWN", Mock(return_value=response))

    def test_teardown_does_not_query_before_verification(self):
        for field in ("verifiedAt", "checkedAt", "tenantId"):
            verified = deepcopy(self.verified)
            if field == "checkedAt":
                verified["gatewayResults"][0][field] = LATER
            else:
                verified[field] = LATER if field == "verifiedAt" else "002"
            fetch = Mock()
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_api("TEARDOWN", "001", "job-1", fetch, NOW, verified)
            fetch.assert_not_called()


class GatewayChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.args = gateway_sample()

    def test_both_pods_and_operator_review(self):
        args = deepcopy(self.args)
        request_ids = check_gateway(*args)
        self.assertEqual(len(set(request_ids)), 4)
        self.assertEqual(request_ids, sorted(request_ids))
        self.assertEqual(args, self.args)

    def test_event_time_must_be_final_confirmation_even_if_attested(self):
        args = deepcopy(self.args)
        args[0]["verifiedAt"] = LATER
        attest(*args)
        with self.assertRaises(ValueError):
            check_gateway(*args)

    def test_trace_requires_request_time_and_explicit_forward_record(self):
        for side, key in (("regional", "forwards"), ("regional", "checkedAt"),
                          ("central", "checkedAt"), ("central", "servedBy")):
            args = deepcopy(self.args)
            traces = args[2]["gatewayReviews"][args[0]["evidenceId"]]["traces"]
            del next(iter(traces.values()))[side][key]
            attest(*args)
            with self.subTest(side=side, key=key), self.assertRaises(ValueError):
                check_gateway(*args)

    def test_each_original_response_matches_its_probe_and_same_history(self):
        for side, change in (("regional", dict(status=200)), ("central", dict(status=410)),
                             ("central", dict(checkedAt=LATER)), ("regional", dict(historyRef="a" * 64)),
                             ("central", dict(checkedAt="2026-12-28T05:00:00Z"))):
            args = deepcopy(self.args)
            traces = args[2]["gatewayReviews"][args[0]["evidenceId"]]["traces"]
            next(iter(traces.values()))[side].update(change)
            attest(*args)
            with self.subTest(side=side, change=change), self.assertRaises(ValueError):
                check_gateway(*args)

    def test_review_requires_distinct_identifiers_and_untampered_original(self):
        for case in ("duplicate", "altered", "wrong-tenant"):
            args = deepcopy(self.args)
            traces = args[2]["gatewayReviews"][args[0]["evidenceId"]]["traces"]
            first, second = traces.values()
            if case == "altered":
                first["central"]["requestId"] = "unreviewed"
            else:
                if case == "duplicate":
                    first["regional"]["requestId"] = second["central"]["requestId"]
                else:
                    second["tenantId"] = "002"
                attest(*args)
            with self.subTest(case=case), self.assertRaises(ValueError):
                check_gateway(*args)

    def test_gateway_requires_current_independent_rehearsal(self):
        for change in (dict(environment="demo"), dict(observations={}), dict(head="a" * 40)):
            args = deepcopy(self.args)
            args[2].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_gateway(*args)

    def test_only_two_distinct_gateway_pods(self):
        rows = self.args[0]["gatewayResults"]
        for invalid in (rows[:1], rows + [rows[1]], [rows[0], rows[0]], tuple(rows)):
            with self.assertRaises(ValueError):
                check_results(invalid)

    def test_strict_seven_fields_per_pod(self):
        for change in (dict(extra=0), dict(regionalDetailStatus=200), dict(centralDetailStatus=500),
                       dict(regionalForwardCount=1), dict(otherTenantsPassed=False),
                       dict(checkedAt="2026-12-28T05:00:00Z"), dict(regionalForwardCount=False),
                       dict(centralDetailStatus=200.0), dict(otherTenantsPassed=1), dict(configVersion="old")):
            rows = deepcopy(self.args[0]["gatewayResults"])
            rows[1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_results(rows)

    def test_wrong_config_or_replaced_pod(self):
        for field in ("configVersion", "podUid"):
            args = deepcopy(self.args)
            for i, row in enumerate(args[0]["gatewayResults"]):
                row[field] = "other" if field == "configVersion" else "replacement-" + str(i)
            attest(*args)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "mounted"):
                check_gateway(*args)

    def test_hidden_regional_forward_and_wrong_central_destination(self):
        for case in ("forward", "central", "same-request", "partial"):
            args = deepcopy(self.args)
            trace = next(iter(next(iter(args[2]["gatewayReviews"].values()))["traces"].values()))
            if case == "forward":
                trace["regional"]["forwards"].append("region-001")
            elif case == "central":
                trace["central"]["servedBy"] = "http://rental.region-001:8080"
            elif case == "same-request":
                trace["central"]["requestId"] = trace["regional"]["requestId"]
            else:
                trace["captureComplete"] = False
            attest(*args)
            with self.subTest(case=case), self.assertRaises(ValueError):
                check_gateway(*args)

    def test_independent_gitops_probe_failure(self):
        for tenant in ("001", "002"):
            args = deepcopy(self.args)
            _, _, auth, data, _ = args
            history = data["smoke"]["gateway-2"]["history"]
            probe = next(r for r in history if r["tenantId"] == tenant and r["status"] == 200)
            probe["servedBy"] = "http://rental.region-001:8080"
            issue(auth, data)
            attest(*args)
            with self.subTest(tenant=tenant), self.assertRaises(ValueError):
                check_gateway(*args)

    def test_review_required_and_bound_to_verified_records(self):
        for change in (None, dict(confirmed=False), dict(reviewer="another"), dict(confirmedAt=LATER),
                       dict(evidenceId="other"), dict(rollout="stale")):
            args = deepcopy(self.args)
            if change is None:
                args[2]["gatewayReviews"].clear()
            else:
                args[-1].update(change)
                receipt = next(iter(args[2]["gatewayReviews"].values()))
                receipt["approval"] = fingerprint(args[-1])
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_gateway(*args)
