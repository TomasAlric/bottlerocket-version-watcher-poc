"""Admission and observed result publication for a module adapter."""

import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from certification.evidence import MAX_RESULT_BYTES, validate_result
from certification.github import GitHub, GitHubError
from certification.plan import MAX_REQUEST_BYTES, validate_batch
from watcher.contracts import digest


def _read(path, maximum):
    with path.open("rb") as file:
        raw = file.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Adapter input exceeded the size limit")
    return json.loads(raw)


def _check_context(request, environment):
    executor = request["executor"]
    allowed_actor = environment.get("CERTIFICATION_DISPATCH_ACTOR")
    if (not allowed_actor or environment["GITHUB_ACTOR"].lower() != allowed_actor.lower()
            or environment["GITHUB_TRIGGERING_ACTOR"].lower() != allowed_actor.lower()
            or environment["GITHUB_EVENT_NAME"] != "workflow_dispatch"
            or environment["GITHUB_RUN_ATTEMPT"] != "1"):
        raise ValueError("Certification dispatch requires the configured actor and a new run")

    expected = {
        "repository": environment["GITHUB_REPOSITORY"],
        "repository_id": int(environment["GITHUB_REPOSITORY_ID"]),
        "workflow": environment["CERTIFICATION_EXECUTOR_WORKFLOW"],
        "workflow_ref": environment["CERTIFICATION_EXECUTOR_REF"],
        "workflow_sha": environment["GITHUB_SHA"],
        "module_repository": environment["CERTIFICATION_MODULE_REPOSITORY"],
        "suite_revision": environment["CERTIFICATION_SUITE_REVISION"],
    }
    workflow_ref = f"{expected['repository']}/.github/workflows/{expected['workflow']}@{expected['workflow_ref']}"
    if (any(executor[key] != value for key, value in expected.items())
            or environment["GITHUB_REF"] != expected["workflow_ref"]
            or environment["GITHUB_WORKFLOW_REF"] != workflow_ref
            or environment["GITHUB_WORKFLOW_SHA"] != expected["workflow_sha"]):
        raise ValueError("Dispatch does not match the authorized module, workflow, ref, or revision")
    if any(entry["target"]["orchestrator"] != environment["CERTIFICATION_PRODUCT"]
           for entry in request["targets"]):
        raise ValueError("Batch product does not match this adapter")
    if executor["retention"] == "KEEP" and environment.get("CERTIFICATION_ACCEPT_KEEP") != "true":
        raise ValueError("Retention requires module authorization")


def _marker(request, environment):
    return {
        "batch_id": request["batch_id"],
        "request_digest": digest(request),
        "run_id": int(environment["GITHUB_RUN_ID"]),
        "run_attempt": int(environment["GITHUB_RUN_ATTEMPT"]),
    }


def admit(client, request, environment):
    """Atomically admit one execution for a batch on an installation-owned branch namespace."""
    _check_context(request, environment)
    executor = request["executor"]
    commit_sha = executor["workflow_sha"]
    prefix = f"/repos/{executor['repository']}/git"
    ref_path = f"heads/certification-admission/{request['batch_id']}"
    try:
        client._get(f"{prefix}/ref/{ref_path}")
    except GitHubError as error:
        if error.status != 404:
            raise
    else:
        raise ValueError("Batch is already admitted. Select a new logical attempt to execute again.")

    parent = client._get(f"{prefix}/commits/{commit_sha}")
    marker = _marker(request, environment)
    _, commit = client._request(f"{prefix}/commits", {
        "message": json.dumps(marker, separators=(",", ":"), sort_keys=True),
        "tree": parent["tree"]["sha"],
        "parents": [commit_sha],
    })
    # A concurrent run can create the same branch after the read. Only the creator
    # gets to start tests. A lost or rejected POST also stops before runtime.
    status, reference = client._request(f"{prefix}/refs", {"ref": f"refs/{ref_path}", "sha": commit["sha"]})
    if status != 201 or reference.get("ref") != f"refs/{ref_path}" or reference.get("object", {}).get("sha") != commit["sha"]:
        raise ValueError("Could not prove creation of the batch admission marker")


def build_result(request, environment, observations):
    _check_context(request, environment)
    executor = request["executor"]
    marker = _marker(request, environment)
    observed_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    consumed_path = observations / "consumed_module_sha.txt"
    targets_path = observations / "targets.json"
    cleanup_path = observations / "cleanup.json"
    result = {
        "schema_version": "1",
        **{key: request[key] for key in ("campaign_id", "batch_id", "attempt", "policy_revision")},
        **{key: executor[key] for key in ("module_repository", "module_ref", "suite_revision")},
        "request_digest": marker["request_digest"],
        "executor": {
            **{key: executor[key] for key in ("repository", "workflow", "workflow_ref", "workflow_sha")},
            **{key: marker[key] for key in ("run_id", "run_attempt")},
        },
        "observed_at": observed_at,
        "targets": _read(targets_path, MAX_RESULT_BYTES) if targets_path.is_file() else [],
        "cleanup": _read(cleanup_path, MAX_RESULT_BYTES) if cleanup_path.is_file() else {"status": "UNKNOWN"},
    }
    if consumed_path.is_file():
        with consumed_path.open(encoding="ascii") as file:
            consumed = file.read(41).strip()
            if file.read(1) or not re.fullmatch(r"[0-9a-f]{40}", consumed):
                raise ValueError("Consumed module file must contain one full SHA")
        result["consumed_module_sha"] = consumed

    # The central collector repeats validation against the actual REST attempt timestamps.
    validate_result(result, request, {"id": marker["run_id"], "run_attempt": marker["run_attempt"],
                                      "run_started_at": observed_at, "updated_at": observed_at})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("admit", "publish"))
    parser.add_argument("--request", required=True, type=Path)
    parser.add_argument("--observations", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        request = _read(args.request, MAX_REQUEST_BYTES)
        validate_batch(request)
        if args.mode == "admit":
            client = GitHub(os.environ["GITHUB_API_URL"], os.environ["CERTIFICATION_API_VERSION"],
                            os.environ["GH_TOKEN"])
            admit(client, request, os.environ)
            executor = request["executor"]
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                for key in ("module_repository", "module_sha"):
                    output.write(f"{key}={executor[key]}\n")
        else:
            if args.observations is None or args.output is None:
                raise ValueError("Publishing requires observations and an output file")
            result = build_result(request, os.environ, args.observations)
            payload = json.dumps(result, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
            if len(payload) > MAX_RESULT_BYTES:
                raise ValueError("Operational result exceeded the size limit")
            args.output.write_bytes(payload)
    except GitHubError as error:
        parser.exit(1, f"Admission GitHub API failure: {error}\n")
    except (KeyError, OSError, TypeError, ValueError) as error:
        if isinstance(error, ValueError) and type(error) is ValueError:
            parser.exit(1, f"Adapter failed validation: {error}\n")
        parser.exit(1, "Adapter configuration or observation file is missing or invalid\n")


if __name__ == "__main__":
    main()
