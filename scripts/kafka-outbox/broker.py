"""Only the private Compose broker. No host endpoints or client secrets."""

import json
from time import monotonic, sleep

from confluent_kafka import Consumer, KafkaError, KafkaException, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, ConfigResource, NewTopic, ResourceType

from contract import TENANTS, topic_for

TOPICS = [topic_for(t) for t in TENANTS]
GROUP = "mileage-central"
CONFIG = {"bootstrap.servers": "kafka:9092", "allow.auto.create.topics": False, "log_level": 2}


def ready(get, seconds=75):
    deadline = monotonic() + seconds
    while True:
        try:
            return get()
        except (KafkaException, TimeoutError, ConnectionError):
            if monotonic() >= deadline:
                raise
            sleep(0.5)


def dead_letter(topic):
    return f"{topic}.{GROUP}.dlt"


def create_topics():
    names = TOPICS + [dead_letter(name) for name in TOPICS]
    admin = AdminClient(CONFIG)
    meta = ready(lambda: admin.list_topics(timeout=3))
    if len(meta.brokers) != 1 or set(names).intersection(meta.topics):
        raise RuntimeError("expected a fresh single broker")
    resource = ConfigResource(ResourceType.BROKER, str(next(iter(meta.brokers))))
    cfg = admin.describe_configs([resource], request_timeout=10)[resource].result(12)
    if cfg["auto.create.topics.enable"].value != "false":
        raise RuntimeError("unexpected automatic topic creation")
    topics = [NewTopic(name, 3, 1, config={"min.insync.replicas": "1", "retention.ms": "864000000"})
              for name in names]
    for future in admin.create_topics(topics, request_timeout=15).values():
        future.result(17)

    def inspect():
        info = admin.list_topics(timeout=3)
        result = {}
        for name in names:
            topic = info.topics.get(name)
            if not topic or topic.error or len(topic.partitions) != 3:
                raise ConnectionError("missing topic or partition")
            parts = list(topic.partitions.values())
            if any(p.error or p.leader < 0 or len(p.replicas) != 1 or p.isrs != p.replicas for p in parts):
                raise ConnectionError("leader or ISR not ready")
            result[name] = [{"partition": p.id, "leader": p.leader, "isr": p.isrs,
                             "replicas": p.replicas} for p in parts]
        return result

    metadata = ready(inspect, 30)
    resources = [ConfigResource(ResourceType.TOPIC, name) for name in names]
    for future in admin.describe_configs(resources, request_timeout=10).values():
        if future.result(12)["min.insync.replicas"].value != "1":
            raise RuntimeError("wrong minimum ISR")
    groups = admin.list_consumer_groups(request_timeout=10).result(12)
    if groups.errors or any(g.group_id == GROUP for g in groups.valid):
        raise RuntimeError("consumer group already present or lookup failed")
    return metadata


def producer(*, unavailable=False, small_limit=False):
    config = {**CONFIG, "enable.idempotence": True, "acks": "all", "message.timeout.ms": 15000}
    if unavailable:
        # Real delivery failure inside the probe, without stopping the broker.
        config.update({"bootstrap.servers": "127.0.0.1:1", "message.timeout.ms": 1500})
    if small_limit:
        config["message.max.bytes"] = 1000
    return Producer(config)


def location(message):
    return dict(topic=message.topic(), partition=message.partition(), offset=message.offset())


def send(client, topic, key, event, *, partition=-1):
    callbacks = []
    value = json.dumps(event).encode()
    client.produce(topic, key=key.encode(), value=value, partition=partition,
                   on_delivery=lambda err, msg: callbacks.append((err, msg)))
    if client.flush(20) or len(callbacks) != 1:
        raise RuntimeError("missing delivery result")
    err, message = callbacks[0]
    if err:
        raise KafkaException(err)
    if message.offset() < 0 or message.topic() != topic or message.key() != key.encode():
        raise RuntimeError("invalid delivery acknowledgement")
    if message.value() != value or (partition >= 0 and message.partition() != partition):
        raise RuntimeError("different acknowledged payload or partition")
    return dict(location(message), messageKey=message.key().decode(), eventId=event["eventId"])


def inspect_dead_letter(ack):
    """Separate, read-only test observer. Never touch the source group's assignment."""
    observer = Consumer({**CONFIG, "group.id": "outbox-dlt-observer",
                         "enable.auto.commit": False, "enable.auto.offset.store": False})
    try:
        observer.assign([TopicPartition(ack["topic"], ack["partition"], ack["offset"])])
        record = observer.poll(10)
        if record is None or record.error():
            raise RuntimeError("failed to read back DLT delivery")
        event = json.loads(record.value())
        position = dict(location(record), messageKey=record.key().decode(), eventId=event["eventId"])
        if position != ack:
            raise RuntimeError("wrong DLT record")
        return dict(position, event=event)
    finally:
        observer.close()


class Reader:
    def __init__(self):
        self.client = Consumer({**CONFIG, "group.id": GROUP, "auto.offset.reset": "earliest",
                                "enable.auto.commit": False, "enable.auto.offset.store": False,
                                "enable.partition.eof": True, "session.timeout.ms": 10000})
        self.starts = {}
        self.client.subscribe(TOPICS, on_assign=self.on_assign)

    def on_assign(self, client, partitions):
        # Keep Kafka's own committed position / reset policy. Never assign or seek here.
        self.starts = {}
        for p in client.committed(partitions, timeout=10):
            if p.error:
                raise KafkaException(p.error)
            low, high = client.get_watermark_offsets(p, timeout=5)
            self.starts[p.topic, p.partition] = dict(topic=p.topic, partition=p.partition,
                                                   low=low, high=high, committed=p.offset)

    def read(self, *, first=False):
        deadline = monotonic() + 40
        record = None
        while monotonic() < deadline:
            msg = self.client.poll(1)
            if msg is None:
                continue
            if msg.error() and msg.error().code() != KafkaError._PARTITION_EOF:
                raise KafkaException(msg.error())
            start = self.starts[msg.topic(), msg.partition()]
            start.setdefault("observed", msg.offset())
            if not msg.error():
                if record is not None:
                    raise RuntimeError("unexpected additional record at first startup")
                record = msg
            if record is not None and (not first or
                                       all("observed" in s for s in self.starts.values())):
                return record
        raise TimeoutError("incomplete receipt or partition observations")

    def committed(self, msg):
        p = TopicPartition(msg.topic(), msg.partition())
        result, = self.client.committed([p], timeout=10)
        if result.error:
            raise KafkaException(result.error)
        return result.offset

    def commit(self, msg):
        result, = self.client.commit(message=msg, asynchronous=False)
        if result.error:
            raise KafkaException(result.error)

    def close(self):
        self.client.close()
