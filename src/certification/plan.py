"""Freeze eligible watcher requests into version-specific certification campaigns."""

import argparse
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import json
import re

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from .config import ROOT
from watcher.contracts import digest, validate_request


BATCH_SCHEMA = json.loads((ROOT / "schemas/certification-batch-request-v1.json").read_bytes())
COMMON_SCHEMA = Resource.from_contents(json.loads((ROOT / "schemas/common-v1.json").read_bytes()))
BATCH_VALIDATOR = Draft202012Validator(
    BATCH_SCHEMA, registry=Registry().with_resource("common-v1.json", COMMON_SCHEMA),
)
MAX_REQUEST_BYTES = 64_000


def validate_batch(batch):
    error = next(BATCH_VALIDATOR.iter_errors(batch), None)
    if error:
        raise ValueError(f"Invalid certification batch at {error.json_path} ({error.validator})")
    targets = batch["targets"]
    if len({item["request_id"] for item in targets}) != len(targets):
        raise ValueError("Batch contains duplicate watcher request IDs")
    if len({digest(item["target"]) for item in targets}) != len(targets):
        raise ValueError("Batch contains duplicate target identities")
    if len({(item["target"]["bottlerocket_version"], item["target"]["orchestrator"], item["target"]["scenario"])
            for item in targets}) != 1:
        raise ValueError("Batch must contain a single Bottlerocket version, product and scenario")
    if len(json.dumps(batch, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_REQUEST_BYTES:
        raise ValueError("Dispatch request is too large. Reduce max_targets_per_batch.")


def eligible_requests(catalog):
    """Return current AWS-confirmed requests without altering the catalog."""
    current = {}
    for entry in catalog["combinations"].values():
        row = entry["current"]
        request_id = row.get("request_id")
        if (not entry["active"] or not request_id
                or row["eligibility"]["status"] != "CONFIRMED"
                or row["availability"]["status"] != "CONFIRMED"):
            continue
        stored = catalog["requests"].get(request_id)
        if stored is None:
            raise ValueError("An eligible combination references an unknown watcher request")
        request = stored["request"]
        if request["mode"] != "aws-read-only":
            continue
        validate_request(request)
        if request["target"] != row["target"] or request["request_id"] != request_id:
            raise ValueError("Watcher request and current combination disagree")
        if request["target"]["bottlerocket_version"] in catalog["window"]:
            current[request_id] = request
    return current


def _matches(product, target):
    return (
        product["enabled"] and product["orchestrator"] == target["orchestrator"]
        and target["scenario"] in product["scenarios"] and target["architecture"] in product["architectures"]
        and target["region"] in product["regions"]
    )


def _scope(catalog, selection, versions, request_ids, operation_id):
    if selection not in {"incremental", "backlog", "regression"}:
        raise ValueError("Unknown certification selection")
    if selection == "regression":
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", operation_id or "") or request_ids:
            raise ValueError("Regression requires a distinct operation ID and whole versions")
    elif operation_id:
        raise ValueError("An operation ID is only used for deliberate regression")

    select_window = selection == "regression" and tuple(versions) == ("window",)
    versions = set(catalog["window"] if select_window else versions)
    request_ids = set(request_ids)
    if selection != "incremental" and not (versions or request_ids):
        raise ValueError("Select explicit watcher request IDs or versions for historical work")
    if versions - set(catalog["window"]):
        raise ValueError("Select a version in the current watcher window")

    current = eligible_requests(catalog)
    if request_ids - current.keys():
        raise ValueError("Selected watcher requests must be current and AWS-confirmed")
    return [
        current[request_id] for request_id in sorted(current)
        if (not request_ids or request_id in request_ids)
        and (not versions or current[request_id]["target"]["bottlerocket_version"] in versions)
    ]


def _make_campaign(version, items, catalog, config, selection, operation_id):
    identifiers = [material for material, *_ in items]
    campaign_id = "campaign-" + digest({"version": version, "material_ids": identifiers, "operation": operation_id})
    groups = defaultdict(list)
    snapshots = {}
    for _, executor, policy_revision, target in items:
        group = digest({"executor": executor, "policy_revision": policy_revision,
                        "orchestrator": target["target"]["orchestrator"], "scenario": target["target"]["scenario"]})
        groups[group].append(target)
        snapshots[group] = (executor, policy_revision)

    batches = []
    limit = config["limits"]["max_targets_per_batch"]
    for group, members in sorted(groups.items()):
        executor, policy_revision = snapshots[group]
        for start in range(0, len(members), limit):
            batch = {
                "schema_version": "1",
                "campaign_id": campaign_id,
                "batch_id": "batch-" + digest({"campaign_id": campaign_id, "group": group, "offset": start}),
                "attempt": 1,
                "executor": executor,
                "policy_revision": policy_revision,
                "targets": members[start:start + limit],
            }
            validate_batch(batch)
            batches.append(batch)
    release = catalog["releases"][version]["release"]
    return {
        "campaign_id": campaign_id,
        "version": version,
        "release": {**release, "html_url": release["url"]},
        "source": selection,
        "operation_id": operation_id,
        "material_ids": identifiers,
        "batches": batches,
        **({"environment": config["environment"]} if "environment" in config else {}),
    }


def build_campaigns(catalog, config, *, baseline, campaigns, resolve_executor, selection="incremental",
                    versions=(), request_ids=(), operation_id=None):
    """Return fresh plans. The caller persists them before handing work to the dispatcher."""
    requests = _scope(catalog, selection, versions, request_ids, operation_id)
    campaigns = list(campaigns)
    tracked = {
        item["request_id"]
        for plan in campaigns for batch in plan["batches"] for item in batch["targets"]
    }
    known = {material for plan in campaigns for material in plan["material_ids"]}
    operated = {
        (plan["operation_id"], plan["version"]) for plan in campaigns if plan["operation_id"] is not None
    }
    protected = set(baseline) - tracked
    cached_executors = {}
    candidates = defaultdict(list)
    matched = set()
    for request in requests:
        request_id = request["request_id"]
        target = request["target"]
        version = target["bottlerocket_version"]
        if selection == "incremental" and request_id in protected:
            continue
        product = next((p for p in config["products"] if _matches(p, target)), None)
        if product is None:
            continue
        matched.add(request_id)
        if (operation_id, version) in operated:
            continue

        executor_settings = product["executor"]
        executor_key = digest(executor_settings)
        if executor_key not in cached_executors:
            cached_executors[executor_key] = resolve_executor(deepcopy(executor_settings))
        executor = cached_executors[executor_key]
        required_gates = sorted(product["required_gates"][target["scenario"]])
        policy_revision = digest({
            "discovery": request["policy_revision"], "product": product["id"], "required_gates": required_gates,
            "retention": executor["retention"],
        })
        material = digest({
            "request_id": request_id, "target": target, "policy": policy_revision,
            # Head changes on a mutable ref are evidence provenance. The suite revision
            # selects the test implementation and is part of the material identity.
            "executor": {k: v for k, v in executor.items() if k != "workflow_sha"},
        })
        if selection != "regression" and material in known:
            continue
        candidates[version].append((material, executor, policy_revision, {
            "request_id": request_id, "target": deepcopy(target), "required_gates": required_gates,
        }))
    if request_ids and set(request_ids) - matched:
        raise ValueError("Selected requests are outside the enabled product scopes or version filter")

    plans = []
    limits = config["limits"]
    maximum = limits["max_targets_per_campaign"]
    for version in catalog["window"]:
        items = candidates[version]
        if not items:
            continue
        if selection != "incremental" and len(items) > maximum:
            raise ValueError("Selected scope exceeds max_targets_per_campaign. Adjust the registered limit or selection.")
        # Always freeze a complete bounded slice. Remaining incremental targets stay queued.
        plans.append(_make_campaign(version, items[:maximum], catalog, config, selection, operation_id))
    return plans


def main():
    parser = argparse.ArgumentParser(description="Validate one frozen certification batch request")
    parser.add_argument("request_file", type=Path)
    args = parser.parse_args()
    try:
        if args.request_file.stat().st_size > MAX_REQUEST_BYTES:
            raise ValueError("Dispatch request exceeds the configured size limit")
        validate_batch(json.loads(args.request_file.read_bytes()))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Batch validation failed: {exc}\n")


if __name__ == "__main__":
    main()
