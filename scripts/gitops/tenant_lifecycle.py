"""In-memory contract rehearsal. No Kafka client, API client, workload writer or persistent store."""

from copy import deepcopy

from catalog import TENANTS, UNITS, require
from ledger import attempt_key, check_open_failures
from policy import approved, canonical, fingerprint, fresh_through_fence, integer, parse, string
from release import context, history_for
from tenant_access import check_replacement, check_restoration, detail_outcome, review_current, scope
from tenant_checks import LookupPolicy, TenantDenied, check_api, check_gateway
from tenant_evidence import check_delivery
from tenant_events import TOPICS, check_payload, check_time, validate_event
from tenant_handover import required_access
from vault_rotation import check_retirement
from waiting import check_receipt

REQUEST, CANCEL, RESEND, RESULT, RECOVERED, CANCEL_RESULT, VERIFIED, INVALID = TOPICS
WRITERS = ("deploy", "retry", "git", "merge", "argocd", "vso", "secret", "serviceaccount", "vault")


def addresses(tenant):
    return sorted(uid for uid, unit in UNITS.items() if TENANTS.get(unit.role) == tenant)


def prerequisites(tenant, payload):
    """Required independent observations, in order. Only a rehearsal uses this as a fixture."""
    regional = addresses(tenant)
    require(regional and payload["tenantId"] == tenant, "unregistered tenant")
    units = sorted(regional + [uid for uid, u in UNITS.items() if u.role == "central" and u.db])
    if payload["verificationType"] == "NEVER_DEPLOYED":
        # There is no Rental preservation, handover or switch to attest to.
        steps = [dict(phase="cancelled", tenantId=tenant, confirmed=True),
                 dict(phase="absent", deploymentEvidenceId=payload["deploymentEvidenceId"])]
    else:
        steps = [dict(phase="preserved", transferred=units, retained=True),
                 dict(phase="settled", reconciled=units, cleanupComplete=True),
                 dict(phase="handover", detailSource="CENTRAL", endAppliedNo=payload["endAppliedNo"],
                      verifyRound=payload["verifyRound"])]
    return steps + [
        *[dict(phase="gateway", podUid=row["podUid"], configVersion=row["configVersion"], ready=True)
          for row in payload["gatewayResults"]],
    ]


class Lifecycle:
    """One simulation per tenant. A trusted external checkpoint is needed after a restart."""

    def __init__(self, tenant):
        check_payload(REQUEST, dict(tenantId=tenant, jobId="registration", jobType="DEPLOY"))
        self.tenant = tenant
        self.state = dict(version=4, tenant=tenant, jobs={}, stops={}, teardowns=[], messages={},
                          evidence={}, invalid={}, notices={}, active=None, lastRevocation=None,
                          lastEvidence=None, accessChanges={}, consumedChecks=[], epoch=0)

    def checkpoint(self):
        return canonical(self.state), fingerprint(self.state)

    @classmethod
    def restart(cls, text, expected):
        try:
            data = parse(text)
            require(fingerprint(data) == expected, "untrusted or stale checkpoint")
            obj = cls(data["tenant"])
            require(set(data) == set(obj.state) and integer(data["version"]) == 4,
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
        runs, observations = set(), set()
        for key, proof in s["evidence"].items():
            p = proof["payload"]
            check_payload(VERIFIED, p)
            require(key == p["evidenceId"] and self.tenant == p["tenantId"]
                    and p["observationId"] not in observations, "invalid evidence index")
            observations.add(p["observationId"])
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
        require((s["lastEvidence"] in s["evidence"] if s["evidence"] else s["lastEvidence"] is None)
                and (not active or s["lastEvidence"] == s["active"]), "lost evidence chain")
        for key, change in s["accessChanges"].items():
            require(key in s["invalid"] and key in s["evidence"], "unbound history change")
            if "decision" in change or "decisions" in change:
                history = change["decisions"]
                require(type(history) is list and history and canonical(change["decision"]) == canonical(history[-1])
                        and history[-1]["jobId"] in s["teardowns"], "missing access decision history")
                for index, entry in enumerate(history):
                    review_current(s["evidence"][key], entry, s["notices"][key]["at"], history[:index])
        for key, notice in s["invalid"].items():
            if notice and notice["reason"] == "HISTORY_ACCESS_CHANGED" and key in s["evidence"]:
                require(key in s["accessChanges"], "missing history access hold")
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
            for job in s["teardowns"]:
                row = s["jobs"][job]
                if row["phase"] == "waiting":
                    row["needsReapproval"] = True
            s["epoch"] += 1

    def access_changed(self, key, when):
        """Block before notifying Tenant, including an unexpected central 404."""
        s = self.state
        require(s["active"] == key and key in s["evidence"], "inactive evidence")
        payload = s["evidence"][key]["payload"]
        require(payload["verificationType"] in ("WITH_HISTORY", "EXPIRED_ONLY")
                and check_time(when) >= check_time(payload["verifiedAt"]), "invalid history change")
        self._revoke(key, when)
        s["accessChanges"][key] = {}

    def record_access(self, key, decision):
        """Independent local input. Missing or inconclusive records leave the hold in place."""
        s = self.state
        change = s["accessChanges"].get(key)
        require(s["lastEvidence"] == key and s["active"] is None and key in s["invalid"]
                and len(s["teardowns"]) == 1 and change is not None
                and not {"recoveryStarted", "restored", "roundInvalidatedAt"}.intersection(change)
                and type(decision) is dict, "unexpected linkage decision")
        job, = s["teardowns"]
        row = self._job(job, "TEARDOWN")
        prior = change.get("decisions", [])
        record = deepcopy(decision)
        if not prior:
            # The original single-decision collector used the only waiting job.
            record.setdefault("jobId", job)
        require(record.get("jobId") == job and row["phase"] == "waiting" and not row.get("superseded"),
                "wrong access decision job")
        review_current(s["evidence"][key], record, s["notices"][key]["at"], prior)
        change.setdefault("decisions", []).append(record)
        change["decision"] = deepcopy(record)
        s["epoch"] += 1

    def recheck_detail(self, key, result, *, confirmed_unavailable=False):
        """Model the #375 proposal without an API client or any user/session identifiers."""
        s = self.state
        require(s["active"] == key and key in s["evidence"], "inactive evidence")
        proof = s["evidence"][key]
        # Fail closed even if the observation is incomplete. Never persist raw responses.
        s["epoch"] += 1
        proof["detailHold"] = True
        outcome = detail_outcome(proof, result)
        at = result["checkedAt"]
        require("detailCheckedAt" not in proof or check_time(at) > check_time(proof["detailCheckedAt"]),
                "stale citizen recheck")
        if confirmed_unavailable:
            require(confirmed_unavailable is True and outcome == "CHECK_AUTH",
                    "unrelated operator confirmation")
            outcome = "HISTORY_ACCESS_CHANGED"
        proof.update(detailCheckedAt=at, detailHold=outcome != "KEEP")
        if outcome == "HISTORY_ACCESS_CHANGED":
            self.access_changed(key, at)
        return outcome

    def regional_recovery(self, key, rollout, receipt):
        s = self.state
        change = s["accessChanges"].get(key, {})
        require(s["lastEvidence"] == key and "decision" in change and "restored" not in change,
                "no pending restoration")
        try:
            check_receipt(change, rollout[1], "ACTIVE")
            restored = check_restoration(s["evidence"][key], change["decision"], rollout, receipt)
        except (KeyError, IndexError, AttributeError, TypeError):
            raise ValueError("incomplete recovery observations") from None
        change["restored"] = restored

    def record_round_invalidation(self, key, record):
        """Rental owns reversal. No internal request or write is made here."""
        s = self.state
        change = s["accessChanges"].get(key, {})
        require(s["lastEvidence"] == key and "restored" in change and "roundInvalidatedAt" not in change,
                "both Gateway recoveries must be verified first")
        when = record.get("invalidatedAt")
        expected = dict(scope(s["evidence"][key]["payload"]), invalidatedAt=when, isSwitched=False)
        require(canonical(expected) == canonical(record)
                and check_time(when) >= check_time(change["restored"]["checkedAt"]), "wrong Rental reversal")
        change["roundInvalidatedAt"] = when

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
        if key in s["accessChanges"]:
            require(p["reason"] == "HISTORY_ACCESS_CHANGED", "wrong history change reason")
        history_change = key in s["evidence"] and p["reason"] == "HISTORY_ACCESS_CHANGED"
        if history_change:
            require(original["verificationType"] in ("WITH_HISTORY", "EXPIRED_ONLY"), "invalid history change")
        self._revoke(key, p["invalidatedAt"])
        if s["invalid"][key] is None:
            notice = s["notices"][key]
            require(p["invalidatedAt"] == notice["at"], "changed revocation time")
            # The proof may already be blocked locally before the cause is confirmed.
            if history_change:
                s["accessChanges"].setdefault(key, {})
            notice["eventId"] = eid
            s["invalid"][key] = deepcopy(p)
        require(s["invalid"][key] == p, "conflicting invalidation")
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
            elif kind == "TEARDOWN" and denial.reason == "EVIDENCE_INVALIDATED":
                self._revoke(proof["evidenceId"], denial.checked_at)
            elif kind == "TEARDOWN" and denial.reason == "REAPPROVAL_REQUIRED":
                self._job(job, kind)["needsReapproval"] = True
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

    def completion(self, event, sample, steps):
        """Model EV-INF-04 delivery. A delayed or duplicate completion grants no new authority."""
        validate_event(VERIFIED, self.tenant, event)
        s, payload, eid = self.state, event["payload"], event["eventId"]
        stamp, key = fingerprint([VERIFIED, event]), payload["evidenceId"]
        prior = s["messages"].get(eid)
        require(not prior or prior["stamp"] == stamp, "event ID collision")
        if key in s["invalid"]:
            answer = "invalidated-before-completion"
        elif key in s["evidence"]:
            require(canonical(payload) == canonical(s["evidence"][key]["payload"]), "evidence ID collision")
            answer = "duplicate"
        else:
            require(not prior and sample and canonical(payload) == canonical(sample[0]),
                    "completion does not match independent verification")
            self.verify(sample, steps)
            answer = "verified"
        s["messages"].setdefault(eid, dict(stamp=stamp, answer=answer))
        return answer

    def _check_local_deployments(self, payload, receipt):
        """A delayed deployment request or a known execution contradicts an empty inventory."""
        if payload["verificationType"] != "NEVER_DEPLOYED":
            return
        cancelled = {j["jobId"] for j in receipt["comparison"]["deployment"]["jobs"]}
        confirmed = set()
        for eid in self.state["stops"]:
            job, record = self._stop_record(eid)
            if record["reply"] and record["reply"]["result"] == "CANCELLED":
                confirmed.add(job)
        for job, row in self.state["jobs"].items():
            if row["kind"] == "DEPLOY":
                require(job in cancelled and row["phase"] == "waiting" and job in confirmed,
                        "unreconciled local deployment")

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
        receipt = auth["gatewayReviews"][key]
        self._check_local_deployments(payload, receipt)
        history_ref = receipt["accessCheck"]["historyRef"]
        handover = receipt["comparison"]["handover"]
        for previous in s["evidence"].values():
            require(run != previous["executionId"], "Gateway execution already used")
            require(set(requests).isdisjoint(previous["requests"]), "Gateway observations already used")
            require(payload["observationId"] != previous["payload"]["observationId"], "reused observation ID")
        if s["lastRevocation"]:
            revoked = check_time(s["lastRevocation"])
            previous = s["lastEvidence"]
            change = s["accessChanges"].get(previous)
            if change and "decision" in change:
                require(s["teardowns"] == [change["decision"]["jobId"]], "changed revalidation job")
                revoked = max(revoked, check_time(change["decision"]["checkedAt"]))
            traces = receipt["traces"]
            require(check_time(receipt["observation"]["checkedAt"]) >= revoked
                    and all(check_time(trace[side]["checkedAt"]) >= revoked
                        for trace in traces.values() for side in ("regional", "central", "other")),
                    "review predates invalidation or citizen check")
            check_replacement(s["evidence"][previous], s["invalid"][previous], change,
                              payload, history_ref, handover, auth)
            if change and change.get("decision", {}).get("finding") == "ALL_WITHDRAWN":
                check_receipt(change, auth, "BLOCKED")
        s["evidence"][key] = dict(payload=deepcopy(payload), executionId=run,
                                  attempt=attempt_key(auth["history"][observed["key"]][-1]),
                                  historyRef=history_ref, handover=fingerprint(handover),
                                  proof=fingerprint(sample), head=auth["head"],
                                  requests=requests, prerequisites=fingerprint(steps), review=deepcopy(review))
        s["active"] = key
        s["lastEvidence"] = key
        s["epoch"] += 1

    def check_evidence(self, sample, as_of=None):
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
                and check_gateway(*sample, as_of=as_of) == proof["requests"], "corrupt or inactive evidence")
        self._check_local_deployments(payload, auth["gatewayReviews"][key])

    def reapprove(self, job, decision):
        """Independent record of Tenant's explicit decision, separate from the fresh GET."""
        s = self.state
        row = self._job(job, "TEARDOWN")
        require(row.get("needsReapproval") and row["phase"] == "waiting" and not row.get("superseded")
                and s["active"] and self._notices_confirmed() and s["teardowns"] == [job],
                "no reapprovable job")
        payload = s["evidence"][s["active"]]["payload"]
        when = decision.get("approvedAt")
        expected = dict(scope(payload), jobId=job, phase="WAITING", explicit=True, approvedAt=when)
        require(canonical(decision) == canonical(expected)
                and check_time(when) >= check_time(payload["verifiedAt"])
                and all(check_time(when) > check_time(a["approvedAt"]) for a in row.get("approvals", []))
                and all(check_time(when) >= check_time(t) for k, j, t in s["consumedChecks"]
                        if (k, j) == ("TEARDOWN", job)), "unrelated reapproval")
        row.setdefault("approvals", []).append(deepcopy(expected))
        row["needsReapproval"] = False
        s["epoch"] += 1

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
        require(not proof.get("detailHold") and ("detailCheckedAt" not in proof
                or check_time(proof["detailCheckedAt"]) <= check_time(now)), "citizen recheck pending")
        observed_pin = proof["proof"]
        observed_at = now
        binding = fingerprint(proof)
        job_pin = fingerprint(row)
        current = proof["payload"]
        if row.get("approvals"):
            latest = row["approvals"][-1]
            require(latest["evidenceId"] == key and check_time(latest["approvedAt"]) <= check_time(now),
                    "stale or future reapproval")
        require(not row.get("needsReapproval"), "explicit Tenant reapproval required")
        expected = dict(tenantId=self.tenant, jobId=job, epoch=epoch, exclusive=True,
                        blocked=list(WRITERS), inFlight=[], pendingMerges=[], autoSync=False,
                        handoverStillValid=True, tenantRechecked=True,
                        currentBasis=dict(scope(current), observationId=current["observationId"],
                                          deploymentEvidenceId=current["deploymentEvidenceId"],
                                          historyRef=proof["historyRef"], independentlyRechecked=True,
                                          checkedAt=now, **required_access(current["verificationType"])))

        def locked():
            require(s["active"] == key and s["epoch"] == epoch and key not in s["invalid"]
                    and self._notices_confirmed(),
                    "concurrent invalidation")
            lease = fence()
            require(isinstance(lease, dict), "missing writer fence")
            basis = lease.get("currentBasis")
            changed = isinstance(basis, dict) and (
                (current["verificationType"] == "WITH_HISTORY" and basis.get("hasViewableRides") is False)
                or (current["verificationType"] == "EXPIRED_ONLY" and basis.get("hasLinkedRides") is False))
            if (lease.get("historyAccessChanged") is True or changed) and s["active"] == key:
                self.access_changed(key, observed_at)
                raise ValueError("citizen access changed")
            # Only the time advances after the fresh GET. Keep every original
            # approval, evidence, writer and epoch binding across the call.
            expected["currentBasis"]["checkedAt"] = observed_at
            require(canonical(lease) == canonical(expected), "incomplete writer fence")
            require(s["active"] == key and s["epoch"] == epoch and key not in s["invalid"]
                    and s["jobs"].get(job) is row and fingerprint(row) == job_pin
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
                self.check_evidence(current, as_of=observed_at)
                if final:
                    locked()
                    compare(current)
                    self._check_local_deployments(current[0], current[2]["gatewayReviews"][key])

        recheck()
        checked = self._fresh("TEARDOWN", job, fetch, now, deepcopy(proof["payload"]), policy)
        if row.get("approvals"):
            require(check_time(checked) >= check_time(row["approvals"][-1]["approvedAt"]),
                    "approval response predates reapproval")
        require(check_time(checked) >= check_time(now), "Tenant approval clock moved backwards")
        observed_at = checked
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
