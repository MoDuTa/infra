"""Read-only observations of the rehearsal broker; observers never join Mileage."""

import json
from contextlib import closing
from time import monotonic

from confluent_kafka import Consumer, KafkaException, TopicCollection, TopicPartition
from confluent_kafka.admin import AdminClient

import broker
from evidence import require
from recovery_check import PARTITIONS, check_lag, fingerprint


def observer(group):
    return Consumer({**broker.CONFIG, "group.id": group, "enable.auto.commit": False,
                     "enable.auto.offset.store": False})


def offsets(active):
    """Wait out a rebalance; a missing group or position is not zero lag."""
    admin = AdminClient(broker.CONFIG)
    expected = "STABLE" if active else "EMPTY"

    def measure():
        group = admin.describe_consumer_groups([broker.GROUP], request_timeout=4)[broker.GROUP].result(6)
        if group.state.name != expected:
            raise ConnectionError(f"group {group.group_id} is {group.state.name}, expected {expected}")
        assigned = [dict(topic=p.topic, partition=p.partition)
                    for m in group.members for p in m.assignment.topic_partitions]
        rows = []
        with closing(observer(broker.GROUP)) as client:
            query = [TopicPartition(t, p) for t, p in sorted(PARTITIONS)]
            for tp in client.committed(query, timeout=5):
                if tp.error:
                    raise KafkaException(tp.error)
                low, end = client.get_watermark_offsets(tp, timeout=4, cached=False)
                rows.append(dict(topic=tp.topic, partition=tp.partition, low=low, end=end,
                                 committed=tp.offset, lag=end - tp.offset))
        snapshot = dict(group=group.group_id, state=group.state.name,
                        members=len(group.members), assigned=assigned, partitions=rows)
        check_lag(snapshot, active)
        return snapshot

    return broker.ready(measure, 35)


def storage(snapshot):
    """Read the whole small test log from offset zero without moving group offsets."""
    admin = AdminClient(broker.CONFIG)
    names = broker.TOPICS + [broker.dead_letter(t) for t in broker.TOPICS]
    cluster = admin.list_topics(timeout=5)
    require(cluster.cluster_id and len(cluster.brokers) == 1, "unknown cluster")
    ids = {}
    for name, future in admin.describe_topics(TopicCollection(names), request_timeout=5).items():
        topic = future.result(7)
        require(len(topic.partitions) == 3 and all(p.leader and len(p.isr) == 1
                and len(p.replicas) == 1 for p in topic.partitions), "unhealthy topic")
        ids[name] = str(topic.topic_id)
    require(len(ids) == len(set(ids.values())) == len(names), "missing topic identity")
    expected = {(p["topic"], p["partition"], i) for p in snapshot["partitions"]
                for i in range(p["end"])}
    records = []
    with closing(observer("recovery-readback")) as client:
        client.assign([TopicPartition(t, p, 0) for t, p in PARTITIONS])
        deadline = monotonic() + 15
        while expected:
            if monotonic() >= deadline:
                raise TimeoutError("retained messages missing")
            msg = client.poll(0.5)
            if msg is None:
                continue
            if msg.error():
                raise KafkaException(msg.error())
            expected.remove((msg.topic(), msg.partition(), msg.offset()))
            data = json.loads(msg.value())
            records.append((msg.topic(), msg.partition(), msg.offset(), msg.key().decode(),
                            data["eventId"], fingerprint(data)))
    return dict(cluster=cluster.cluster_id, topics=ids, records=sorted(records))


def connection_failure():
    try:
        AdminClient(broker.CONFIG).list_topics(timeout=3)
    except KafkaException as exc:
        error = exc.args[0].name()
        require(error in ("_TRANSPORT", "_ALL_BROKERS_DOWN", "_TIMED_OUT"), "unexpected outage")
        return error
    raise RuntimeError("broker reachable during stop")


def reject_commit(client, msg):
    """Kafka rejects oversized offset metadata even though the business DB committed."""
    tp = TopicPartition(msg.topic(), msg.partition(), msg.offset() + 1, metadata="x" * 8192)
    try:
        result, = client.commit(offsets=[tp], asynchronous=False)
        error = result.error
    except KafkaException as exc:
        error = exc.args[0]
    require(error and error.name() == "OFFSET_METADATA_TOO_LARGE", "commit not rejected as expected")
    return error.name()
