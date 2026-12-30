"""Credential-free local Docker rehearsal. All spans are synthetic, including Kafka."""
import argparse
import hashlib
import http.client
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from export_zipkin import fetch

from settings import IMAGE, OPTIONS

VERSION = IMAGE.split("sha256:")[1]
EXPORTER = Path(__file__).with_name("export_zipkin.py")


def verify(value, reason):
    if not value:
        raise RuntimeError(reason)


def docker(*args, timeout=120):
    return subprocess.check_output(["docker", *args], timeout=timeout, text=True).strip()


def ready(container):
    for _ in range(180):
        binding = docker("port", container, "9411/tcp")
        verify(re.fullmatch(r"127\.0\.0\.1:\d+", binding), "not a private binding")
        try:
            with closing(http.client.HTTPConnection(binding, timeout=2)) as conn:
                conn.request("GET", "/health")
                response = conn.getresponse()
                if response.status == 200 and json.loads(response.read())["status"] == "UP":
                    return binding
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(1)
    raise RuntimeError("health timeout")


def samples():
    start = time.time_ns() // 1000 - 5000000
    spans = []

    def trace(names, region):
        tid, parent = secrets.token_hex(16), None
        for i, (service, kind, op) in enumerate(names):
            tags = {"moduta.region": region if service == "rental" else "central"}
            if op == "retry":
                tags["error"] = "true"
            item = dict(traceId=tid, id=secrets.token_hex(8), kind=kind, name=op, tags=tags,
                        localEndpoint={"serviceName": service}, timestamp=start + 1000*i,
                        duration=50000 - i*4000)
            if parent:
                item["parentId"] = parent
            parent = item["id"]
            spans.append(item)
        return tid

    http = trace([("gateway", "SERVER", "post"), ("gateway", "CLIENT", "post"),
                  ("payment", "SERVER", "post"), ("payment", "CLIENT", "post"),
                  ("mileage", "SERVER", "post")], "central")
    kafka = trace([("rental", "PRODUCER", "send"), ("mileage", "CONSUMER", "receive"),
                   ("mileage", "PRODUCER", "retry"), ("mileage", "CONSUMER", "process")], "region-001")
    for region in ("central", "region-002"):
        trace([("rental", "SERVER", "synthetic")], region)
    return spans, http, kafka


def checked_files(out):
    entries = (out / "SHA256SUMS").read_text().splitlines()
    expected = {"metadata.json", "summary.md", "traces.json", "aggregate.md"}
    verify(len(entries) == len(expected), "missing digest")
    names = set()
    for line in entries:
        digest, name = line.split("  ")
        verify(name in expected and not (out / name).is_symlink(), "unknown artifact")
        verify(hashlib.sha256((out / name).read_bytes()).hexdigest() == digest, "bad digest")
        names.add(name)
    verify(names == expected, "missing artifact")
    return json.loads((out / "traces.json").read_text())


def ingest(binding, spans):
    url = "http://" + binding
    with closing(http.client.HTTPConnection(binding, timeout=5)) as conn:
        conn.request("POST", "/api/v2/spans", json.dumps(spans), {"Content-Type": "application/json"})
        verify(conn.getresponse().status == 202, "ingest rejected")
    for _ in range(30):
        if all(fetch(url, "/api/v2/trace/" + t) for t in {s["traceId"] for s in spans}):
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("ingest timeout")


def collect(binding, parent, commit):
    spans, http_id, kafka_id = samples()
    ingest(binding, spans)
    url = "http://" + binding

    def run(*flags, code=0):
        result = subprocess.run([sys.executable, str(EXPORTER), "--url", url, "--out", str(parent),
                                 "--test", "SYN-022", "--sampling", "100", "--commit", commit,
                                 "--version", VERSION, *flags], capture_output=True, text=True, timeout=20)
        verify(result.returncode == code, "export failed " + result.stderr.strip())
        return parent / result.stdout.split()[1] if code != 2 else result.stderr.strip()

    window = ["--start", str(spans[0]["timestamp"] // 1000 - 1000), "--end", str(time.time_ns() // 1000000)]
    whole = run(*window)
    results = checked_files(whole)
    report = (whole / "aggregate.md").read_text()
    verify(all(s[k] not in report for s in spans for k in ("id", "traceId"))
           and "rental | region-001" in report and "rental | region-002" in report, "unsafe aggregate")
    expected = {(s["traceId"], s["id"], s.get("parentId"), s["duration"], s["tags"]["moduta.region"],
                 s["localEndpoint"]["serviceName"], s["kind"]) for s in spans}
    actual = {(s["traceId"], s["spanId"], s["parentId"], s["durationUs"], s["region"], s["service"], s["kind"])
              for group in results for s in group}
    verify(len(results) == 4 and expected == actual, "span fields or scope")
    verify({s["region"] for g in results for s in g if s["service"] == "rental"} ==
           {"central", "region-001", "region-002"}, "rental scope")
    for tid, size in [(http_id, 5), (kafka_id, 4)]:
        group, = checked_files(run("--trace", tid))
        verify(len(group) == size and group[0]["traceId"] == tid, "trace identity")
    by_service = checked_files(run(*window, "--service", "payment"))
    verify(len(by_service) == 1 and by_service[0][0]["traceId"] == http_id, "service query")
    verify(sum(s["error"] for g in results for s in g) == 1 and "오류" in (whole / "summary.md").read_text(),
           "missing error")
    limited = run(*window, "--limit", "1", code=3)
    verify(json.loads((limited / "metadata.json").read_text())["status"] == "limit-reached", "cap")
    verify(run("--trace", secrets.token_hex(16), code=2) == "no-result", "unknown trace")
    print("PASS synthetic HTTP, Kafka, regions, error, direct/service/window/limit/missing, checksums")
    return whole, http_id, kafka_id


def stop(container):
    begin = time.monotonic()
    docker("stop", "--time", "30", container, timeout=40)
    status = json.loads(docker("inspect", "--format", "{{json .State}}", container))
    verify(status["ExitCode"] in (0, 143) and not status["OOMKilled"] and not status["Running"], "unclean stop")
    print("SIGTERM exit", status["ExitCode"], "seconds", round(time.monotonic() - begin, 2))


def check_retention(create):
    # A single trace can consume the entire two-span budget.
    small = create("2")
    try:
        docker("start", small)
        binding = ready(small)
        spans, first, _ = samples()
        ingest(binding, spans[:2])
        path = "/api/v2/trace/" + first
        verify(len(fetch("http://"+binding, path)) == 2, "expected two retained spans")
        ingest(binding, [spans[-1]])
        verify(fetch("http://"+binding, path) == [], "old trace not evicted")
        stop(small)
        print("PASS MEM_MAX_SPANS=2 evicted the oldest two-span trace")
    finally:
        docker("rm", "-f", small)

    bad = create("invalid")
    try:
        docker("start", bad)
        code = docker("wait", bad, timeout=60)
        logs = docker("logs", bad)
        verify(code == "1" and "ZipkinConfiguration$InMemoryConfiguration" in logs
               and 'NumberFormatException: For input string: "invalid"' in logs, "invalid span limit")
        print("PASS rejected invalid MEM_MAX_SPANS")
    finally:
        docker("rm", "-f", bad)


def run_local(commit):
    verify(not os.environ.get("DOCKER_HOST") and
           docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").startswith("unix://"),
           "local Docker required")
    name = "moduta-zipkin-" + secrets.token_hex(8)
    docker("pull", IMAGE, timeout=240)
    network = docker("network", "create", name)

    def create(limit):
        return docker("create", "--network", network, "--name", name + "-" + limit, "--user", "1000:1000",
                      "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=32m",
                      "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
                      "--cpus=.5", "--memory=1g", "-p", "127.0.0.1::9411",
                      "-e", "STORAGE_TYPE=mem", "-e", "MEM_MAX_SPANS="+limit,
                      "-e", "JAVA_OPTS="+OPTIONS+" -XX:+PrintFlagsFinal", IMAGE)

    container = None
    try:
        container = create("10000")
        start = time.monotonic()
        docker("start", container)
        binding = ready(container)
        flags = docker("logs", container)
        for key, mib in (("InitialHeapSize", 128), ("MaxHeapSize", 512)):
            verify(re.search(rf"\b{key}\s+=\s+{mib*1024*1024}\b", flags), "heap drift")
        print("PASS /health, heap 128/512 MiB, startup seconds", round(time.monotonic()-start, 2))
        with tempfile.TemporaryDirectory() as tmp:
            directory, http_id, kafka_id = collect(binding, Path(tmp).resolve(), commit)
            print("snapshot", docker("stats", "--no-stream", "--format", "{{.CPUPerc}} {{.MemUsage}}", container))
            stop(container)
            # Invalid heap settings must fail. Restore the last tested immutable configuration.
            bad = subprocess.run(["docker", "run", "--rm", "--network", "none", "--memory=1g",
                                  "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                                  "-e", "JAVA_OPTS=-Xms512m -Xmx128m", IMAGE],
                                 capture_output=True, text=True, timeout=30)
            verify(bad.returncode == 1 and "heap" in (bad.stdout+bad.stderr).lower(), "expected JVM failure")
            print("PASS rejected invalid heap")
            check_retention(create)
            docker("start", container)
            binding = ready(container)
            for tid in [http_id, kafka_id]:
                verify(fetch("http://"+binding, "/api/v2/trace/"+tid) == [], "expected volatile traces")
            verify(len(checked_files(directory)) == 4, "lost local evidence")
            spans, first, _ = samples()
            ingest(binding, spans[:5])
            verify(len(fetch("http://"+binding, "/api/v2/trace/"+first)) == 5, "limit not restored")
            print("PASS restored MEM_MAX_SPANS=10000 with five-span trace")
            stop(container)
            print("PASS restart, volatile trace loss and retained evidence")
    finally:
        try:
            if container:
                docker("rm", "-f", container)
        finally:
            docker("network", "rm", network)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    verify(re.fullmatch("[a-f0-9]{40}", args.commit), "expected source SHA")
    run_local(args.commit)
