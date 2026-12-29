"""Independent release, retry and approval evidence. No code here issues a live authorization."""

from catalog import UNITS, require
from policy import REVIEW, fingerprint, fresh, integer, revision, string


def attempt_key(entry):
    number = integer(entry["attempt"], 1)
    sha = revision(entry["revision"])
    return sha if number == 1 else f"{sha}/{number}"


def deployment_id(head, key, operation, current, target):
    return fingerprint([head, key, operation, current, target])


def identity(entry):
    string(entry["deploymentId"], r"[a-f0-9]{64}", "deployment ID")
    return [entry["deploymentId"], entry["revision"], entry["attempt"]]


def observation(auth, entry):
    digest = auth["observations"].get(attempt_key(entry))
    string(digest, r"[a-f0-9]{64}", "deployment observation")
    return digest


def retry_authorized(ticket, pin, number):
    require(ticket["pin"] == pin and ticket["reviewed"] is True
            and integer(ticket["attempt"], 2) == number and ticket["previousTerminated"] is True,
            "unapproved manual retry")


def check_renewal(renewal, pin):
    require(isinstance(renewal, dict) and renewal["pin"] == pin
            and renewal["approvalOnly"] is True and renewal["authorized"] is True,
            "missing approval renewal")


def check_attempt(auth, events, index):
    event = events[index]
    identity(event)
    if integer(event["attempt"], 1) == 1:
        require(not any(e["deploymentId"] == event["deploymentId"] or e["revision"] == event["revision"]
                        for e in events[:index]), "duplicate deployment")
        return
    require(index > 0 and event["action"] == "deploy" and all(not e["verified"] for e in events[:index]),
            "only initial failures may be retried")
    prior = events[index - 1]
    ticket = event["permission"]
    pin = attempt_pin(auth, prior, prior["revision"], prior["tree"], prior["lease"])
    if "renewal" in event:
        # The applied SHA stays fixed. Only the approval tree and its revision fence may change.
        renewal = event["renewal"]
        head = revision(renewal["pin"]["head"])
        require(head != prior["revision"] and integer(renewal["issued"]) <= integer(event["observedAt"])
                < integer(renewal["expires"]), "invalid retry renewal window")
        pin.update(head=head, tree=event["tree"], lease=event["lease"])
        check_renewal(renewal, pin)
    else:
        require("renewal" not in prior and event["lease"] == prior["lease"]
                and event["tree"] == prior["tree"], "missing retry renewal")
    retry_authorized(ticket, pin, event["attempt"])
    require(integer(ticket["issued"]) <= integer(event["observedAt"]) < integer(ticket["expires"])
            and event["observedAt"] <= auth["issued"], "retry outside its approval window")
    require(event["attempt"] == prior["attempt"] + 1 and prior["action"] == "deploy"
            and all(event[k] == prior[k] for k in ("deploymentId", "revision", "key", "value", "runtime",
                                                   "delta", "rollbackDelta", "constraints"))
            and event["retryOf"] == identity(prior), "retry is not linked to its failed attempt")


def runtime(files):
    return fingerprint({k: v for k, v in files.items() if k != REVIEW})


def constraints(auth, units):
    # Only a fence's Git revision can move during an approval-only change.
    gates = {n: {k: v for k, v in gate.items() if k != "revision"}
             for n, gate in auth["lifecycle"].items()}
    schemas = {uid: auth["prepared"][uid]["currentSchema"] for uid in units
               if uid in UNITS and UNITS[uid].db}
    inputs = [gates, schemas]
    if "central/gateway" in units:
        inputs.append(auth["routeApprovals"])
    return fingerprint(inputs)


def attempt_pin(auth, event, head, tree, lease):
    return dict(key=event["key"], applied=identity(event), observation=observation(auth, event),
                runtime=event["runtime"], constraints=event["constraints"], head=head, tree=tree, lease=lease)


def failure_pin(auth, event):
    return attempt_pin(auth, event, auth["head"], auth["tree"], fingerprint(auth["lifecycle"]))


def check_binding(files, auth, event, units):
    require(event["runtime"] == runtime(files) and event["constraints"] == constraints(auth, units),
            "applied configuration, observation job or schema changed")
    approval_head = event["revision"]
    if event["attempt"] > 1 and "renewal" in event:
        approval_head = event["renewal"]["pin"]["head"]
    if auth["head"] == approval_head:
        require(event["lease"] == fingerprint(auth["lifecycle"]) and event["tree"] == auth["tree"],
                "wrong observation job")
        return
    renewal = auth.get("renewal")
    check_renewal(renewal, failure_pin(auth, event))
    fresh(renewal)


def resolution(auth, failure, success):
    return fingerprint([identity(failure), observation(auth, failure), identity(success),
                        observation(auth, success), success["key"], success["value"]])


def check_open_failures(auth, recovering=None):
    """A generated patch, a changed HEAD or even a healthy rollout alone cannot close an incident."""
    for key, entries in auth["history"].items():
        if not key.startswith(("image:", "route:", "base:")):
            continue
        for i, event in enumerate(entries):
            if event["verified"] is True and event["result"] == "healthy":
                continue
            require(event["verified"] is False and event["result"] == "failed"
                    and event["action"] == "deploy", "unresolved recovery failure")
            if i + 1 == len(entries):
                require(key == recovering, "unresolved deployment failure")
                continue
            following = entries[i + 1]
            if following["action"] == "deploy":
                check_attempt(auth, entries, i + 1)
                require(following["attempt"] > 1, "unresolved deployment failure")
                if following["result"] == "failed":
                    continue
            else:
                require(following["action"] == "restore" and following["failedAttempt"] == identity(event),
                        "wrong recovery reference")
            require(following["verified"] is True and following["result"] == "healthy"
                    and auth.get("resolutions", {}).get(attempt_key(event)) == resolution(auth, event, following),
                    "missing independent recovery verification")
