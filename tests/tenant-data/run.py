"""Run the fixed local suites. Only fixture-level evidence crosses the probe boundary."""

import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

import build
from browser import HistoryError
import station
from evidence import save, validate_cycle
from fixtures import AUTH, BACKEND, WEB, require
from isolation import Lab, SERVICES


def images(lab, backend_ref=BACKEND):
    backend = lab.root / "backend"
    modules = (["services/account", "services/tenant", "gateway"] if lab.mode == "admin"
               else ["services/station"])
    build.prepare(lab.root, lab.mode, backend_ref)
    print("Building pinned application artifacts", backend_ref, flush=True)
    build.jars(lab.root, modules, lab.docker)
    if lab.mode == "admin":
        print("Admin web", WEB, "auth contract", AUTH, flush=True)
        lab.build("probe", lab.root / "tests/auth")
        lab.build("web", lab.root / "web")
    for name in modules:
        lab.build(name.split("/")[-1], backend, "--build-arg", "MODULE_DIR=" + name)


def interrupt(*_):
    raise InterruptedError("test interrupted")


def admin_cycle(process, index):
    signal.alarm(420)
    try:
        process.stdin.write(f"{index}\n")
        process.stdin.flush()
        for line in process.stdout:
            if line.startswith("RESULT "):
                return json.loads(line[7:])
            if line.startswith("HISTORY "):
                raise HistoryError(*json.loads(line[8:]))
            if line.startswith("ERROR "):
                raise ValueError(line.strip()[:140])
        raise RuntimeError("browser probe exited without evidence")
    finally:
        signal.alarm(0)


def rehearse(lab, report):
    images(lab)
    lab.start()
    process = None
    try:
        if lab.mode == "admin":
            process = subprocess.Popen(
                ["docker", "exec", "-i", lab.ids["probe"], "python", "-B", "-u", "/suite/admin.py"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=lab.env, text=True)
        for index in range(4):
            print(f"{lab.mode} generation {index}: start", flush=True)
            if index:
                lab.reset()
            lab.up("db", "redis", "kafka")
            if process:
                lab.exec("probe", "python", "-B", "setup.py")
            lab.up(*sorted(SERVICES[lab.mode]))
            cycle = admin_cycle(process, index) if process else station.exercise(lab, index)
            cycle.update(index=index, db=lab.ids["db"])
            validate_cycle(lab.mode, index, cycle)
            report["cycles"].append(cycle)
            print(f"REAL {lab.mode} generation {index} API + SQL OK", flush=True)
        if process:
            require(process.wait(timeout=30) == 0, "browser probe failed after final round")
    finally:
        if process:
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            process.stdout.close()


def main(mode):
    require(mode in SERVICES, "use --station or --admin")
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGALRM, interrupt)
    output = Path(tempfile.mkdtemp(prefix="tenant-evidence-"))
    print("Evidence directory:", output, flush=True)
    with tempfile.TemporaryDirectory(prefix="tenant-lab-") as tmp:
        lab = Lab(Path(tmp).resolve(), mode)
        print("Project:", lab.project, flush=True)
        report = dict(mode=mode, project=lab.project, backend=BACKEND,
                      web=WEB if mode == "admin" else None, auth=AUTH if mode == "admin" else None,
                      cycles=[], cleaned=False, error=None)
        try:
            rehearse(lab, report)
        except HistoryError as exc:
            report.update(error=str(exc), historyFailure=exc.history)
        except BaseException as exc:
            report["error"] = (str(exc) if type(exc) in (RuntimeError, ValueError, TimeoutError)
                               else type(exc).__name__)
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            try:
                lab.close()
                report["cleaned"] = True
            except Exception as exc:
                report["error"] = (report["error"] or "") + " cleanup failed: " + type(exc).__name__
            save(output, report)
    if report["error"]:
        raise SystemExit(report["error"])
    print("PASS", mode, "3 resets, no project resources remain")


if __name__ == "__main__":
    main(sys.argv[1])
