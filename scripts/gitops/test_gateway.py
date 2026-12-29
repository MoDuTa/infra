"""Gateway regional settings, independent route grants and synthetic rollout observations."""

from copy import deepcopy
import unittest

from catalog import ROUTES, UNITS
from gateway import CENTRAL, GATEWAY, destination
from manifests import check_unit, decode, desired, parse_routes, render, routes_yaml
from policy import fingerprint
from rehearsal import advance, options, route_approval, state
from release import judge, propose, replay
from test_operations import WEB, move, observe_again, retired
from test_review import config_map, deployment, observed


class Configuration(unittest.TestCase):
    def test_region_keys_remain_strings_and_order_does_not_change_bytes(self):
        values = {"002": "BLOCKED", "001": "ACTIVE", "013": "REMOVED"}
        text = routes_yaml(values)
        self.assertEqual(parse_routes(text, True), values)
        self.assertEqual(text, routes_yaml(dict(reversed(list(values.items())))))
        self.assertIn('"001": ACTIVE', text)

    def test_disabled_only_before_commissioning(self):
        self.assertEqual(desired({})[ROUTES], "{}\n")
        files = deployment("route:001")[0]
        for base, content in ((files, "{}\n"), (desired({}), files[ROUTES])):
            with self.assertRaises(ValueError):
                render({**base, ROUTES: content}, True)

    def test_ascii_only_numbers_and_exact_status(self):
        for key in (1, "00", "0001", "０１２", "١٢٣", "001\n", None, True):
            with self.subTest(key=key), self.assertRaises(ValueError):
                routes_yaml({key: "ACTIVE"})
        for value in ("active", "DELETED", "REMOVED ", None, True, {}, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                routes_yaml({"001": value})

    def test_reserved_zero_is_invalid_before_unregistered_lookup(self):
        with self.assertRaises(ValueError):
            routes_yaml({"000": "ACTIVE"})
        with self.assertRaises(ValueError):
            destination({"001": "ACTIVE"}, "000", "RT-GWY-14")

    def test_yaml_duplicates_numbers_and_aliases(self):
        for content in ('001: ACTIVE', '1: ACTIVE', '"001": ACTIVE\n      "001": BLOCKED',
                        '"001": &s ACTIVE\n      "002": *s', '"001": null'):
            with self.subTest(content=content), self.assertRaises(ValueError):
                parse_routes("moduta:\n  gateway:\n    regions:\n      " + content, True)

    def test_closed_yaml_and_legacy_rejection(self):
        valid = routes_yaml({"001": "ACTIVE"})
        for text in ("", "null", "---\n" + valid + "---\n{}", valid + "history: x",
                     'moduta: {gateway: {regions: {}}}', valid + "    addresses: {}",
                     'moduta: {gateway: {regions: []}}', '{"001":{"addresses":{},"history":"x"}}',
                     'moduta: {gateway: {regions: {"001": {history: x}}}}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_routes(text, True)

    def test_kustomize_name_stable_on_reordering_and_changes_with_state(self):
        before, _, _, blocked = deployment("route:001")
        values, modes = decode(before, True)
        reordered = desired(dict(reversed(list(values.items()))), modes)
        self.assertEqual(before[ROUTES], reordered[ROUTES])
        self.assertEqual(config_map(before), config_map(reordered))
        self.assertNotEqual(config_map(before)["metadata"]["name"], config_map(blocked)["metadata"]["name"])

    def test_mount_and_hash_even_if_both_names_agree(self):
        files = deployment("route:001")[3]
        for field in ("name", "readOnly", "mountPath", "maxUnavailable", "maxSurge", "binaryData"):
            docs = deepcopy(render(files, True)[GATEWAY])
            cm = next(o for o in docs if o["kind"] == "ConfigMap")
            dep = next(o for o in docs if o["kind"] == "Deployment")["spec"]
            pod = dep["template"]["spec"]
            if field == "name":
                volume = next(v for v in pod["volumes"] if v["name"] == "routes")
                cm["metadata"]["name"] = volume["configMap"]["name"] = "gateway-routes-0000000000"
            elif field == "binaryData":
                cm[field] = {}
            elif field.startswith("max"):
                dep["strategy"]["rollingUpdate"][field] = 2
            else:
                mount = next(m for m in pod["containers"][0]["volumeMounts"] if m["name"] == "routes")
                mount[field] = False if field == "readOnly" else "/wrong"
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_unit(UNITS[GATEWAY], docs, *decode(files, True))


class Routing(unittest.TestCase):
    def test_gateway_local_response_and_upstream_are_distinct(self):
        regions = {"001": "ACTIVE", "002": "BLOCKED", "003": "REMOVED"}
        self.assertEqual(destination(regions, "001", "RT-GWY-06"), (None, "http://rental.region-001:8080"))
        for number in ("002", "003"):
            self.assertEqual(destination(regions, number, "RT-GWY-06"), (410, None))
        for path in ("RT-GWY-14", "RT-GWY-15", "RT-GWY-16"):
            for number in regions:
                self.assertEqual(destination(regions, number, path), (None, CENTRAL))
        for path in ("RT-GWY-06", "RT-GWY-14", "RT-GWY-15", "RT-GWY-16"):
            self.assertEqual(destination(regions, "004", path), (404, None))

    def test_block_requires_completed_cleanup_and_switched_handover(self):
        for field in ("tenantId", "cleanupCompleted", "reconciled", "isSwitched", "invalidatedAt"):
            files, auth, req = state("route:001")
            grant = auth["routeApprovals"]["001"]
            if field in ("isSwitched", "invalidatedAt"):
                grant["proof"]["handover"][field] = False if field == "isSwitched" else grant["checkedAt"]
            else:
                grant[field] = "002" if field == "tenantId" else False
            with self.subTest(field=field), self.assertRaises(ValueError):
                propose(files, files, auth, req, True)

    def test_never_deployed_requires_no_region_in_release_or_controller_history(self):
        f, a, d = observed("route:001", verification="NEVER_DEPLOYED", verify_round=None,
                           deployment_evidence_id="deployment-001")
        self.assertEqual(judge(f, f, a, d, True)[0]["status"], "verified")
        for kind, name in (("history", "image:seoul/rental-regional"), ("controllers", "seoul/station")):
            bad = deepcopy(a)
            bad[kind][name] = []
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "contradictory"):
                judge(f, f, bad, d, True)

    def test_central_exception_requires_processing_and_correct_error(self):
        for kind in ("ZERO_HISTORY", "WITHDRAWN_ONLY", "NEVER_DEPLOYED"):
            scope = dict(verify_round=None, deployment_evidence_id="cancellation") if kind == "NEVER_DEPLOYED" else {}
            files, auth, data = observed("route:001", verification=kind, **scope)
            self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
            for field in ("code", "processed", "servedBy"):
                changed = deepcopy(data)
                changed["smoke"]["gateway-2"]["history"][1][field] = None
                with self.subTest(kind=kind, field=field), self.assertRaises(ValueError):
                    observe_again(files, deepcopy(auth), changed)

    def test_live_pair_checked_before_proposal_and_after_deployment(self):
        files, auth, req = state("route:001")
        earlier = auth["controllers"][GATEWAY][-1]
        earlier["mountedVersions"][earlier["podUids"][1]] = "other"
        with self.assertRaisesRegex(ValueError, "mixed versions"):
            propose(files, files, auth, req, True)
        files, auth, data = observed("route:001")
        data["units"][GATEWAY]["pods"][1]["configVersion"] = "other"
        with self.assertRaisesRegex(ValueError, "config version"):
            observe_again(files, auth, data)

    def test_partial_rollout_old_traffic_and_out_of_order_replacement_fail_closed(self):
        for field in ("steps", "reversed", "previous", "mixed", "remaining", "traffic", "not-ready"):
            files, auth, data = observed("route:001")
            trace = data["units"][GATEWAY]["replacement"]
            if field == "steps":
                trace["steps"].pop()
            elif field == "reversed":
                trace["steps"].reverse()
            elif field == "previous":
                trace["previous"][0] = "unknown"
            elif field == "mixed":
                trace["steps"][1]["configVersion"] = "old"
            elif field == "traffic":
                trace["steps"][0]["servingAfter"] = []
            elif field == "not-ready":
                trace["steps"][0]["ready"] = False
            else:
                trace["remaining"] = trace["previous"][:1]
            with self.subTest(field=field), self.assertRaises(ValueError):
                observe_again(files, auth, data)

    def test_prior_clearance_cannot_follow_configuration_approval_change(self):
        files, auth, req = state("route:001")
        plan, patch, after = propose(files, files, auth, req, True)
        updated, report = advance(auth, plan, after, False)
        for issuer in (auth, updated):
            issuer["routeApprovals"]["001"]["recoveryAllowed"] = False
        with self.assertRaises(ValueError):
            replay(files, files, auth, plan, patch, True)
        with self.assertRaises(ValueError):
            judge(after, after, updated, report, True)

    def test_gateway_inventory_cannot_change_after_review(self):
        files, auth, req = state("route:001")
        plan, patch, after = propose(files, files, auth, req, True)
        prior = auth["controllers"][GATEWAY][-1]
        pods = ["new-a", "new-b"]
        prior.update(podUids=pods, serving=pods, mountedVersions=dict.fromkeys(pods, prior["configVersion"]))
        with self.assertRaises(ValueError):
            replay(files, files, auth, plan, patch, True)
        updated, report = advance(auth, plan, after, False)
        with self.assertRaises(ValueError):
            judge(after, after, updated, report, True)

    def test_withdrawal_recovery_requires_a_new_round_before_blocking(self):
        files, auth, _ = observed("route:001")
        auth["routeApprovals"]["001"]["allWithdrawn"] = dict(
            tenantId="001", endAppliedNo=5, verifyRound=1, independentlyConfirmed=True,
            hasLinkedRides=False, hasViewableRides=False)
        files, auth, recovery = move(files, auth, "route:001", "ACTIVE")
        self.assertEqual(judge(files, files, auth, recovery, True)[0]["status"], "verified")
        for kind, number in (("WITHDRAWN_ONLY", 1), ("WITH_HISTORY", 2)):
            auth["routeApprovals"]["001"] = route_approval("001", kind, number)
            with self.subTest(kind=kind, number=number), self.assertRaisesRegex(ValueError, "new withdrawal"):
                move(files, auth, "route:001", "BLOCKED")
        auth["routeApprovals"]["001"] = route_approval(
            "001", "WITHDRAWN_ONLY", 2, times=tuple(f"2026-12-28T14:00:0{n}+09:00" for n in (5, 6, 7)))
        files, auth, renewed = move(files, auth, "route:001", "BLOCKED")
        self.assertEqual(judge(files, files, auth, renewed, True)[0]["status"], "verified")

    def test_restored_missing_history_requires_regional_processing(self):
        for kind in ("WITH_HISTORY", "ZERO_HISTORY", "WITHDRAWN_ONLY"):
            files, auth, _ = observed("route:001", verification=kind)
            if kind == "WITH_HISTORY":
                auth["routeApprovals"]["001"]["allWithdrawn"] = dict(
                    tenantId="001", endAppliedNo=5, verifyRound=1, independentlyConfirmed=True,
                    hasLinkedRides=False, hasViewableRides=False)
            files, auth, data = move(files, auth, "route:001", "ACTIVE")
            self.assertEqual(judge(files, files, auth, data, True)[0]["status"], "verified")
            for name in ("gateway-1", "gateway-2"):
                probe = data["smoke"][name]["history"][0]
                self.assertEqual((probe["status"], probe["code"], probe["servedBy"]),
                                 (404, "RNT_RIDE_NOT_FOUND", "http://rental.region-001:8080"))
                invalid = deepcopy(data)
                del invalid["smoke"][name]["history"][0]["processed"]
                with self.subTest(kind=kind, name=name), self.assertRaises(ValueError):
                    observe_again(files, deepcopy(auth), invalid)

    def test_unverified_last_citizen_cannot_authorize_404(self):
        files, auth, _ = observed("route:001")
        auth["routeApprovals"]["001"]["allWithdrawn"] = dict(
            tenantId="001", endAppliedNo=5, verifyRound=1, independentlyConfirmed=False,
            hasLinkedRides=False, hasViewableRides=False)
        with self.assertRaises(ValueError):
            move(files, auth, "route:001", "ACTIVE")

    def test_active_or_unfinished_region_cannot_be_removed(self):
        for before, issuer in (state()[:2], observed("route:001")[:2]):
            with self.assertRaises(ValueError):
                move(before, issuer, "route:001", "REMOVED")

    def test_retained_tombstone_cannot_disappear_on_unrelated_release(self):
        files, auth, _ = retired(WEB)
        for replacement in ("BLOCKED", "ACTIVE", None):
            values, modes = decode(files, True)
            if replacement is None:
                del values["route:001"]
            else:
                values["route:001"] = replacement
            modified = desired(values, modes)
            auth["tree"] = fingerprint(modified)
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                move(modified, auth, WEB, options(WEB)[1])
