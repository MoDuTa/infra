"""Bounded host-side controller. The unprivileged probe never sees Docker's socket."""

import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent


def now():
    return datetime.now(timezone.utc).isoformat()


class Cancelled(Exception):
    """Unlike InterruptedError, this must propagate through subprocess selectors."""


def interrupt(signum, _frame):
    if signum == signal.SIGALRM:
        raise TimeoutError("recovery rehearsal deadline exceeded")
    raise Cancelled(f"received signal {signum}")


def diagnose(stderr):
    """Expose probe frames and contract errors, not raw Docker or driver logs."""
    for line in stderr.splitlines():
        if re.fullmatch(r'  File "/verify/[\w.]+\.py", line \d+, in [\w<>]+', line):
            print(line, file=sys.stderr)
        elif re.fullmatch(r"(AssertionError|RuntimeError|ValueError|TimeoutError|ConnectionError): "
                          r"[\w .(),-]{1,180}", line) and not re.search(
                "token|password|secret|credential|authorization", line, re.IGNORECASE):
            print(line, file=sys.stderr)


class Lab:
    def __init__(self, mode, output, log):
        self.mode, self.output, self.log = mode, output, log
        self.project = "moduta-recovery-" + secrets.token_hex(10)
        self.label = "label=com.docker.compose.project=" + self.project
        self.image = self.project + "-probe:latest"
        self.compose = ("compose", "--env-file", os.devnull, "-p", self.project,
                        "-f", "compose.yaml", "-f", "recovery.compose.yaml")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
        self.env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        self.controls, self.observations, self.report = [], [], None
        self.owned = False
        self.remaining = -1  # A failed inventory never means empty.

    def docker(self, *args, timeout=20, capture=True):
        print("$ docker", *args, file=self.log, flush=True)
        proc = subprocess.run(["docker", *args], cwd=HERE, env=self.env, text=True, check=True,
                              stdout=subprocess.PIPE if capture else self.log,
                              stderr=self.log, timeout=timeout)
        return proc.stdout.strip() if capture else None

    def resources(self):
        filters = ("--filter", self.label)
        return sum(len(s.splitlines()) for s in (
            self.docker("ps", "-aq", *filters),
            self.docker("network", "ls", "-q", *filters),
            self.docker("volume", "ls", "-q", *filters),
            self.docker("image", "ls", "-q", "--filter", "reference=" + self.image)))

    def setup(self):
        endpoint = self.env.get("DOCKER_HOST") or self.docker(
            "context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
        if not endpoint.startswith("unix:///"):
            raise RuntimeError("local Unix Docker socket required")
        self.env.pop("DOCKER_CONTEXT", None)
        self.env["DOCKER_HOST"] = endpoint
        self.docker(*self.compose, "config", "--quiet")
        if (self.resources() or
                self.docker("volume", "ls", "-q", "--filter", f"name=^{self.project}_kraft$") or
                self.docker("network", "ls", "-q", "--filter", f"name=^{self.project}_default$")):
            raise RuntimeError("project already in use")
        self.owned = True
        self.docker(*self.compose, "build", "probe", timeout=150, capture=False)
        self.docker(*self.compose, "up", "-d", "db", "kafka", timeout=120, capture=False)
        if self.docker("network", "inspect", self.project + "_default",
                       "--format", "{{.Internal}}") != "true":
            raise RuntimeError("expected internal network")
        self.observe("initial")

    def observe(self, phase):
        """Only retain lifecycle fields, never full Docker inspect data."""
        live = phase != "stop"
        row = {"phase": phase, "time": now()}
        for service in ("db", "kafka"):
            cid = self.docker(*self.compose, "ps", "-aq", service)
            if not re.fullmatch("[0-9a-f]{12,64}", cid):
                raise RuntimeError(f"expected exactly one {service} container")
            data = self.docker("inspect", "--format",
                               '{{.Id}} {{.State.Status}} {{.State.StartedAt}} {{.State.ExitCode}} '
                               '{{.State.OOMKilled}} {{index .Config.Labels "com.docker.compose.project"}} '
                               '{{if .HostConfig.PortBindings}}published{{else}}0{{end}} '
                               '{{range .Mounts}}{{if eq .Destination "/var/lib/kafka/data"}}'
                               '{{.Name}}{{end}}{{end}}', cid).split()
            ident, status, start, code, oom, project, ports, *mounts = data
            expected = "running" if service == "db" or live else "exited"
            if (status != expected or oom != "false" or project != self.project or ports != "0"
                    or (expected == "exited" and code not in ("0", "143"))):
                raise RuntimeError(f"{phase}: unexpected {service} lifecycle or exposure")
            if service == "kafka" and mounts != [self.project + "_kraft"]:
                raise RuntimeError("unexpected Kafka storage")
            row[service] = dict(id=ident, status=status, startedAt=start, exitCode=int(code))
        row["volume"] = self.docker("volume", "inspect", self.project + "_kraft", "--format",
                                    "{{.Name}} {{.CreatedAt}}")
        self.observations.append(row)
        first = self.observations[0]
        if (row["db"] != first["db"] or row["kafka"]["id"] != first["kafka"]["id"]
                or row["volume"] != first["volume"]):
            raise RuntimeError("database, broker or volume was replaced")
        if phase != "initial":
            restarted = row["kafka"]["startedAt"] != self.observations[-2]["kafka"]["startedAt"]
            if restarted != (phase == "start"):
                raise RuntimeError("unexpected broker restart")
            self.docker(*self.compose, "exec", "-T", "db", "pg_isready", "-U", "postgres", "-d", "rehearsal")
        if live:
            self.docker(*self.compose, "exec", "-T", "kafka", "sh", "-c", "test -w /var/lib/kafka/data")

    def command(self, packet):
        # No Docker arguments are accepted from the probe.
        if self.mode == "consumer" or self.report is not None:
            raise RuntimeError("unexpected broker command")
        if not self.controls and packet == {"command": "stop"}:
            self.docker(*self.compose, "stop", "--timeout", "35", "kafka", timeout=50)
            self.observe("stop")
        elif self.controls == ["stop"] and packet == {"command": "start"}:
            self.docker(*self.compose, "start", "kafka", timeout=40)
            self.observe("start")
        else:
            raise RuntimeError("invalid broker control sequence")
        self.controls.append(packet["command"])

    def exercise(self, stderr):
        process = subprocess.Popen(
            ["docker", *self.compose, "run", "-T", "--no-deps", "--rm", "--entrypoint", "python",
             "probe", "-B", "-u", "recovery.py", self.mode],
            cwd=HERE, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=stderr, text=True)
        try:
            with process.stdin, process.stdout, (self.output / "probe.jsonl").open("w") as transcript:
                for line in process.stdout:
                    print(line, end="", file=transcript, flush=True)
                    packet = json.loads(line)
                    if set(packet) == {"report"} and self.report is None and isinstance(packet["report"], dict):
                        self.report = packet["report"]
                    else:
                        self.command(packet)
                        print("OK", file=process.stdin, flush=True)
            if process.wait(timeout=15) != 0 or not self.report or self.report.get("success") is not True:
                raise RuntimeError((self.report or {}).get("error") or "probe failed or report missing")
            if self.report.get("scenario") != self.mode:
                raise RuntimeError("wrong recovery scenario")
            if self.controls != ([] if self.mode == "consumer" else ["stop", "start"]):
                raise RuntimeError("missing broker exercise")
            self.observe("final")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    def cleanup(self):
        if not self.owned:
            return
        failures = []

        def attempt(*args, timeout=20, capture=True):
            try:
                return self.docker(*args, timeout=timeout, capture=capture)
            except (subprocess.SubprocessError, OSError) as exc:
                failures.append(str(exc))
                return ""

        attempt(*self.compose, "logs", "--no-color", "db", "kafka", capture=False)
        # A killed Compose client may leave its one-off probe running.
        probes = attempt("ps", "-q", "--filter", self.label, "--filter", "label=com.docker.compose.service=probe")
        if probes:
            attempt("stop", "--timeout", "5", *probes.split())
        attempt(*self.compose, "down", "--volumes", "--remove-orphans", "--timeout", "15", timeout=45)
        if attempt("image", "ls", "-q", "--filter", "reference=" + self.image):
            attempt("image", "rm", self.image)
        self.remaining = self.resources()
        if failures or self.remaining:
            raise RuntimeError(f"cleanup failed ({self.remaining} resources left): {failures}")


def run(mode, sha, output, log):
    from recovery_check import markdown, verify

    lab = Lab(mode, output, log)
    started = now()
    errors = []
    diagnostics = output / "probe.stderr.log"
    print("Project:", lab.project, flush=True)
    try:
        signal.alarm(480)
        lab.setup()
        with diagnostics.open("w") as stderr:
            lab.exercise(stderr)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            lab.cleanup()
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")

    print(f"Remaining resources for {lab.project}: {lab.remaining}", flush=True)
    report = dict(lab.report or {"scenario": mode}, mode=mode, runId=lab.project, gitSha=sha,
                  startedAt=started, endedAt=now(), remainingResources=lab.remaining,
                  controls=lab.controls, host=lab.observations, success=not errors,
                  error="; ".join(errors) or None)
    if not errors:
        try:
            verify(report)
            summary = markdown(report)
            (output / "summary.md").write_text(summary)
            print(summary)
        except Exception as exc:
            report.update(success=False, error=f"{type(exc).__name__}: {exc}")
    (output / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    if not report["success"]:
        if diagnostics.exists():
            diagnose(diagnostics.read_text(errors="replace"))
        raise SystemExit(report["error"])


if __name__ == "__main__":
    if (len(sys.argv) != 3 or sys.argv[1] not in ("consumer", "broker", "all")
            or not re.fullmatch("[a-f0-9]{40}", sys.argv[2])):
        raise SystemExit("usage: lab.py consumer|broker|all <git-sha>")
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM):
        signal.signal(sig, interrupt)
    directory = Path(tempfile.mkdtemp(prefix="moduta-recovery."))
    print("Evidence directory:", directory, flush=True)
    with (directory / "docker.log").open("w") as diagnostics:
        run(sys.argv[1], sys.argv[2], directory, diagnostics)
