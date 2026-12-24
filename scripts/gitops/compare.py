"""Examine both parents and the entire candidate tree, independent of changed-file filters."""

import io
import os
import subprocess

from catalog import ROOT, UNITS, require
from manifests import FOLDERS, changed, decode, render, resources
from policy import REVIEW, approved, canonical, fingerprint, fresh, parse, revision, subscriber, subscription
from release import impact


def git(*args, data=None):
    return subprocess.check_output(["git", *args], input=data, cwd=ROOT, timeout=60)


def resolve(ref):
    if ref in ("origin/main", "origin/develop"):
        ref = "refs/remotes/" + ref
    return revision(git("rev-parse", "--verify", ref + "^{commit}").decode().strip())


def snapshot(ref):
    commit = resolve(ref)
    entries = git("ls-tree", "-r", "-t", "-l", "-z", commit).split(b"\0")
    tree, files, blobs = {}, {}, {}
    for entry in entries:
        if not entry:
            continue
        meta, raw = entry.split(b"\t", 1)
        name = raw.decode()
        mode, kind, oid, size = meta.decode().split()
        # Keep empty directories too. A directory's object ID includes all child changes.
        tree[name] = (mode, kind, None if kind == "tree" else oid)
        if kind == "tree" or name == "argocd/README.md" or not name.startswith(tuple(d + "/" for d in FOLDERS)):
            continue
        require(mode == "100644" and kind == "blob" and ".." not in name.split("/"),
                "unexpected GitOps path mode")
        require(int(size) <= 4_000_000, "large input")
        blobs[name] = (oid, int(size))
    if blobs:
        # Pin all reads to the object IDs above, without an index or a checkout.
        query = "".join(oid + "\n" for oid, _ in blobs.values())
        stream = io.BytesIO(git("cat-file", "--batch", data=query.encode()))
        for name, (oid, size) in blobs.items():
            require(stream.readline() == f"{oid} blob {size}\n".encode(), "unexpected Git object")
            files[name] = stream.read(size).decode()
            require(stream.read(1) == b"\n", "incomplete Git object")
        require(not stream.read(1), "unexpected Git output")
    return commit, tree, files


def delta(before, after):
    return {path: [before.get(path), after.get(path)] for path in changed(before, after)}


def permit(grant, lab):
    keys = {"key", "next", "delta", "rollback", "issued", "expires", "environment", "account",
            "region", "tenants", "approved", "publications", "availableModels"}
    require(set(grant) == keys, "public approval fields only")
    fresh(grant)
    approved(grant, grant["key"], grant["next"], lab)
    if grant["rollback"] is not None:
        require(set(grant["rollback"]) == {"next", "delta"}, "bad fallback grant")
        approved(grant, grant["key"], grant["rollback"]["next"], lab)


def compare(before, after, main, whole_diff, lab=False):
    actual = render(after, lab)
    new, modes = decode(after, lab)
    baseline = render(before, lab) if before else {}
    old, old_modes = decode(before, lab) if before else ({}, set())
    touched = changed(baseline, actual)
    if not before:
        require(not modes and all(k.startswith("base:") and v == 90 for k, v in new.items())
                and not parse(after[REVIEW]), "first registration must stay disabled")
        return {"paths": len(actual), "introduction": True, "promotion": "blocked"}
    if before == after:
        return {"paths": len(actual), "changed": [], "promotion": "not requested"}
    changes = changed(old, new)
    if changed(before, after) == [REVIEW]:
        require(not touched and set(whole_diff) == {REVIEW}, "approval must be isolated")
        grant = parse(after[REVIEW])
        if grant:
            permit(grant, lab)
        return {"paths": len(actual), "promotion": "approval review only"}
    if set(changes) == {"image:central/gateway", "route:001", "route:002"} and "image:central/gateway" not in old:
        changes = ["image:central/gateway"]
    require(not any(k.startswith("subscription:") for k in changes)
            or (len(changes) == 2 and changes[0].startswith("image:")), "isolated subscription change")
    if len(changes) == 2 and changes[0].startswith("image:"):
        uid = changes[0][6:]
        if subscriber(uid) and changes[1] == "subscription:" + uid:
            changes = changes[:1]
    require(len(changes) == 1, "exactly one intended version change")
    key = changes[0]
    require(all("image:" + uid == key or key == "base:" + UNITS[uid].key
                for uid in modes ^ old_modes), "unexpected migration scope")
    expected = impact(before, after, key, lab)
    # A request cannot authorize itself. The permit must already exist on protected main.
    require(main and REVIEW in main and main == before, "main/develop must agree for promotion")
    grant = parse(main[REVIEW])
    require(grant and grant["key"] == key and key in new, "prior approval missing")
    permit(grant, lab)
    restoring = grant["next"] != new[key]
    scope = grant["rollback"] if restoring else grant
    require(scope and scope["next"] == new[key] and (not restoring or grant["next"] == old.get(key)),
            "unapproved forward or fallback version")
    for uid in expected:
        if uid in UNITS:
            approved(grant, "image:" + uid, new["image:" + uid], lab)
            if subscriber(uid):
                require(subscription(grant, uid) == new["subscription:" + uid], "unapproved subscription")
            if UNITS[uid].db:
                require((uid in modes) == restoring, "incorrect migration mode")
    for name in changed(old, new):
        if not name.startswith("subscription:"):
            approved(grant, name, new[name], lab)
    actual_delta = delta(main, after)
    require(set(actual_delta) == set(whole_diff) and REVIEW not in actual_delta
            and scope["delta"] == fingerprint(actual_delta), "unexpected full-tree release change")
    return {"paths": len(actual), "changed": expected, "promotion": "reviewed diff only"}


def validate_pr():
    head, candidate_tree, candidate = snapshot("HEAD")
    local = resources(ROOT)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        require(os.environ.get("GITHUB_EVENT_NAME") == "pull_request"
                and os.environ["PR_BASE"] in {"develop", "main"}, "invalid event")
        lineage = git("rev-list", "--parents", "-1", "HEAD").decode().split()
        require(len(lineage) == 3 and lineage[0] == os.environ["GITHUB_SHA"] == head
                and lineage[2] == revision(os.environ["PR_HEAD"]), "wrong test merge")
        require(candidate == local, "checkout differs from Git tree")
        _, base_tree, before = snapshot(lineage[1])
        _, main_tree, main = snapshot(lineage[1] if os.environ["PR_BASE"] == "main" else "origin/main")
        whole = changed(base_tree, candidate_tree)
        if before and before != candidate:
            require(base_tree == main_tree, "isolate unreleased develop changes before a GitOps PR")
    else:
        _, _, before = snapshot("origin/develop")
        _, _, main = snapshot("origin/main")
        candidate = local
        whole = changed(before, candidate)
    if main:
        render(main)
    result = compare(before, candidate, main, whole)
    print("GitOps PR", canonical(result))
    print("main baseline", "present" if main else "absent; bootstrap and promotion blocked")
