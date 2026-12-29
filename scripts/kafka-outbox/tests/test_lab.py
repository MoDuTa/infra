"""Exercise the controller with Docker CLI responses only. No daemon required."""

import io
import json
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import lab


class Controller(unittest.TestCase):
    def setUp(self):
        self.run = lab.Lab("all", None, io.StringIO())
        self.run.docker = Mock(return_value="")
        self.run.env["DOCKER_HOST"] = "unix:///test.sock"

    def test_refuse_nonlocal_daemon(self):
        self.run.env["DOCKER_HOST"] = "tcp://somewhere:2375"
        with self.assertRaisesRegex(RuntimeError, "Unix"):
            self.run.setup()
        self.run.docker.assert_not_called()

    def test_never_clean_existing_project(self):
        self.run.docker.side_effect = ["", "preexisting", "", "", ""]
        with self.assertRaisesRegex(RuntimeError, "already in use"):
            self.run.setup()
        self.run.docker.reset_mock()
        self.run.cleanup()
        self.run.docker.assert_not_called()

    def test_only_scoped_broker_restart(self):
        with patch.object(self.run, "observe") as observe:
            self.run.command({"command": "stop"})
            self.run.command({"command": "start"})
        self.assertEqual([c.args for c in self.run.docker.call_args_list], [
            (*self.run.compose, "stop", "--timeout", "35", "kafka"),
            (*self.run.compose, "start", "kafka")])
        self.assertEqual([c.args for c in observe.call_args_list], [("stop",), ("start",)])
        self.assertEqual(self.run.controls, ["stop", "start"])

    def test_reject_unexpected_control(self):
        for packet in ({"command": "start"}, {"command": "stop", "service": "db"}, {"command": "down"}):
            with self.assertRaises(RuntimeError):
                self.run.command(packet)
        self.run.mode = "consumer"
        with self.assertRaises(RuntimeError):
            self.run.command({"command": "stop"})
        self.run.docker.assert_not_called()

    def test_probe_cannot_skip_broker_outage(self):
        with tempfile.TemporaryDirectory() as directory, patch("lab.subprocess.Popen") as launch:
            self.run.output = Path(directory)
            child = launch.return_value
            child.stdout = io.StringIO('{"report":{"scenario":"all","success":true}}\n')
            child.stdin = io.StringIO()
            child.wait.return_value = 0
            with self.assertRaisesRegex(RuntimeError, "missing broker exercise"):
                self.run.exercise(io.StringIO())

    def test_ci_failure_diagnostic_excludes_raw_logs(self):
        frame = '  File "/verify/recovery.py", line 87, in drain'
        reason = "ValueError: invalid offset or lag"
        lines = [frame, "Docker startup output", "RuntimeError: password unavailable", reason]
        with patch("sys.stderr", new_callable=io.StringIO) as stream:
            lab.diagnose("\n".join(lines))
        self.assertEqual(stream.getvalue().splitlines(), [frame, reason])

    def observation(self, status="running", code=0, start="first", db_start="same", volume="original"):
        name = self.run.project
        db, kafka = "b" * 64, "f" * 64
        self.run.docker.side_effect = [
            db, f"{db} running {db_start} 0 false {name} 0",
            kafka, f"{kafka} {status} {start} {code} false {name} 0 {name}_kraft",
            f"{name}_kraft {volume}", "", ""]

    def test_failed_or_forced_stop(self):
        self.observation()
        self.run.observe("initial")
        for status, code in (("running", 0), ("exited", 137)):
            self.observation(status, code)
            with self.assertRaisesRegex(RuntimeError, "lifecycle"):
                self.run.observe("stop")

    def test_database_or_storage_replaced(self):
        self.observation()
        self.run.observe("initial")
        for changes in ({"db_start": "restarted"}, {"volume": "replacement"}):
            self.observation("exited", **changes)
            with self.assertRaisesRegex(RuntimeError, "replaced"):
                self.run.observe("stop")

    def test_restart_must_be_observed(self):
        self.observation()
        self.run.observe("initial")
        self.observation("exited")
        self.run.observe("stop")
        self.observation()
        with self.assertRaisesRegex(RuntimeError, "restart"):
            self.run.observe("start")

    def test_residual_resource_fails_cleanup(self):
        self.run.owned = True
        self.run.docker.side_effect = ["", "", "", "", "", "", "leftover-volume", ""]
        with self.assertRaisesRegex(RuntimeError, "1 resources"):
            self.run.cleanup()
        self.assertEqual(self.run.remaining, 1)

    def test_cancellation_is_not_an_interrupted_system_call(self):
        # selectors may catch InterruptedError and retry the Docker command.
        for signum in (signal.SIGTERM, signal.SIGINT):
            with self.assertRaises(lab.Cancelled) as caught:
                lab.interrupt(signum, None)
            self.assertNotIsInstance(caught.exception, OSError)

    def test_timeout_and_cleanup_error_saved(self):
        def stalled():
            self.run.owned = True
            lab.interrupt(signal.SIGALRM, None)

        self.run.setup = stalled
        self.run.docker.side_effect = ["", "", subprocess.TimeoutExpired("down", 45), "", "", "", "", ""]
        with tempfile.TemporaryDirectory() as directory, patch.object(lab, "Lab", return_value=self.run), \
                patch.object(signal, "signal"), patch.object(signal, "alarm"), \
                patch.dict("sys.modules", {"recovery_check": Mock()}), patch("builtins.print"):
            with self.assertRaises(SystemExit):
                lab.run("all", "a" * 40, Path(directory), io.StringIO())
            report = json.loads((Path(directory) / "report.json").read_text())
        self.assertIs(report["success"], False)
        self.assertIn("deadline", report["error"])
        self.assertIn("cleanup failed", report["error"])
        self.assertEqual(report["remainingResources"], 0)
