"""Validated input with one result per planned target."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures" / "teams"
SCENARIOS = ("success", "certification_failed", "partial", "cleanup_failed", "cancelled")
OUTCOMES = ("PASSED", "FAILED", "PENDING", "NOT_RUN", "INCONCLUSIVE")
GATES = {
    "ami_availability": "AMI Availability",
    "terraform_test": "Terraform Test",
    "taac": "TaaC",
    "p4all": "P4ALL",
}
CLEANUP_STEPS = {"destroy": "Destroy", "janitor": "Janitor", "destroy_retry": "Destroy Retry"}
INPUT_VALIDATOR = Draft202012Validator(
    json.loads((ROOT / "schemas/certification-card-input-v1.json").read_bytes()),
    format_checker=FormatChecker(),
)


def https_url(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("Esperada uma URL HTTPS.")
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or not FormatChecker().conforms(value, "uri") or parsed.port == 0):
        raise ValueError("Esperada uma URL HTTPS sem credenciais.")
    return value


def target_key(target):
    return tuple(target.get(k, "") for k in ("product", "scenario", "kubernetes", "architecture", "region", "variant"))


def counts(targets):
    observed = Counter(t["outcome"] for t in targets)
    return {key: observed[key] for key in OUTCOMES}


def validate_campaign(campaign):
    error = next(INPUT_VALIDATOR.iter_errors(campaign), None)
    if error:
        raise ValueError(f"Entrada inválida em {error.json_path} ({error.validator}).")

    targets = campaign["targets"]
    if len({target_key(t) for t in targets}) != len(targets):
        raise ValueError("Combinação prevista duplicada.")
    if campaign["state"] != "IN_PROGRESS" and any(t["outcome"] == "PENDING" for t in targets):
        raise ValueError("Use NOT_RUN para alvos sem execução após o encerramento.")

    cleanup = campaign["cleanup"]
    status = cleanup["status"]
    destroy = cleanup.get("destroy", {}).get("status")
    residual = cleanup.get("residual_resources")
    recovered = any(cleanup.get(k, {}).get("status") == "PASSED" for k in ("janitor", "destroy_retry"))
    if status in ("DESTROYED", "RECOVERED") and residual and residual["count"]:
        raise ValueError("O inventário residual contradiz a limpeza concluída.")
    if status == "DESTROYED" and destroy not in (None, "PASSED"):
        raise ValueError("O status Destroy contradiz DESTROYED.")
    if status == "RECOVERED" and not (cleanup.get("recovery_evidence") or destroy == "FAILED" and recovered):
        raise ValueError("RECOVERED requer falha no Destroy e recuperação por Janitor ou Destroy Retry.")
    if status == "KEPT" and not cleanup.get("retention") and not campaign["simulated"]:
        raise ValueError("KEPT requer motivo e evidência da retenção.")
    if status == "FAILED" and recovered and "batch_summary" not in cleanup:
        raise ValueError("A recuperação bem-sucedida contradiz uma falha final de limpeza.")

    links = campaign.get("links", {})
    for url in [links[k] for k in ("execution", "release_notes") if k in links]:
        https_url(url)
    for link in links.get("evidence", []):
        https_url(link["url"])
    if "retention" in cleanup:
        https_url(cleanup["retention"]["evidence_url"])
    if "recovery_evidence" in cleanup:
        for url in cleanup["recovery_evidence"].values():
            https_url(url)
    observations = [*campaign.get("quality_gates", {}).values(),
                    *(cleanup[k] for k in CLEANUP_STEPS if k in cleanup)]
    for observation in observations + ([residual] if residual else []):
        if "evidence_url" in observation:
            https_url(observation["evidence_url"])


def load_fixture(scenario):
    if scenario not in SCENARIOS:
        raise ValueError("Cenário desconhecido.")
    fixture = json.loads((FIXTURES / f"{scenario}.json").read_bytes())
    validate_campaign(fixture)
    if not fixture["simulated"] or fixture.get("scenario") != scenario:
        raise ValueError("A fixture deve identificar a simulação e o cenário solicitado.")
    return fixture


def event_id(campaign):
    normalized = {**campaign, "targets": sorted(campaign["targets"], key=target_key)}
    data = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "cert-" + hashlib.sha256(data.encode("utf-8")).hexdigest()
