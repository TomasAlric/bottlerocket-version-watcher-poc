"""Derive eligible test targets from explicit policy and scoped observations."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from semver import Version

_ARCHITECTURES = {"x86_64", "arm64"}
_EKS_FLAVORS = {"standard", "nvidia", "fips", "nvidia-fips"}
_KUBERNETES = r"[1-9][0-9]*\.(?:0|[1-9][0-9]*)"
_ECS_VARIANT = r"aws-ecs-[1-9][0-9]*(?:-(?:nvidia(?:-fips)?|fips))?"
_EKS_VARIANT = rf"aws-k8s-{_KUBERNETES}(?:-(?:nvidia(?:-fips)?|fips))?"
_REGION = r"[a-z]{2}(?:-[a-z]+)+-[0-9]+"
_AMI_ID = r"ami-(?:[0-9a-f]{8}|[0-9a-f]{17})"
_REASONS_UNOBSERVED = {
    "NOT_EXECUTED": "SSM_NOT_QUERIED",
    "UNKNOWN": "SSM_OBSERVATION_UNKNOWN",
    "QUERY_ERROR": "SSM_QUERY_ERROR",
    "PENDING": "SSM_PARAMETER_NOT_FOUND",
    "OUT_OF_SCOPE": "SSM_POLICY_EXCLUSION",
    "CONFIRMED": "SSM_PARAMETER_RESOLVED",
}


def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _exact_keys(value, expected, name):
    if type(value) is not dict or set(value) != expected:
        raise ValueError(f"Invalid fields in {name}")


def _items(value, accepted, name):
    if (type(value) is not list or not value
            or any(type(item) is not str or not accepted(item) for item in value)
            or len(set(value)) != len(value)):
        raise ValueError(f"{name} must contain unique supported values")


def load_policy(path):
    policy = json.loads(Path(path).read_text(encoding="utf-8"))
    validate_policy(policy)
    return policy


def validate_policy(policy):
    fields = {"schema_version", "window_size", "max_targets", "regions", "architectures", "eks", "ecs"}
    if isinstance(policy, dict) and "module" in policy:
        fields.add("module")
    _exact_keys(
        policy,
        fields,
        "watcher policy",
    )
    if type(policy["schema_version"]) is not int or policy["schema_version"] != 1:
        raise ValueError("Unsupported watcher policy schema version")
    for name in ("window_size", "max_targets"):
        if type(policy[name]) is not int or policy[name] < 1:
            raise ValueError(f"{name} must be a positive integer")
    _items(policy["regions"], lambda value: _matches(_REGION, value), "regions")
    _items(policy["architectures"], _ARCHITECTURES.__contains__, "architectures")
    _exact_keys(policy["eks"], {"scenarios", "flavors"}, "eks")
    _items(policy["eks"]["scenarios"], {"managed", "karpenter"}.__contains__, "eks.scenarios")
    _items(policy["eks"]["flavors"], _EKS_FLAVORS.__contains__, "eks.flavors")
    _exact_keys(policy["ecs"], {"variants"}, "ecs")
    _items(policy["ecs"]["variants"], lambda value: _matches(_ECS_VARIANT, value), "ecs.variants")
    if (module := policy.get("module")) is not None:
        _exact_keys(module, {"repository", "revision"}, "module")
        if (not _matches(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", module["repository"])
                or any(part in {".", ".."} for part in module["repository"].split("/"))
                or not _matches(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", module["revision"])):
            raise ValueError("module must identify a repository and an immutable commit SHA")


def ssm_parameter(variant, architecture, version):
    """Construct the one exact release parameter used by a test target."""
    if not (_matches(_EKS_VARIANT, variant) or _matches(_ECS_VARIANT, variant)):
        raise ValueError("Unsupported Bottlerocket variant")
    if not isinstance(architecture, str) or architecture not in _ARCHITECTURES:
        raise ValueError("Unsupported architecture")
    parsed = Version.parse(version)
    if parsed.prerelease or parsed.build or str(parsed) != version:
        raise ValueError("SSM requires an exact stable version without a prefix")
    return f"/aws/service/bottlerocket/{variant}/{architecture}/{version}/image_id"


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("Evidence date must be UTC")
    return value


def _support_for_region(support, clock):
    if not isinstance(support, dict):
        return {}, "EKS_SUPPORT_NOT_CHECKED"
    if support.get("status") != "CONFIRMED":
        return {}, support.get("reason") or "EKS_SUPPORT_UNCONFIRMED"
    try:
        observed = _utc(support["observed_at"])
        valid_until = _utc(support["valid_until"])
        if not observed <= clock < valid_until:
            return {}, "EKS_SUPPORT_STALE_OR_FUTURE"
    except (KeyError, ValueError):
        return {}, "EKS_SUPPORT_PROVENANCE_INVALID"
    versions = support.get("versions")
    if (not isinstance(support.get("source"), str) or not support["source"]
            or not isinstance(versions, dict)
            or any(not _matches(_KUBERNETES, minor) or not isinstance(row, dict)
                   or not isinstance(row.get("status"), str) for minor, row in versions.items())):
        return {}, "EKS_SUPPORT_PROVENANCE_INVALID"
    return versions, None


def _past_standard_support(record, clock):
    if "end_of_standard_support" not in record:
        return False
    try:
        return _utc(record["end_of_standard_support"]) <= clock
    except ValueError:
        return True


def _eligibility(release, variant, variant_evidence):
    if (not isinstance(variant_evidence, dict) or variant_evidence.get("status") != "CONFIRMED"
            or variant_evidence.get("tag") != release["tag"]):
        return "UNKNOWN", "RELEASE_VARIANTS_UNCONFIRMED"
    variants = variant_evidence.get("variants")
    if (not isinstance(variant_evidence.get("source"), str) or not variant_evidence["source"]
            or not isinstance(variants, list) or not all(isinstance(item, str) for item in variants)):
        return "UNKNOWN", "RELEASE_VARIANTS_UNCONFIRMED"
    if variant not in variants:
        return "EXCLUDED", "VARIANT_NOT_IN_RELEASE_EVIDENCE"
    return "CONFIRMED", "RELEASE_VARIANT_CONFIRMED"


def _availability(target, status, ami_observations):
    if status == "EXCLUDED":
        return {"status": "OUT_OF_SCOPE", "reason": "TARGET_EXCLUDED", "parameter": None}
    if target["variant"] is None:
        return {"status": "NOT_EXECUTED", "reason": "NO_EXACT_VARIANT", "parameter": None}

    version = target["bottlerocket_version"]
    if Version.parse(version).build is not None:
        # Build metadata is valid SemVer but '+' cannot be used in an SSM parameter name.
        return {"status": "OUT_OF_SCOPE", "reason": "SSM_UNSUPPORTED_VERSION", "parameter": None}
    parameter = ssm_parameter(target["variant"], target["architecture"], version)
    observation = ami_observations.get(parameter)
    if observation is None:
        return {"status": "NOT_EXECUTED", "reason": "SSM_NOT_QUERIED", "parameter": parameter}
    if not isinstance(observation, dict):
        raise ValueError("AMI observation must be an object")
    observed_status = observation.get("status")
    if not isinstance(observed_status, str) or observed_status not in _REASONS_UNOBSERVED:
        raise ValueError("Invalid AMI observation status")
    expected_region = target["region"]
    if observation.get("parameter", parameter) != parameter or observation.get("region", expected_region) != expected_region:
        raise ValueError("AMI observation must identify the exact parameter and region")
    ami_id = observation.get("ami_id")
    if observed_status == "CONFIRMED":
        if not _matches(_AMI_ID, ami_id):
            raise ValueError("Confirmed availability requires a valid AMI ID")
        target["ami_id"] = ami_id
    elif ami_id is not None:
        raise ValueError("An unconfirmed observation cannot supply an AMI ID")
    return {
        **{key: observation[key] for key in ("source", "observed_at", "parameter_version", "discovered_ami_id", "ec2") if key in observation},
        "status": observed_status,
        "reason": observation.get("reason") or _REASONS_UNOBSERVED[observed_status],
        "parameter": parameter,
    }


def plan_matrix(releases, policy, evidence=None, *, as_of=None):
    """Return one record per planned combination or unresolved EKS scope.

    Releases are the caller's ordered global window. No fallback version is
    chosen for targets with unavailable images or unknown support evidence.
    """
    validate_policy(policy)
    if evidence is None:
        evidence = {}
    if not isinstance(evidence, dict):
        raise ValueError("Matrix evidence must be an object")
    clock = _utc(as_of) if as_of is not None else datetime.now(timezone.utc)
    support = evidence.get("eks_support", {})
    variants = evidence.get("release_variants", {})
    amis = evidence.get("amis", {})
    rows = []
    for release in releases:
        scoped_variants = variants.get(release["version"])
        for region in policy["regions"]:
            region_support = support.get(region)
            versions, unknown_reason = _support_for_region(region_support, clock)
            candidates = [
                ("ECS", "ec2", None, variant, *_eligibility(release, variant, scoped_variants))
                for variant in policy["ecs"]["variants"]
            ]
            for scenario in policy["eks"]["scenarios"]:
                if unknown_reason or not versions:
                    status = "UNKNOWN" if unknown_reason else "EXCLUDED"
                    candidates.append(
                        ("EKS", scenario, None, None, status, unknown_reason or "NO_STANDARD_SUPPORT")
                    )
                for minor, support_row in sorted(versions.items()):
                    if support_row["status"] != "STANDARD_SUPPORT":
                        candidates.append(
                            ("EKS", scenario, minor, None, "EXCLUDED", "EKS_NOT_IN_STANDARD_SUPPORT")
                        )
                        continue
                    if _past_standard_support(support_row, clock):
                        candidates.append(
                            ("EKS", scenario, minor, None, "UNKNOWN", "EKS_STANDARD_SUPPORT_OBSERVATION_EXPIRED")
                        )
                        continue
                    for flavor in policy["eks"]["flavors"]:
                        suffix = "" if flavor == "standard" else f"-{flavor}"
                        variant = f"aws-k8s-{minor}{suffix}"
                        candidates.append(
                            ("EKS", scenario, minor, variant, *_eligibility(release, variant, scoped_variants))
                        )
            for orchestrator, scenario, minor, variant, status, reason in candidates:
                for architecture in policy["architectures"]:
                    target = {
                        "orchestrator": orchestrator,
                        "scenario": scenario,
                        "kubernetes_version": minor,
                        "bottlerocket_version": release["version"],
                        "variant": variant,
                        "architecture": architecture,
                        "region": region,
                        "ami_id": None,
                    }
                    eligibility = {"status": status, "reason": reason}
                    if variant is not None and isinstance(scoped_variants, dict):
                        eligibility["variant_evidence"] = {
                            field: scoped_variants[field] for field in ("tag", "tag_source", "commit", "source", "observed_at")
                            if field in scoped_variants
                        }
                    if orchestrator == "EKS" and isinstance(region_support, dict):
                        eligibility["support"] = {
                            **{field: region_support[field] for field in ("source", "observed_at", "valid_until")
                               if field in region_support},
                            **versions.get(minor, {}),
                        }
                    rows.append({
                        "target": target,
                        "eligibility": eligibility,
                        "availability": _availability(target, status, amis.get(region, {})),
                    })
    return rows
