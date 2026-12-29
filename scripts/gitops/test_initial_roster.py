"""Cold start with an approved non-deployment, including the first subsequent releases."""

import unittest
from copy import deepcopy

from catalog import UNITS
from gateway import CENTRAL, GATEWAY
from ledger import failure_pin
from policy import fingerprint
from rehearsal import advance, confirm, issue_baselines, options, state
from release import history_for, judge, manual_retry
from test_flyway import restore
from test_operations import PAYMENT, WEB, move, observe_again


class InitialRoster(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        files, auth, _ = state(WEB, initial=True, never="001")
        reports = {}
        # Exercise initial Gateway evidence both at rollout and later on another image.
        for uid in [u for u in UNITS if not u.startswith("seoul/") and u not in (GATEWAY, WEB[6:])] + [GATEWAY, WEB[6:]]:
            if uid == WEB[6:]:
                cls.partial = files, auth, reports.copy()
            key = "image:" + uid
            files, auth, report = move(files, auth, key, options(key)[0])
            if judge(files, files, auth, report, True)[0]["status"] != "verified":
                raise AssertionError(uid)
            reports[uid] = report
        cls.files, cls.raw, cls.reports = files, auth, reports
        cls.issued = issue_baselines(files, auth, reports)

    def assert_central(self, report):
        for pod in ("gateway-1", "gateway-2"):
            regional, central = [row for row in report["smoke"][pod]["history"] if row["tenantId"] == "001"]
            self.assertEqual((regional["status"], regional["servedBy"]), (410, None))
            self.assertEqual((central["status"], central["code"], central["servedBy"], central["processed"]),
                             (409, "RNT_DETAIL_NOT_SWITCHED", CENTRAL, True))

    def test_twenty_initial_services_then_release_retirement_and_another_release(self):
        auth, files = deepcopy(self.issued), self.files
        self.assertEqual(len(self.reports), 20)
        self.assertEqual(auth["startup"]["phase"], "FULL")
        self.assertEqual(auth["startup"]["operating"], sorted(self.reports))
        self.assertEqual(set(auth["controllers"]), set(self.reports))
        self.assertIsNone(auth["routeApprovals"]["001"]["verifyRound"])
        self.assert_central(self.reports[GATEWAY])
        for key in auth["configurationProofs"]:
            proof = history_for(auth, key)[0]["origin"]
            expected = {GATEWAY} if key.startswith("route:") else {"daejeon/" + key[5:]}
            self.assertEqual(set(proof["units"]), expected)
        for key, value in ((WEB, options(WEB)[1]), ("route:001", "REMOVED"), (PAYMENT, options(PAYMENT)[1])):
            if key == "route:001":
                auth["lifecycle"]["001"].update(state="RETIRED", teardowns=["A"])
            files, auth, data = move(files, auth, key, value)
            self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
            self.assert_central(data)
            self.assertFalse(any(k.startswith("image:seoul/") for k in auth["history"]))
            self.assertEqual(len(auth["controllers"]), 20)

    def test_first_reports_and_controllers_cannot_omit_any_approved_service(self):
        for uid in self.reports:
            observations = self.reports.copy()
            del observations[uid]
            with self.subTest(missing_report=uid), self.assertRaises(ValueError):
                issue_baselines(self.files, self.raw, observations)
            controls = self.raw["controllers"].copy()
            del controls[uid]
            with self.subTest(missing_controller=uid), self.assertRaises(ValueError):
                issue_baselines(self.files, dict(self.raw, controllers=controls), self.reports)

    def test_last_service_retry_uses_the_same_twenty_service_scope(self):
        before, authority, reports = deepcopy(self.partial)
        files, failed, report = move(before, authority, WEB, options(WEB)[0], True)
        self.assertEqual(failed["startup"]["phase"], "STARTING")
        failed["manualRetry"] = dict(issued=failed["issued"], expires=failed["expires"],
                                     pin=failure_pin(failed, failed["history"][WEB][-1]),
                                     reviewed=True, previousTerminated=True, attempt=2)
        retry = manual_retry(files, failed, report, True)
        auth, reports[WEB[6:]] = advance(failed, retry, files, False)
        issued = issue_baselines(files, confirm(files, auth, reports[WEB[6:]]), reports)
        self.assertEqual(issued["startup"]["phase"], "FULL")
        self.assertEqual(issued["firstFullKey"], report["infra"] + "/2")
        self.assertEqual(issued["installationPin"], authority["installationPin"])

    def test_no_approval_from_runtime_inventory_or_missing_deployment_evidence(self):
        for case in ("type", "roster", "inventory", "evidence", "round"):
            auth = deepcopy(self.raw)
            if case == "type":
                auth["installation"]["verificationTypes"]["002"] = "ZERO_HISTORY"
            elif case == "roster":
                auth["installation"]["services"].remove("central/billing")
            elif case == "inventory":
                auth["startup"]["operating"].remove("central/billing")
            elif case == "evidence":
                auth["routeApprovals"]["001"]["proof"]["deployment"]["complete"] = False
            else:
                auth["routeApprovals"]["001"]["verifyRound"] = 1
            with self.subTest(case=case), self.assertRaises(ValueError):
                issue_baselines(self.files, auth, self.reports)

    def test_central_exception_requires_both_pods_and_processing_evidence(self):
        for field, value in (("status", 200), ("code", "OTHER"), ("servedBy", None), ("processed", False)):
            auth, reports = deepcopy((self.raw, self.reports))
            report = reports[GATEWAY]
            report["smoke"]["gateway-2"]["history"][1][field] = value
            auth["observations"][report["infra"]] = fingerprint(report)
            with self.subTest(field=field), self.assertRaises(ValueError):
                issue_baselines(self.files, auth, reports)

    def test_release_requires_unchanged_scope_and_all_first_observations(self):
        for case in ("type", "scope", "controller", "report", "origin", "service"):
            auth = deepcopy(self.issued)
            if case == "type":
                auth["installation"]["verificationTypes"]["002"] = "WITHDRAWN_ONLY"
                auth["installationPin"] = fingerprint(auth["installation"])
            elif case == "scope":
                auth["installation"]["services"].pop()
            elif case == "controller":
                del auth["controllers"]["central/billing"]
            elif case == "report":
                del auth["observations"][self.reports["central/billing"]["infra"]]
            elif case == "origin":
                del auth["history"]["base:station"][0]["origin"]["units"]["daejeon/station"]
            else:
                auth["startup"]["operating"].remove("central/billing")
            with self.subTest(case=case), self.assertRaises(ValueError):
                move(self.files, auth, WEB, options(WEB)[1])

    def test_undeployed_service_cannot_be_added_by_an_image_or_subscription_change(self):
        target = "image:seoul/station"
        with self.assertRaises(ValueError):
            move(self.files, self.issued, target, options(target)[0])
        auth = deepcopy(self.issued)
        key = "image:central/billing"
        auth["approved"][key]["subscription"]["tenants"] = ["001", "002"]
        with self.assertRaises(ValueError):
            move(self.files, auth, key, options(key)[1])

    def test_rollback_and_verification_require_both_central_exceptions(self):
        failed = move(self.files, self.issued, WEB, options(WEB)[1], True)
        files, auth, report = restore(*failed)
        self.assertEqual(judge(files, files, auth, report, True, True)[0]["status"], "verified")
        self.assert_central(report)
        for name in ("gateway-1", "gateway-2"):
            amended = deepcopy(report)
            amended["smoke"][name]["history"][1]["processed"] = False
            with self.subTest(pod=name), self.assertRaises(ValueError):
                observe_again(files, deepcopy(auth), amended, True)
