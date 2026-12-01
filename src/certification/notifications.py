"""Persist the exact notification payload and reserve each HTTP attempt before POST."""
from copy import deepcopy
from uuid import uuid4

from teams_notifications.card import render_card
from teams_notifications.model import https_url
from teams_notifications.sender import deliver
from teams_notifications.transport import corporate_envelope, serialize
from watcher.__main__ import utc_now

from .consolidate import consolidate
from .orchestrator import TERMINAL, elapsed, select_entries


def prepare(store, execution_url, *, campaign_id=None, explicit=False):
    def update(state):
        for cid, entry in select_entries(state, campaign_id):
            ready = (not entry["plan"].get("waiting_targets")
                     and all(b["status"] in TERMINAL for b in entry["batches"].values()))
            interrupted = entry["phase"] == "INTERRUPTED"
            if not ready and not interrupted:
                continue
            if ready and not interrupted:
                entry["phase"] = "CLOSED"
            if entry["revision"] and not explicit:
                continue
            records = {bid: {**b.get("verified", {}), "run": b.get("run", {}), "status": b["status"]}
                       for bid, b in entry["batches"].items()}
            consolidated = consolidate(entry["plan"], records, partial=interrupted or any(not r.get("result") for r in records.values()),
                                       execution_url=execution_url, evidence_url=execution_url)
            if entry["checkout"].get("environment"):
                consolidated["environment"] = entry["checkout"]["environment"]
            # Hosting the same evidence in a different central run does not revise a certification.
            material = deepcopy(consolidated)
            material.pop("links", None)
            if material == entry.get("published_material"):
                continue
            revision = entry["revision"] + 1
            consolidated["revision"] = revision
            options = {"image_url": entry["checkout"]["image_url"]} if entry["checkout"].get("image_url") else {}
            payload = corporate_envelope(consolidated, render_card(consolidated, **options))
            serialize(payload)
            event = payload["event_id"]
            state["notifications"][event] = {
                "campaign_id": cid, "revision": revision, "status": "PREPARED",
                "payload": payload, "attempts": [],
            }
            entry.update(revision=revision, published_material=material, latest_event=event)
        return state
    return store.mutate(update)


def send_pending(store, config, webhook, *, event=None, retry_unknown=False, authorization=None):
    if not config["notifications_enabled"]:
        print("Envio desabilitado na configuração.")
        return
    _, _, state = store.snapshot()
    if event and event not in state["notifications"]:
        raise ValueError("Unknown notification event")
    ids = [event] if event else sorted(state["notifications"], key=lambda key: (
        state["notifications"][key]["campaign_id"], state["notifications"][key]["revision"],
    ))
    allowed = {"PREPARED"} | ({"FAILED", "BLOCKED"} if event else set())
    if event and retry_unknown:
        allowed |= {"UNKNOWN", "SENDING"}
    for identifier in ids:
        nonce = uuid4().hex

        def reserve(data):
            row = data["notifications"][identifier]
            recent = row["status"] == "SENDING" and elapsed(row["attempts"][-1]["started_at"], utc_now()) < 120
            if row["status"] in allowed and not recent:
                row.update(status="SENDING", reservation=nonce)
                row["attempts"].append({"started_at": utc_now(), "status": "SENDING"})
            return data

        row = store.mutate(reserve)["notifications"][identifier]
        if row.get("reservation") != nonce:
            continue
        report = deliver(row["payload"], webhook, transport=config["notification_transport"],
                         authorization=authorization)
        completed_at = utc_now()

        def record(data):
            current = data["notifications"][identifier]
            if current.get("reservation") == nonce:
                current["status"] = report["status"]
                current["attempts"][-1].update(report, completed_at=completed_at)
                del current["reservation"]
            return data

        store.mutate(record)
        print(f"{identifier} · {report['status']}")
        if report["status"] not in ("ACCEPTED", "DELIVERED"):
            return False
    return True


def confirm_delivery(store, event, evidence_url):
    https_url(evidence_url)

    def confirm(state):
        row = state["notifications"].get(event)
        if not row or row["status"] not in {"ACCEPTED", "UNKNOWN", "SENDING", "DELIVERED"}:
            raise ValueError("Confirmation requires an event with a prior send attempt")
        if row["status"] != "DELIVERED":
            if row["status"] == "SENDING" and elapsed(row["attempts"][-1]["started_at"], utc_now()) < 120:
                raise ValueError("Wait for the current send attempt to finish")
            row.update(status="DELIVERED", confirmation={"evidence_url": evidence_url, "recorded_at": utc_now()})
            row.pop("reservation", None)
        return state

    store.mutate(confirm)
