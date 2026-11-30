"""Versioned contracts for a requested test, simulated evidence, and a prepared event."""

import argparse
import hashlib
import json
import re
from copy import deepcopy
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource
from semver import Version


SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
REQUEST_CONTENT = (
    "schema_version", "target", "mode", "policy_revision", "suite_revision", "module",
)
RESULT_BINDING = REQUEST_CONTENT + ("request_id", "correlation_id", "content_digest", "attempt")
EVENT_TYPE = "TEST_RESULT_RECORDED"


class ContractError(ValueError):
    """A payload fails schema validation or does not identify the expected work."""


def digest(value):
    canonical = json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


@lru_cache
def _validator(name):
    common = json.loads((SCHEMAS / "common-v1.json").read_text(encoding="utf-8"))
    schema = json.loads((SCHEMAS / f"{name}-v1.json").read_text(encoding="utf-8"))
    registry = Registry().with_resource(common["$id"], Resource.from_contents(common))
    return Draft202012Validator(schema, registry=registry)


def _validate(name, payload):
    try:
        _validator(name).validate(payload)
    except ValidationError as exc:
        location = ".".join(map(str, exc.absolute_path)) or "$"
        raise ContractError(f"{name} schema violation at {location}: {exc.message}") from exc


def _validate_utc(value):
    # UTC timestamps are part of the contract even when optional format plugins are absent.
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", value):
            raise ValueError
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise ContractError("expected a valid UTC timestamp with a Z suffix") from exc


def _validate_url(value):
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or any(character.isspace() for character in value)
        ):
            raise ValueError
    except ValueError as exc:
        raise ContractError("expected an HTTPS URL without credentials") from exc


def _validate_provenance(evidence, mode, policy_revision):
    if evidence["mode"] != mode or evidence["policy_revision"] != policy_revision:
        raise ContractError("evidence mode or policy differs from contract")
    _validate_utc(evidence["observed_at"])
    if evidence.get("run_url") is not None:
        _validate_url(evidence["run_url"])


def _validate_target(target):
    try:
        version = Version.parse(target["bottlerocket_version"])
        if version.prerelease:
            raise ValueError
    except ValueError as exc:
        raise ContractError("target must carry an exact stable Bottlerocket SemVer") from exc
    if target["orchestrator"] == "EKS":
        family = f"aws-k8s-{target['kubernetes_version']}"
        if target["variant"] != family and not target["variant"].startswith(family + "-"):
            raise ContractError("EKS variant must match the expected Kubernetes minor")


def _request_identity(request):
    content = {key: request[key] for key in REQUEST_CONTENT}
    correlation_id = "target-" + digest(content)
    content_digest = digest({**content, "attempt": request["attempt"]})
    return {
        "correlation_id": correlation_id,
        "content_digest": content_digest,
        "request_id": "request-" + content_digest,
    }


def make_request(target, *, mode, policy_revision, suite_revision, origin, attempt=1, module=None):
    request = {
        "schema_version": "1",
        "target": deepcopy(target),
        "mode": mode,
        "policy_revision": policy_revision,
        "suite_revision": suite_revision,
        "module": deepcopy(module),
        "attempt": attempt,
        "origin": deepcopy(origin),
    }
    request.update(_request_identity(request))
    validate_request(request)
    return request


def validate_request(request):
    _validate("test-request", request)
    _validate_target(request["target"])
    _validate_provenance(request["origin"], request["mode"], request["policy_revision"])
    if any(request[key] != value for key, value in _request_identity(request).items()):
        raise ContractError("request digest, correlation, or identity differs from its contents")


def make_simulated_result(request, outcome, *, evidence, summary):
    validate_request(request)
    result = {key: deepcopy(request[key]) for key in RESULT_BINDING}
    result.update({"outcome": outcome, "summary": summary, "evidence": deepcopy(evidence)})
    validate_result(request, result)
    return result


def validate_result(request, result):
    """Require exact correlation. Provenance fields provide metadata, not authentication."""
    validate_request(request)
    _validate("test-result", result)
    for key in RESULT_BINDING:
        if result[key] != request[key]:
            raise ContractError(f"result {key} differs from request")
    _validate_provenance(result["evidence"], request["mode"], request["policy_revision"])


def _event_id(request_id):
    return "event-" + digest({"event_type": EVENT_TYPE, "request_id": request_id})


def make_notification(request, result, *, release, pending_targets=0, partial_coverage=False):
    validate_result(request, result)
    payload = {
        "schema_version": "1",
        "event_type": EVENT_TYPE,
        "event_id": _event_id(request["request_id"]),
        "request_id": request["request_id"],
        "correlation_id": request["correlation_id"],
        "content_digest": request["content_digest"],
        "attempt": request["attempt"],
        "target": deepcopy(request["target"]),
        "release": deepcopy(release),
        "mode": request["mode"],
        "simulated": True,
        "delivery": "PREPARED",
        "outcome": result["outcome"],
        "summary": result["summary"],
        "evidence": deepcopy(result["evidence"]),
        "pending_targets": pending_targets,
        "partial_coverage": partial_coverage or pending_targets > 0,
    }
    validate_notification(payload)
    return payload


def validate_notification(payload):
    _validate("notification", payload)
    _validate_target(payload["target"])
    release = payload["release"]
    version = payload["target"]["bottlerocket_version"]
    if release["version"] != version or release["tag"].removeprefix("v") != version:
        raise ContractError("notification release differs from target")
    _validate_utc(release["published_at"])
    _validate_url(release["url"])
    _validate_provenance(payload["evidence"], payload["mode"], payload["evidence"]["policy_revision"])
    if payload["request_id"] != "request-" + payload["content_digest"]:
        raise ContractError("notification request digest does not match its ID")
    if payload["event_id"] != _event_id(payload["request_id"]):
        raise ContractError("notification event ID differs from its request")

def main():
    parser = argparse.ArgumentParser(description="Validate a v1 test result against its request")
    parser.add_argument("request", type=Path)
    parser.add_argument("result", type=Path)
    args = parser.parse_args()
    try:
        request = json.loads(args.request.read_text(encoding="utf-8"))
        result = json.loads(args.result.read_text(encoding="utf-8"))
        validate_result(request, result)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(f'{result["request_id"]}: {result["outcome"]}')


if __name__ == "__main__":
    main()
