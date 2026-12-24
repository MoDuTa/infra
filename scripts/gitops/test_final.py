"""Real Git objects and the non-lab CLI, with a temporary repository and fake issuer."""

import copy
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cli
import compare
import release
import test_cli
from manifests import decode, desired, materialize
from policy import ACCOUNT, REVIEW, encode, fingerprint, parse, read
from rehearsal import RENTAL, advance, record, seed_controllers, state
from release import propose

WEB = "image:central/admin-web"
DOC = "docs/other.md"


def demo(key=WEB):
    _, auth, request = state(key)
    account = "1" * 12
    publications, versions = {}, []
    for item in (request["current"], request["next"]):
        proof = auth["publications"][fingerprint(item)]
        item["uri"] = item["uri"].replace(ACCOUNT, account)
        versions.append(fingerprint(item))
        publications[versions[-1]] = dict(proof, uri=item["uri"])
    binding = dict(auth["approved"][key], values=versions)
    auth.update(environment="demo", account=account, approved={key: binding}, publications=publications,
                history={key: [record(key, request["current"], auth["head"], 1, True, "deploy")]})
    auth.update(startup=dict(phase="STARTING", revision=auth["head"], firstFull=None, operating=[key[6:]]))
    auth["prepared"][key[6:]]["compatibleWith"] = versions[0]
    old = {key: request["current"]}
    if "subscription" in binding:
        old["subscription:" + key[6:]] = ["001", "002"]
        auth["lifecycle"]["001"].update(state="RETIRED", teardowns=["A"])
        binding["subscription"]["tenants"] = ["002"]
        request["lease"] = fingerprint(auth["lifecycle"])
    files = desired(old)
    seed_controllers(auth, files)
    auth["tree"] = fingerprint(files)
    plan = propose(files, files, auth, request)[0]
    return grant_for(old, auth, request, plan)


def grant_for(old, auth, request, plan):
    key = request["key"]
    grant = {k: auth[k] for k in ("environment", "region", "tenants", "account", "issued", "expires",
                                  "approved", "publications", "availableModels")}
    grant.update(key=key, next=request["next"], delta=plan["delta"],
                 rollback=dict(next=request["current"], delta=plan["rollbackDelta"]))
    return auth, request, desired(old, review=grant)


def configuration_demo(key):
    # The fake external issuer certifies an existing installation for the non-lab Git adapter.
    files, auth, request = state(key)
    old = {k: v for k, v in decode(files, True)[0].items() if not k.startswith(("model:", "image:ai/"))}
    auth.update(environment="demo", account="1" * 12)
    for name, image in old.items():
        if not name.startswith("image:"):
            continue
        proof = auth["publications"][fingerprint(image)]
        image["uri"] = image["uri"].replace(ACCOUNT, auth["account"])
        stamp = fingerprint(image)
        auth["approved"][name]["values"] = [stamp]
        auth["publications"][stamp] = dict(proof, uri=image["uri"])
        auth["history"][name] = [record(name, image, auth["head"], 1, True, "deploy")]
        auth["prepared"][name[6:]]["compatibleWith"] = stamp
    files = desired(old)
    seed_controllers(auth, files)
    # Reissue observations and rendered template identities after changing registry.
    for name in auth["configurationProofs"]:
        origin = auth["history"][name][0]["origin"]
        origin["firstFullObservation"] = auth["observations"][auth["head"]]
        for uid, item in origin["units"].items():
            first = auth["controllers"][uid][0]
            item.update(observation=origin["firstFullObservation"], controller=fingerprint(first),
                        template=first["replicaSet"]["template"])
        auth["configurationProofs"][name] = fingerprint(origin)
    auth["tree"] = fingerprint(files)
    return grant_for(old, auth, request, propose(files, files, auth, request)[0])


class FinalReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "objects.git"
        self.enterContext(patch.dict(os.environ))
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR"):
            os.environ.pop(key, None)
        self.imported = set()
        subprocess.run(["git", "init", "--bare", "--quiet", str(self.repo)], check=True)
        self.enterContext(patch.object(compare, "ROOT", self.repo))
        self.auth, self.req, self.main = demo()
        self.issuer = self.enterContext(patch.object(cli, "authority", return_value=self.auth))
        self.install("main", self.main)
        self.install("develop", self.main)
        self.plan, self.diff, self.after = propose(self.main, self.main, self.auth, self.req)
        self.bundle = self.root / "change"
        materialize(self.bundle, cli.preview(self.plan, self.diff))

    def install(self, ref, files, doc="100644", refresh=True):
        # A single import creates blobs, trees and a synthetic remote-tracking ref, with no checkout.
        name = "refs/remotes/origin/" + ref
        lines = [f"commit {name}", "committer Fixture <test@example.invalid> 1000000000 +0000",
                 "data 4", "test"]
        if name in self.imported:
            lines.append("from " + name + "^0")
        self.imported.add(name)
        lines.append("deleteall")
        for path, (mode, body) in [(k, ("100644", v)) for k, v in files.items()] + [(DOC, (doc, "text"))]:
            if mode:
                lines.extend([f"M {mode} inline {path}", f"data {len(body.encode())}", body])
        subprocess.run(["git", "fast-import", "--quiet"], cwd=self.repo, check=True,
                       input=("\n".join(lines) + "\n\ndone\n").encode())
        sha = compare.git("rev-parse", name).decode().strip()
        if ref == "main" and refresh:
            self.auth.update(head=sha, tree=fingerprint(files))
            self.auth["startup"]["revision"] = sha
            for gate in self.auth["lifecycle"].values():
                gate.update(revision=sha)
            self.req.update(head=sha, lease=fingerprint(self.auth["lifecycle"]))
        return sha

    def final(self, code=2):
        return test_cli.Commands.cmd(code, "recheck", "--final", "--input", self.bundle)

    def test_only_approved_change_on_develop(self):
        path = self.root / "request.json"
        path.write_text(encode(self.req))
        self.assertNotEqual(compare.resolve("origin/main"), self.install("develop", self.main))
        test_cli.Commands.cmd(0, "prepare", "--input", path)
        test_cli.Commands.cmd(0, "recheck", "--input", self.bundle)
        self.install("develop", self.after)
        test_cli.Commands.cmd(2, "recheck", "--input", self.bundle)
        with patch.object(release, "applied", wraps=release.applied) as applied:
            self.assertIn("revalidated", self.final(0))
            applied.assert_called_once_with(self.main, self.diff)
        self.assertFalse((self.repo / "index").exists())

    def test_preparation_refuses_unrelated_pending_change(self):
        self.install("develop", {**self.main, "docs/pending.md": "pending"})
        path = self.root / "request.json"
        path.write_text(encode(self.req))
        test_cli.Commands.cmd(2, "prepare", "--input", path)
        test_cli.Commands.cmd(2, "recheck", "--input", self.bundle)

    def test_final_rechecks_live_and_protected_subscription_before_promotion(self):
        key = "image:central/simulator"
        self.auth, self.req, before = demo(key)
        self.issuer.return_value = self.auth
        self.install("main", before)
        self.install("develop", before)
        plan, diff, after = propose(before, before, self.auth, self.req)
        self.bundle = self.root / "subscriber"
        materialize(self.bundle, cli.preview(plan, diff))
        self.install("develop", after)
        self.final(0)
        self.auth["approved"][key]["subscription"]["tenants"] = ["001", "002"]
        self.final()

    def test_first_route_and_base_require_the_issued_origin_at_final_review(self):
        for key in ("route:001", "base:rental-regional"):
            self.auth, self.req, before = configuration_demo(key)
            self.issuer.return_value = self.auth
            self.install("main", before)
            plan, diff, after = propose(before, before, self.auth, self.req)
            self.bundle = self.root / key
            materialize(self.bundle, cli.preview(plan, diff))
            self.install("develop", after)
            self.final(0)
            del self.auth["configurationProofs"][key]
            self.final()

    def test_approved_restore(self):
        failed = self.install("main", self.after, refresh=False)
        self.auth, data = advance(self.auth, self.plan, self.after, True, head=failed)
        self.issuer.return_value = self.auth
        req = dict(head=failed, key=WEB, current=self.plan["next"], lease=data["lease"])
        back, diff, recovered = propose(self.after, self.after, self.auth, req, restore=True)
        self.assertEqual(back["delta"], self.plan["rollbackDelta"])
        self.bundle = self.root / "restore"
        materialize(self.bundle, cli.preview(back, diff))
        self.install("develop", recovered)
        self.final(0)
        self.auth["history"][WEB][0]["verified"] = False
        self.final()

    def test_presync_candidate_through_final_review_and_separate_verify(self):
        self.auth, self.req, before = demo(RENTAL)
        self.issuer.return_value = self.auth
        self.install("main", before)
        self.install("develop", before)
        plan, diff, after = propose(before, before, self.auth, self.req)
        self.bundle = self.root / "release"
        materialize(self.bundle, cli.preview(plan, diff))
        self.install("develop", after)
        self.final(0)

        uid = "seoul/rental-regional"
        sha = self.install("main", after, refresh=False)
        self.auth, failure = advance(self.auth, plan, after, False, presync={uid: "timeout"}, head=sha)
        self.issuer.return_value = self.auth
        observation = self.root / "observed.json"
        observation.write_text(encode(failure))
        self.bundle = self.root / "restore"
        cmd = test_cli.Commands.cmd
        cmd(3, "judge", "--input", observation, "--out", self.bundle)
        cmd(0, "recheck", "--input", self.bundle)
        back = read(self.bundle / "summary.json")
        self.assertEqual(back["delta"], plan["rollbackDelta"])
        recovered = desired({RENTAL: self.req["current"]}, {uid}, parse(before[REVIEW]))
        self.install("develop", recovered)
        self.final(0)
        for case in ("revoked", "lease", "lost evidence", "schema"):
            authority = copy.deepcopy(self.auth)
            if case == "revoked":
                authority["approved"][RENTAL]["values"].remove(fingerprint(back["next"]))
            elif case == "lease":
                authority["lifecycle"]["001"].update(jobId="C", currentJobId="C")
            elif case == "lost evidence":
                del authority["observations"][sha]
            else:
                authority["prepared"][uid].update(currentSchema="partial", checkedSchema="partial")
            self.issuer.return_value = authority
            with self.subTest(case=case):
                self.final()

        sha = self.install("main", recovered, refresh=False)
        final, data = advance(self.auth, back, recovered, False, head=sha)
        self.issuer.return_value = final
        cmd(2, "verify", "--input", observation)
        observation.write_text(encode(data))
        self.assertIn("verified", cmd(0, "verify", "--input", observation))

    def test_missing_partial_or_tampered_patch(self):
        self.final()
        self.assertGreater(len(self.plan["files"]), 1)
        path = self.plan["files"][0]
        for body in (self.main[path], self.after[path] + " "):
            self.install("develop", {**self.after, path: body})
            self.final()

    def test_external_file_add_delete_chmod_or_symlink(self):
        self.install("develop", {**self.after, "docs/unrelated.md": "extra"})
        self.final()
        for mode in (None, "100755", "120000"):
            with self.subTest(mode=mode):
                self.install("develop", self.after, doc=mode)
                self.final()

    def test_tampered_bundle(self):
        self.install("develop", self.after)
        for field in ("files", "delta", "rollbackDelta", "changes", "current", "next", "lease"):
            with self.subTest(field=field):
                (self.bundle / "summary.json").write_text(encode(dict(self.plan, **{field: "edited"})))
                self.final()
        (self.bundle / "summary.json").write_text(encode(self.plan))
        (self.bundle / "change.patch").write_bytes(self.diff.replace("\n", "\r\n").encode())
        self.final()

    def test_expired_revoked_or_missing_publication(self):
        self.install("develop", self.after)
        for case in ("expired", "revoked", "run", "unavailable", "expired proof", "old job", "consumed"):
            auth = copy.deepcopy(self.auth)
            self.issuer.return_value = auth
            proof = auth["publications"][fingerprint(self.plan["next"])]
            if case == "expired":
                auth["expires"] = 1
            elif case == "revoked":
                auth["approved"][WEB]["values"].remove(fingerprint(self.plan["next"]))
            elif case == "run":
                proof["run"] += 1
            elif case == "unavailable":
                proof["available"] = False
            elif case == "expired proof":
                proof["expires"] = 1
            elif case == "old job":
                auth["lifecycle"]["002"]["currentJobId"] = "B"
            else:
                auth["consumed"].append(self.plan["id"])
            with self.subTest(case=case):
                self.final()

    def test_public_approval_must_match_history_and_inverse(self):
        for i, field in enumerate(("expires", "delta", "rollback", "fallback", "previous")):
            grant = parse(self.main[REVIEW])
            if field == "fallback":
                grant["rollback"]["delta"] = "0" * 64
            elif field == "previous":
                grant["rollback"]["next"] = grant["next"]
            else:
                grant[field] = {"expires": 1, "delta": "0" * 64, "rollback": None}[field]
            before = {**self.main, REVIEW: encode(grant)}
            self.install("main", before)
            plan, diff, after = propose(before, before, self.auth, self.req)
            self.install("develop", after)
            self.bundle = self.root / str(i)
            materialize(self.bundle, cli.preview(plan, diff))
            with self.subTest(field=field):
                self.final()

    def test_same_tree_ref_movement_during_review(self):
        self.install("develop", self.after)
        for ref in ("develop", "main"):
            def during_review():
                yield self.auth
                self.install(ref, self.main if ref == "main" else self.after, refresh=False)
                yield self.auth

            with self.subTest(ref=ref), patch.object(cli, "authority", side_effect=during_review()) as issuer:
                self.final()
                self.assertEqual(issuer.call_count, 2)

    def test_last_moment_revocation_or_lease_change(self):
        self.install("develop", self.after)
        for case in ("lease", "grant"):
            latest = copy.deepcopy(self.auth)
            if case == "lease":
                latest["lifecycle"]["001"].update(jobId="B", currentJobId="B")
            else:
                latest["approved"][WEB]["values"] = []
            self.issuer.side_effect = [self.auth, latest]
            with self.subTest(case=case):
                self.final()
        test_cli.Commands.cmd(2, "recheck", "--final", "--lab", self.root, "--input", self.bundle)
