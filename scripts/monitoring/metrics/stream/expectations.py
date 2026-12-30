"""Offline rule evaluation at real proposal intervals, including platform fault injection."""
from pathlib import Path
import subprocess
import tempfile
from bundle import IMAGES, PROM, dump
from stream.exercise import EXPECTED, INVENTORY
from stream.policy import AM, rules, prometheus
from stream.routing import routing
from stream.collector import routes


def suite():
    inputs, checks = [], []

    def series(name, labels, values):
        inputs.append(dict(series=name+"{"+labels+"}", values=values))

    def expect(expr, value=None, at="20m"):
        checks.append(dict(expr=expr, eval_time=at, exp_samples=[] if value is None else [
            dict(labels="{}", value=value)]))

    def alarm(name, n=1, at="20m"):
        expect('count(ALERTS{alertname="'+name+'",alertstate="firing"})', n, at)

    scope = 'environment="demo",namespace="region-001",service="rental",region="001"'
    steady = "1+0x21"
    for pod in ("a", "b"):
        series("moduta_outbox_pending", scope+f',pod="{pod}"', "10+0x21")
    series("moduta_outbox_failed_total", 'pod="a"', "0+0x15 4 6 0 2 4")
    series("moduta_outbox_failed_total", 'pod="b"', "0+0x15 2 4 6 8 10")
    series("moduta_event_moved_total", 'to="dlt"', "_x16 1+0x4")
    series("moduta_event_moved_total", 'to="retry",pod="repeat"', "0+0x14 1 1 2 2 2 2")
    series("moduta_outbox_oldest_pending_seconds", scope, "300+0x10 301+0x10")
    series("moduta_kafka_partition_mismatch", 'topic="different"', steady)
    series("moduta_kafka_collection_success", 'job="observer"', "1+0x16 0+0x4")
    series("moduta_kafka_sample_seconds", 'job="observer"', "0+60x20")
    series("up", 'job="observer"', steady)
    for partition in ("0","1"):
        series("moduta_kafka_lag", f'job="observer",kind="main",partition="{partition}"',
               str(1000 if partition == "0" else 4)+"+0x21")
    series("moduta_kafka_lag", 'job="observer",kind="retry"', "12+0x21")
    for status, n in [("200", 30), ("500", 10)]:
        for svc, step in [("busy", n), ("quiet", 0), ("low", 1)]:
            series("http_server_requests_seconds_count", f'service="{svc}",status="{status}"', "0+"+str(step)+"x21")
    for bound in ("2", "+Inf"):
        series("http_server_requests_seconds_bucket", f'service="busy",le="{bound}"', "0+40x21")
    series("kube_pod_status_ready", 'condition="true",pod="bad"', "0+0x21")
    series("kube_pod_status_ready", 'condition="true",pod="rollout"', "1+0x9 0 0 1+0x8")
    series("kube_pod_container_status_restarts_total", 'container="rental"', "0+2x21")
    series("kube_pod_container_status_last_terminated_reason", 'container="rental",reason="OOMKilled"', steady)
    series("kube_deployment_spec_replicas", "", "2+0x21")
    series("kube_deployment_status_replicas_available", "", steady)
    series("kube_node_status_allocatable", 'resource="memory"', "100+0x21")
    series("node_memory_working_set_bytes", "", "86+0x21")
    series("kube_node_status_allocatable", 'resource="cpu"', steady)
    series("node_cpu_usage_seconds_total", "", "0+54x21")
    series("kube_node_status_condition", 'condition="DiskPressure",status="true"', steady)
    series("kube_node_status_condition", 'condition="Ready",status="true"', "0+0x21")
    series("prometheus_notifications_alertmanagers_discovered", "", "0+0x21")
    series("alertmanager_notifications_failed_total", "", "0+1x21")
    expect("sum(moduta:pending)", 10)
    expect("sum(moduta:failed)", 17.5)
    expect("sum(moduta:first_seen)", None, "15m")
    expect('sum(moduta:first_seen{to="dlt"})', 1)
    expect('sum(moduta:moved{to="retry"})', 1.25)
    expect('sum(moduta:moved{to="dlt"})', 0)
    expect('sum(moduta:group_lag_sum{kind="main"})', 1004, "16m")
    expect('max(moduta:topic_lag_max{kind="main"})', 1000, "16m")
    expect('sum(moduta:group_lag_sum{kind="retry"})', 12, "16m")
    expect("sum(moduta:group_lag_sum)")
    expect('sum(moduta:errors{service="quiet"})')
    expect('sum(moduta:requests{service="quiet"})', 0)
    expect('sum(moduta:requests{service="never"})')
    expect('count(ALERTS{service=~"quiet|low",alertname="High5xx"})')
    expect('count(ALERTS{pod="rollout",alertstate="firing"})', None, "11m")
    expect("sum(moduta:observer_fresh)", None, "23m")
    expect("sum(moduta:partition_lag)", None, "23m")
    alarm("LagCritical", None, "1m")
    alarm("LagCritical", None, "20m")
    alarm("PendingOld", None, "10m")
    alarm("PendingOld", None, "12m")
    alarm("LagCritical", 1, "16m")
    alarm("SeriesMissing", 3)
    for name in ("High5xx", "SlowP95", "NotReady", "RestartBurst", "OutOfMemory", "ReplicaShortage",
                 "CpuPressure", "MemoryPressure", "DiskPressure", "NodeNotReady", "NotificationPath",
                 "ReceiverFailure", "PartitionMismatch", "PendingOld", "DeadLetter"):
        alarm(name)
    return dict(rule_files=["rules.yml"], evaluation_interval="1m", tests=[
        dict(interval="1m", input_series=inputs, promql_expr_test=checks)])


def main():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()/"review"
        folder.mkdir(mode=0o755)
        tests = suite()
        files = {"prom.yml": prometheus(routes(INVENTORY), {"node": "10.0.0.1"}),
                 "rules.yml": rules(EXPECTED), "tests.yml": tests,
                 "silent.yml": routing(), "lab.yml": routing(lab=True), "future.yml": routing(external_review=True)}
        folder.chmod(0o755)
        for key, data in files.items():
            (folder/key).write_text(dump(data))
            (folder/key).chmod(0o644)
        args = ["docker", "run", "--rm", "--network", "none", "--cap-drop", "ALL", "--read-only", "--tmpfs", "/tmp:size=64m",
                "-v", str(folder)+":/etc/prometheus:ro", "-w", "/etc/prometheus", "--entrypoint"]
        for command in (["check", "config", "--syntax-only", "prom.yml"],
                        ["check", "rules", "rules.yml"], ["test", "rules", "tests.yml"]):
            subprocess.run([*args, "/bin/promtool", IMAGES[PROM], *command], check=True, timeout=180)
        for key in ("silent", "lab", "future"):
            subprocess.run([*args, "/bin/amtool", AM, "check-config", key+".yml"], check=True, timeout=180)
        print("PASS scenario 9 · promtool", len(tests["tests"][0]["promql_expr_test"]), "expectations")


if __name__ == "__main__":
    main()
