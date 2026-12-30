"""Use the same pinned promtool for core and candidate. No live API requests."""
import os
import subprocess
import tempfile
from pathlib import Path

from bundle import BASE, IMAGES, PROM, dump, require
from scrapes import config, zipkin_review
from boards import cpu, ratio, traffic, latency, gc_change
from lab import expand


def checks():
    rows = []
    def series(name, labels, values):
        rows.append(dict(series=name+"{"+labels+"}", values=values))

    series("up", 'environment="lab",job="example"', "1 1 0 0 0 0")
    series("container_cpu_usage_seconds_total", 'container="rental"', "0+15x5")
    series("counter_total", 'pod="new"', "0 60 120 0 60 120")
    for pod, step in [("replica1", 60), ("replica2", 120)]:
        for bound, k in [("0.1", .5), ("0.5", 1), ("+Inf", 1)]:
            series("http_server_requests_seconds_bucket", f'pod="{pod}",le="{bound}"', f"0+{int(k*step)}x5")
        series("http_server_requests_seconds_count", f'pod="{pod}",status="200"', f"0+{step}x5")
    tests = []
    def expect(expr, value=None, labels="{}"):
        tests.append(dict(expr=expand(expr), eval_time="5m",
                          exp_samples=[] if value is None else [dict(labels=labels, value=value)]))
    expect('moduta:scrape_failed:count', 1, 'moduta:scrape_failed:count{environment="lab",job="example"}')
    expect("moduta:scrape_seen:count", 1, 'moduta:scrape_seen:count{environment="lab",job="example"}')
    expect("sum(up)", 0)
    expect("sum(up{job=\"missing\"})")
    expect(ratio("vector(0)", "vector(0)"))
    expect(ratio("vector(0)", "vector(1)"), 0)
    expect(ratio(traffic(status="5.."), traffic()))
    expect("sum(resets(counter_total[5m]))", 1)
    expect("sum(increase(counter_total[5m]))", 225)
    expect(cpu("region"), .25)
    expect(traffic(), 3)
    expect(traffic(total=True), 900)
    for q, sec in [(.50, .1), (.95, .46), (.99, .492)]:
        expect(latency(q), sec)
    # At 5m the range is (0m, 5m]. The first series resets independently.
    # Seoul has two distinct causes in one Pod and the same cause in another.
    # Exact binary fractions keep reset and extrapolation assertions deterministic.
    for suffix, scale in (("count", 1), ("sum", 1/64)):
        name = "jvm_gc_pause_seconds_"+suffix
        def sample(region, pod, cause, values):
            ns = "central" if region == "central" else "region-"+region
            group = f'namespace="{ns}",service="rental",region="{region}"'
            series(name, group+f',pod="{pod}",action="end of minor GC",cause="{cause}"',
                   " ".join(str(v*scale) if isinstance(v, int) else v for v in values))
            return "{"+group+"}"
        cause = "G1 Evacuation Pause"
        seoul = sample("001", "s1", cause, [20, 22, 24, 2, 4, 6])
        sample("001", "s1", "G1 Humongous Allocation", [4, 8, 12, 16, 20, 24])
        sample("001", "s2", cause, [3, 6, 9, 12, 15, 18])
        central = sample("central", "c1", cause, [1, 2, 3, 4, 5, 6])
        daejeon = sample("002", "d1", cause, [0]*6)
        expr = gc_change(suffix)
        def select(region):
            return expr.replace("$region", region)
        expect(select("001"), 45*scale, seoul)
        expect(expr.replace("$pod", "s1"), 30*scale, seoul)
        expect(select("central"), 5*scale, central)
        expect(expr.replace("$pod", "d1"), 0, daejeon)
        expect(expr.replace("$pod", "missing"))
        for pod, invalid in [("bad1", "NaN"), ("bad2", "+Inf")]:
            sample("002", pod, cause, [1, 2, 3, 4, 5, invalid])
            expect(expr.replace("$pod", pod))
        expect(select("002"))  # Do not present the valid Pod alone as the regional total.
    return dict(rule_files=["rules.yml"], evaluation_interval="1m", fuzzy_compare=True,
                tests=[dict(interval="1m", input_series=rows, promql_expr_test=tests)])


def main():
    require(not os.getenv("DOCKER_HOST") and subprocess.check_output(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True
        ).startswith("unix://"), "local Docker required")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp).resolve()/"check"
        path.mkdir()
        for name in ("prometheus.yml", "rules.yml"):
            (path/name).write_bytes((BASE/"runtime"/name).read_bytes())
        candidate = config({"mock": "10.0.0.1"})
        (path/"candidate.yml").write_text(dump(candidate))
        candidate["scrape_configs"].append(zipkin_review())
        (path/"zipkin-review.yml").write_text(dump(candidate))
        suite = checks()
        (path/"test.yml").write_text(dump(suite))
        path.chmod(0o755)
        for f in path.iterdir():
            f.chmod(0o644)
        for args in (["check", "config", "prometheus.yml"], ["check", "config", "--syntax-only", "candidate.yml"],
                     ["check", "config", "--syntax-only", "zipkin-review.yml"],
                     ["check", "rules", "rules.yml"], ["test", "rules", "test.yml"]):
            subprocess.run(["docker", "run", "--rm", "--network", "none", "--cap-drop", "ALL",
                            "-v", str(path)+":/etc/prometheus:ro", "-w", "/etc/prometheus",
                            "--entrypoint", "/bin/promtool", IMAGES[PROM], *args], check=True, timeout=240)
    print("PASS promtool", len(suite["tests"][0]["promql_expr_test"]), "expectations including GC")


if __name__ == "__main__":
    main()
