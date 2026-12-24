"""Service-scoped grants, inactive municipalities and actual rendered rollback templates."""

import copy
import unittest

from catalog import SUBSCRIBERS, TENANTS
from compare import compare
from manifests import changed, decode, desired, render
from policy import REVIEW, encode, fingerprint
from rehearsal import advance, options, state
from release import judge, propose, replay
from test_flyway import restore, template
from test_operations import BIKE, CENTRAL, PAYMENT, WEB, handover, move, observe_again, retired

SIM = "image:central/simulator"


def tenants(files, uid):
    env = template(files, uid)["spec"]["containers"][0]["env"]
    variable, = [entry for entry in env if entry["name"] == "MODUTA_TENANTS"]
    return variable["value"]


def teardown(role):
    files, auth, _ = retired(SIM, role)
    values = {k: v for k, v in decode(files, True)[0].items() if not k.startswith("image:" + role + "/")}
    files = desired(values)
    auth["tree"] = fingerprint(files)
    return files, auth


def permit_one(auth, key, active):
    issuer = copy.deepcopy(auth)
    issuer["approved"][key]["subscription"]["tenants"] = [active]
    return issuer


class Subscriptions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.removed = {role: teardown(role) for role in TENANTS}

    def test_seven_consumers_in_both_directions_and_no_sibling_changes(self):
        self.assertEqual(SUBSCRIBERS, {"billing", "mileage", "notification", "simulator",
                                       "statistics", "tenant", "rental-central"})
        for role, active in (("seoul", "002"), ("daejeon", "001")):
            files, auth = self.removed[role]
            baseline = render(files, True)
            for service in sorted(SUBSCRIBERS):
                uid = "central/" + service
                key = "image:" + uid
                with self.subTest(removed=role, uid=uid):
                    issuer = permit_one(auth, key, active)
                    after, current, report = move(files, issuer, key, options(key)[1])
                    self.assertEqual(judge(after, after, current, report, True)[0]["status"], "verified")
                    self.assertEqual(changed(baseline, render(after, True)), [uid])
                    self.assertEqual(tenants(after, uid), active)
                    failed, issuing, data = move(files, issuer, key, options(key)[1], True)
                    back, final, restored = restore(failed, issuing, data)
                    self.assertEqual(judge(back, back, final, restored, True, True)[0]["status"], "verified")
                    self.assertEqual(tenants(back, uid), active)
                    self.assertEqual(changed(baseline, render(back, True)), [uid])
                    self.assertEqual(final["controllers"][uid][-1]["phase"], "Rollout")
                    self.assertNotEqual(template(back, uid), template(files, uid))

    def test_first_handover_does_not_remove_active_subscribers(self):
        files, auth = handover()
        after, current, report = move(files, auth, SIM, options(SIM)[1])
        self.assertEqual(judge(after, after, current, report, True)[0]["status"], "verified")
        self.assertEqual(tenants(after, SIM[6:]), "001,002")
        with self.assertRaisesRegex(ValueError, "incomplete subscription"):
            move(files, permit_one(auth, SIM, "002"), SIM, options(SIM)[1])

    def test_missing_stale_non_string_duplicate_or_other_service_grants(self):
        files, auth = self.removed["seoul"]
        for invalid in (["001", "002"], ["002", "002"], [], ["000"], ["2"], [2], "002",
                        "expired", "copied", "missing"):
            issuer = permit_one(auth, SIM, "002")
            spec = issuer["approved"][SIM]
            if invalid == "expired":
                spec["subscription"]["expires"] = 1
            elif invalid == "copied":
                spec["subscription"]["target"] = "central/mileage"
            elif invalid == "missing":
                del spec["subscription"]
            else:
                spec["subscription"]["tenants"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                move(files, issuer, SIM, options(SIM)[1])

    def test_gateway_retired_history_is_still_mandatory(self):
        for role, number in TENANTS.items():
            files, auth = self.removed[role]
            active = "001" if role == "daejeon" else "002"
            issuer = permit_one(auth, SIM, active)
            after, failed, report = move(files, issuer, SIM, options(SIM)[1], True)
            back, final, restored = restore(after, failed, report)
            for tree, live, data, verify in ((after, failed, report, False), (back, final, restored, True)):
                for name in ("gateway-1", "gateway-2"):
                    rows = data["smoke"][name]["history"]
                    self.assertEqual([(r["status"], r["servedBy"]) for r in rows if r["tenantId"] == number],
                                     [(410, None), (200, CENTRAL)])
                    self.assertEqual([r["status"] for r in rows if r["tenantId"] == active], [200])
                    wrong = copy.deepcopy(data)
                    wrong["smoke"][name]["history"].pop()
                    with self.assertRaisesRegex(ValueError, "history evidence"):
                        observe_again(tree, copy.deepcopy(live), wrong, verify)

    def test_stale_patch_and_revocation_block_recheck_and_verify(self):
        initial, old, req = state(SIM)
        stale, patch, _ = propose(initial, initial, old, req, True)
        files, auth = self.removed["seoul"]
        issuer = permit_one(auth, SIM, "002")
        with self.assertRaisesRegex(ValueError, "stale"):
            replay(files, files, issuer, stale, patch, True)
        after, failed, data = move(files, issuer, SIM, options(SIM)[1], True)
        _, (plan, patch, back) = judge(after, after, failed, data, True)
        final, report = advance(failed, plan, back, False)
        for current in (failed, final):
            current["approved"][SIM]["subscription"]["tenants"] = ["001", "002"]
        with self.assertRaisesRegex(ValueError, "stale"):
            replay(after, after, failed, plan, patch, True)
        with self.assertRaisesRegex(ValueError, "stale"):
            judge(back, back, final, report, True, True)

    def test_pre_sync_stop_cannot_retain_old_subscription_template(self):
        files, auth = self.removed["seoul"]
        uid = SIM[6:]
        current = permit_one(auth, SIM, "002")
        req = dict(key=SIM, current=options(SIM)[0], next=options(SIM)[1], head=current["head"],
                   lease=fingerprint(current["lifecycle"]))
        plan, _, after = propose(files, files, current, req, True)
        failed, data = advance(current, plan, after, False, presync={uid: "failed"})
        back, final, recovered = restore(after, failed, data)
        self.assertEqual(judge(back, back, final, recovered, True, True)[0]["status"], "verified")
        self.assertEqual(tenants(back, uid), "002")
        final["controllers"][uid][-1]["phase"] = "Retained"
        with self.assertRaisesRegex(ValueError, "unapproved ReplicaSet reuse"):
            judge(back, back, final, recovered, True, True)

    def test_protected_approval_matches_both_deltas_and_rejects_wrong_subscriber(self):
        files, live = self.removed["seoul"]
        auth = permit_one(live, SIM, "002")
        req = dict(key=SIM, current=options(SIM)[0], next=options(SIM)[1], head=auth["head"],
                   lease=fingerprint(auth["lifecycle"]))
        plan, _, _ = propose(files, files, auth, req, True)
        grant = {k: auth[k] for k in ("environment", "region", "tenants", "account", "issued", "expires",
                                       "approved", "publications", "availableModels")}
        grant.update(key=SIM, next=req["next"], delta=plan["delta"],
                     rollback=dict(next=req["current"], delta=plan["rollbackDelta"]))
        main = dict(files, **{REVIEW: encode(grant)})
        auth["tree"] = fingerprint(main)
        after, failed, data = move(main, auth, SIM, req["next"], True)
        back, _, _ = restore(after, failed, data)
        for old, new in ((main, after), (after, back)):
            result = compare(old, new, old, changed(old, new), True)
            self.assertEqual(result["changed"], [SIM[6:]])
        grant["approved"][SIM]["subscription"]["tenants"] = ["001", "002"]
        wrong = [{**tree, REVIEW: encode(grant)} for tree in (main, after)]
        with self.assertRaisesRegex(ValueError, "unapproved subscription"):
            compare(*wrong, wrong[0], changed(*wrong), True)

    def test_stale_sibling_does_not_block_web_payment_or_daejeon(self):
        files, auth = self.removed["seoul"]
        for key in (WEB, PAYMENT, BIKE):
            after, issued, report = move(files, auth, key, options(key)[1])
            self.assertEqual(judge(after, after, issued, report, True)[0]["status"], "verified")
            failed, current, data = move(files, auth, key, options(key)[1], True)
            back, final, recovered = restore(failed, current, data)
            self.assertEqual(judge(back, back, final, recovered, True, True)[0]["status"], "verified")
