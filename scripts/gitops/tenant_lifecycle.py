"""In-memory contract rehearsal. No Kafka client, API client, workload writer or persistent store."""

from copy import deepcopy

from catalog import TENANTS, UNITS, require
from ledger import check_open_failures
from policy import canonical, fingerprint, parse
from release import context
from tenant_checks import check_api, check_gateway
from tenant_events import TOPICS, check_payload, check_time, validate_event
from vault_rotation import check_retirement

REQUEST, CANCEL, RESEND, RESULT, RECOVERED, CANCEL_RESULT, VERIFIED, INVALID = TOPICS
WRITERS = ("deploy", "retry", "git", "merge", "argocd", "vso", "secret", "serviceaccount", "vault")


def addresses(tenant):
    return sorted(uid for uid, unit in UNITS.items() if TENANTS.get(unit.role) == tenant)


def prerequisites(tenant, payload):
    """Required independent observations, in order. Only a rehearsal uses this as a fixture."""
    regional = addresses(tenant)
    require(regional and payload["tenantId"] == tenant, "unregistered tenant")
    units = sorted(regional + [uid for uid, u in UNITS.items() if u.role == "central" and u.db])
    return [
        dict(phase="preserved", transferred=units, retained=True),
        dict(phase="settled", reconciled=units, cleanupComplete=True),
        dict(phase="handover", detailSource="CENTRAL", endAppliedNo=payload["endAppliedNo"],
             verifyRound=payload["verifyRound"]),
        *[dict(phase="gateway", podUid=row["podUid"], configVersion=row["configVersion"], ready=True)
          for row in payload["gatewayResults"]],
    ]


class Lifecycle:
    """One simulation per tenant. A trusted external checkpoint is needed after a restart."""

    def __init__(self, tenant):
        check_payload(REQUEST, dict(tenantId=tenant, jobId="registration", jobType="DEPLOY"))
        self.tenant = tenant
        self.state = dict(tenant=tenant, jobs={}, stops={}, teardowns=[], messages={},
                          evidence={}, invalid={}, active=None, consumedChecks=[], epoch=0)

    def checkpoint(self):
        return canonical(self.state), fingerprint(self.state)

    @classmethod
    def restart(cls, text, expected):
        data = parse(text)
        require(fingerprint(data) == expected, "untrusted or stale checkpoint")
        obj = cls(data["tenant"])
        obj.state = data
        # In-flight writes need reconciliation. Never grant a second execution on restart.
        obj.state["epoch"] += 1
        return obj

    def _job(self, job, kind):
        record = self.state["jobs"].get(job)
        require(record and record["kind"] == kind, "unknown or wrong job")
        return record

    def invalidate(self, event):
        """Own outgoing observation, also models Tenant recording an early tombstone."""
        validate_event(INVALID, self.tenant, event)
        s, p = self.state, event["payload"]
        key = p["evidenceId"]
        stamp = fingerprint([INVALID, event])
        prior = s["messages"].get(event["eventId"])
        require(not prior or prior["stamp"] == stamp, "event ID collision")
        if key in s["evidence"]:
            require(all(p[k] == s["evidence"][key]["payload"][k]
                        for k in ("endAppliedNo", "verifyRound")), "wrong evidence revision")
        s["invalid"].setdefault(key, deepcopy(p))
        if s["active"] == key:
            s["active"] = None
            s["epoch"] += 1
        s["messages"][event["eventId"]] = dict(stamp=stamp, answer="invalidated")

    def receive(self, topic, event):
        require(topic in (REQUEST, CANCEL, RESEND), "unexpected inbound event")
        validate_event(topic, self.tenant, event)
        s, p, eid = self.state, event["payload"], event["eventId"]
        stamp = fingerprint([topic, event])
        if eid in s["messages"]:
            prior = s["messages"][eid]
            require(stamp == prior["stamp"], "event ID collision")
            if topic != RESEND:
                return prior["answer"]
        job = p["jobId"]
        if topic == RESEND:
            # Recheck provisional results on redelivery, never re-execute removal.
            answer = self.resend(job)
        elif topic == CANCEL:
            record = s["jobs"].get(job)
            require(not record or record["kind"] == "DEPLOY", "not a deployment")
            s["stops"][eid] = job
            answer = "stopped"
        else:
            kind = p["jobType"]
            if job in s["jobs"]:
                self._job(job, kind)
            else:
                if kind == "TEARDOWN":
                    require(job not in s["stops"].values(), "reused deployment ID")
                    s["teardowns"].append(job)
                    s["epoch"] += 1
                s["jobs"][job] = dict(kind=kind, phase="waiting", result=None)
            answer = "recorded"
        s["messages"][eid] = dict(stamp=stamp, answer=deepcopy(answer))
        return answer

    def cancellation(self, request_id, checked_at):
        s = self.state
        require(request_id in s["stops"], "unrelated cancellation")
        job = s["stops"][request_id]
        row = s["jobs"].get(job, {})
        result, failure = "CANCELLED", None
        if row.get("result"):
            result = "ALREADY_" + row["result"]["result"]
            failure = row["result"]["failureReason"]
        elif row.get("phase") == "running":
            result, failure = "CANCEL_FAILED", "in-flight reconciliation required"
        payload = dict(tenantId=self.tenant, jobId=job, requestEventId=request_id,
                       checkedAt=checked_at, result=result, failureReason=failure)
        check_payload(CANCEL_RESULT, payload)
        return payload

    def guard(self, job, writer, epoch):
        """Recheck before every write, including queued reconciliations."""
        s = self.state
        require(writer in WRITERS and type(epoch) is int and epoch == s["epoch"]
                and not s["teardowns"] and job not in s["stops"].values(), "blocked writer")
        require(self._job(job, "DEPLOY")["phase"] in ("waiting", "running"), "terminal job")

    def _fresh(self, kind, job, fetch, now, proof=None):
        checked = check_api(kind, self.tenant, job, fetch, now, proof)
        stamp = [kind, job, check_time(checked).isoformat()]
        require(stamp not in self.state["consumedChecks"], "replayed API check")
        self.state["consumedChecks"].append(stamp)

    def deploy(self, job, fetch, now, authority, *, retry=False):
        s = self.state
        epoch = s["epoch"]
        row = self._job(job, "DEPLOY")
        require(row["phase"] == "waiting" and not any(r["phase"] == "running"
                for r in s["jobs"].values()), "in progress or terminal")
        self.guard(job, "retry" if retry else "deploy", epoch)
        units = addresses(self.tenant)
        require(units and authority["environment"] == "simulation", "no approved catalog entry")
        before = fingerprint(authority)
        require(authority["lifecycle"][self.tenant]["currentJobId"] == job, "not the current job")
        for uid in units:
            context(authority, authority["head"], [uid], key="image:" + uid)
        check_open_failures(authority)
        self._fresh("DEPLOY", job, fetch, now)
        self.guard(job, "git", epoch)
        require(fingerprint(authority) == before and row["phase"] == "waiting", "authority changed")
        row.update(phase="running", epoch=epoch, authority=before)
        return epoch

    def recheck_write(self, job, writer, epoch, authority):
        self.guard(job, writer, epoch)
        row = self._job(job, "DEPLOY")
        require(row["phase"] == "running" and row["epoch"] == epoch
                and fingerprint(authority) == row["authority"], "changed lease")
        for uid in addresses(self.tenant):
            context(authority, authority["head"], [uid], key="image:" + uid)

    def verify(self, sample, steps):
        payload, files, auth, observed, review = sample
        check_payload(VERIFIED, payload)
        key = payload["evidenceId"]
        s = self.state
        require(key not in s["invalid"] and key not in s["evidence"], "burned or duplicate evidence")
        require(s["active"] is None, "invalidate previous evidence first")
        require(canonical(steps) == canonical(prerequisites(self.tenant, payload)), "handover incomplete")
        check_gateway(payload, files, auth, observed, review)
        s["evidence"][key] = dict(payload=deepcopy(payload), proof=fingerprint(sample), head=auth["head"],
                                  prerequisites=fingerprint(steps), review=deepcopy(review))
        s["active"] = key
        s["epoch"] += 1

    def teardown(self, job, key, fetch, now, observe, fence):
        """Model the last serialized check, immediately before removal, never delete anything."""
        s = self.state
        row = self._job(job, "TEARDOWN")
        require(s["teardowns"] == [job] and row["phase"] == "waiting"
                and not any(r["phase"] == "running" for r in s["jobs"].values()),
                "ambiguous or running teardown")
        epoch = s["epoch"]
        require(s["active"] == key and key not in s["invalid"], "no valid evidence")
        proof = s["evidence"][key]
        expected = dict(tenantId=self.tenant, jobId=job, epoch=epoch, exclusive=True,
                        blocked=list(WRITERS), inFlight=[], pendingMerges=[], autoSync=False,
                        handoverStillValid=True, tenantRechecked=True)

        def recheck():
            require(s["active"] == key and s["epoch"] == epoch and key not in s["invalid"],
                    "concurrent invalidation")
            require(canonical(fence()) == canonical(expected), "incomplete writer fence")
            current = observe()
            if fingerprint(current) != proof["proof"]:
                # Never allow the old snapshot again, even if the previous config returns.
                s["invalid"].setdefault(key, None)
                s["active"] = None
                s["epoch"] += 1
                raise ValueError("gateway proof changed, reverify and notify Tenant")
            check_gateway(*current)

        recheck()
        self._fresh("TEARDOWN", job, fetch, now, deepcopy(proof["payload"]))
        recheck()
        require(s["epoch"] == epoch and row["phase"] == "waiting", "changed before teardown")
        row.update(phase="running", evidence=key, epoch=epoch)

    def finish(self, payload, retirement=None):
        check_payload(RESULT, payload)
        require(payload["tenantId"] == self.tenant, "wrong tenant")
        job, kind = payload["jobId"], payload["jobType"]
        row = self._job(job, kind)
        require(row["phase"] == "running", "not a running job")
        if kind == "TEARDOWN" and payload["result"] == "COMPLETED":
            require(retirement and row["epoch"] == self.state["epoch"]
                    and row["evidence"] == self.state["active"], "retirement evidence required")
            auth, ticket, report = retirement
            approved = self.state["evidence"][row["evidence"]]
            expected_pods = {p["podUid"] for p in approved["payload"]["gatewayResults"]}
            require(TENANTS.get(ticket["role"]) == self.tenant
                    and auth["lifecycle"][self.tenant]["jobId"] == job
                    and auth["head"] == approved["head"]
                    and set(auth["controllers"]["central/gateway"][-1]["podUids"]) == expected_pods,
                    "wrong retirement receipt")
            check_retirement(auth, ticket, report)
        row.update(phase="done", result=deepcopy(payload))

    def resend(self, job):
        row = self.state["jobs"].get(job)
        if not row or row["kind"] != "TEARDOWN":
            return "reconcile"
        if row["phase"] in ("waiting", "running") and row["result"] is None:
            return "wait"
        p = row["result"]
        if row["phase"] != "done" or not p:
            return "reconcile"
        check_payload(RESULT, p)
        require((p["tenantId"], p["jobId"], p["jobType"]) == (self.tenant, job, "TEARDOWN"),
                "inconsistent stored result")
        return deepcopy(p)


class Recovery:
    """Tenant-side specification only. Neither issues IDs nor publishes requests."""

    def __init__(self, tenant, job):
        check_payload(REQUEST, dict(tenantId=tenant, jobId=job, jobType="DEPLOY"))
        self.tenant, self.job = tenant, job
        self.result = self.next_job = None
        self.recovered = False
        self.events = {}

    def receive(self, topic, event):
        require(topic in (RESULT, RECOVERED), "unexpected recovery input")
        validate_event(topic, self.tenant, event)
        p = event["payload"]
        require(p["jobId"] == self.job and p.get("jobType", "DEPLOY") == "DEPLOY", "wrong failure")
        prior = self.events.get(event["eventId"])
        require(not prior or prior == fingerprint(event), "conflicting event")
        if topic == RESULT:
            require(self.result is None or self.result == p, "conflicting terminal result")
            self.result = deepcopy(p)
        else:
            self.recovered = True
        self.events[event["eventId"]] = fingerprint(event)

    def redeploy(self, new_job, current):
        expected = dict(tenantId=self.tenant, currentJobId=self.job, status="FAILED",
                        stopped=False, registrationCancelled=False, ending=False, teardown=False,
                        locked=True, unusedJobId=new_job)
        require(self.result and self.result["result"] == "FAILED" and self.recovered
                and not self.next_job and new_job != self.job and canonical(current) == canonical(expected),
                "redeployment not authorized")
        p = dict(tenantId=self.tenant, jobId=new_job, jobType="DEPLOY")
        check_payload(REQUEST, p)
        self.next_job = new_job
        return p
