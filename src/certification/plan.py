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
from watcher.reconcile import combination_id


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


def _batches(campaign_id, items, limit):
    groups = defaultdict(list)
    snapshots = {}
    for _, executor, policy_revision, target in items:
        group = digest({"executor": executor, "policy_revision": policy_revision,
                        "orchestrator": target["target"]["orchestrator"], "scenario": target["target"]["scenario"]})
        groups[group].append(target)
        snapshots[group] = (executor, policy_revision)

    batches = []
    for group, members in sorted(groups.items()):
        executor, policy_revision = snapshots[group]
        for start in range(0, len(members), limit):
            targets = members[start:start + limit]
            batch = {
                "schema_version": "1",
                "campaign_id": campaign_id,
                "batch_id": "batch-" + digest([campaign_id, group, [item["request_id"] for item in targets]]),
                "attempt": 1,
                "executor": executor,
                "policy_revision": policy_revision,
                "targets": targets,
            }
            validate_batch(batch)
            batches.append(batch)
    return batches


def _item(request, executor, policy_revision, required_gates):
    target = request["target"]
    material = digest({
        "request_id": request["request_id"], "target": target, "policy": policy_revision,
        # A mutable workflow head is provenance. The suite revision selects test implementation.
        "executor": {k: v for k, v in executor.items() if k != "workflow_sha"},
    })
    return material, executor, policy_revision, {
        "request_id": request["request_id"], "target": deepcopy(target), "required_gates": required_gates,
    }


def _expected(catalog, config):
    scoped = defaultdict(dict)
    for entry in catalog["combinations"].values():
        row = entry["current"]
        target = row["target"]
        if not entry["active"] or row["eligibility"]["status"] == "EXCLUDED" or row["availability"]["status"] == "OUT_OF_SCOPE":
            continue
        product = next((p for p in config["products"] if _matches(p, target)), None)
        if product:
            key = combination_id(target)
            scoped[target["bottlerocket_version"]][key] = (row, product, entry.get("observed", {}))
    return scoped


def _add_ready(plan, requests, protected, limit):
    """Bind newly ready requests to frozen waiting slots without changing existing batches."""
    waiting = plan.get("waiting_targets", {})
    items = []
    for key, slot in sorted(waiting.items()):
        request = requests.get(key)
        if not request or request["request_id"] in protected:
            continue
        if slot["discovery_policy"] != request["policy_revision"]:
            continue
        if slot["target"].get("ami_id") not in (None, request["target"]["ami_id"]):
            continue
        items.append(_item(request, slot["executor"], slot["policy_revision"], slot["required_gates"]))

    if not items:
        return None, set()
    bound = {combination_id(item[3]["target"]) for item in items}
    return {
        **plan,
        "material_ids": [*plan["material_ids"], *(item[0] for item in items)],
        "batches": [*plan["batches"], *_batches(plan["campaign_id"], items, limit)],
        "waiting_targets": {key: slot for key, slot in waiting.items() if key not in bound},
    }, bound


def refresh_waiting(plan, catalog, baseline, limits):
    """Resume one campaign without planning or resolving executors for other releases."""
    if not plan.get("waiting_targets"):
        return None
    ready = {combination_id(r["target"]): r for r in eligible_requests(catalog).values()}
    protected = set(baseline) if plan["source"] == "incremental" else set()
    return _add_ready(plan, ready, protected, limits["max_targets_per_batch"])[0]


def build_campaigns(catalog, config, *, baseline, campaigns, resolve_executor, selection="incremental",
                    versions=(), request_ids=(), operation_id=None):
    """Build new release campaigns or bind requests to their existing waiting slots."""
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
    limits = config["limits"]
    limit = limits["max_targets_per_batch"]
    expected = _expected(catalog, config)
    plans = []
    reserved = set()
    open_versions = set()
    scoped = {combination_id(request["target"]): request for request in requests}
    for plan in campaigns:
        if not plan.get("waiting_targets"):
            continue
        version = plan["version"]
        if selection == "regression" and (plan["source"], plan["operation_id"]) != (selection, operation_id):
            continue
        unavailable = protected if selection == "incremental" and plan["source"] == "incremental" else set()
        amended, bound = _add_ready(plan, scoped, unavailable, limit)
        if amended:
            plans.append(amended)
        reserved.update(bound)
        open_versions.add(version)

    cached_executors = {}

    def freeze(product, discovery_policy, target):
        settings = product["executor"]
        key = digest(settings)
        if key not in cached_executors:
            cached_executors[key] = resolve_executor(deepcopy(settings))
        executor = cached_executors[key]
        required_gates = sorted(product["required_gates"][target["scenario"]])
        policy_revision = digest({
            "discovery": discovery_policy, "product": product["id"], "required_gates": required_gates,
            "retention": executor["retention"],
        })
        return executor, policy_revision, required_gates

    candidates = defaultdict(list)
    matched = set()
    reduced = bool(request_ids)
    unresolved = {version for version, rows in expected.items()
                  if any(not row["target"]["variant"] for row, _, _ in rows.values())}
    for key, request in scoped.items():
        target = request["target"]
        version = target["bottlerocket_version"]
        entry = expected[version].get(key)
        if entry is None and key not in reserved:
            continue
        matched.add(request["request_id"])
        if (key in reserved or (not reduced and (version in open_versions or version in unresolved))
                or (operation_id, version) in operated
                or (selection == "incremental" and request["request_id"] in protected)):
            continue
        executor, policy, gates = freeze(entry[1], request["policy_revision"], target)
        item = _item(request, executor, policy, gates)
        if selection != "regression" and item[0] in known:
            continue
        candidates[version].append(item)

    if request_ids and set(request_ids) - matched:
        raise ValueError("Selected requests are outside the enabled product scopes or version filter")

    for version in catalog["window"]:
        items = candidates[version]
        if not items:
            continue
        ready_keys = {combination_id(item[3]["target"]) for item in items}
        waiting = {}
        if not reduced:
            rows = expected[version]
            for key, (row, product, observed) in rows.items():
                if key in ready_keys or (key in scoped and scoped[key]["request_id"] not in protected):
                    continue
                target = row["target"]
                discovery_policy = observed.get("policy_revision") or next(
                    request["policy_revision"] for request in requests
                    if request["target"]["bottlerocket_version"] == version
                )
                executor, policy, gates = freeze(product, discovery_policy, target)
                waiting[key] = {"target": deepcopy(target), "executor": executor, "policy_revision": policy,
                                "discovery_policy": discovery_policy, "required_gates": gates}
        if len(items) + len(waiting) > limits["max_targets_per_campaign"]:
            raise ValueError("Selected scope exceeds max_targets_per_campaign. Adjust the registered limit or selection.")
        identifiers = [item[0] for item in items]
        campaign_id = "campaign-" + digest([version, identifiers, sorted(waiting), selection, operation_id])
        release = catalog["releases"][version]["release"]
        full = not reduced and len(ready_keys | waiting.keys()) == len(expected[version])
        plans.append({
            "campaign_id": campaign_id, "version": version, "release": {**release, "html_url": release["url"]},
            "source": selection, "scope": "release" if full else "selected", "operation_id": operation_id,
            "material_ids": identifiers, "batches": _batches(campaign_id, items, limit), "waiting_targets": waiting,
            **({"environment": config["environment"]} if "environment" in config else {}),
        })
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
