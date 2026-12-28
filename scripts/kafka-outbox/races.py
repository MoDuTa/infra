"""Observe overlapping Mileage transactions on three real PostgreSQL sessions."""

from concurrent.futures import ThreadPoolExecutor, wait
from time import monotonic

from contract import eligible, sample, topic_for, validate
from evidence import same


def _blockers(observer, owner, worker, task, independent):
    if independent:
        # The other rental must commit before the owner releases its lock.
        task.result(timeout=2)
    deadline = monotonic() + 2
    while monotonic() < deadline:
        blockers = observer.execute("SELECT pg_blocking_pids(%s) AS pids", (worker,)).fetchone()["pids"]
        if independent or owner in blockers:
            return blockers
        if task.done():
            task.result()  # Surface a database error before reporting a missing lock.
            raise RuntimeError("same rental completed while the first transaction was open")
        wait([task], timeout=0.01)
    raise TimeoutError("did not observe the first consumer blocking the second")


def run():
    import store
    from contract import theft_pair

    def consume(db, event):
        return store.consume(db, topic_for(event["tenantId"]), event["payload"]["rentalId"], event)

    def compete(event):
        with worker.transaction():
            return consume(worker, event)

    event = sample()
    pairs = {"same-event": (event, event), "theft-correction": theft_pair(),
             "independent": (sample(), sample())}
    observations = {}
    with store.connect() as owner, store.connect() as worker, store.connect() as observer, \
            ThreadPoolExecutor(max_workers=1) as pool:
        sessions = [db.info.backend_pid for db in (owner, worker, observer)]
        for name, (left, right) in pairs.items():
            events = [left, right]
            with owner.transaction():
                first = consume(owner, left)
                task = pool.submit(compete, right)
                blockers = _blockers(observer, sessions[0], sessions[1], task, name == "independent")
                during = [store.results(observer, item) for item in events]
            second = task.result(timeout=5)
            observations[name] = dict(events=events, sessions=sessions, blockers=blockers,
                                      decisions=[first, second], during=during,
                                      after=[store.results(observer, item) for item in events])
    verify(observations)
    return observations


def _state(first=None, correction=None):
    credit = correction or first
    return dict(firstId=first and first["eventId"], firstReason=first and first["payload"]["endReason"],
                correctionId=correction and correction["eventId"], correctionApplied=bool(correction),
                credits=int(bool(credit)), increments=int(bool(credit)), creditedEvent=credit and credit["eventId"])


def verify(results):
    """Recheck the persisted observations without database drivers or a live server."""
    if not isinstance(results, dict) or set(results) != {"same-event", "theft-correction", "independent"}:
        raise ValueError("incomplete concurrency cases")
    for name, row in results.items():
        left, right = row["events"]
        first, second = left["payload"], right["payload"]
        for event in (left, right):
            validate(topic_for(event["tenantId"]), event["payload"]["rentalId"], event)
        pids = row["sessions"]
        if len(pids) != 3 or len(set(pids)) != 3 or any(type(i) is not int or i <= 0 for i in pids):
            raise ValueError("expected three distinct PostgreSQL sessions")
        independent = name == "independent"
        correction = name == "theft-correction"
        duplicate = name == "same-event"
        if any((first[key] != second[key]) != independent for key in ("rentalId", "userId")):
            raise ValueError(f"wrong rental or user for {name}")
        if (left != right if duplicate else left["eventId"] == right["eventId"]):
            raise ValueError(f"wrong event identity for {name}")
        if (first["isCorrection"] or second["isCorrection"] != correction or not eligible(second)
                or (first["endReason"] != "THEFT_CONVERTED" if correction else not eligible(first))):
            raise ValueError(f"wrong concurrent inputs for {name}")
        final = _state(left, right if correction else None)
        expected = dict(blockers=[] if independent else [pids[0]],
                        decisions=["ineligible" if correction else "credited",
                                   "duplicate-business" if duplicate else "credited"],
                        during=[_state(), _state(right) if independent else _state()],
                        after=[final, _state(right) if independent else final])
        for key, values in expected.items():
            if not same(row[key], values):
                raise ValueError(f"inconsistent {name} {key}")
