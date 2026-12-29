"""Isolated receipts for rotation, rollback, withdrawal and regional teardown."""

import unittest
from copy import deepcopy

from catalog import UNITS
from policy import fingerprint
from rehearsal import RENTAL, state
from test_operations import WEB, retired
from vault_contract import EXTERNAL, REDIS, supplies
from vault_rotation import check_retirement, check_rotation

UNIT = RENTAL.split(":")[1]
PASSWORD = "SPRING_DATASOURCE_PASSWORD"
TOKEN = "MODUTA_INTERNAL_TOKEN"


def issue(auth, ticket, report):
    # Reissue after a mutation to exercise semantics, not just a stale fingerprint.
    auth["vault"]["approval"] = report["approval"] = fingerprint(ticket)
    auth["vault"]["observation"] = fingerprint(report)
    return auth, ticket, report


def envelope(auth):
    times = dict(issued=auth["issued"], expires=auth["expires"])
    ticket = dict(**times, head=auth["head"], lease=fingerprint(auth["lifecycle"]))
    return ticket, dict(**times, steps=[])


def rotation(auth, key=PASSWORD, restore=None, unit=UNIT):
    auth = deepcopy(auth)
    ticket, report = envelope(auth)
    target = next(s for s in supplies(unit) if key in s.keys)
    image = auth["history"]["image:" + unit][-1]["value"]
    ticket.update(unit=unit, image=fingerprint(image), path=target.path, key=key,
                  before=5, version=6, restoreFrom=restore)
    auth["vault"] = dict(current=5, lastGood=4, revoked=[2], hashVersion=10,
                         spare=dict(measured=True, role=UNITS[unit].role, cpu=100, memoryMi=512, slots=1))
    steps = report["steps"]
    steps.append(dict(phase="prepare", source=restore, oldValid=True, providerReady=True,
                      changedKeys=[key], compatibleImage=fingerprint(image), restartTargets=[],
                      strategy=dict(type="RollingUpdate", rollingUpdate=dict(maxUnavailable=0, maxSurge=1))))
    before = {u: entries[-1]["podUids"] for u, entries in auth["controllers"].items()
              if u != "central/admin-web"}
    new = ["new-a", "new-b"]

    def probes(pods, old):
        return {u: {p: dict(reloaded=True, oldAccepted=old, newAccepted=True) for p in ids}
                for u, ids in pods.items()}

    if key == TOKEN:
        ticket.update(overlapVersion=11, finalVersion=12)
        steps.append(dict(phase="overlap", address="rental.region-001", version=11, probes=probes(before, True)))
    results = {s.name: dict(namespace=UNITS[unit].namespace, path=s.path, version=6, ready=True, keys=sorted(s.keys),
                            generation=3, observedGeneration=3, resourceVersion="resource-" + s.name)
               for s in supplies(unit) if s.path == target.path}
    auth["vault"]["priorVersions"] = {name: "prior" for name in results}
    steps.append(dict(phase="sync", secrets=results))
    for old, pod in zip(before[unit], new):
        steps.append(dict(phase="replace", old=old, new=pod, unit=unit, image=image["digest"],
                          versions={name: r["resourceVersion"] for name, r in results.items()},
                          ready=True, authenticated=True, oldTerminated=True))
    steps.append(dict(phase="drain", oldUsers=[], readyPods=new))
    if key == TOKEN:
        steps.append(dict(phase="withdraw", address="rental.region-001", version=12,
                          probes=probes({**before, unit: new}, False)))
    steps.append(dict(phase="revoke", providerRevoked=True, oldRejected=True, newAccepted=True))
    return issue(auth, ticket, report)


class Rotation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.auth, _ = state()

    def test_approved_rotation_is_read_only(self):
        args = rotation(self.auth)
        original = deepcopy(args)
        self.assertIsNone(check_rotation(*args))
        self.assertEqual(args, original)

    def test_separate_db_redis_and_external_rotation(self):
        for unit, key in (("daejeon/rental-regional", PASSWORD), ("seoul/station", REDIS),
                          ("central/account", EXTERNAL["account"][0])):
            args = rotation(self.auth, key, unit=unit)
            check_rotation(*args)
            auth, ticket, report = args
            report["steps"][0]["changedKeys"].append(TOKEN)
            with self.subTest(unit=unit), self.assertRaises(ValueError):
                check_rotation(*issue(auth, ticket, report))

    def test_no_approval_or_real_execution(self):
        for change in (dict(environment="demo"), dict(inProgress=[UNIT]), dict(singleWriter=False)):
            auth, ticket, report = rotation(self.auth)
            auth.update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_rotation(auth, ticket, report)

    def test_expiration_replay_and_independent_observation(self):
        for case in ("expired", "extended", "stale-report", "consumed", "lease", "observer",
                     "approval", "revoked-image", "stale-rs"):
            auth, ticket, report = rotation(self.auth)
            if case == "expired":
                ticket["expires"] = 0
                issue(auth, ticket, report)
            elif case == "extended":
                ticket["expires"] += 3600
            elif case == "stale-report":
                report["expires"] = 0
                issue(auth, ticket, report)
            elif case == "consumed":
                auth["consumed"].append(fingerprint(ticket))
            elif case == "lease":
                auth["lifecycle"]["002"]["currentJobId"] = "changed"
            elif case == "revoked-image":
                auth["approved"][RENTAL]["values"] = []
            elif case == "stale-rs":
                auth["controllers"][UNIT][-1]["replicaSet"]["namespace"] = "region-002"
            else:
                auth["vault"]["observation" if case == "observer" else "approval"] = ""
            with self.subTest(case=case), self.assertRaises(ValueError):
                check_rotation(auth, ticket, report)

    def test_no_rotation_during_unresolved_failure(self):
        auth, ticket, report = rotation(self.auth)
        auth["history"]["image:central/account"][-1].update(result="failed", verified=False)
        with self.assertRaisesRegex(ValueError, "unresolved"):
            check_rotation(auth, ticket, report)

    def test_stopped_or_retired_cannot_recreate(self):
        for change in (dict(stops=["A"]), dict(teardowns=["A"]), dict(state="RETIRED", teardowns=["A"])):
            auth, ticket, report = rotation(self.auth)
            auth["lifecycle"]["001"].update(change)
            ticket["lease"] = fingerprint(auth["lifecycle"])
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_rotation(*issue(auth, ticket, report))

    def test_connection_node_and_secret_readiness(self):
        for case in ("db", "cpu", "memoryMi", "slots", "measured", "secretsVerified"):
            auth, ticket, report = rotation(self.auth)
            if case == "db":
                auth["db"]["management"] = 40
            elif case == "secretsVerified":
                auth["prepared"][UNIT][case] = False
            else:
                auth["vault"]["spare"][case] = 0
            with self.subTest(case=case), self.assertRaises(ValueError):
                check_rotation(auth, ticket, report)

    def test_no_automatic_restart_or_job_rotation(self):
        auth, ticket, report = rotation(self.auth)
        report["steps"][0]["restartTargets"] = [UNIT]
        with self.assertRaisesRegex(ValueError, "unsafe"):
            check_rotation(*issue(auth, ticket, report))
        for supply in supplies(UNIT):
            if supply.kind in ("hashes", "flyway"):
                ticket.update(path=supply.path, key=supply.keys[0])
                with self.subTest(kind=supply.kind), self.assertRaisesRegex(ValueError, "source"):
                    check_rotation(*issue(auth, ticket, report))

    def test_failed_partial_or_wrong_sync_blocks_replacement(self):
        for change in (dict(ready=False), dict(observedGeneration=2), dict(version=5), dict(keys=[]),
                       dict(namespace="region-002"), dict(resourceVersion=""), dict(resourceVersion="prior"), None):
            auth, ticket, report = rotation(self.auth)
            secrets = report["steps"][1]["secrets"]
            if change is None:
                secrets.popitem()
            else:
                next(iter(secrets.values())).update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_rotation(*issue(auth, ticket, report))

    def test_startup_or_revocation_failure(self):
        for index, change in ((0, dict(providerReady=False)), (0, dict(strategy={})), (2, dict(ready=False)),
                              (3, dict(authenticated=False)), (3, dict(new="new-a")), (3, dict(versions={})),
                              (3, dict(oldTerminated=False)), (4, dict(oldUsers=["pod"])),
                              (5, dict(providerRevoked=False)), (5, dict(oldRejected=False))):
            auth, ticket, report = rotation(self.auth)
            report["steps"][index].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_rotation(*issue(auth, ticket, report))

    def test_last_good_recovery_requires_compatibility_and_live_credential(self):
        check_rotation(*rotation(self.auth, restore=4))
        for case in ("revoked", "changed", "incompatible", "schema"):
            auth, ticket, report = rotation(self.auth, restore=4)
            if case == "revoked":
                auth["vault"]["revoked"].append(4)
            elif case == "changed":
                auth["vault"]["lastGood"] = 3
            elif case == "schema":
                auth["prepared"][UNIT]["checkedSchema"] = "db-v1"
            else:
                auth["prepared"][UNIT]["backwardCompatible"] = False
            with self.subTest(case=case), self.assertRaises(ValueError):
                check_rotation(auth, ticket, report)

    def test_internal_token_double_read(self):
        check_rotation(*rotation(self.auth, TOKEN))

    def test_all_receivers_must_reload_before_and_after_sender_change(self):
        for phase in (1, -2):
            for change in ("missing", "stale", "address", "version", "old", "order"):
                auth, ticket, report = rotation(self.auth, TOKEN)
                steps = report["steps"]
                stage = steps[phase]
                receiver = stage["probes"]["daejeon/rental-regional"]
                if change == "missing":
                    receiver.popitem()
                elif change == "stale":
                    next(iter(receiver.values()))["reloaded"] = False
                elif change == "address":
                    stage["address"] = "rental.region-002"
                elif change == "version":
                    stage["version"] = 10
                elif change == "old":
                    next(iter(receiver.values()))["oldAccepted"] = phase == -2
                else:
                    steps[1], steps[-2] = steps[-2], steps[1]
                with self.subTest(phase=phase, change=change), self.assertRaises(ValueError):
                    check_rotation(*issue(auth, ticket, report))


def retirement(auth):
    auth["vault"] = {}
    ticket, report = envelope(auth)
    ticket["role"] = "seoul"
    retired_units = [uid for uid in UNITS if uid.startswith("seoul/")]
    report["steps"] = [
        dict(phase="fence", role="seoul", writersDisabled=True, syncDisabled=True, vaultAccessRevoked=True),
        dict(phase="drain", activePods=[], runningJobs=[], activeSessions=[]),
        dict(phase="revoke", credentials={u: sorted(s.name for s in supplies(u) if s.kind != "hashes")
                                         for u in retired_units}, oldAccessDenied=True),
        dict(phase="cleanup", deleted={u: sorted(s.name for s in supplies(u)) for u in retired_units},
             remainingSecrets=[], recreated=[]),
        dict(phase="verify", healthy=sorted(set(UNITS) - set(retired_units)), retiredCallersRejected=sorted(
            UNITS[uid].name + ".region-001" for uid in retired_units)),
    ]
    return issue(auth, ticket, report)


class Retirement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The Secret retirement receipt must refer to the approved BLOCKED pair.
        # Only after completion can the REMOVED rollout replace those Pods.
        _, auth, _ = retired(WEB, completed=False)
        cls.args = retirement(auth)

    def test_confirm_retirement_after_gateway_handover(self):
        check_retirement(*self.args)

    def test_retired_sender_roster_cannot_be_republished(self):
        with self.assertRaisesRegex(ValueError, "stale sender roster"):
            check_rotation(*rotation(self.args[0], TOKEN, unit="daejeon/rental-regional"))

    def test_vault_denial_alone_is_not_retirement(self):
        for index, change in ((0, dict(syncDisabled=False)), (1, dict(activePods=["old"])),
                              (1, dict(runningJobs=["job"])), (2, dict(oldAccessDenied=False)),
                              (3, dict(recreated=[UNIT])), (3, dict(deleted={})), (4, dict(healthy=[])),
                              (4, dict(retiredCallersRejected=[]))):
            auth, ticket, report = deepcopy(self.args)
            report["steps"][index].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_retirement(*issue(auth, ticket, report))
