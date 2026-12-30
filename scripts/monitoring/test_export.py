"""No external services or user data. Exercise the wire parser on loopback."""
import contextlib
import http.server
import io
import json
import os
import network_check
import sys
import tempfile
import threading
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import export_zipkin as ex
from smoke import checked_files, samples


@contextlib.contextmanager
def response(data, status=200, content_type="application/json", delay=0, size=None):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            time.sleep(delay)
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data) if size is None else size))
                self.send_header("Location", "http://example.invalid/")
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.handle_request, daemon=True)
        server.timeout = 2
        worker.start()
        try:
            yield "http://127.0.0.1:" + str(server.server_port)
        finally:
            worker.join(timeout=3)


class Export(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        items, self.trace, self.kafka = samples()
        self.row = items[:5]
        self.one = items[-1]
        self.path, self.params = ex.query(trace=self.trace)
        self.args = Namespace(url="http://127.0.0.1:9411", trace=self.trace, sampling=100, limit=10,
                              commit="a"*40, version="b"*64, service=None, start=None, end=None,
                              out=str(self.root), test="SYN-022")

    def run_export(self, data):
        with patch.object(ex, "fetch", return_value=data):
            return ex.export(self.args)

    def reject(self, data, reason):
        with self.assertRaisesRegex(ex.Refuse, reason):
            self.run_export(data)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_query_filters(self):
        self.assertEqual(self.path, "/api/v2/trace/"+self.trace)
        path, _ = ex.query(start=1000, end=3000, limit=7, service="payment")
        self.assertEqual(path, "/api/v2/traces?endTs=3000&lookback=2000&limit=7&serviceName=payment")

    def test_bad_ids(self):
        for bad in ("A"*16, "a"*17, "a"*33, "0"*16, "../spans", "a"*16+"?pass", "", "nothex"*4):
            with self.subTest(length=len(bad)), self.assertRaises(ex.Refuse):
                ex.query(trace=bad)

    def test_invalid_bounds(self):
        for args in [dict(trace=self.trace, start=1), dict(start=1, end=86400002),
                     dict(start=5, end=1), dict(start=True, end=100), dict(end=5),
                     dict(start=1, end=2, service="arbitrary"), dict(limit=101), dict(limit=0)]:
            with self.subTest(args), self.assertRaises(ex.Refuse):
                ex.query(**args)

    def test_only_loopback(self):
        with patch("http.client.HTTPConnection") as conn:
            for url in ("http://localhost:9411", "http://127.0.0.1:0", "http://127.0.0.1:65536",
                        "https://127.0.0.1:80", "http://127.0.0.1:80@other", "http://[::1]:9411",
                        "http://127.0.0.1:9411/", "http://127.0.0.1:80?foo", "http://127.1:80"):
                with self.subTest(url), self.assertRaisesRegex(ex.Refuse, "loopback"):
                    ex.fetch(url, self.path)
            conn.assert_not_called()

    def test_redirect(self):
        with response(b"[]", 302) as url, self.assertRaisesRegex(ex.Refuse, "redirect"):
            ex.fetch(url, self.path)

    def test_no_result(self):
        with response(b"", 404) as url:
            self.reject(ex.fetch(url, self.path), "^no-result")
        self.args.sampling = 10
        self.reject([], "sampled-no-result")

    def test_server_failure(self):
        with response(b"[]", 503) as url, self.assertRaisesRegex(ex.Refuse, "http-error"):
            ex.fetch(url, self.path)
        with response(b"[]", 404) as url, self.assertRaisesRegex(ex.Refuse, "http-error"):
            ex.fetch(url, "/api/v2/traces?limit=1")

    def test_size(self):
        with response(b"[]", size=ex.MAX_BYTES+1) as url, self.assertRaisesRegex(ex.Refuse, "too-large"):
            ex.fetch(url, self.path)

    def test_truncation(self):
        with response(b"[]", size=9) as url, self.assertRaisesRegex(ex.Refuse, "truncated"):
            ex.fetch(url, self.path)

    def test_timeout(self):
        with patch.object(ex, "TIMEOUT", .03), response(b"[]", delay=.15) as url:
            with self.assertRaisesRegex(ex.Refuse, "timeout"):
                ex.fetch(url, self.path)

    def test_refused(self):
        # A bound, non-listening port can time out on macOS.
        with patch("socket.create_connection", side_effect=ConnectionRefusedError):
            with self.assertRaisesRegex(ex.Refuse, "connection"):
                ex.fetch("http://127.0.0.1:9411", self.path)

    def test_invalid_json(self):
        for raw in (b"not-json", b'[{"x":1,"x":2}]', b"[NaN]", b"\xff"):
            with response(raw) as url, self.assertRaisesRegex(ex.Refuse, "invalid-json"):
                ex.fetch(url, self.path)
        with response(b"[]", content_type="text/html") as url, self.assertRaises(ex.Refuse):
            ex.fetch(url, self.path)

    def test_missing_or_malformed(self):
        for data in ([{}], {}, [None], [dict(self.row[0], timestamp=True)], [dict(self.row[0], duration=-1)],
                     [dict(self.row[0], tags=[])], [dict(self.row[0], name=[])], [dict(self.row[0], id="0"*16)]):
            self.reject(data, "invalid|missing|unsafe")

    def test_tree(self):
        _, out = self.run_export(self.row)
        trace, = checked_files(out)
        self.assertEqual(trace[2]["parentService"], "gateway")
        self.assertEqual(trace[2]["service"], "payment")
        self.assertEqual(trace[2]["durationUs"], 42000)

    def test_wrong_or_mixed_id(self):
        self.reject([self.one], "wrong-trace")
        self.reject([*self.row, self.one], "mixed-traces")

    def test_duplicates(self):
        self.reject(self.row*2, "duplicate-span")

    def test_broken_tree(self):
        self.reject(self.row[1:], "incomplete-root")
        self.reject([self.row[0], self.row[2]], "incomplete-parent")
        self.row[1]["parentId"] = self.row[-1]["id"]
        self.reject(self.row, "incomplete-parent")

    def test_shared_server(self):
        client = dict(self.row[0], kind="CLIENT")
        server = dict(client, kind="SERVER", shared=True, localEndpoint=dict(serviceName="account"))
        self.reject([server], "incomplete-shared")
        _, out = self.run_export([client, server])
        self.assertEqual(checked_files(out)[0][1]["parentService"], "gateway")

    def test_region_requires_evidence(self):
        self.one.pop("tags")
        self.assertEqual(ex.sanitize(self.one)["region"], "unknown")

    def test_conflicting_scope(self):
        for service, tag in [("synthetic-region-001", "region-002"), ("gateway", "region-001"),
                             ("station", "central"), ("rental", "region-003"), ("rental", "region-01")]:
            with self.subTest(service, tag=tag), self.assertRaises(ex.Refuse):
                ex.sanitize(dict(self.one, localEndpoint=dict(serviceName=service), tags={"moduta.region": tag}))

    def test_share_has_only_aggregate_columns(self):
        _, out = self.run_export(self.row)
        report = (out / "aggregate.md").read_text()
        for value in [self.trace, self.args.test, self.args.commit, self.args.version,
                      "traceId", "spanId", "parentId", *[s["id"] for s in self.row]]:
            self.assertNotIn(value, report)
        self.assertIn("gateway | central | 2 | 96000 | 0", report)
        self.assertIn("100%", report)
        self.assertIn("unknown", report)

    def test_expansion_requires_approval_for_synthetic_and_rental(self):
        name = "synthetic-region-003"
        tags = {"moduta.region": "region-003"}
        span = dict(self.one, tags=tags)
        with self.assertRaises(ex.Refuse):
            ex.query(start=1, end=2, service=name)
        with patch.dict(ex.NAMESPACES, {"region-003": "example"}):
            self.assertEqual(ex.query(start=1, end=2, service=name)[1]["serviceName"], name)
            self.assertEqual(ex.sanitize(dict(span, localEndpoint=dict(serviceName=name)))["region"], "region-003")
            groups = [[ex.sanitize(dict(span, tags={"moduta.region": ns}))] for ns in ex.NAMESPACES]
            report = ex.aggregate(groups, dict(test="INT-123", samplingPercent=10, status="sampled", missing="possible"))
            for ns in ("central", "region-001", "region-002", "region-003"):
                self.assertEqual(report.count("rental | " + ns + " | 1 |"), 1)

    def test_reject_nested_raw_information(self):
        raw = {"requestId": "private", "error": {"detail": "private"}}
        for extra in (dict(tags={"error": raw}), dict(localEndpoint={"serviceName": "gateway", "extra": raw}),
                      dict(annotations=[raw]), dict(tags={"eventId": "private"})):
            self.reject([dict(self.row[0], **extra)], "unsafe")

    def test_ip_and_error_not_in_review_copy(self):
        row = dict(self.row[0], localEndpoint={"serviceName": "gateway", "ipv4": "192.0.2.19", "port": 8080},
                   tags={"http.status_code": "500", "moduta.region": "central"})
        _, out = self.run_export([row])
        share = (out / "aggregate.md").read_text()
        self.assertIn("gateway | central | 1 | 50000 | 1", share)
        for field in ("192.0.2.19", "8080", "http.status_code", "moduta.region"):
            self.assertNotIn(field, share)
        (out / "aggregate.md").write_text("changed")
        with self.assertRaises(RuntimeError):
            checked_files(out)

    def test_missing_leaf_detected_by_independent_count(self):
        self.args.expected_spans = 0
        self.reject(self.row, "invalid-expected")
        self.args.expected_spans = 5
        status, out = self.run_export(self.row[:-1])
        self.assertEqual(status, "count-mismatch")
        self.assertIn("detected", (out / "aggregate.md").read_text())
        self.assertEqual(self.run_export(self.row)[0], "observed")

    def test_read_only_output(self):
        os.chmod(self.root, 0o500)
        try:
            with self.assertRaisesRegex(ex.Refuse, "unsafe-directory"):
                self.run_export(self.row)
        finally:
            os.chmod(self.root, 0o700)

    def test_limit_is_not_complete(self):
        t = self.row[0]["timestamp"] // 1000
        self.args.trace, self.args.limit, self.args.start, self.args.end = None, 1, t-5, t+25
        self.reject([self.row, [self.one]], "over-limit")
        status, out = self.run_export([self.row])
        self.assertEqual(status, "limit-reached")
        meta = json.loads((out/"metadata.json").read_text())
        self.assertTrue(meta["queryLimitReached"])
        self.assertEqual(meta["populationComplete"], "unverified")

    def test_wrong_service_or_time(self):
        for service, start in [("account", self.row[0]["timestamp"] // 1000), ("gateway", 10)]:
            _, params = ex.query(start=start, end=start+1000, service=service)
            with self.assertRaisesRegex(ex.Refuse, "wrong-window"):
                ex.normalize([self.row], params, 100)

    def test_privacy(self):
        for tag in ("Authorization", "Cookie", "Set-Cookie", "access_token", "refresh_token",
                    "X-Internal-Token", "password", "apiKey", "loginId", "name", "phone", "email",
                    "http.url", "http.query", "db.statement", "error", "exception.message", "moduta.region"):
            self.reject([dict(self.row[0], tags={tag: "sample@example.invalid"})], "unsafe-tag")
        for extra in [dict(annotations=[{"value": "sensitive"}]), dict(name="GET /?name=sample"),
                      dict(localEndpoint=dict(serviceName="sample@example.invalid")),
                      dict(remoteEndpoint=dict(ipv6="::1%private"))]:
            self.reject([dict(self.row[0], **extra)], "unsafe|invalid")

    def test_no_raw_error(self):
        secret = "PRIVATE-TEST-MESSAGE"
        self.row[0]["tags"]["error"] = secret
        with response(json.dumps(self.row).encode()) as url:
            cli = ["export", "--trace", self.trace, "--url", url, "--test", "INT-001", "--sampling", "100",
                   "--commit", "a"*40, "--version", "b"*40, "--out", str(self.root)]
            with patch.object(sys, "argv", cli), contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(ex.main(), 2)
                self.assertEqual(errors.getvalue(), "unsafe-tag\n")
        self.assertFalse(list(self.root.iterdir()))

    def test_private_checksums_no_overwrite(self):
        first, second = [self.run_export(self.row)[1] for _ in range(2)]
        self.assertNotEqual(first, second)
        self.assertEqual(checked_files(first), checked_files(second))
        for entry in [first, *first.iterdir()]:
            self.assertEqual(entry.stat().st_mode & 0o077, 0)
        (first / "summary.md").write_text("changed")
        with self.assertRaises(RuntimeError):
            checked_files(first)

    def test_refuse_repository_and_symlinks(self):
        (self.root/".git").touch()
        with self.assertRaisesRegex(ex.Refuse, "repository-output"):
            self.run_export(self.row)
        (self.root/".git").unlink()
        alias = self.root/"link"
        alias.symlink_to(self.root)
        self.args.out = str(alias)
        with self.assertRaisesRegex(ex.Refuse, "unsafe-directory"):
            self.run_export(self.row)
        self.args.out = str(self.root)
        os.chmod(self.root, 0o755)
        with self.assertRaisesRegex(ex.Refuse, "unsafe-directory"):
            self.run_export(self.row)

    def test_storage_failure(self):
        with patch("os.fsync", side_effect=OSError), self.assertRaises(OSError):
            self.run_export(self.row)
        self.assertFalse(list(self.root.glob("*/SHA256SUMS")))

    def test_cannot_inject_metadata(self):
        for field, value in [("test", "../out"), ("version", "latest"), ("commit", "main"), ("sampling", 0)]:
            with patch.object(self.args, field, value):
                self.reject(self.row, "invalid")

    def test_sampling(self):
        self.args.sampling = 5
        status, out = self.run_export(self.row)
        self.assertEqual(status, "sampled")
        self.assertIn("5%", (out/"summary.md").read_text())


class NetworkProbe(unittest.TestCase):
    def probe(self, region, mode, unavailable=True, mismatch=False):
        with patch.dict(os.environ, CHECK_REGION=region, CHECK_MODE=mode), \
                patch("socket.gethostbyname", return_value="127.0.0.1"), \
                patch("socket.create_connection") as tcp, patch("time.sleep"), \
                patch("http.client.HTTPConnection") as client, contextlib.redirect_stdout(io.StringIO()):
            tcp.side_effect = [TimeoutError, TimeoutError if unavailable else contextlib.nullcontext()]
            conn = client.return_value
            reply = conn.getresponse.return_value
            reply.getheader.return_value = None
            spans = []

            def handle(method, path, body, headers):
                reply.status = 200
                if path == "/health":
                    reply.read.return_value = b'{"status":"UP"}'
                elif method == "POST":
                    self.assertEqual(path, "/api/v2/spans")
                    spans.extend(json.loads(body))
                    self.assertEqual(spans[0]["localEndpoint"]["serviceName"], "synthetic-" + region)
                    reply.status = 202
                    reply.read.return_value = b""
                else:
                    self.assertEqual(path, "/api/v2/trace/" + spans[0]["traceId"])
                    reply.read.return_value = b"[]" if mismatch else json.dumps(spans).encode()

            conn.request.side_effect = handle
            exec(network_check.synthetic_program(), {})
            self.assertEqual(conn.request.call_count, 3)

    def test_allowed_roundtrip(self):
        for namespace in network_check.NAMESPACES:
            self.probe(namespace, "allowed")

    def test_blocked(self):
        for namespace in network_check.NAMESPACES:
            with self.assertRaises(SystemExit) as stop:
                self.probe(namespace, "denied")
            self.assertEqual(stop.exception.code, 0)

    def test_unexpected_connection(self):
        with self.assertRaisesRegex(SystemExit, "unexpected TCP"):
            self.probe("central", "denied", unavailable=False)

    def test_missing_trace(self):
        with self.assertRaisesRegex(SystemExit, "mismatch"):
            self.probe("region-001", "allowed", mismatch=True)
