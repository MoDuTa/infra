"""In-memory contract rehearsal. No Kafka client, API client, workload writer or persistent store."""

from copy import deepcopy

from catalog import TENANTS, UNITS, require
from ledger import check_open_failures
from policy import approved, canonical, fingerprint, fresh_through_fence, integer, parse, string
from release import context, history_for
from tenant_checks import LookupPolicy, TenantDenied, check_api, check_gateway
from tenant_evidence import check_delivery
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
        self.state = dict(version=3, tenant=tenant, jobs={}, stops={}, teardowns=[], messages={},
                          evidence={}, invalid={}, notices={}, active=None, lastRevocation=None,
                          consumedChecks=[], epoch=0)

    def checkpoint(self):
        return canonical(self.state), fingerprint(self.state)

    @classmethod
    def restart(cls, text, expected):
        try:
            data = parse(text)
            require(fingerprint(data) == expected, "untrusted or stale checkpoint")
            obj = cls(data["tenant"])
            require(set(data) == set(obj.state) and integer(data["version"]) == 3,
                    "reconcile legacy checkpoint before restart")
            obj.state = data
            obj._check_records()
        except (KeyError, TypeError, AttributeError, IndexError):
            raise ValueError("incomplete checkpoint") from None
        # In-flight writes need reconciliation. Never grant a second execution on restart.
        obj.state["epoch"] = integer(data["epoch"]) + 1
        return obj

    def _check_records(self):
        s = self.state
        require(set(s["stops"]) == {eid for eid, item in s["messages"].items()
                                   if item["answer"] == "stopped" or "cancel" in item},
                "inconsistent stop index")
        for eid in s["stops"]:
            self._stop_record(eid)
        runs = set()
        for proof in s["evidence"].values():
            run = proof["executionId"]
            string(run, r"[0-9a-f]{64}", "Gateway execution ID")
            require(run not in runs, "reused verification Job")
            runs.add(run)
        revoked = set()
        for eid, item in s["messages"].items():
            if item["answer"] != "invalidated":
                continue
            event = item["invalidation"]
            validate_event(INVALID, self.tenant, event)
            key = event["payload"]["evidenceId"]
            require(event["eventId"] == eid and item["stamp"] == fingerprint([INVALID, event])
                    and key in s["invalid"], "missing or corrupt invalidation")
            if event["payload"] == s["invalid"][key]:
                revoked.add(key)
        require(revoked == {k for k, p in s["invalid"].items() if p is not None},
                "unmatched invalidation record")
        self._notices_confirmed()
        active = set() if s["active"] is None else {s["active"]}
        require(set(s["evidence"]) - s["invalid"].keys() == active, "lost evidence status")
        for job, row in s["jobs"].items():
            check_payload(REQUEST, dict(tenantId=self.tenant, jobId=job, jobType=row["kind"]))
            require(row["phase"] in ("waiting", "running", "done"), "unknown phase")
            self._terminal(job, row["kind"])
        require(len(s["teardowns"]) == len(set(s["teardowns"])) and
                set(s["teardowns"]) == {job for job, row in s["jobs"].items() if row["kind"] == "TEARDOWN"},
                "inconsistent teardown block")

    def _job(self, job, kind):
        record = self.state["jobs"].get(job)
        require(record and record["kind"] == kind, "unknown or wrong job")
        return record

    def _revoke(self, key, when):
        """Block locally first, even when no notification can be sent yet."""
        s = self.state
        if key in s["invalid"]:
            return
        s["invalid"][key] = None
        s["notices"][key] = dict(at=when, eventId=None, confirmed=False)
        if s["active"] == key:
            s["lastRevocation"] = when
            s["active"] = None
            s["epoch"] += 1

    def invalidate(self, event):
        """Bind the first EV-INF-05 to the local block. Sending is not confirmation."""
        validate_event(INVALID, self.tenant, event)
        s, p, eid = self.state, event["payload"], event["eventId"]
        key = p["evidenceId"]
        stamp = fingerprint([INVALID, event])
        prior = s["messages"].get(eid)
        require(not prior or prior["stamp"] == stamp, "event ID collision")
        if key in s["evidence"]:
            original = s["evidence"][key]["payload"]
            require(all(p[k] == original[k] for k in ("endAppliedNo", "verifyRound"))
                    and check_time(p["invalidatedAt"]) >= check_time(original["verifiedAt"]),
                    "wrong evidence revision or time")
        self._revoke(key, p["invalidatedAt"])
        if s["invalid"][key] is None:
            notice = s["notices"][key]
            require(p["invalidatedAt"] == notice["at"], "changed revocation time")
            notice["eventId"] = eid
            s["invalid"][key] = deepcopy(p)
        s["messages"].setdefault(eid, dict(stamp=stamp, answer="invalidated", invalidation=deepcopy(event)))

    def confirm_invalidation(self, event, *, delivered):
        """An independently confirmed delivery of the original event, never a retry attempt."""
        validate_event(INVALID, self.tenant, event)
        notice = self.state["notices"].get(event["payload"]["evidenceId"])
        require(delivered is True and notice and notice["eventId"] == event["eventId"]
                and self.state["messages"][event["eventId"]]["stamp"] == fingerprint([INVALID, event]),
                "unmatched revocation receipt")
        notice["confirmed"] = True

    def _notices_confirmed(self):
        s = self.state
        require(s["invalid"].keys() == s["notices"].keys(), "missing invalidation delivery state")
        for key, notice in s["notices"].items():
            check_time(notice["at"])
            require(type(notice["confirmed"]) is bool, "invalid delivery state")
            event_id = notice["eventId"]
            if event_id is None:
                require(not notice["confirmed"] and s["invalid"][key] is None, "unbound delivery")
            else:
                event = s["messages"][event_id]["invalidation"]
                require(event["payload"] == s["invalid"][key] and event["payload"]["evidenceId"] == key
                        and event["payload"]["invalidatedAt"] == notice["at"], "wrong notification")
        return all(n["confirmed"] for n in s["notices"].values())

    def receive(self, topic, event):
        require(topic in (REQUEST, CANCEL, RESEND), "unexpected inbound event")
        validate_event(topic, self.tenant, event)
        s, p, eid = self.state, event["payload"], event["eventId"]
        stamp = fingerprint([topic, event])
        if eid in s["messages"]:
            prior = s["messages"][eid]
            require(stamp == prior["stamp"], "event ID collision")
            if topic == CANCEL:
                self._stop_record(eid)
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
        if topic == CANCEL:
            # Explicit pending state distinguishes a first decision from a lost reply.
            s["messages"][eid]["cancel"] = dict(request=deepcopy(event), reply=None,
                                                pin=fingerprint([stamp, None]))
        return answer

    def _stop_record(self, request_id):
        s = self.state
        require(request_id in s["stops"], "unrelated cancellation")
        job = s["stops"][request_id]
        item = s["messages"].get(request_id, {})
        record = item.get("cancel")
        require(item.get("answer") == "stopped" and type(record) is dict
                and set(record) == {"request", "reply", "pin"}, "missing cancellation record")
        req, reply = record["request"], record["reply"]
        validate_event(CANCEL, self.tenant, req)
        stamp = fingerprint([CANCEL, req])
        require(item.get("stamp") == stamp and req["eventId"] == request_id
                and req["payload"]["jobId"] == job and fingerprint([stamp, reply]) == record["pin"],
                "inconsistent cancellation record")
        if job in s["jobs"]:
            self._job(job, "DEPLOY")
        if reply is not None:
            check_payload(CANCEL_RESULT, reply)
            require((reply["tenantId"], reply["jobId"], reply["requestEventId"]) ==
                    (self.tenant, job, request_id), "misdirected reply")
        return job, record

    def cancellation(self, request_id, checked_at):
        """Only a distinct request may observe a new cancellation outcome."""
        job, record = self._stop_record(request_id)
        if record["reply"] is not None:
            return deepcopy(record["reply"])
        row = self.state["jobs"].get(job)
        terminal = self.deployment_result(job)
        result, failure = "CANCELLED", None
        if terminal:
            result = "ALREADY_" + terminal["result"]
            failure = terminal["failureReason"]
        elif row and row["phase"] == "running":
            result, failure = "CANCEL_FAILED", "in-flight reconciliation required"
        else:
            require(row is None or row["phase"] == "waiting", "reconcile ambiguous deployment")
        payload = dict(tenantId=self.tenant, jobId=job, requestEventId=request_id,
                       checkedAt=checked_at, result=result, failureReason=failure)
        check_payload(CANCEL_RESULT, payload)
        record.update(reply=deepcopy(payload), pin=fingerprint([self.state["messages"][request_id]["stamp"], payload]))
        return payload

    def guard(self, job, writer, epoch):
        """Recheck before every write, including queued reconciliations."""
        s = self.state
        require(writer in WRITERS and type(epoch) is int and epoch == s["epoch"]
                and not s["teardowns"] and job not in s["stops"].values(), "blocked writer")
        row = self._job(job, "DEPLOY")
        require(not row.get("superseded") and row["phase"] in ("waiting", "running"), "inactive job")

    def _record_check(self, kind, job, checked):
        instant = check_time(checked)
        require(all(instant > check_time(t) for k, j, t in self.state["consumedChecks"]
                    if (k, j) == (kind, job)), "replayed API check")
        self.state["consumedChecks"].append([kind, job, instant.isoformat()])

    def _fresh(self, kind, job, fetch, now, proof=None, policy=LookupPolicy()):
        try:
            checked = check_api(kind, self.tenant, job, fetch, now, proof, policy=policy)
        except TenantDenied as denial:
            self._record_check(kind, job, denial.checked_at)
            if denial.action == "stop":
                self._job(job, kind)["superseded"] = True
            raise
        self._record_check(kind, job, checked)
        return checked

    def _authority(self, job, authority):
        units = addresses(self.tenant)
        require(units and authority["environment"] == "simulation", "no approved catalog entry")
        require(authority["lifecycle"][self.tenant]["currentJobId"] == job, "not the current job")
        check_open_failures(authority)
        for uid in units:
            key = "image:" + uid
            context(authority, authority["head"], [uid], key=key)
            # A matching lock alone cannot authorize a revoked image or an expired publication.
            approved(authority, key, history_for(authority, key)[-1]["value"], lab=True)

    def deploy(self, job, fetch, now, authority, *, retry=False, policy=LookupPolicy()):
        s = self.state
        epoch = s["epoch"]
        row = self._job(job, "DEPLOY")
        require(row["phase"] == "waiting" and not any(r["phase"] == "running"
                for r in s["jobs"].values()), "in progress or terminal")
        self.guard(job, "retry" if retry else "deploy", epoch)
        self._authority(job, authority)
        before = fingerprint(authority)
        self._fresh("DEPLOY", job, fetch, now, policy=policy)
        self.guard(job, "git", epoch)
        require(fingerprint(authority) == before and row["phase"] == "waiting", "authority changed")
        self._authority(job, authority)
        row.update(phase="running", epoch=epoch, authority=before)
        return epoch

    def recheck_write(self, job, writer, epoch, authority):
        self.guard(job, writer, epoch)
        row = self._job(job, "DEPLOY")
        require(row["phase"] == "running" and row["epoch"] == epoch
                and fingerprint(authority) == row["authority"], "changed lease")
        self._authority(job, authority)

    def verify(self, sample, steps):
        payload, files, auth, observed, review = sample
        check_payload(VERIFIED, payload)
        key = payload["evidenceId"]
        s = self.state
        require(key not in s["invalid"] and key not in s["evidence"], "burned or duplicate evidence")
        require(s["active"] is None, "invalidate previous evidence first")
        require(canonical(steps) == canonical(prerequisites(self.tenant, payload)), "handover incomplete")
        requests = check_gateway(payload, files, auth, observed, review)
        run = check_delivery(payload, auth, review)
        for previous in s["evidence"].values():
            require(run != previous["executionId"], "Gateway execution already used")
            require(set(requests).isdisjoint(previous["requests"]), "Gateway observations already used")
        if s["lastRevocation"]:
            revoked = check_time(s["lastRevocation"])
            traces = auth["gatewayReviews"][key]["traces"]
            require(all(check_time(trace[side]["checkedAt"]) >= revoked
                        for trace in traces.values() for side in ("regional", "central")),
                    "review predates invalidation")
        s["evidence"][key] = dict(payload=deepcopy(payload), executionId=run,
                                  proof=fingerprint(sample), head=auth["head"],
                                  requests=requests, prerequisites=fingerprint(steps), review=deepcopy(review))
        s["active"] = key
        s["epoch"] += 1

    def check_evidence(self, sample):
        """Verify the same reviewed bytes before archival and immediately before removal."""
        payload, _, auth, _, review = sample
        check_payload(VERIFIED, payload)
        key, s = payload["evidenceId"], self.state
        proof = s["evidence"].get(key)
        require(payload["tenantId"] == self.tenant == s["tenant"] and s["active"] == key
                and key not in s["invalid"] and proof and fingerprint(sample) == proof["proof"]
                and canonical(payload) == canonical(proof["payload"])
                and canonical(review) == canonical(proof["review"]) and auth["head"] == proof["head"]
                and proof["prerequisites"] == fingerprint(prerequisites(self.tenant, payload))
                and check_delivery(payload, auth, review) == proof["executionId"]
                and check_gateway(*sample) == proof["requests"], "corrupt or inactive evidence")

    def teardown(self, job, key, fetch, now, observe, fence, *, policy=LookupPolicy()):
        """Model the last serialized check, immediately before removal, never delete anything."""
        s = self.state
        row = self._job(job, "TEARDOWN")
        require(s["teardowns"] == [job] and row["phase"] == "waiting" and not row.get("superseded")
                and not any(r["phase"] == "running" for r in s["jobs"].values()),
                "ambiguous or running teardown")
        epoch = s["epoch"]
        require(s["active"] == key and key not in s["invalid"], "no valid evidence")
        proof = s["evidence"][key]
        require(check_time(now) >= check_time(proof["payload"]["verifiedAt"]), "future verification")
        observed_pin = proof["proof"]
        observed_at = now
        binding = fingerprint(proof)
        expected = dict(tenantId=self.tenant, jobId=job, epoch=epoch, exclusive=True,
                        blocked=list(WRITERS), inFlight=[], pendingMerges=[], autoSync=False,
                        handoverStillValid=True, tenantRechecked=True)

        def locked():
            require(s["active"] == key and s["epoch"] == epoch and key not in s["invalid"]
                    and self._notices_confirmed(),
                    "concurrent invalidation")
            require(canonical(fence()) == canonical(expected), "incomplete writer fence")
            require(s["active"] == key and s["epoch"] == epoch and key not in s["invalid"]
                    and s["teardowns"] == [job] and row["phase"] == "waiting" and not row.get("superseded")
                    and self._notices_confirmed() and binding == fingerprint(s["evidence"][key]), "changed before teardown")

        def compare(current):
            # Pin the original identity before calling out. Never revoke a replacement
            # registered by a concurrent observer or overwrite an earlier revocation.
            try:
                matches = fingerprint(current) == observed_pin
            except (TypeError, ValueError, RecursionError):
                matches = False
            if not matches:
                self._revoke(key, observed_at)
                raise ValueError("gateway proof changed, reverify and notify Tenant")
        def recheck(final=False):
            locked()
            current = observe()
            compare(current)
            # Complete even uncached Kustomize work before the final lock callback.
            with fresh_through_fence():
                self.check_evidence(current)
                if final:
                    locked()
                    compare(current)

        recheck()
        checked = self._fresh("TEARDOWN", job, fetch, now, deepcopy(proof["payload"]), policy)
        observed_at = max(now, checked, key=check_time)
        recheck(final=True)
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
        row.update(phase="done", result=deepcopy(payload), resultPin=fingerprint(payload))

    def _terminal(self, job, kind):
        row = self._job(job, kind)
        p = row["result"]
        if row["phase"] != "done":
            require(p is None and "resultPin" not in row, "ambiguous result")
            return None
        check_payload(RESULT, p)
        require((p["tenantId"], p["jobId"], p["jobType"]) == (self.tenant, job, kind)
                and row.get("resultPin") == fingerprint(p), "inconsistent stored result")
        return deepcopy(p)

    def deployment_result(self, job):
        """Independent EV-INF-01 redelivery, never a TEARDOWN result request."""
        if job not in self.state["jobs"]:
            return None
        return self._terminal(job, "DEPLOY")

    def resend(self, job):
        row = self.state["jobs"].get(job)
        if not row or row["kind"] != "TEARDOWN":
            return "reconcile"
        if row["phase"] in ("waiting", "running") and row["result"] is None:
            return "wait"
        if row["phase"] != "done" or not row["result"]:
            return "reconcile"
        return self._terminal(job, "TEARDOWN")


class Recovery:
    """Tenant-side specification only. Neither issues IDs nor publishes requests."""

    def __init__(self, tenant, job):
        check_payload(REQUEST, dict(tenantId=tenant, jobId=job, jobType="DEPLOY"))
        self.tenant, self.job = tenant, job
        self.result = self.next_job = None
        self.recovered_at = None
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
        elif self.recovered_at is None:
            self.recovered_at = p["recoveredAt"]
        self.events[event["eventId"]] = fingerprint(event)

    def redeploy(self, new_job, current):
        expected = dict(tenantId=self.tenant, currentJobId=self.job, status="FAILED",
                        stopped=False, registrationCancelled=False, ending=False, teardown=False,
                        locked=True, unusedJobId=new_job)
        require(self.result and self.result["result"] == "FAILED" and self.recovered_at is not None
                and not self.next_job and new_job != self.job and canonical(current) == canonical(expected),
                "redeployment not authorized")
        p = dict(tenantId=self.tenant, jobId=new_job, jobType="DEPLOY")
        check_payload(REQUEST, p)
        self.next_job = new_job
        return p
