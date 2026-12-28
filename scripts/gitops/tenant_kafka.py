"""Offline demo topic ownership, consumer retries and least-privilege Kafka review."""

from catalog import require


TENANT_SOURCES = (
    "central.tenant.deployment-requested",
    "central.tenant.deployment-cancel-requested",
    "central.tenant.deployment-result-resend-requested",
)
INFRA_SOURCES = (
    "central.infra.deployment-result",
    "central.infra.deployment-recovered",
    "central.infra.deployment-cancel-result",
    "central.infra.gateway-routes-verified",
    "central.infra.gateway-routes-invalidated",
)
GROUPS = {"infra": "infra-central", "tenant": "tenant-central"}
REPLAY_GROUP = "infra-central-dlt-replay"
REPLAY_ACCOUNT = "kafka-replay.infra-ops"
RETRY_MS = (1000, 5000, 30000) + (300000,) * 7


def _derived(source, group, delay=None):
    suffix = "dlt" if delay is None else f"retry-{delay}"
    return f"{source}.{group}.{suffix}"


def kafka_contract(topics):
    """Keep broker grants disabled. Never infer a group ID from a topic."""
    inventory = {}
    deployment = {}
    replay = {}
    for name, row in topics.items():
        sender, receiver = row["producer"], row["consumer"]
        inventory[name] = dict(owner=sender, kind="original")
        group = GROUPS[receiver]
        # The final seven attempts reuse one retry topic.
        retries = [_derived(name, group, delay) for delay in dict.fromkeys(RETRY_MS)]
        dlt = _derived(name, group)
        for topic in retries:
            inventory[topic] = dict(owner=receiver, kind="retry", source=name)
        inventory[dlt] = dict(owner=receiver, kind="dlt", source=name)
        if sender == "infra":
            deployment[name] = ["Create", "Write"]
        else:
            deployment[name] = ["Read"]
            for topic in retries:
                deployment[topic] = ["Create", "Read", "Write"]
            deployment[dlt] = ["Create", "Write"]
            replay[dlt] = ["Read"]
            replay[name] = ["Write"]

    require(len(inventory) == 48, "incomplete or duplicate topic inventory")
    return dict(
        enabled=False, protocol="SASL_SSL", mechanism="SCRAM-SHA-512",
        demo=dict(partitions=3, replicationFactor=1, retentionDays=10, autoCreateTopics=False),
        topics=topics, topicInventory=inventory, retryDelaysMs=list(RETRY_MS),
        principals=dict(
            tenant=dict(account=None, consumerGroup=GROUPS["tenant"]),
            infra=dict(account="infra.central", consumerGroup=GROUPS["infra"]),
            replay=dict(account=REPLAY_ACCOUNT, consumerGroup=REPLAY_GROUP)),
        # None means unverified, not proof that all retry listeners share the base group.
        groupRegistration=dict(infra="LITERAL", replay="LITERAL", existingBackend="PREFIXED",
                               infraRetryGroupIds=None),
        acl=dict(
            infra=dict(topics=deployment, groupReadLiteral=[GROUPS["infra"]]),
            replay=dict(topics=replay, groupReadLiteral=[REPLAY_GROUP])))


def failure_destination(source, cause, retries_used):
    """Model consumer failures only. No HTTP retries, business resends or publishes."""
    require(source in TENANT_SOURCES + INFRA_SOURCES, "expected an original business topic")
    require(type(retries_used) is int and 0 <= retries_used <= len(RETRY_MS), "invalid retry count")
    group = GROUPS["infra" if source in TENANT_SOURCES else "tenant"]
    if cause == "business-rejection":
        return None
    if cause in ("malformed", "unsupported-version"):
        return _derived(source, group)
    require(cause == "transient", "unknown failure class")
    if retries_used == len(RETRY_MS):
        return _derived(source, group)
    return _derived(source, group, RETRY_MS[retries_used])


def check_replay(account, group, dlt, destination, *, cause_reviewed, approved):
    """An offline pairing check for a separately approved replay job, never an ACL grant."""
    require(cause_reviewed is True and approved is True, "replay requires investigation and approval")
    require(account == REPLAY_ACCOUNT and group == REPLAY_GROUP, "dedicated replay identity required")
    require(destination in TENANT_SOURCES and dlt == _derived(destination, GROUPS["infra"]),
            "unrelated replay destination")
