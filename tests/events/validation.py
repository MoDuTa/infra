from collections import Counter


def expected_totals(events):
    counts = Counter(event["tenantId"] for event in events)
    return {tenant: (count, 300 * count) for tenant, count in counts.items()}


def expected_ride(event):
    tenant, user = event["tenantId"], event["payload"]["userId"]
    return ([("RENT", 200, tenant, user), ("RETURN", 100, tenant, user)],
            300, [(tenant, True)], [(tenant, user, True)], 1)


def validate_alert(row, topic, key, event, source):
    if (topic, key, event["eventId"], event["eventType"]) != (
        row["topic"], row["message_key"], row["id"], "EV-MIL-02"
    ):
        raise ValueError("alert routing or identity mismatch")
    payload = event["payload"]
    if payload != row["payload"] or payload["targetUserId"] != key or payload["alertType"] != "MIL_EARNED":
        raise ValueError("alert payload mismatch")
    params = payload["params"]
    ride = source["payload"]
    rid = ride["rentalId"]
    if topic != "central.mileage.alert-requested" or (
        payload["targetUserId"], payload["causeId"], payload["businessId"],
        params["rentalId"], params["tenantId"], event["tenantId"]
    ) != (ride["userId"], rid, rid, rid, source["tenantId"], source["tenantId"]):
        raise ValueError("alert differs from source ride")
    if tuple(params[k] for k in ("rentPaid", "returnPaid", "totalPaid")) != (200, 100, 300):
        raise ValueError("incorrect alert amounts")
