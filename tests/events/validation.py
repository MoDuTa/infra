def validate_alert(row, topic, key, event):
    if (topic, key, event["eventId"], event["eventType"]) != (
        row["topic"], row["message_key"], row["id"], "EV-MIL-02"
    ):
        raise ValueError("alert routing or identity mismatch")
    payload = event["payload"]
    if payload != row["payload"] or payload["targetUserId"] != key or payload["alertType"] != "MIL_EARNED":
        raise ValueError("alert payload mismatch")
    params = payload["params"]
    if tuple(params[k] for k in ("rentPaid", "returnPaid", "totalPaid")) != (200, 100, 300):
        raise ValueError("incorrect alert amounts")
