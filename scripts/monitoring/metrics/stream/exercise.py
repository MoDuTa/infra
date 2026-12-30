"""Real Kafka, PostgreSQL, Prometheus, Alertmanager and Grafana. No host service targets."""
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sys
import tempfile
import time
from urllib.parse import urlencode

import yaml
from lab import call, compose, request, wait, PYTHON
from bundle import dump, require, verify, ROOT
from stream.collector import routes, SUFFIXES
from stream.policy import AM, prometheus, rules
from stream.routing import routing
from stream.views import views

INVENTORY = [["central", "mileage", "mileage-central", "001.rental.ride-ended",
              dict.fromkeys(SUFFIXES)]]
EXPECTED = [("region-001", "rental", True), ("region-002", "rental", True), ("central", "mileage", False)]
HERE = Path(__file__).resolve().parent


def prepare(root, image):
    password = compose(root)
    doc = yaml.safe_load((root/"compose.yml").read_text())
    services = doc["services"]
    del services["fixture"]
    suite = ROOT/"scripts/kafka-outbox"
    old = yaml.safe_load((suite/"compose.yaml").read_text())["services"]
    for key in ("kafka", "db"):
        services[key] = old[key]
    services["kafka"]["environment"]["KAFKA_LOG_DIRS"] = "/var/lib/kafka/data"
    services["kafka"]["volumes"] = ["kraft:/var/lib/kafka/data"]
    doc["volumes"] = {"kraft": {}}
    doc["networks"] = {"default": {"internal": True}, "ui": {}}
    for key in ("prometheus", "grafana"):
        services[key]["networks"] = ["default", "ui"]
    base = dict(read_only=True, cap_drop=["ALL"], security_opt=["no-new-privileges:true"], user="65534:65534")
    public = root/"config"
    source = yaml.safe_load((public/"datasource.yml").read_text())
    source["datasources"][0]["jsonData"]["timeInterval"] = "1s"
    (public/"datasource.yml").write_text(dump(source))
    for name in ("collector.py", "rehearsal.py", "receiver.py"):
        (public/name).write_bytes((HERE/name).read_bytes())
    for key, args in [("worker", ["rehearsal.py", "serve"]), ("receiver", ["receiver.py"]),
                      ("observer", ["collector.py", "/app/routes.json", "--lab"])]:
        services[key] = dict(**base, image=PYTHON if key == "receiver" else image,
            entrypoint=["python", "-Bu", "/app/"+args[0], *args[1:]], environment={"PYTHONPATH": "/verify"},
            volumes=["./config:/app:ro"], tmpfs=["/tmp:size=8m"])
    services["observer"].update(image=image.split(":")[0]+":observer",
                                entrypoint=["python", "-Bu", "/observer.py", "/app/routes.json", "--lab"])
    services["alertmanager"] = dict(**base, image=AM, volumes=["./config:/etc/review:ro"],
        tmpfs=["/alertmanager:uid=65534,gid=65534,size=32m"],
        command=["--config.file=/etc/review/alert.yml", "--cluster.listen-address=",
                 "--storage.path=/alertmanager"])
    fixtures = [dict(targets=["worker:8082"], labels=dict(namespace=ns, service=svc,
                region=ns[-3:] if ns.startswith("region") else ns, pod=name, __metrics_path__="/"+name))
                for name, (ns, svc, _) in zip(("a","b","daejeon","central"),
                                             [EXPECTED[0], *EXPECTED], strict=True)]
    (public/"routes.json").write_text(json.dumps(INVENTORY))
    (public/"prometheus.yml").write_text(dump(prometheus(routes(INVENTORY), fixtures=fixtures)))
    (public/"rules.yml").write_text(dump(rules(EXPECTED, True)))
    (public/"alert.yml").write_text(dump(routing(lab=True)))
    for f in public.iterdir():
        if f.is_file():
            f.chmod(0o644)
    (root/"compose.yml").write_text(dump(doc))
    return password


def test(root, cmd, image, ui):
    password = prepare(root, image)
    cmd("up", "-d", "db", "kafka", "worker", "receiver", timeout=360)

    def work(*args):
        cmd("exec", "-T", "worker", "python", "-Bu", "/app/rehearsal.py", *args)

    work("init")
    cmd("up", "-d", "observer", "alertmanager", "prometheus", "grafana", timeout=360)

    def port(name, number):
        host, value = cmd("port", name, str(number)).rsplit(":", 1)
        require(host == "127.0.0.1", "loopback required")
        return int(value)

    p, g = port("prometheus", 9090), port("grafana", 3000)
    wait("Prometheus", lambda: request(p, "/-/ready")[0] == 200)
    wait("Grafana", lambda: request(g, "/api/health")[1].get("database") == "ok")

    def query(expr):
        code, data = request(p, "/api/v1/query?"+urlencode({"query": expr}))
        require(code == 200 and data.get("status") == "success", "invalid query "+expr)
        return data["data"]["result"]

    def value(expr):
        rows = query(expr)
        return float(rows[0]["value"][1]) if len(rows) == 1 else None

    def check(expr, expected):
        wait(expr+" = "+str(expected), lambda: value(expr) == expected, 60)

    def receipts():
        return [json.loads(line) for line in cmd("exec", "-T", "receiver", "cat", "/tmp/receipts").splitlines()]

    def matching(name, status="firing", result=200):
        return [e for e in receipts() if (e["alertname"], e["status"], e["result"]) == (name, status, result)]

    def delivered(name, status="firing", count=1):
        wait("webhook "+name+" "+status, lambda: len(matching(name, status)) >= count, 50)

    lag = 'moduta:group_lag_sum{kind="main"}'
    pending = 'moduta:pending{region="001"}'
    check("sum(up)", 8)
    check(lag, 0)
    check(pending, 0)
    check("sum(moduta_kafka_partition_mismatch)", 0)
    time.sleep(4)
    firing = query('ALERTS{alertstate="firing"}')
    require(not firing and not receipts(), "unexpected baseline alert "+str([r["metric"]["alertname"] for r in firing]))
    print("PASS scenario 1 · three partitions and unique credits")
    for raw in views().values():
        expected = json.loads(raw)
        path = "/api/dashboards/uid/"+expected["uid"]
        wait(expected["uid"], lambda: request(g, path, password)[0] == 200)
        board = request(g, path, password)[1]["dashboard"]
        require(len(board["panels"]) == len(expected["panels"]), "panel count")
        for panel in board["panels"]:
            query(re.sub(r"\$[a-z_]+", ".*", panel["targets"][0]["expr"]))
    work("publish", "1")
    check(lag, 1)
    time.sleep(4)
    require(not matching("Lag"), "warning below threshold")
    work("publish", "1")
    check(lag, 2)
    check(pending, 0)
    delivered("Lag")
    require(len(matching("Lag", result=503)) == 1 and
            matching("Lag", result=503)[0]["start"] == matching("Lag")[0]["start"], "receiver retry")
    time.sleep(4)
    require(len(matching("Lag")) == 1, "duplicate warning")
    initial = matching("Lag")[0]
    work("publish", "3")
    check(lag, 5)
    delivered("LagCritical")
    require(matching("LagCritical")[0]["namespace"] == "central" and initial["service"] == "mileage",
            "consumer assignment")
    if ui:
        ui(g, password, receipts())
    work("consume", "5")
    check(lag, 0)
    delivered("LagCritical", "resolved")
    print("PASS scenario 2 · stopped consumer, resumed from commit")
    work("publish", "2")
    delivered("Lag", count=2)
    require(len({e["start"] for e in matching("Lag")}) >= 2, "recurrence")
    work("consume", "2")
    check(lag, 0)
    wait("recurrent warning resolved", lambda: matching("Lag")[-1]["start"] in
         {e["start"] for e in matching("Lag", "resolved")})
    cmd("stop", "-t", "15", "kafka")
    work("outage")
    check(pending, 1)
    check('sum(moduta_outbox_pending{region="001"})', 2)
    check('moduta:pending{region="002"}', 0)
    check('count(moduta_kafka_lag)', None)
    delivered("KafkaUnavailable")
    delivered("PendingOld")
    require(all(e["namespace"] == "region-001" for e in matching("PendingOld")), "regional isolation")
    require(value('moduta:oldest_seconds{region="001"}') > 4, "age")
    cmd("start", "kafka")
    check(lag, 0)
    work("resume")
    check(lag, 0)
    check(pending, 0)
    delivered("PendingOld", "resolved")
    delivered("KafkaUnavailable", "resolved")
    print("PASS scenario 3 · outage, attempt 11, preserved log, database reconciliation")
    print("PASS scenario 7 · same ledger twice, central consumer and regional isolation")
    work("abandon")
    delivered("Abandoned")
    require(value('moduta:failed{region="001"}') > 0, "terminal failure count")
    print("PASS scenario 4 · abandoned vs temporary")
    require(not query("moduta_event_moved_total"), "lazy counter")
    work("reject")
    require(not query("moduta_event_moved_total"), "failed move")
    work("retry", "1")
    check('moduta_event_moved_total{to="retry"}', 1)
    work("retry", "3")
    work("dead")
    delivered("DeadLetter")
    delivered("RetryBurst")
    check('moduta_event_moved_total{to="dlt"}', 1)
    require(not query('moduta_kafka_lag{kind="dlt"}'), "no invented replay position")
    print("PASS scenario 5 · real destination ACKs, receipt ledger unknown")
    cmd("stop", "-t", "3", "observer")
    check('up{job="observer"}', 0)
    check(lag, None)
    delivered("ObserverDown")
    require(not query('ALERTS{alertname="KafkaUnavailable"}'), "collector != broker")
    cmd("start", "observer")
    check(lag, 0)
    delivered("ObserverDown", "resolved")
    print("PASS scenario 6 · stale data removed and collected again")
    for entry in receipts():
        print("RECEIPT", json.dumps(entry, ensure_ascii=False, sort_keys=True))
    if ui:
        ui(None, None, receipts())
    print("PASS scenario 8 · retry, deduplication, escalation, simultaneous alerts, resolution and recurrence")


def main(ui=None):
    verify()
    require(os.getuid() != 0 and not os.getenv("DOCKER_HOST") and call("docker", "context", "inspect",
            "--format", "{{.Endpoints.docker.Host}}").startswith("unix://"), "local Docker required")
    project = "stream-"+secrets.token_hex(10)
    image = project+":fixture"
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    with tempfile.TemporaryDirectory(prefix="stream-") as tmp:
        root = Path(tmp).resolve()

        def cmd(*args, **kwargs):
            return call("docker", "compose", "--env-file", "/dev/null", "-p", project,
                        "-f", str(root/"compose.yml"), *args, **kwargs)

        observer = project+":observer"
        built = []
        try:
            for name, folder, extra in [(image, ROOT/"scripts/kafka-outbox", []),
                                        (observer, ROOT/"scripts", ["-f", str(HERE/"Dockerfile")])]:
                call("docker", "build", "-q", "-t", name, *extra, str(folder), timeout=360)
                built.append(name)
            test(root, cmd, image, ui)
        except Exception:
            if not (root/"compose.yml").exists():
                raise
            print(cmd("ps", "-a", "--format", "{{.Service}} {{.State}}"))
            for service in ("observer", "alertmanager", "prometheus"):
                print(cmd("logs", "--tail", "6", service))
            raise
        finally:
            if (root/"compose.yml").exists():
                cmd("down", "--volumes", "--timeout", "15")
            for name in built:
                call("docker", "image", "rm", name)
            for kind in [["ps", "-aq"], ["volume", "ls", "-q"], ["network", "ls", "-q"]]:
                require(not call("docker", *kind, "--filter", "label=com.docker.compose.project="+project), "leak")
            print("PASS isolated project cleanup")


if __name__ == "__main__":
    main()
