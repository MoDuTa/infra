"""Offline GitOps review commands. No network, no cluster operations or Git writes."""

import argparse
import fcntl
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from jsonschema import ValidationError

from catalog import ROOT, TENANTS, UNITS, dump, require
from compare import compare, delta, snapshot, validate_pr
from manifests import decode, materialize, platform, render, resources, validate_argo
from policy import approved, canonical, encode, fence, fingerprint, fresh, read, regular
from release import context, judge, leased, propose, replay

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
        if unit.key == "gateway":
            for tenant in TENANTS.values():
                approved(auth, "route:" + tenant, values["route:" + tenant], lab)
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


def calculate(args):
    lab = bool(args.lab)
    if args.command == "validate":
        validate_pr()
        platform()
        return {"status": "checked"}, {}
    if args.command == "example":
        import rehearsal
        files, auth, request = rehearsal.state(args.key)
        render(files, True)
        return {"status": "simulation", "key": args.key}, lab_files(files, auth, request)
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
    if args.command in ("judge", "verify", "recover"):
        data = read(args.input)
        result, recovery = judge(main, candidate, auth, data, lab, args.command == "verify")
        if recovery:
            return result, preview(*recovery[:2])
        require(args.command != "recover", "no confirmed failure")
        return result, {}
    if args.command == "prepare":
        plan, patch, after = propose(main, candidate, auth, read(args.input), lab)
        return plan, preview(plan, patch)
    path = Path(args.input)
    plan = read(path / "summary.json")
    patch = regular(path / "change.patch").read_text()
    after = replay(main, candidate, auth, plan, patch, lab)
    if not lab:
        compare(main, after, main, plan["files"])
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
    parser.add_argument("command", choices=["validate", "example", "platform", "register", "prepare",
                                           "judge", "recover", "recheck", "simulate", "verify"])
    parser.add_argument("--lab", type=Path)
    parser.add_argument("--key", default="image:seoul/rental-regional")
    parser.add_argument("--unit")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--enable", action="store_true")
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument("--failure", action="store_true")
    scenario.add_argument("--stall", action="store_true", help="simulate a first-Pod rollout deadline")
    args = parser.parse_args()
    if (args.failure or args.stall) and args.command != "simulate":
        parser.error("failure scenarios require simulate")
    if args.command in {"prepare", "judge", "recover", "recheck", "simulate", "verify"} and not args.input:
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
            return 3
        return 0
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError, RecursionError,
            subprocess.SubprocessError, yaml.YAMLError, ValidationError) as exc:
        # Avoid embedding input values, manifests, subprocess output or paths in CI logs.
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        print("BLOCKED:", reason, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
