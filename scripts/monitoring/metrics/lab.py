"""Real local Compose rehearsal with a private one-use login and synthetic data."""
import base64
import http.client
import json
import math
import os
import secrets
import sys
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

from bundle import BASE, GRAFANA, GUARD, GF, IMAGES, OPTIONS, PROM, dump, require, verify
from boards import UID, dashboards, gc_change, latency, traffic, ratio
from scrapes import backend, config

PYTHON = "python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f"


def call(*args, timeout=180):
    return subprocess.check_output(args, timeout=timeout, text=True).strip()


def request(port, path, password=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
    headers = {"Content-Type": "application/json"}
    if password:
        headers["Authorization"] = "Basic "+base64.b64encode(("admin:"+password).encode()).decode()
    try:
        conn.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
        r = conn.getresponse()
        data = r.read(4*1024*1024)
        return r.status, json.loads(data) if data.startswith((b"{", b"[")) else {}
    finally:
        conn.close()


def wait(description, fn, timeout=80):
    until = time.monotonic()+timeout
    while time.monotonic() < until:
        try:
            if fn():
                print("PASS", description, flush=True)
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(2)
    raise RuntimeError(description)


def synthetic():
    data = config()
    data["global"].update(scrape_interval="2s", scrape_timeout="1s", evaluation_interval="2s")
    for job in data["scrape_configs"]:
        job["relabel_configs"][-1]["replacement"] = "lab"
    targets = [("central", "central", "central"), ("seoul", "region-001", "001"),
               ("second", "region-001", "001"), ("daejeon", "region-002", "002")]
    static = [dict(targets=["fixture:8000"], labels=dict(namespace=ns, service="rental", pod="rental-"+path,
              region=region, __metrics_path__="/"+path)) for path, ns, region in targets]
    data["scrape_configs"].append(dict(job_name="backend", static_configs=static,
        relabel_configs=[dict(target_label="environment", replacement="lab")],
        metric_relabel_configs=backend()["metric_relabel_configs"]))
    data["scrape_configs"].append(dict(job_name="usage", static_configs=static[:1],
        relabel_configs=[dict(target_label="environment", replacement="lab")],
        metric_relabel_configs=[dict(action="keep", source_labels=["__name__"], regex="(container|kube)_.+")]))
    return data


def compose(root):
    public = root/"config"
    public.mkdir(mode=0o755)
    def put(name, value, private=False):
        f = root/name if private else public/name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(value)
        f.chmod(0o600 if private else 0o644)

    password = secrets.token_hex(32)
    for key, value in [("admin-input", password), ("key", secrets.token_hex(32))]:
        put(key, value, True)
    for f in (BASE/"runtime").iterdir():
        prefix = "boards/" if f.suffix == ".json" else ""
        if f.suffix in (".json", ".yml"):
            put(prefix+f.name, f.read_text())
    put("prometheus.yml", dump(synthetic()))
    put("fixture.py", Path(__file__).with_name("fixture.py").read_text())
    for folder in (public, public/"boards"):
        folder.chmod(0o755)
    common = dict(read_only=True, cap_drop=["ALL"], security_opt=["no-new-privileges:true"])
    services = {
        "fixture": dict(**common, image=PYTHON, user="65534", init=True, command=["python", "-B", "/fixture.py"],
                        volumes=["./config/fixture.py:/fixture.py:ro"]),
        PROM: dict(**common, image=IMAGES[PROM], ports=["127.0.0.1::9090"], command=OPTIONS,
                   volumes=["./config:/etc/prometheus:ro"], tmpfs=["/prometheus:uid=65534,gid=65534,size=256m"]),
        GF: dict(**common, image=IMAGES[GF], ports=["127.0.0.1::3000"], environment=GRAFANA,
                 entrypoint=["/bin/sh", "-ec", GUARD.replace("$", "$$")], command=[],
                 user=f"{os.getuid()}:{os.getgid()}",
                 tmpfs=[f"/var/lib/grafana:uid={os.getuid()},gid={os.getgid()},size=256m", "/tmp:size=32m"],
                 volumes=["./admin-input:/etc/moduta-auth/password:ro", "./key:/etc/moduta-auth/key:ro",
                          "./config/boards:/etc/moduta:ro",
                          "./config/datasource.yml:/etc/grafana/provisioning/datasources/source.yml:ro",
                          "./config/provider.yml:/etc/grafana/provisioning/dashboards/provider.yml:ro"])}
    put("compose.yml", dump(dict(services=services)), True)
    return password


def expand(expr):
    for key in ("environment", "region", "service", "pod", "namespace"):
        expr = expr.replace("$"+key, ".*")
    return expr.replace("$__range", "5m")


def gc_series(rows):
    # Independent oracle for the exposed dimensions, including the legacy Pod.
    minor, major = "end of minor GC", "end of major GC"
    young = ("G1 Young Generation", minor, "G1 Evacuation Pause")
    cases = {
        "central": ("central", [young, (young[0], minor, "G1 Humongous Allocation")]),
        "seoul": ("001", [("", minor, "System.gc()"), ("", major, "System.gc()")]),
        "second": ("001", [young, ("G1 Old Generation", major, "System.gc()")]),
        "daejeon": ("002", [("", "", "")]),
    }
    expected = {}
    for pod, (region, identities) in cases.items():
        for i, identity in enumerate(identities):
            labels = dict(job="backend", instance="fixture:8000", service="rental", environment="lab",
                          region=region, namespace="central" if region == "central" else "region-"+region,
                          pod="rental-"+pod)
            labels.update({k: v for k, v in zip(("gc", "action", "cause"), identity) if v})
            expected[frozenset(labels.items())] = [(10, .12), (2, .08)][i] if len(identities) > 1 else (1, .001)
    actual = {frozenset(row["metric"].items()): float(row["value"][1]) for row in rows}
    require(len(rows) == len(expected) and actual.keys() == expected.keys(), "GC series missing or mislabeled")
    return actual, expected


def check_gc(query, proxy):
    # Use a single evaluation time. All counters for a Pod advance with the same
    # clock, so the 200 counter gives an independent reference even with jitter.
    at = query("vector(time())")[0]["value"][1]
    def increases(name):
        return query(f"increase({name}[5m])", at)
    samples = {r["metric"]["pod"]: float(r["value"][1]) for r in
               query('count_over_time(http_server_requests_seconds_count{status="200"}[1m])', at)}
    ticks = {r["metric"]["pod"]: float(r["value"][1])/9
             for r in increases('http_server_requests_seconds_count{status="200"}')}
    for i, suffix in enumerate(("count", "sum")):
        name = "jvm_gc_pause_seconds_"+suffix
        counts, factors = gc_series(query(f"count_over_time({name}[1m])", at))
        actual, _ = gc_series(increases(name))
        totals = {}
        for key, delta in actual.items():
            labels = dict(key)
            require(counts[key] == samples[labels["pod"]] >= 3, "GC missing samples")
            expected = ticks[labels["pod"]] * factors[key][i]
            require(0 < delta < math.inf and math.isclose(delta, expected), "GC counter "+suffix)
            group = tuple(labels[k] for k in ("namespace", "service", "region"))
            totals[group] = totals.get(group, 0) + delta
        expr = gc_change(suffix)
        rows = query(expr, at)
        require(len(rows) == len(totals) == 3, "GC regions")
        for row in rows:
            group = tuple(row["metric"][k] for k in ("namespace", "service", "region"))
            require(math.isclose(float(row["value"][1]), totals.pop(group)), "GC aggregate "+suffix)
        status, result = proxy(expand(expr))
        data = result.get("results", {}).get("A", {})
        frames = data.get("frames", [])
        require(status == 200 and not data.get("error") and len(frames) == 3 and
                all(0 < frame["data"]["values"][-1][-1] < math.inf for frame in frames), "Grafana GC "+suffix)
        print("PASS GC", suffix, len(actual), "series, 4 Pods, 3 groups, increases and Grafana", flush=True)


def exercise(root, cmd, ui=None):
    password = compose(root)
    require(os.getuid() != 0, "use an unprivileged local user")
    cmd("up", "-d", timeout=360)

    def port(name, n):
        addr, number = cmd("port", name, str(n)).rsplit(":", 1)
        require(addr == "127.0.0.1", "unsafe binding")
        return int(number)

    def ready():
        nonlocal p, g
        p, g = port(PROM, 9090), port(GF, 3000)
        wait("prometheus ready", lambda: request(p, "/-/ready")[0] == 200)
        wait("grafana database", lambda: request(g, "/api/health")[1].get("database") == "ok")
    p = g = None
    ready()
    require(request(g, "/api/user", "wrong")[0] == 401 and request(g, "/api/user")[0] == 401, "auth")
    def graf(path, body=None):
        return request(g, path, password, body)
    def query(expr, at=None):
        params = dict(query=expand(expr))
        if at is not None:
            params["time"] = at
        code, data = request(p, "/api/v1/query?"+urlencode(params))
        require(code == 200 and data["status"] == "success", "PromQL "+expr)
        return data["data"]["result"]
    def value(expr):
        values = query(expr)
        return float(values[0]["value"][1]) if len(values) == 1 else None
    def provisioned():
        if graf("/api/datasources/uid/"+UID)[1].get("url") != "http://prometheus:9090":
            return False
        for text in dashboards().values():
            expected = json.loads(text)
            board = graf("/api/dashboards/uid/"+expected["uid"])[1].get("dashboard", {})
            if board.get("uid") != expected["uid"] or len(board.get("panels", [])) != len(expected["panels"]):
                return False
        return True
    def proxy(expr="up"):
        return graf("/api/ds/query", dict(queries=[dict(refId="A", datasource=dict(uid=UID, type="prometheus"),
                    expr=expr, instant=True, range=False, intervalMs=2000, maxDataPoints=100)],
                    **{"from": "now-5m", "to": "now"}))
    def healthy():
        status, data = proxy()
        a = data.get("results", {}).get("A", {})
        return status == 200 and not a.get("error") and bool(a.get("frames"))
    def gc_ready():
        wait("GC scrape samples", lambda: value(
            'count(count_over_time(http_server_requests_seconds_count{status="200"}[1m]) >= 3)') == 4)
        check_gc(query, proxy)

    wait("datasource and four dashboards", provisioned)
    wait("all targets healthy", lambda: value("sum(up)") == 7)
    wait("Grafana queries Prometheus", healthy)
    require(value('prometheus_tsdb_head_series{job="prometheus"}') is not None, "self metrics")
    require(value('process_start_time_seconds{job="grafana"}') is not None, "Grafana metrics")
    wait("counter growth for every replica", lambda: value('count(increase(http_server_requests_seconds_count{status="200"}[1m]) > 0)') == 4 and
         value("count(rate(container_cpu_usage_seconds_total[1m]))") == 1)
    require({s["metric"]["region"] for s in query(traffic())} == {"central","001","002"}, "scope")
    require(value('count(up{region="001",job="backend"})') == 2, "replicas")
    for expr, expected in [(ratio(traffic(status="5.."), traffic()), .1), (latency(.95), .46),
                           (latency(.99), .492)]:
        rows = query(expr)
        require(len(rows) == 3 and all(abs(float(s["value"][1])-expected) < .001 for s in rows), expr)
    require(value("container_memory_working_set_bytes") == 67108864 and
            value("kube_pod_container_status_restarts_total") == 2 and
            abs(value("irate(container_cpu_usage_seconds_total[5m])") - .25) < .025, "units")
    require(not query('{uri=~".*unapproved.*"}') and not query('{email!=""}') and not query('{traceId!=""}'), "labels")
    require(value('count(jvm_threads_live_threads{action="",cause="",gc=""})') == 4 and
            value('sum(hikaricp_connections_active{pool="HikariPool-1"})') == 12 and
            value('count(jvm_memory_used_bytes{area="heap"})') == 4 and
            value('count(http_server_requests_seconds_bucket{le="+Inf"})') == 4, "non-GC contract")
    gc_ready()
    for doc in dashboards().values():
        for panel in json.loads(doc)["panels"]:
            query(panel["targets"][0]["expr"])
    print("PASS real queries, labels, units, multi-pod, HTTP and histograms", flush=True)
    require(value('sum(http_server_requests_seconds_count{status="404"})') == 0, "true zero")
    if ui:
        ui(g, password)
    cmd("stop", "fixture")
    wait("scrape failure", lambda: value('sum(up{job="backend"})') == 0)
    cmd("start", "fixture")
    wait("scrape recovery", lambda: value('sum(up{job="backend"})') == 4)
    cmd("stop", PROM)
    status, data = proxy()
    require(status in (400, 500, 502, 503) or data.get("results", {}).get("A", {}).get("error"), "upstream outage")
    print("PASS unavailable upstream reported as query failure")
    # Exercise the rejected candidate and explicitly restore the prior file.
    current = root/"config/prometheus.yml"
    saved = current.read_bytes()
    try:
        current.write_text("global: {scrape_interval: invalid}\n")
        failed = cmd("run", "--rm", "--no-deps", "--entrypoint", "/bin/sh", PROM, "-c",
                     "/bin/promtool check config /etc/prometheus/prometheus.yml 2>&1 || echo REJECTED")
        require("REJECTED" in failed and "invalid" in failed.lower(), "invalid candidate accepted")
    finally:
        current.write_bytes(saved)
    require(current.read_bytes() == saved, "rollback drift")
    print("PASS rejected invalid scrape config and restored prior bytes")
    cmd("start", PROM)
    ready()
    wait("restored scrape", lambda: value("sum(up)") == 7)
    wait("restored Grafana queries", healthy)
    cmd("restart", GF)
    ready()
    wait("dashboard recovery", provisioned)
    wait("restored datasource", healthy)
    gc_ready()


def main(ui=None):
    verify()
    require(not os.getenv("DOCKER_HOST") and call("docker", "context", "inspect", "--format",
            "{{.Endpoints.docker.Host}}").startswith("unix://"), "local Docker required")
    project = "metrics-"+secrets.token_hex(10)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    with tempfile.TemporaryDirectory(prefix="metrics-") as tmp:
        root = Path(tmp).resolve()
        def cmd(*args, **kwargs):
            return call("docker", "compose", "--env-file", "/dev/null", "-p", project,
                        "-f", str(root/"compose.yml"), *args, **kwargs)
        try:
            exercise(root, cmd, ui)
        finally:
            if (root/"compose.yml").exists():
                cmd("down", "--volumes", "--timeout", "15")
            for kind in [["ps", "-aq"], ["volume", "ls", "-q"], ["network", "ls", "-q"]]:
                require(not call("docker", *kind, "--filter", "label=com.docker.compose.project="+project), "leak")
            print("PASS project cleanup")


if __name__ == "__main__":
    main()
