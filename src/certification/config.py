"""Validate the declarative registry and installation settings."""

import json
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "config/certification.json"
CONFIG_VALIDATOR = Draft202012Validator(
    json.loads((ROOT / "schemas/certification-config-v1.json").read_bytes()),
    format_checker=FormatChecker(),
)


def _check_ref(ref):
    parts = ref.split("/")
    if ".." in ref or any(not part or part.startswith(".") or part.endswith((".", ".lock")) for part in parts):
        raise ValueError("Git ref must identify a single branch or tag")


def _https(url, *, api=False):
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.username is not None or parsed.fragment or parsed.port == 0:
        raise ValueError("URL must have an HTTPS host and no credentials or fragment")
    if api and (parsed.query or "//" in parsed.path or ".." in parsed.path.split("/")):
        raise ValueError("GitHub API base URL must have a literal path with no query")


def validate_config(config):
    error = next(CONFIG_VALIDATOR.iter_errors(config), None)
    if error:
        raise ValueError(f"Invalid certification configuration at {error.json_path} ({error.validator})")
    github = config["github"]
    _https(github["api_url"], api=True)
    for name in ("control_branch", "state_branch"):
        _check_ref(github[name])
    if github["control_branch"] == github["state_branch"]:
        raise ValueError("Control and state branches must be distinct")
    if "image_url" in config:
        _https(config["image_url"])

    limits = config["limits"]
    if limits["max_targets_per_batch"] > limits["max_targets_per_campaign"]:
        raise ValueError("A batch cannot exceed the maximum campaign size")
    if limits["poll_interval_seconds"] > limits["timeout_seconds"]:
        raise ValueError("Polling interval cannot exceed the tracking deadline")

    known_ids = set()
    assigned = set()
    for product in config["products"]:
        if product["id"] in known_ids:
            raise ValueError("Certification product IDs must be unique")
        known_ids.add(product["id"])
        scenarios = set(product["scenarios"])
        accepted = {"managed", "karpenter"} if product["orchestrator"] == "EKS" else {"ec2"}
        if not scenarios <= accepted or scenarios != product["required_gates"].keys():
            raise ValueError("Assign required gates to each supported product scenario")
        executor = product["executor"]
        _check_ref(executor["workflow_ref"])
        repositories = [executor["repository"], executor["module_repository"]]
        if any(repo.split("/")[1] in {".", ".."} for repo in repositories):
            raise ValueError("A destination must identify a repository")
        if not product["enabled"]:
            continue
        if not executor["suite_revision"] or executor["suite_revision"] == "0" * 40:
            raise ValueError("Enabled products require a pinned executor suite revision")
        if config["dispatch_enabled"] and any(repo.lower().startswith("example-org/") for repo in repositories):
            raise ValueError("Configure authorized destinations before enabling dispatch")
        scope = {
            (product["orchestrator"], scenario, region, arch)
            for scenario in scenarios for region in product["regions"] for arch in product["architectures"]
        }
        if assigned & scope:
            raise ValueError("Enabled products have overlapping target scopes")
        assigned.update(scope)


def load_config(path=None):
    source = Path(path) if path is not None else DEFAULT_CONFIG
    config = json.loads(source.read_bytes())
    validate_config(config)
    return config
