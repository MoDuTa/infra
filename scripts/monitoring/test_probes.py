"""Run the exact stdin probe without a cluster or a collector."""
import contextlib
import io
import json
import os
import socket
import unittest
from unittest.mock import patch

import network_check as net


class Probe(unittest.TestCase):
    def exercise(self, body=b'{"status":"UP"}', status=200, length=None,
                 dns=None, tcp=TimeoutError, synthetic=False, post=202, failure=None):
        with patch.dict(os.environ, CHECK_REGION="region-001", CHECK_MODE="allowed"), \
                patch("socket.gethostbyname", side_effect=dns, return_value="127.0.0.1"), \
                patch("socket.create_connection", side_effect=tcp), patch("time.sleep"), \
                patch("http.client.HTTPConnection") as client, contextlib.redirect_stdout(io.StringIO()):
            conn = client.return_value
            response = conn.getresponse.return_value
            calls = []
            sent = None

            def request(method, path, data, headers):
                nonlocal sent
                if failure:
                    raise failure
                calls.append((method, path))
                response.status = status
                response.getheader.return_value = length
                if method == "POST":
                    sent = json.loads(data)
                    response.status = post
                    response.read.return_value = b""
                elif path == "/health":
                    response.read.return_value = body
                else:
                    self.assertEqual(path, "/api/v2/trace/" + sent[0]["traceId"])
                    response.read.return_value = json.dumps(sent).encode()

            conn.request.side_effect = request
            code = net.synthetic_program() if synthetic else net.PROGRAM
            exec(code, {})
            return calls

    def test_health_only_default(self):
        with patch("secrets.token_hex", side_effect=AssertionError("unexpected span")):
            self.assertEqual(self.exercise(), [("GET", "/health")])
        self.assertNotIn("/api/v2/", net.PROGRAM)
        self.assertNotIn("POST", net.PROGRAM)

    def test_bad_health_body(self):
        for raw in (b'', b'{', b'{}', b'[]', b'{"status":"DOWN"}', b'{"status":"up"}',
                    b'{"status":"DOWN","status":"UP"}', b'{"status":"UP","x":NaN}'):
            with self.subTest(raw), self.assertRaises(SystemExit):
                self.exercise(body=raw)

    def test_redirect_and_http_errors(self):
        for status in (301, 307, 404, 503):
            with self.subTest(status), self.assertRaises(SystemExit):
                self.exercise(status=status)

    def test_body_limits(self):
        for length in ("123", "x", "-1", "65537"):
            with self.subTest(length), self.assertRaises(SystemExit):
                self.exercise(length=length)
        with self.assertRaises(SystemExit):
            self.exercise(body=b'{"status":"UP"}' + b' '*65536)

    def test_dns_failure(self):
        with self.assertRaises(SystemExit):
            self.exercise(dns=socket.gaierror)

    def test_positive_control_requires_tcp(self):
        for failure in (TimeoutError, ConnectionRefusedError):
            with self.subTest(failure), self.assertRaises(SystemExit):
                self.exercise(failure=failure)

    def test_control_port_open(self):
        with self.assertRaisesRegex(SystemExit, "unexpected TCP"):
            self.exercise(tcp=None)

    def test_synthetic_requires_accepted(self):
        self.assertEqual([m for m, _ in self.exercise(synthetic=True)], ["GET", "POST", "GET"])
        with self.assertRaises(SystemExit):
            self.exercise(synthetic=True, post=200)

    def test_cleanup_is_run_scoped(self):
        run = "ab0123456789"
        items = list(net.fixtures("region-001", run))
        self.assertEqual(net.cleanup_targets("region-001", run),
                         [(d["kind"], d["metadata"]["namespace"], d["metadata"]["name"])
                          for d in reversed(items)])
        self.assertTrue(all(run in d["metadata"]["name"] for d in items))
        self.assertNotEqual(items, list(net.fixtures("region-001", "ab0123456788")))
