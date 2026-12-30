"""Synthetic isolated metrics target. No host publishing or real business input."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit
import time

BEGIN = time.monotonic()


class Metrics(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        part = urlsplit(self.path).path.strip("/")
        weight = {"central": 1, "seoul": 2, "daejeon": 1, "second": 1}.get(part, 1)
        n = int(time.monotonic() - BEGIN + 1) * weight
        lines = []
        for code, factor in [("200", 9), ("404", 0), ("500", 1)]:
            lines.append(f'http_server_requests_seconds_count{{status="{code}",method="GET",uri="/api/rentals"}} {factor*n}')
        for le, factor in [("0.1", 5), ("0.5", 10), ("+Inf", 10)]:
            lines.append(f'http_server_requests_seconds_bucket{{le="{le}"}} {factor*n}')
        lines.extend(['jvm_memory_used_bytes{area="heap"} 134217728',
                      'http_server_requests_seconds_count{uri="/unapproved/12345",status="404"} 3',
                      'jvm_threads_live_threads{traceId="synthetic",email="fixture.invalid"} 9',
                      'container_memory_working_set_bytes{container="rental"} 67108864',
                      f'container_cpu_usage_seconds_total{{container="rental"}} {(time.monotonic()-BEGIN)/4}',
                      'kube_pod_container_status_restarts_total{container="rental"} 2',
                      'kube_pod_status_ready{condition="true"} 1'])
        lines.extend(['jvm_memory_used_bytes{area="nonheap"} 33554432',
                      f'jvm_gc_pause_seconds_count {n}',
                      f'jvm_gc_pause_seconds_sum {n/1000}',
                      'hikaricp_connections_active{pool="HikariPool-1"} 3',
                      'hikaricp_connections_pending{pool="HikariPool-1"} 0',
                      'process_start_time_seconds 1700000000'])
        data = ("\n".join(lines)+"\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


HTTPServer(("0.0.0.0", 8000), Metrics).serve_forever()
