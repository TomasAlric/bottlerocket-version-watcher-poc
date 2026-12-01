"""Short Git transactions around remote dispatch and evidence collection."""
import copy
import time
from datetime import datetime
from uuid import uuid4

from watcher.__main__ import utc_now
from watcher.contracts import digest

from .github import GitHubError
from .plan import validate_batch

ACTIVE = {"DISPATCHING", "ASSOCIATED", "AWAITING_ARTIFACT"}
TERMINAL = {"COLLECTED", "INCONCLUSIVE", "DISPATCH_REJECTED"}


def elapsed(start, now):
    return (datetime.fromisoformat(now) - datetime.fromisoformat(start)).total_seconds()


def install_plans(store, plans, previous, config):
    def add(state):
        if {cid: entry["plan"] for cid, entry in state["campaigns"].items()} != previous:
            raise ValueError("Campaigns changed during planning. Run planning again.")
        for plan in plans:
            key = plan["campaign_id"]
            entry = state["campaigns"].setdefault(key, {
                "batches": {}, "phase": "OPEN", "revision": 0,
                "checkout": {"image_url": config.get("image_url"), "environment": config.get("environment")},
            })
            entry["plan"] = plan
            for batch in plan["batches"]:
                entry["batches"].setdefault(batch["batch_id"], {"status": "PLANNED"})
        return state
    if plans:
        store.mutate(add)


def select_entries(state, campaign_id=None):
    if campaign_id:
        if campaign_id not in state["campaigns"]:
            raise ValueError("Unknown campaign")
        return [(campaign_id, state["campaigns"][campaign_id])]
    return list(state["campaigns"].items())


def edit_campaign(store, campaign_id, action, operation_id=None):
    def edit(state):
        key, campaign = select_entries(state, campaign_id)[0]
        if action == "interrupt":
            campaign["phase"] = "INTERRUPTED"
        elif action == "resume":
            campaign["phase"] = "OPEN"
            for entry in campaign["batches"].values():
                if entry["status"] == "INCONCLUSIVE" and entry.get("run"):
                    entry["status"] = "ASSOCIATED"
        elif action == "retry-tests":
            if campaign["phase"] != "CLOSED" or any(
                entry["status"] not in TERMINAL for entry in campaign["batches"].values()
            ):
                raise ValueError("Repeat tests only after the original work is resolved")
            identifier = "campaign-" + digest([key, operation_id])
            if identifier in state["campaigns"]:
                return state
            plan = copy.deepcopy(campaign["plan"])
            plan["campaign_id"] = identifier
            plan["operation_id"] = operation_id
            for batch in plan["batches"]:
                batch["campaign_id"] = identifier
                batch["attempt"] += 1
                batch["batch_id"] = "batch-" + digest([identifier, batch["batch_id"]])
            state["campaigns"][identifier] = {
                "phase": "OPEN", "revision": 0, "plan": plan,
                "checkout": copy.deepcopy(campaign.get("checkout", {})),
                "batches": {b["batch_id"]: {"status": "PLANNED"} for b in plan["batches"]},
            }
        return state
    return store.mutate(edit)


def put_batch(store, cid, bid, expected, update):
    def edit(state):
        entry = state["campaigns"][cid]["batches"][bid]
        if entry == expected:
            entry.update(update)
        return state
    return store.mutate(edit)["campaigns"][cid]["batches"][bid]


def reserve_dispatch(store, cid, bid, limits, now):
    nonce = uuid4().hex

    def reserve(state):
        campaign = state["campaigns"][cid]
        entry = campaign["batches"][bid]
        active = sum(record["status"] in ACTIVE for other in state["campaigns"].values()
                     for record in other["batches"].values())
        if (campaign["phase"] == "OPEN" and entry["status"] == "PLANNED"
                and active < limits["max_parallel"]):
            entry.update(status="DISPATCHING", reservation=nonce, last_dispatch_at=now)
            entry.setdefault("requested_at", now)
            entry.setdefault("dispatch_windows", []).append(now)
        return state

    entry = store.mutate(reserve)["campaigns"][cid]["batches"][bid]
    return entry if entry.get("reservation") == nonce else None


def dispatch(store, client, cid, batch, limits, now):
    validate_batch(batch)
    bid = batch["batch_id"]
    entry = reserve_dispatch(store, cid, bid, limits, now)
    if not entry:
        return
    try:
        run_id = client.dispatch(batch)
    except ValueError:
        put_batch(store, cid, bid, entry, {"status": "DISPATCH_REJECTED", "evidence_issue": "INVALID_EXECUTOR_REF"})
    except GitHubError as error:
        definite = error.status in (400, 401, 403, 404, 409, 422) and not error.retry_after
        put_batch(store, cid, bid, entry, {"dispatch_http": error.status,
                  "status": "DISPATCH_REJECTED" if definite else "DISPATCHING"})
        if not definite and error.retry_after:
            raise
    else:
        if run_id is not None:
            put_batch(store, cid, bid, entry, {"dispatch_run_id": run_id, "run_id": run_id, "matched_window": now, "status": "ASSOCIATED"})


def observe(store, client, cid, batch, entry, limits, now):
    bid = batch["batch_id"]
    matched_window = entry.get("matched_window", entry["requested_at"])
    if "run_id" in entry:
        run = client.get_run(batch, entry["run_id"], matched_window)
    else:
        run, matched_window = recover_run(client, batch, entry)
    if not run:
        return
    status = {"run_id": run["id"], "run": run, "matched_window": matched_window, "status": "ASSOCIATED"}
    admitted = None
    if run["status"] == "completed":
        for window in entry.get("dispatch_windows") or [matched_window]:
            admitted = client.admitted_run(batch, window)
            if admitted:
                run = admitted
                status.update(run_id=run["id"], run=run, matched_window=window)
                break
    if run["status"] == "completed":
        status["first_completed_seen"] = entry.get("first_completed_seen", now)
        try:
            verified = client.collect(batch, run) if admitted else None
        except ValueError:
            status.update(status="INCONCLUSIVE", evidence_issue="INVALID_RESULT")
        else:
            if verified:
                status.update(status="COLLECTED", verified=verified, evidence_issue=None)
            elif elapsed(status["first_completed_seen"], now) >= limits["artifact_grace_seconds"]:
                status.update(status="INCONCLUSIVE", evidence_issue="ARTIFACT_UNAVAILABLE" if admitted else "ADMISSION_UNAVAILABLE")
            else:
                status.update(status="AWAITING_ARTIFACT")
    put_batch(store, cid, bid, entry, status)


def step(store, client, config, *, campaign_id=None):
    _, _, state = store.snapshot()
    limits = config["limits"]
    for cid, campaign in select_entries(state, campaign_id):
        for batch in campaign["plan"]["batches"]:
            bid = batch["batch_id"]
            entry = campaign["batches"][bid]
            if entry["status"] in ACTIVE:
                observe(store, client, cid, batch, entry, limits, utc_now())
            elif entry["status"] == "PLANNED" and campaign["phase"] == "OPEN" and config["dispatch_enabled"]:
                dispatch(store, client, cid, batch, limits, utc_now())


def follow(store, client, config, *, campaign_id=None, once=False):
    limits = config["limits"]
    deadline = time.monotonic() + limits["timeout_seconds"]
    while True:
        delay = limits["poll_interval_seconds"]
        try:
            step(store, client, config, campaign_id=campaign_id)
        except GitHubError as error:
            if not (error.retry_after or error.status is None or error.status >= 500):
                raise
            delay = max(delay, error.retry_after or 0)
        _, _, state = store.snapshot()
        active = any(entry["status"] in ACTIVE
                     for _, c in select_entries(state, campaign_id) for entry in c["batches"].values())
        if once or not active:
            return
        if time.monotonic() + delay >= deadline:
            def record_deadline(data):
                for _, campaign in select_entries(data, campaign_id):
                    if any(entry["status"] in ACTIVE for entry in campaign["batches"].values()):
                        campaign["tracking_deadline_at"] = utc_now()
                return data
            store.mutate(record_deadline)
            print("Prazo de acompanhamento atingido. As associações ficam disponíveis para retomada.")
            return
        time.sleep(delay)

def recover_run(client, batch, entry):
    candidates = {}
    for window in entry.get("dispatch_windows") or [entry["requested_at"]]:
        run = client.recover(batch, window)
        if run:
            candidates[run["id"]] = (run, window)
    if len(candidates) > 1:
        for window in entry.get("dispatch_windows", [entry["requested_at"]]):
            admitted = client.admitted_run(batch, window)
            if admitted:
                return admitted, window
        raise ValueError("Multiple runs match this batch. Inspect the module admission record.")
    return next(iter(candidates.values()), (None, None))


def retry_dispatch(store, client, cid, batch_id, limits):
    _, _, state = store.snapshot()
    _, campaign = select_entries(state, cid)[0]
    if campaign["phase"] == "INTERRUPTED":
        raise ValueError("Resume the campaign before retrying dispatch")
    entry = campaign["batches"].get(batch_id)
    if not entry or entry["status"] not in {"DISPATCHING", "DISPATCH_REJECTED"} or "run_id" in entry:
        raise ValueError("The selected batch has no retryable dispatch")
    now = utc_now()
    if elapsed(entry["last_dispatch_at"], now) < max(120, limits["timeout_seconds"]):
        raise ValueError("Allow the dispatch recovery window before retrying")
    batch = next(item for item in campaign["plan"]["batches"] if item["batch_id"] == batch_id)
    run, window = recover_run(client, batch, entry)
    if run:
        put_batch(store, cid, batch_id, entry,
                  {"status": "ASSOCIATED", "run_id": run["id"], "run": run, "matched_window": window})
    else:
        # The module-side admission ref prevents two runs with this key from executing.
        def reopen(state):
            campaign = state["campaigns"][cid]
            if campaign["batches"][batch_id] == entry and campaign["phase"] != "INTERRUPTED":
                campaign["batches"][batch_id]["status"] = "PLANNED"
                campaign["phase"] = "OPEN"
            return state
        store.mutate(reopen)
        dispatch(store, client, cid, batch, limits, utc_now())
