"""Offline GitOps review commands. No network, no cluster operations or Git writes."""

import argparse
import fcntl
import os
import subprocess
import sys
import time
import tempfile
from pathlib import Path

import yaml
from jsonschema import ValidationError

from catalog import ROOT, UNITS, dump, require
from compare import cancellation, check_cancellation_commit, compare, delta, permit, resolve, snapshot, validate_pr
from ledger import attempt_key, identity
from manifests import changed, decode, materialize, platform, render, resources, validate_argo
from policy import REVIEW, approved, canonical, encode, fence, fingerprint, fresh, integer, parse, read, regular, revision, subscriber, subscription
from release import (applied, context, gateway_routes, git_patch, history_for, judge, leased, manual_retry, propose,
                     replay, require_destinations, revalidate_removed)

AUTHORITY = Path("/private/etc" if sys.platform == "darwin" else "/etc") / "moduta/gitops/authority.json"
MARKER = "moduta-offline-rehearsal-v1"


def outside(path, simulation=False):
    dest = regular(path, False)
    require(ROOT != dest and ROOT not in dest.parents and dest.parent.is_dir(), "output outside repository only")
    require(not any((p / ".git").exists() for p in [dest, *dest.parents]), "not inside a checkout")
    if simulation:
        tmp = Path(tempfile.gettempdir()).resolve()
        require(tmp in dest.parents or Path("/private/tmp") in dest.parents or Path("/tmp") in dest.parents,
                "simulation requires a temporary directory")
    return dest


def authority():
    regular(AUTHORITY)
    for item in [AUTHORITY, *AUTHORITY.parents]:
        require(item.stat().st_uid == 0 and not item.stat().st_mode & 0o022, "untrusted authority path")
    return read(AUTHORITY)


def inputs(lab):
    if lab:
        path = outside(lab, True)
        require(regular(path / "SIMULATION").read_text() == MARKER, "missing simulation marker")
        a = read(path / "authority.json")
        main, proposed = resources(path / "main"), resources(path / "candidate")
        require(a["environment"] == "simulation", "wrong authority")
        return main, proposed, a
    a = authority()
    head, tree, main = snapshot("origin/main")
    _, other, proposed = snapshot("origin/develop")
    require(a["environment"] == "demo" and a["head"] == head and a["tree"] == fingerprint(main)
            and tree == other, "wrong HEAD or pending develop changes")
    return main, proposed, a


def lab_files(files, auth, request=None, data=None):
    out = {"SIMULATION": MARKER, "authority.json": encode(auth)}
    for prefix in ("main/", "candidate/"):
        out.update({prefix + name: value for name, value in files.items()})
    if request:
        out["request.json"] = encode(request)
    if data:
        out["observation.json"] = encode(data)
    return out


def preview(plan, patch):
    scope = ", ".join(plan["units"])
    verb = "복구" if plan["operation"] == "restore" else "승격"
    body = f"""## 문제와 변경 내용

{scope} {verb} 검토. 기준 `{plan['head']}`, 변경 식별자 `{plan['id']}`.

## 관련 이슈

담당자 승인 기록과 발행 실행 ID를 제출 전에 연결해 주세요.

## 검증 결과

전체 차이와 렌더링 대조. DB 연결 예산 {plan['peak']}/300. 실환경 동기화와 정상 판정은 대기 중입니다.

## 다른 파트에 미치는 영향

변경 경로는 {", ".join(plan["files"])}입니다. 실환경 결과와 앞선 승인에 차이가 있으면 중단합니다.

## 리뷰 요청사항

발행 증빙과 스키마 호환성, 중단·철거 이력 및 양쪽 Gateway 결과를 대조해 주세요.
"""
    return {"change.patch": patch, "summary.json": encode(plan), "PR.md": body}


def registration(files, auth, uid, enable, lab):
    require(uid in UNITS and auth["bootstrap"] is True and auth["tree"] == fingerprint(files),
            "unapproved registration")
    fresh(auth)
    fence(auth, auth["head"], leased([uid]))
    require(auth["restrictedBootstrap"] is True and auth["fullSyncOnly"] is True
            and auth["mainProtected"] is True and auth["accessReviewed"] is True,
            "missing registration controls")
    values, restores = decode(files, lab)
    unit = UNITS[uid]
    key = "image:" + uid
    if enable:
        context(auth, auth["head"], [uid], uid in restores)
        approved(auth, key, values[key], lab)
        if subscriber(uid):
            require(subscription(auth, uid) == values["subscription:" + uid], "stale subscription")
        if unit.key == "gateway":
            require_destinations(values, auth["startup"]["operating"], auth)
            gateway_routes(auth, values, lab)
        require(auth["prepared"][uid]["registeredDisabled"] is True, "register disabled first")
    else:
        require(key not in values, "initial enrollment accepts Service only")
    render(files, lab)
    docs = validate_argo([uid] if enable else [])
    wanted = {"AppProject": "moduta-" + unit.role, "Application": unit.app}
    result = {"01-project.yaml": dump(next(x for x in docs if x["kind"] == "AppProject"
                                            and x["metadata"]["name"] == wanted["AppProject"])),
              "02-application.yaml": dump(next(x for x in docs if x["kind"] == "Application"
                                                and x["metadata"]["name"] == wanted["Application"]))}
    if lab:
        return {"SIMULATION": MARKER, **{p + ".preview": v for p, v in result.items()}}
    return result


def bundle_inputs(path):
    return read(path / "summary.json"), regular(path / "change.patch").read_bytes().decode()


def review_bundle(path, final=False):
    """Use the same trusted baseline, history and Git-derived inverse at both merge gates."""
    plan, patch = bundle_inputs(path)
    auth = authority()
    stamp = fingerprint(auth)
    head, tree, main = snapshot("origin/main")
    tip, other, candidate = snapshot("origin/develop")
    require(auth["environment"] == "demo" and auth["head"] == head, "wrong authority or HEAD")
    after = replay(main, main, auth, plan, patch, False)
    whole = changed(tree, other)
    if final:
        require(candidate == after and whole == plan["files"], "develop differs from the approved Git tree")
    else:
        require(tree == other and main == candidate, "pending develop changes")
    compare(main, after, main, plan["files"])
    grant = parse(main[REVIEW])
    key = plan["key"]
    cancellation_proof = auth.get("cancellation")
    if cancellation_proof is not None:
        require(cancellation_proof["pin"]["main"] != head,
                "promotion blocked by pending cancellation")
    if plan["operation"] == "deploy":
        rollback = None
        if plan["current"] is not None:
            last = history_for(auth, key)[-1]
            require(last["verified"] and last["value"] == plan["current"], "unverified rollback baseline")
            if plan["rollbackDelta"] is not None:
                rollback = dict(next=plan["current"], delta=plan["rollbackDelta"])
        else:
            require(not auth["history"].get(key), "unexpected previous release")
        require(grant["next"] == plan["next"] and grant["rollback"] == rollback, "wrong rollback approval")
    else:
        failure = history_for(auth, key)[-1]
        require(grant["delta"] == failure["delta"] and grant["next"] == plan["current"] and
                grant["rollback"] == dict(next=plan["next"], delta=plan["delta"]), "wrong recovery approval")

        check_application(main, auth, failure)
    # Re-read the trusted issuer and the local refs after rendering. Never reapply to develop.
    current = authority()
    require(fingerprint(current) == stamp and bundle_inputs(path) == (plan, patch), "approval, lease or input changed")
    fresh(current)
    permit(grant, False)
    for value in (plan["current"], plan["next"]):
        if value is not None:
            approved(current, key, value, False)
    values, _ = decode(after)
    for uid in plan["units"]:
        image = "image:" + uid
        approved(current, image, values[image], False)
        approved(grant, image, values[image], False)
        if subscriber(uid):
            require(subscription(current, uid) == subscription(grant, uid) == values["subscription:" + uid],
                    "subscription changed before promotion")
    require(resolve("origin/main") == head and resolve("origin/develop") == tip, "Git refs moved")
    return {"status": "revalidated", "main": head, "develop": tip, "delta": plan["delta"],
            "units": plan["units"]}, {}


def check_application(main, auth, entry):
    """An approval refresh must not hide another deployed version or an unrelated Git change."""
    if entry["revision"] != auth["head"]:
        _, applied_tree, applied = snapshot(revision(entry["revision"]))
        head, current, _ = snapshot("origin/main")
        require(head == auth["head"] and changed(applied_tree, current) == [REVIEW]
                and changed(applied, main) == [REVIEW], "not an approval-only renewal")


def observation_review(args):
    """Observe an applied revision even when an independent develop change blocks new patches."""
    auth = authority()
    stamp = fingerprint(auth)
    head, tree, main = snapshot("origin/main")
    tip, other, _ = snapshot("origin/develop")
    require(auth["environment"] == "demo" and auth["head"] == head, "wrong authority or HEAD")
    data = read(args.input)
    key = data["key"]
    entry = history_for(auth, key)[-1]
    check_application(main, auth, entry)
    bundle = {}
    if args.command == "revalidate-removed":
        grant = parse(main[REVIEW])
        permit(grant, False)
        require(grant["key"] == key and grant["next"] == "REMOVED" and grant["rollback"] is None
                and grant["delta"] == entry["delta"], "wrong removal approval")
        result = revalidate_removed(main, auth, data)
    elif args.command == "retry":
        require(tree == other, "pending develop changes")
        plan = manual_retry(main, auth, data)
        grant = parse(main[REVIEW])
        permit(grant, False)
        require(grant["key"] == key and grant["next"] == plan["next"] and grant["rollback"] is None
                and grant["delta"] == plan["delta"], "wrong original approval")
        if subscriber(key[6:]):
            require(subscription(grant, key[6:]) == subscription(auth, key[6:]), "changed retry subscription")
        result = {"status": "retry reviewed", "attempt": plan["attempt"], "id": plan["id"],
                  "appliedRevision": entry["revision"], "approvalHead": head}
    else:
        result, recovery = judge(main, main, auth, data, verify=args.command == "verify",
                                 observe_only=tree != other)
        if recovery:
            grant = parse(main[REVIEW])
            require(entry["delta"] == grant["delta"], "original approval changed")
            compare(main, recovery[2], main, recovery[0]["files"])
            bundle = preview(*recovery[:2])
        elif args.command == "recover" and result["status"] != "failed":
            raise ValueError("no confirmed failure")
    require(fingerprint(authority()) == stamp and read(args.input) == data
            and resolve("origin/main") == head and resolve("origin/develop") == tip, "observation inputs moved")
    fresh(auth)
    fresh(data)
    if args.command == "revalidate-removed":
        permit(grant, False)
        fresh(auth["removalChecks"][attempt_key(entry)]["authorization"])
    if args.command == "retry":
        permit(grant, False)
        fresh(plan["permission"])
        if "renewal" in plan:
            fresh(plan["renewal"])
    return result, bundle


def cancel(args):
    require(not args.lab and bool(args.input) == bool(args.candidate), "cancel requires pinned Git refs")
    base, pending = snapshot("origin/main"), snapshot("origin/develop")
    head, _, main = base
    tip, _, files = pending
    pin = cancellation(base, pending)
    auth = authority()
    stamp = fingerprint(auth)
    fresh(auth)
    proof = auth["cancellation"]
    fresh(proof)
    require(auth["environment"] == "demo" and auth["head"] == head and auth["tree"] == fingerprint(main)
            and proof["pin"] == pin and proof["authorized"] is True and proof["undeployed"] is True
            and proof["lease"] == fingerprint(auth["lifecycle"]), "missing cancellation authorization")
    context(auth, head, pin["units"], key=pin["key"])
    public = parse(main[REVIEW])
    admitted = integer(proof["admittedAt"], integer(public["issued"]))
    require(admitted < integer(public["expires"]) and admitted <= proof["issued"]
            and proof["previouslyApproved"] is True, "missing original admission")
    require(proof["reason"] == "revoked" or (proof["reason"] == "expired"
            and integer(public["expires"]) <= time.time()), "approval still valid")
    if pin["operation"] == "restore":
        failure = history_for(auth, pin["key"])[-1]
        check_application(main, auth, failure)
        require(failure["action"] == "deploy" and failure["result"] == "failed"
                and failure["value"] == public["next"] and failure["delta"] == public["delta"]
                and failure["rollbackDelta"] == pin["delta"] and proof["failedAttempt"] == identity(failure),
                "wrong failure for pending restore")
    require(pin["deploymentId"] not in auth["consumed"] and tip not in auth["observations"]
            and all(event["deploymentId"] != pin["deploymentId"] and event["revision"] != tip
                    for history in auth["history"].values() for event in history), "already deployed")
    patch = git_patch(files, main)
    require(applied(files, patch) == main, "incomplete cancellation")
    result = dict(operation="cancel", pin=pin, trailer="MoDuTa-Cancel: " + fingerprint(pin),
                  evidence=fingerprint(proof))
    if args.candidate:
        check_cancellation_commit(pin, revision(args.candidate))
        require(snapshot(args.candidate)[1] == base[1]
                and bundle_inputs(args.input) == (result, patch), "wrong cancellation candidate")
        bundle = {}
    else:
        bundle = {"change.patch": patch, "summary.json": encode(result)}
    current = authority()
    fresh(current)
    fresh(current["cancellation"])
    require(fingerprint(current) == stamp and resolve("origin/main") == head
            and resolve("origin/develop") == tip, "cancellation inputs changed")
    return result, bundle


def calculate(args):
    lab = bool(args.lab)
    if args.command == "validate":
        validate_pr()
        platform()
        return {"status": "checked"}, {}
    if args.command == "example":
        import rehearsal
        files, auth, request = rehearsal.state(args.key, args.initial)
        render(files, True)
        return {"status": "simulation", "key": args.key}, lab_files(files, auth, request)
    if args.final:
        require(args.command == "recheck" and not lab, "final review requires protected Git refs")
    if args.command == "recheck" and not lab:
        return review_bundle(args.input, args.final)
    if not lab and args.command in ("judge", "verify", "recover", "retry", "revalidate-removed"):
        return observation_review(args)
    if args.command == "cancel":
        return cancel(args)
    main, candidate, auth = inputs(args.lab)
    require(main == candidate, "pending changes in candidate")
    if args.command == "platform":
        require(auth["bootstrap"] is True and auth["restrictedBootstrap"] is True
                and auth["accessReviewed"] is True, "platform not approved")
        fresh(auth)
        fence(auth, auth["head"], leased(list(UNITS)))
        suffix = ".preview" if lab else ""
        return {"status": "platform review only"}, {"namespace-install.yaml" + suffix: platform()}
    if args.command == "register":
        bundle = registration(main, auth, args.unit, args.enable, lab)
        return {"unit": args.unit, "enabled": args.enable}, bundle
    if args.command == "revalidate-removed":
        return revalidate_removed(main, auth, read(args.input), lab), {}
    if args.command in ("judge", "verify", "recover"):
        data = read(args.input)
        result, recovery = judge(main, candidate, auth, data, lab, args.command == "verify")
        if recovery:
            return result, preview(*recovery[:2])
        require(args.command != "recover", "no confirmed failure")
        return result, {}
    if args.command == "retry":
        return manual_retry(main, auth, read(args.input), lab), {}
    if args.command == "prepare":
        plan, patch, after = propose(main, candidate, auth, read(args.input), lab)
        return plan, preview(plan, patch)
    plan, patch = bundle_inputs(args.input)
    after = replay(main, candidate, auth, plan, patch, lab)
    if parse(main[REVIEW]):
        compare(main, after, main, plan["files"], lab)
    if args.command == "simulate":
        require(lab, "simulation only")
        import rehearsal
        updated, data = rehearsal.advance(auth, plan, after, args.failure, args.stall)
        return {"simulation": updated["head"]}, lab_files(after, updated, data=data)
    return {"status": "revalidated", "units": plan["units"], "delta": fingerprint(delta(main, after))}, {}


def publish_preview(dest, bundle, verify):
    require(bundle and not dest.exists(), "missing output or already generated")
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        staged = Path(scratch) / "bundle"
        materialize(staged, bundle)
        # Serialize local writers and re-read the current external evidence just before rename.
        fd = os.open(dest.parent, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            require(not dest.exists() and verify() == bundle, "stale job or duplicate output")
            staged.rename(dest)
        finally:
            os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["validate", "cancel", "retry", "example", "platform", "register", "prepare",
                                           "judge", "recover", "recheck", "simulate", "verify", "revalidate-removed"])
    parser.add_argument("--lab", type=Path)
    parser.add_argument("--key", default="image:seoul/rental-regional")
    parser.add_argument("--unit")
    parser.add_argument("--candidate", help="exact cancellation commit SHA for revalidation")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--enable", action="store_true")
    parser.add_argument("--initial", action="store_true", help="start a rehearsal without releases")
    parser.add_argument("--final", action="store_true", help="check develop after the approved squash merge")
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument("--failure", action="store_true")
    scenario.add_argument("--stall", action="store_true", help="simulate a first-Pod rollout deadline")
    args = parser.parse_args()
    if args.candidate is not None and args.command != "cancel":
        parser.error("--candidate requires cancel")
    if args.initial and args.command != "example":
        parser.error("--initial requires example")
    if args.final and args.command != "recheck":
        parser.error("--final requires recheck")
    if (args.failure or args.stall) and args.command != "simulate":
        parser.error("failure scenarios require simulate")
    if args.command in {"prepare", "judge", "recover", "recheck", "simulate", "verify", "retry",
                         "revalidate-removed"} and not args.input:
        parser.error("--input is required")
    try:
        result, bundle = calculate(args)
        if args.out and bundle:
            dest = outside(args.out, args.lab or args.command == "example")
            if args.lab:
                require(outside(args.lab, True) not in dest.parents, "cannot modify simulation inputs")
            def recheck():
                if args.command == "example":
                    return bundle
                if args.command == "simulate":
                    # The observation timestamp can change. Revalidate the plan and lease.
                    args.command = "recheck"
                    calculate(args)
                    return bundle
                return calculate(args)[1]
            publish_preview(dest, bundle, recheck)
        print(canonical(result))
        if result.get("status") == "failed":
            return 3 if bundle else 2
        return 0
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError, RecursionError,
            subprocess.SubprocessError, yaml.YAMLError, ValidationError) as exc:
        # Avoid embedding input values, manifests, subprocess output or paths in CI logs.
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        print("BLOCKED:", reason, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
