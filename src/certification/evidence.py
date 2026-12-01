"""Validate remote results as data bound to a request and a verified run."""

import hashlib
import io
import json
import stat
import zlib
from datetime import datetime, timedelta
from functools import lru_cache
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from watcher.contracts import SCHEMAS, digest, _validate_url

MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_RESULT_BYTES = 256 * 1024


@lru_cache
def result_validator():
    schema = json.loads((SCHEMAS / "certification-batch-result-v1.json").read_bytes())
    common = json.loads((SCHEMAS / "common-v1.json").read_bytes())
    registry = Registry().with_resource("common-v1.json", Resource.from_contents(common))
    return Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())


def _timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(0):
        raise ValueError("A observação deve indicar um horário UTC.")
    return stamp


def _validate_links(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "evidence_url":
                _validate_url(item)
            else:
                _validate_links(item)
    elif isinstance(value, list):
        for item in value:
            _validate_links(item)


def _validate_cleanup(cleanup, retention):
    status = cleanup["status"]
    destroy = cleanup.get("destroy", {}).get("status")
    recovering_steps = [cleanup.get(step, {}).get("status") for step in ("janitor", "destroy_retry")]
    if status == "DESTROYED" and destroy != "PASSED":
        raise ValueError("DESTROYED requer evidência de Destroy aprovado.")
    if status == "RECOVERED" and (destroy != "FAILED" or "PASSED" not in recovering_steps):
        raise ValueError("RECOVERED requer falha de Destroy e recuperação comprovada.")
    if status == "KEPT" and (retention != "KEEP" or destroy == "PASSED" or "PASSED" in recovering_steps):
        raise ValueError("KEPT requer uma solicitação de retenção compatível com o cleanup.")
    if status == "FAILED" and ("FAILED" not in (destroy, *recovering_steps) or "PASSED" in recovering_steps):
        raise ValueError("FAILED requer uma falha de limpeza sem recuperação comprovada.")
    if status in ("DESTROYED", "RECOVERED") and cleanup.get("residual_resources", {}).get("count", 0):
        raise ValueError("O inventário residual contradiz a limpeza concluída.")


def validate_result(result, batch, run):
    error = next(result_validator().iter_errors(result), None)
    if error:
        raise ValueError(f"Resultado operacional inválido em {error.json_path} ({error.validator}).")
    executor = batch["executor"]
    binding = {
        **{key: batch[key] for key in ("campaign_id", "batch_id", "attempt", "policy_revision")},
        **{key: executor[key] for key in ("module_repository", "module_ref", "suite_revision")},
        "request_digest": digest(batch),
        "executor": {
            **{key: executor[key] for key in ("repository", "workflow", "workflow_ref", "workflow_sha")},
            "run_id": run["id"], "run_attempt": run["run_attempt"],
        },
    }
    if any(result[key] != value for key, value in binding.items()):
        raise ValueError("Resultado operacional não corresponde à solicitação e à tentativa.")
    observed = _timestamp(result["observed_at"])
    started = _timestamp(run["run_started_at"])
    updated = _timestamp(run["updated_at"])
    if not started - timedelta(seconds=5) <= observed <= updated + timedelta(minutes=1):
        raise ValueError("Observação do resultado fora da janela da tentativa.")
    consumed = result.get("consumed_module_sha")
    if consumed is not None and consumed != executor["module_sha"]:
        raise ValueError("Módulo consumido diverge do módulo solicitado.")

    expected = {entry["request_id"]: entry for entry in batch["targets"]}
    seen = set()
    for target in result["targets"]:
        request_id = target["request_id"]
        matching = expected.get(request_id)
        if request_id in seen or matching is None or target["target"] != matching["target"]:
            raise ValueError("Resultado contém alvo inesperado, divergente ou duplicado.")
        seen.add(request_id)
        outcome = target["outcome"]
        observed_ami = target.get("observed_ami_id")
        if observed_ami is not None and observed_ami != matching["target"]["ami_id"]:
            raise ValueError("AMI usada diverge do alvo solicitado.")
        if outcome in ("PASSED", "FAILED") and consumed is None:
            raise ValueError("A execução precisa informar o commit do módulo consumido.")
        gates = target["gates"]
        if outcome == "PASSED" and any(gates.get(key, {}).get("status") != "PASSED"
                                       for key in matching["required_gates"]):
            raise ValueError("Aprovação de alvo sem evidência dos gates obrigatórios.")
    _validate_cleanup(result["cleanup"], executor["retention"])
    _validate_links(result)


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("O resultado operacional contém campos duplicados.")
    return obj


def _invalid_number(_):
    raise ValueError("Número JSON inválido no resultado operacional.")


def read_archive(raw, expected_digest, batch, run):
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise ValueError("Arquivo do resultado operacional excede o limite.")
    actual = "sha256:" + hashlib.sha256(raw).hexdigest()
    if expected_digest is not None and actual != expected_digest:
        raise ValueError("Digest do arquivo diverge dos metadados GitHub.")
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) != 1 or entries[0].orig_filename != "result.json":
                raise ValueError("O arquivo deve conter somente result.json.")
            entry = entries[0]
            file_type = stat.S_IFMT(entry.external_attr >> 16)
            if (file_type not in (0, stat.S_IFREG) or entry.flag_bits & 1
                    or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or entry.file_size > MAX_RESULT_BYTES):
                raise ValueError("result.json possui formato ou tamanho inválido.")
            with archive.open(entry) as content:
                data = content.read(MAX_RESULT_BYTES + 1)
    except (BadZipFile, RuntimeError, EOFError, OSError, zlib.error):
        raise ValueError("Arquivo do resultado operacional inválido.") from None
    if len(data) > MAX_RESULT_BYTES:
        raise ValueError("result.json excede o limite de tamanho.")
    try:
        result = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_keys, parse_constant=_invalid_number)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("result.json precisa conter JSON UTF-8 válido.") from None
    validate_result(result, batch, run)
    return actual, result
