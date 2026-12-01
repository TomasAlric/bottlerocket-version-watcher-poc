"""Operate Containers Products campaigns from the trusted GitHub workflow."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from watcher.contracts import digest
from watcher.__main__ import hosted_repository, trusted_context, write_json

from .config import load_config
from .github import GitHub, GitHubError
from .notifications import confirm_delivery, prepare, send_pending
from .orchestrator import edit_campaign, follow, install_plans, retry_dispatch, select_entries
from .plan import build_campaigns, refresh_waiting
from .state import State

COMMANDS = ("initialize", "preview", "start", "resume", "interrupt", "retry-dispatch",
            "retry-tests", "prepare-update", "notify", "retry-notification", "confirm-delivery", "scan", "drain")


def context(config):
    settings = config["github"]
    if not trusted_context(settings["control_branch"]):
        raise ValueError("Use the configured control branch in GitHub Actions")
    if (os.environ.get("WATCHER_CONTROL_BRANCH") != settings["control_branch"]
            or os.environ.get("WATCHER_STATE_BRANCH") != settings["state_branch"]):
        raise ValueError("Match the branch variables to config/certification.json")
    if settings["api_url"].rstrip("/") != os.environ.get("GITHUB_API_URL", "").rstrip("/"):
        raise ValueError("Match the configured GitHub API URL to the Actions instance")
    repository = hosted_repository()
    return repository


def run(args, store, config, execution_url):
    operation = args.operation
    if operation == "initialize":
        print(f"Estado inicializado · {store.initialize()}")
        return
    head, catalog, state = store.snapshot()
    if state is None and operation == "preview" and args.selection != "incremental":
        state = {"baseline": sorted(catalog["requests"]), "campaigns": {}}
    if state is None:
        if operation in ("scan", "drain"):
            print("Inicialize o estado para planejar campanhas.")
            return
        raise ValueError("Initialize certification state first")

    if operation == "confirm-delivery":
        confirm_delivery(store, args.event, args.evidence_url)
        return
    if operation in ("notify", "retry-notification", "drain"):
        retry = operation == "retry-notification"
        if retry and os.environ.get("CERTIFICATION_FLOW_DEDUP") != "true":
            raise ValueError("An ambiguous retry requires configured flow deduplication")
        delivered = send_pending(
            store, config, os.environ.get("TEAMS_WEBHOOK_URL"), event=args.event or None, retry_unknown=retry,
            authorization=os.environ.get("TEAMS_WEBHOOK_AUTHORIZATION"),
        )
        if delivered is False:
            raise ValueError("Notification needs attention. Review its recorded transport status.")
        return

    pat = os.environ.get("CERTIFICATION_GITHUB_PAT")
    if config["dispatch_enabled"] and not pat and operation in (
        "start", "scan", "resume", "retry-dispatch", "retry-tests",
    ):
        raise ValueError("Configure CERTIFICATION_GITHUB_PAT before enabling dispatch")
    client = GitHub(config["github"]["api_url"], config["github"]["api_version"], pat)
    if operation in ("preview", "start", "scan"):
        existing = {cid: entry["plan"] for cid, entry in state["campaigns"].items()}
        plans = build_campaigns(
            catalog, config, baseline=state["baseline"], campaigns=existing.values(),
            resolve_executor=client.resolve_executor, selection=args.selection,
            versions=args.versions.split(), request_ids=args.requests.split(), operation_id=args.operation_id or None,
        )
        for plan in plans:
            plan.setdefault("catalog_sha", head)
        if operation == "preview":
            write_json(args.output / "plan.json", {"catalog_sha": head, "campaigns": plans})
            print(f"{len(plans)} campanha(s) planejada(s) na prévia.")
            return
        install_plans(store, plans, existing, config)
    elif operation in ("resume", "interrupt", "retry-tests"):
        state = edit_campaign(store, args.campaign, operation, args.operation_id)
        if operation == "resume":
            existing = {cid: entry["plan"] for cid, entry in state["campaigns"].items()}
            amended = refresh_waiting(existing[args.campaign], catalog, state["baseline"], config["limits"])
            if amended:
                install_plans(store, [amended], existing, config)
    elif operation == "retry-dispatch":
        if not config["dispatch_enabled"]:
            raise ValueError("Enable dispatch before retrying a batch")
        retry_dispatch(store, client, args.campaign, args.batch, config["limits"])

    campaign_id = args.campaign
    if operation == "retry-tests":
        campaign_id = "campaign-" + digest([args.campaign, args.operation_id])
    if operation not in ("interrupt", "prepare-update"):
        follow(store, client, config, campaign_id=campaign_id, once=operation == "scan")
    state = prepare(store, execution_url, campaign_id=campaign_id,
                    explicit=operation in ("interrupt", "prepare-update"))
    selected = dict(select_entries(state, campaign_id))
    write_json(args.output / "campaigns.json", selected)
    for cid, entry in selected.items():
        details = ", ".join(f"{bid} {b['status']}" for bid, b in entry["batches"].items())
        waiting = len(entry["plan"].get("waiting_targets", {}))
        print(f"{cid} · {entry['phase']} · {waiting} alvos aguardando solicitação · {details}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=COMMANDS)
    parser.add_argument("--selection", choices=("incremental", "backlog", "regression"), default="incremental")
    parser.add_argument("--versions", default="")
    parser.add_argument("--requests", default="")
    parser.add_argument("--operation-id")
    parser.add_argument("--campaign")
    parser.add_argument("--batch")
    parser.add_argument("--event")
    parser.add_argument("--evidence-url")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.operation in ("resume", "interrupt", "retry-dispatch", "retry-tests", "prepare-update") and not args.campaign:
        parser.error("Select a campaign")
    if args.operation == "retry-dispatch" and not args.batch:
        parser.error("Select a batch")
    if args.operation == "retry-tests" and not args.operation_id:
        parser.error("Provide a unique operation ID")
    if args.operation in ("notify", "retry-notification") and not args.event:
        parser.error("Select a notification event")
    if args.operation == "confirm-delivery" and not (args.event and args.evidence_url):
        parser.error("Select an event and provide the verified publication evidence URL")
    try:
        config = load_config()
        repository = context(config)
        token = os.environ.get("GH_TOKEN")
        if not token:
            raise ValueError("The workflow requires its repository token")
        control_ref = f"refs/heads/{config['github']['state_branch']}"
        execution_url = f"{repository}/actions/runs/{int(os.environ['GITHUB_RUN_ID'])}/attempts/{int(os.environ['GITHUB_RUN_ATTEMPT'])}"
        args.output.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="certification-state-") as path:
            store = State(Path(path), repository + ".git", control_ref, token, repository.lower())
            run(args, store, config, execution_url)
    except (ValueError, GitHubError, OSError, subprocess.CalledProcessError, KeyError) as error:
        # API errors expose only sanitized metadata. Keep process failures out of public logs.
        print("Falha na certificação.", str(error) if isinstance(error, (ValueError, GitHubError))
              else type(error).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
