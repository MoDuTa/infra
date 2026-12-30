"""Allowlisted Kafka administrative observations. No consumer, produce or mutation calls."""
import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

REGIONS = {"central": "central", "region-001": "001", "region-002": "002"}
SUFFIXES = ("retry-1000", "retry-5000", "retry-30000", "retry-300000", "dlt")
SNAPSHOT = b""
LAST = 0


def routes(data):
    """One row per original subscription. Only explicitly approved derived groups get offsets."""
    rows = []
    seen = set()
    for entry in data:
        ns, service, group, topic, children = entry
        if (ns not in REGIONS or not re.fullmatch("[a-z][a-z0-9-]{0,39}", service)
                or not re.fullmatch("[a-z0-9-]{1,48}", group)
                or not re.fullmatch(r"(central|001|002)\.[a-z0-9-]{1,36}\.[a-z0-9-]{1,50}", topic)
                or not isinstance(children, dict) or set(children) != set(SUFFIXES)):
            raise ValueError("unapproved subscription")
        for suffix, derived in [("", group), *children.items()]:
            name = topic + ("."+group+"."+suffix if suffix else "")
            kind = "main" if not suffix else ("replay" if suffix == "dlt" else "retry")
            if derived is None:
                kind = "dlt" if suffix == "dlt" else "retry"
            elif not re.fullmatch(re.escape(group)+r"([.-][a-z0-9.-]{1,69})?", derived) or (suffix and derived == group):
                raise ValueError("invalid derived group")
            if (derived, name) in seen:
                raise ValueError("duplicate subscription")
            seen.add((derived, name))
            rows.append((topic, dict(namespace=ns, service=service, region=REGIONS[ns],
                                     topic=name, consumer_group=derived or group, kind=kind), derived))
    if not rows or len(rows) > 96:
        raise ValueError("inventory bounds")
    return rows


def state(low, high, committed):
    if low < 0 or high < low:
        return "bounds"
    if committed == -1001:
        return "uncommitted"
    if committed < 0 or committed > high:
        return "invalid"
    if committed < low:
        return "expired"
    return "valid"


def category(error, fallback):
    obj = error.args[0] if error.args else None
    name = obj.name() if callable(getattr(obj, "name", None)) else ""
    if "AUTHORIZATION" in name or "AUTHENTICATION" in name:
        return "access"
    if name == "GROUP_ID_NOT_FOUND":
        return "new_group"
    if isinstance(error, TimeoutError) or name in ("_TRANSPORT", "_ALL_BROKERS_DOWN", "_TIMED_OUT", "REQUEST_TIMED_OUT"):
        return "unreachable"
    return fallback


class Admin:
    def __init__(self, config, timeout):
        self.config = {**config, "allow.auto.create.topics": False, "log_level": 0}
        self.reconnect()
        self.args = dict(request_timeout=timeout)
        self.timeout = timeout + 1

    def reconnect(self):
        # A broker restart can invalidate cached coordinator endpoints even once metadata recovers.
        from confluent_kafka.admin import AdminClient
        self.auth_failed = False

        def report(error):
            if category(RuntimeError(error), "") == "access":
                self.auth_failed = True

        self.client = AdminClient({**self.config, "error_cb": report})

    def metadata(self, topics):
        from confluent_kafka import TopicCollection
        self.auth_failed = False
        self.client.describe_cluster(**self.args).result(self.timeout)
        return self.client.describe_topics(TopicCollection(sorted(topics)), **self.args)

    def count(self, future):
        desc = future.result(self.timeout)
        if not desc.partitions or any(not p.leader or p.leader.id < 0 for p in desc.partitions):
            raise ValueError("leader unavailable")
        return len(desc.partitions)

    def offsets(self, group, parts):
        from confluent_kafka import ConsumerGroupTopicPartitions, TopicPartition
        from confluent_kafka.admin import OffsetSpec
        details = self.client.describe_consumer_groups([group], **self.args)[group].result(self.timeout)
        status = details.state.name
        if status not in ("EMPTY", "STABLE"):
            return status, {}
        keys = [TopicPartition(topic, p) for topic, p in parts]
        req = ConsumerGroupTopicPartitions(group, keys)
        # Read committed positions before the high watermark. Never fill missing partitions.
        reply = self.client.list_consumer_group_offsets([req], **self.args)[group].result(self.timeout)
        commits = {(p.topic, p.partition): p for p in reply.topic_partitions}
        ends = [self.client.list_offsets({key: spec for key in keys}, **self.args)
                for spec in (OffsetSpec.earliest(), OffsetSpec.latest())]
        result = {}
        for tp in keys:
            key = tp.topic, tp.partition
            try:
                current = commits[key]
                if current.error:
                    raise RuntimeError(current.error)
                result[key] = (*(values[tp].result(self.timeout).offset for values in ends), current.offset)
            except Exception as exc:
                result[key] = category(exc, "partition")
        return status, result


def measure(admin, inventory):
    points = []

    def put(name, value, **labels):
        tags = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
        points.append(f"moduta_kafka_{name}"+("{"+tags+"}" if tags else "")+f" {int(value)}\n")

    counts, groups = {}, {}
    complete = True
    try:
        futures = admin.metadata({labels["topic"] for _, labels, _ in inventory})
    except Exception as exc:
        cause = "access" if getattr(admin, "auth_failed", False) else category(exc, "metadata")
        if cause == "unreachable":
            put("broker_up", 0)
        put("error", 1, reason=cause)
        return points, False
    put("broker_up", 1)
    for parent, labels, group in inventory:
        topic = labels["topic"]
        try:
            size = counts[topic] = admin.count(futures[topic])
            put("partitions", size, **labels)
            if parent != topic:
                put("partition_mismatch", size != counts[parent], **labels)
            if group:
                groups.setdefault(group, {}).update({(topic, p): labels for p in range(size)})
        except Exception as exc:
            complete = False
            put("error", 1, reason=category(exc, "metadata"), **labels)
    if sum(map(len, groups.values())) > 512:
        put("error", 1, reason="limit")
        return points, False
    for group, parts in groups.items():
        try:
            status, offsets = admin.offsets(group, parts)
        except Exception as exc:
            status, offsets = category(exc, "group"), {}
        for (topic, p), base in parts.items():
            labels = dict(base, partition=str(p))
            if status not in ("STABLE", "EMPTY"):
                reason = "new_group" if status == "DEAD" else (
                    status if status.islower() else "rebalance")
            else:
                put("group_active", status == "STABLE", **labels)
                values = offsets.get((topic, p), "partition")
                if isinstance(values, str):
                    reason = values
                else:
                    low, high, committed = values
                    put("log_start", low, **labels)
                    put("log_end", high, **labels)
                    if committed >= 0:
                        put("committed", committed, **labels)
                    reason = state(*values)
                    if reason == "valid":
                        put("lag", high-committed, **labels)
                        continue
            complete = False
            put("error", 1, reason=reason, **labels)
    return points, complete


def poll(admin, inventory, interval):
    global SNAPSHOT, LAST
    while True:
        then = time.monotonic()
        try:
            points, ok = measure(admin, inventory)
        except Exception:
            points, ok = ["moduta_kafka_error{reason=\"internal\"} 1\n"], False
        now = int(time.time())
        if ok:
            LAST = now
        SNAPSHOT = ("".join(points)+f"moduta_kafka_collection_success {int(ok)}\n"
                    f"moduta_kafka_sample_seconds {now}\n"+
                    (f"moduta_kafka_last_success_seconds {LAST}\n" if LAST else "")).encode()
        if not ok and any('reason="unreachable"' in line for line in points):
            admin.reconnect()
        time.sleep(max(.2, interval-(time.monotonic()-then)))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path not in ("/metrics", "/health"):
            return self.send_error(404)
        self.send_response(200 if SNAPSHOT or self.path == "/health" else 503)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        if self.path == "/metrics":
            self.wfile.write(SNAPSHOT)


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf8") as fp:
        approved = routes(json.load(fp))
    if sys.argv[2:] == ["--lab"]:
        client, period = Admin({"bootstrap.servers": "kafka:9092"}, 2), 1
    else:
        with open("/run/kafka/client.json", encoding="utf8") as fp:
            auth = json.load(fp)
        allowed = {"security.protocol", "sasl.mechanism", "bootstrap.servers", "sasl.username", "sasl.password"}
        if (set(auth) != allowed or not all(isinstance(v, str) and v for v in auth.values()) or
                auth["security.protocol"] != "SASL_SSL" or auth["sasl.mechanism"] != "SCRAM-SHA-512"):
            raise ValueError("review transport before enabling")
        try:
            client, period = Admin(auth, 5), 30
        except Exception:
            raise SystemExit("invalid client settings") from None
    Thread(target=poll, args=(client, approved, period), daemon=True).start()
    ThreadingHTTPServer(("", 9404), Handler).serve_forever()
