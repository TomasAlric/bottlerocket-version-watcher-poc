"""Compute a complete state update before making any writes."""
import copy

from .contracts import (
    digest, make_notification, make_request, make_simulated_result, validate_notification,
    validate_request, validate_result,
)
from .matrix import plan_matrix

SCHEMA_VERSION = 1
LIVE_MODES = {"public-live", "aws-read-only"}


def empty_state(mode):
    mode = "public-live" if mode in LIVE_MODES else mode
    return {
        "schema_version": SCHEMA_VERSION, "mode": mode, "window": [],
        "releases": {}, "combinations": {}, "requests": {}, "events": {},
    }


def validate_state(state, mode):
    storage_mode = "public-live" if mode in LIVE_MODES else mode
    record_modes = LIVE_MODES if storage_mode == "public-live" else {mode}
    expected = empty_state(storage_mode)
    if not isinstance(state, dict) or state.keys() != expected.keys():
        raise ValueError("Unrecognized catalog structure")
    if state["schema_version"] != SCHEMA_VERSION or state["mode"] != storage_mode:
        raise ValueError("Incompatible catalog schema or evidence mode")
    for key in ("releases", "combinations", "requests", "events"):
        if not isinstance(state[key], dict):
            raise ValueError(f"Invalid catalog collection: {key}")
    for version, record in state["releases"].items():
        if record["release"]["version"] != version or record["first_seen"]["mode"] not in record_modes:
            raise ValueError("Release provenance differs from catalog")
    if not isinstance(state["window"], list) or not all(
        version in state["releases"] for version in state["window"]
    ):
        raise ValueError("Catalog window references an unknown release")
    for key, combination in state["combinations"].items():
        current = combination["current"]
        if key != combination_id(current["target"]) or combination["observed"]["mode"] not in record_modes:
            raise ValueError("Combination provenance differs from catalog")
    for key, entry in state["requests"].items():
        request = entry["request"]
        validate_request(request)
        if key != request["request_id"] or request["mode"] not in record_modes:
            raise ValueError("Request identity differs from catalog")
        if entry["result"] is not None:
            validate_result(request, entry["result"])
    for key, event in state["events"].items():
        validate_notification(event)
        associated = state["requests"].get(event["request_id"])
        if (key != event["event_id"] or event["mode"] not in record_modes or associated is None
                or associated["request"]["mode"] != event["mode"]
                or (associated["result"] or {}).get("outcome") != event["outcome"]
                or associated["request"]["target"] != event["target"]
                or event["release"]["version"] != event["target"]["bottlerocket_version"]):
            raise ValueError("Event does not refer to the recorded result")


def combination_id(target):
    return digest({key: value for key, value in target.items() if key != "ami_id"})


def semantic(value):
    if isinstance(value, dict):
        return {k: semantic(v) for k, v in value.items() if k not in {"observed_at", "valid_until"}}
    if isinstance(value, list):
        return [semantic(v) for v in value]
    return value


def apply_result(state, result, *, pending_targets, partial_coverage):
    entry = state["requests"][result["request_id"]]
    request = entry["request"]
    validate_result(request, result)
    if entry["result"] is not None:
        if entry["result"] != result:
            raise ValueError("An attempt already has a different result")
        return
    version = request["target"]["bottlerocket_version"]
    event = make_notification(
        request, result, release=state["releases"][version]["release"],
        pending_targets=pending_targets, partial_coverage=partial_coverage,
    )
    entry["result"] = result
    state["events"][event["event_id"]] = event


def reconcile(state, releases, policy, origin, suite_revision, *, evidence=None,
              retry_request_id=None, simulate=False, as_of=None):
    mode = origin["mode"]
    validate_state(state, mode)
    if not releases:
        raise ValueError("An empty upstream collection cannot replace the catalog")
    if simulate and mode not in {"fixture", "aws-read-only"}:
        raise ValueError("Simulation requires fixture or AWS-backed targets")
    result = copy.deepcopy(state)
    window = [release["version"] for release in releases[:policy["window_size"]]]
    result["window"] = window
    for release in releases:
        version = release["version"]
        previous = result["releases"].get(version)
        if previous is None:
            result["releases"][version] = {
                "release": release, "first_seen": origin, "changes": [],
            }
        elif previous["release"] != release:
            previous["changes"].append({"release": previous["release"], "changed_at": origin})
            previous["release"] = release
    for version, record in result["releases"].items():
        position = window.index(version) + 1 if version in window else None
        if "window_position" in record and record["window_position"] != position:
            record["changes"].append({
                "previous_window_position": record["window_position"],
                "window_position": position, "changed_at": origin,
            })
        record["window_position"] = position

    matrix = plan_matrix(releases[:policy["window_size"]], policy, evidence, as_of=as_of)
    current = {}
    for row in matrix:
        key = combination_id(row["target"])
        if key in current:
            raise ValueError("Policy produced duplicate matrix rows")
        current[key] = row

    retry = result["requests"].get(retry_request_id)
    if retry_request_id and retry is None:
        raise ValueError("Retry must reference an existing request ID from this catalog")
    active = {}
    for entry in result["requests"].values():
        request = entry["request"]
        correlation = request["correlation_id"]
        if correlation not in active or active[correlation]["request"]["attempt"] < request["attempt"]:
            active[correlation] = entry

    new_requests = []
    for key, row in current.items():
        target = row["target"]
        availability = row["availability"]["status"]
        row["certification"] = "NOT_REQUESTED"
        row["request_id"] = None
        if row["eligibility"]["status"] != "CONFIRMED" or availability != "CONFIRMED":
            continue

        request = make_request(
            target, mode=mode, policy_revision=origin["policy_revision"],
            suite_revision=suite_revision, origin=origin, module=policy.get("module"),
        )
        existing = active.get(request["correlation_id"])
        if existing is not None:
            previous_request = existing["request"]
            if retry_request_id == previous_request["request_id"]:
                request = make_request(
                    target, mode=mode, policy_revision=origin["policy_revision"],
                    suite_revision=suite_revision, origin=origin, module=policy.get("module"),
                    attempt=previous_request["attempt"] + 1,
                )
            else:
                row["request_id"] = previous_request["request_id"]
                continue
        if len(new_requests) >= policy["max_targets"]:
            row["certification"] = "DEFERRED_BY_LIMIT"
            continue
        row["request_id"] = request["request_id"]
        result["requests"][request["request_id"]] = {"request": request, "result": None}
        new_requests.append(request)

    if retry and not any(
        row["request_id"] and result["requests"][row["request_id"]]["request"]["correlation_id"]
        == retry["request"]["correlation_id"] for row in matrix
    ):
        raise ValueError("Retry target is no longer eligible for this policy, suite or image")

    if simulate:
        outcomes = ("SIMULATED_PASS", "SIMULATED_FAIL") if mode == "fixture" else ["SIMULATED_PASS"] * len(new_requests)
        executions = list(zip(new_requests, outcomes))
        pending = sum(
            row["eligibility"]["status"] != "EXCLUDED"
            and (result["requests"].get(row["request_id"], {}).get("result") is None)
            for row in matrix
        ) - len(executions)
        for request, outcome in executions:
            simulated = make_simulated_result(
                request, outcome, evidence=origin, summary=f"Deterministic {mode} simulation: {outcome}",
            )
            apply_result(result, simulated, pending_targets=pending, partial_coverage=pending > 0)

    for key, row in current.items():
        if row["request_id"]:
            test_result = result["requests"][row["request_id"]]["result"]
            row["certification"] = test_result["outcome"] if test_result else "PENDING"
        previous = result["combinations"].get(key)
        if previous is None:
            result["combinations"][key] = {"current": row, "observed": origin, "history": [], "active": True}
        elif not previous["active"] or semantic(previous["current"]) != semantic(row):
            previous["history"].append({
                "record": previous["current"], "observed": previous["observed"], "active": previous["active"],
            })
            previous.update(current=row, observed=origin, active=True)
    for key, previous in result["combinations"].items():
        if key not in current and previous["active"]:
            previous["history"].append({"record": previous["current"], "observed": previous["observed"], "active": True})
            previous.update(observed=origin, active=False)

    validate_state(result, mode)
    return result
