"""Exercise the same argument parser and output boundary used by operators."""

import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cli
from catalog import ROOT, ROUTES
from policy import encode, fingerprint, read


class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = TemporaryDirectory()
        cls.root = Path(cls.folder.name).resolve()
        cls.a, cls.b = cls.root / "A", cls.root / "B"
        cls.change = cls.root / "deploy"
        cls.cmd(0, "example", "--out", cls.a)
        cls.cmd(0, "prepare", "--lab", cls.a, "--input", cls.a / "request.json", "--out", cls.change)
        cls.cmd(0, "simulate", "--lab", cls.a, "--input", cls.change, "--failure", "--out", cls.b)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    @staticmethod
    def cmd(expected, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["cli.py", *map(str, args)]), redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli.main()
        if code != expected:
            raise AssertionError((args[0], code, stderr.getvalue()))
        return stdout.getvalue()

    def test_rollback_and_verify(self):
        back = self.root / "restore"
        recovered = self.root / "C"
        self.cmd(3, "judge", "--lab", self.b, "--input", self.b / "observation.json", "--out", back)
        self.cmd(0, "recheck", "--lab", self.b, "--input", back)
        self.cmd(0, "simulate", "--lab", self.b, "--input", back, "--out", recovered)
        self.assertIn("verified", self.cmd(0, "verify", "--lab", recovered,
                                           "--input", recovered / "observation.json"))
        self.cmd(2, "recover", "--lab", recovered, "--input", recovered / "observation.json")

    def test_preview_only(self):
        dest = self.root / "registration"
        self.cmd(0, "register", "--lab", self.a, "--unit", "seoul/rental-regional", "--enable", "--out", dest)
        self.assertTrue((dest / "SIMULATION").exists())
        self.assertFalse(list(dest.glob("*.yaml")))
        self.assertTrue((dest / "02-application.yaml.preview").is_file())

    def test_platform_preview(self):
        dest = self.root / "platform"
        self.cmd(0, "platform", "--lab", self.a, "--out", dest)
        self.assertEqual([f.name for f in dest.iterdir()], ["namespace-install.yaml.preview"])

    def test_no_credential_fallback(self):
        with patch.object(cli, "AUTHORITY", self.root / "missing"):
            self.cmd(2, "prepare", "--input", self.a / "request.json")

    def test_checkout_denied(self):
        with self.assertRaises(ValueError):
            cli.outside(ROOT / "output", True)
        checkout = self.root / "checkout"
        (checkout / ".git").mkdir(parents=True)
        with self.assertRaises(ValueError):
            cli.outside(checkout / "out", True)

    def test_no_overwrite(self):
        before = (self.change / "change.patch").read_bytes()
        self.cmd(2, "prepare", "--lab", self.a, "--input", self.a / "request.json", "--out", self.change)
        self.assertEqual((self.change / "change.patch").read_bytes(), before)

    def test_no_marker_or_symlink(self):
        self.cmd(2, "recheck", "--lab", self.root, "--input", self.change)
        link = self.root / "linked"
        link.symlink_to(self.a)
        self.cmd(2, "recheck", "--lab", link, "--input", self.change)

    def test_expired_approval_at_recheck(self):
        lab = self.root / "expired"
        self.cmd(0, "example", "--out", lab)
        grant = lab / "authority.json"
        grant.write_text(encode(dict(read(grant), expires=1)))
        self.cmd(2, "recheck", "--lab", lab, "--input", self.change)

    def exercise_rollout(self, key, uid):
        with TemporaryDirectory(dir=self.root) as temp:
            folder = Path(temp)
            start, change = folder / "start", folder / "deploy"
            self.cmd(0, "example", "--key", key, "--out", start)
            self.cmd(0, "prepare", "--lab", start, "--input", start / "request.json", "--out", change)
            success, stalled = folder / "healthy", folder / "deadline"
            for dest, flags in ((success, []), (stalled, ["--stall"])):
                self.cmd(0, "simulate", "--lab", start, "--input", change, "--out", dest, *flags)
            back = folder / "restore"
            passed = self.cmd(0, "judge", "--lab", success, "--input", success / "observation.json", "--out", back)
            self.assertIn("verified", passed)
            self.assertFalse(back.exists())
            report = stalled / "observation.json"
            self.cmd(3, "judge", "--lab", stalled, "--input", report, "--out", back)
            self.assertEqual(read(back / "summary.json")["units"], [uid])
            self.cmd(0, "recheck", "--lab", stalled, "--input", back)

            # Issue a complete simulation fingerprint for a still-running rollout.
            pending = folder / "pending"
            data = read(report)
            data["units"][uid]["terminal"] = False
            grant = stalled / "authority.json"
            auth = read(grant)
            self.assertEqual(auth["environment"], "simulation")
            auth["observations"][data["infra"]] = fingerprint(data)
            report.write_text(encode(data))
            grant.write_text(encode(auth))
            for command in ("judge", "recover"):
                self.cmd(2, command, "--lab", stalled, "--input", report, "--out", pending)
                self.assertFalse(pending.exists())

    def test_rental_deadline_and_progress(self):
        self.exercise_rollout("image:seoul/rental-regional", "seoul/rental-regional")

    def test_gateway_deadline_and_progress(self):
        self.exercise_rollout("route:001", "central/gateway")

    def test_history_failure_and_regional_recovery(self):
        a, change, failed = self.root / "regional", self.root / "switch", self.root / "partial"
        back, fixed = self.root / "revert", self.root / "restored"
        self.cmd(0, "example", "--key", "route:002", "--out", a)
        self.cmd(0, "prepare", "--lab", a, "--input", a / "request.json", "--out", change)
        self.cmd(0, "simulate", "--lab", a, "--input", change, "--failure", "--out", failed)
        self.cmd(3, "judge", "--lab", failed, "--input", failed / "observation.json", "--out", back)
        self.assertEqual(read(back / "summary.json")["files"], [ROUTES])
        self.cmd(0, "recheck", "--lab", failed, "--input", back)
        self.cmd(0, "simulate", "--lab", failed, "--input", back, "--out", fixed)
        self.cmd(0, "verify", "--lab", fixed, "--input", fixed / "observation.json")
        self.assertEqual((a / "main" / ROUTES).read_bytes(), (fixed / "main" / ROUTES).read_bytes())
