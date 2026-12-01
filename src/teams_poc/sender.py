"""Envio manual de artefatos gerados pela POC ao webhook pessoal do Teams."""

import argparse
import hashlib
import http.client
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .model import SCENARIOS, event_id, validate_campaign
from .transport import identifiers, serialize_payload


def parse_endpoint(value):
    """Confere a URL assinada, preservando o caminho e a query originais."""
    if not value or not value.isascii() or re.search(r'[\x00-\x20\x7f<>"{}|\\^#`]', value):
        raise ValueError("URL inválida")
    endpoint = urlsplit(value)
    if endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None:
        raise ValueError("URL inválida")
    # urlsplit já valida o literal IPv6. Confira também o restante da autoridade.
    host = endpoint.hostname
    if endpoint.netloc.startswith("["):
        if not re.fullmatch(r"\[[^\]]+\](?::[0-9]+)?", endpoint.netloc):
            raise ValueError("Host inválido")
    else:
        labels = host.removesuffix(".").split(".")
        if (len(host.removesuffix(".")) > 253 or endpoint.netloc.endswith(":") or
                any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)):
            raise ValueError("Host inválido")
    if endpoint.port == 0 or re.search(r"%(?![0-9a-fA-F]{2})", value):
        raise ValueError("URL inválida")
    return endpoint


def post(endpoint, body):
    connection = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=15)
    path = endpoint.path or "/"
    if endpoint.query:
        path += "?" + endpoint.query
    try:
        connection.request("POST", path, body=body, headers={"Content-Type": "application/json; charset=utf-8"})
        # Somente o status é necessário. O corpo e os cabeçalhos podem conter dados do fluxo.
        return connection.getresponse().status
    finally:
        connection.close()


def send_one(directory, scenario, webhook_url):
    report = {
        "scenario": scenario,
        "event_id": None,
        "observed_at_utc": datetime.now(timezone.utc).isoformat(),
        "http_status": None,
        "status": "BLOCKED",
    }
    for field in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
        value = os.environ.get(field, "")
        if re.fullmatch(r"[0-9]+", value):
            report[field.lower()] = value
    try:
        fixture = json.loads((directory / "fixture.json").read_text(encoding="utf-8"))
        validate_campaign(fixture)
        if not fixture["simulated"] or fixture.get("scenario") != scenario:
            raise ValueError("Cenário divergente")
        report["event_id"] = event_id(fixture)
        payload = json.loads((directory / "payload.json").read_text(encoding="utf-8"))
        body = serialize_payload(payload)
        if identifiers(payload) != (scenario, report["event_id"]):
            raise ValueError("Identificadores divergentes")
        report["payload_sha256"] = hashlib.sha256(body).hexdigest()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        report["detail"] = "Artefato inválido, ausente ou incompatível com a fixture."
        return report

    if not webhook_url:
        report["detail"] = "Cadastre o secret TEAMS_WEBHOOK_URL para o chat pessoal de teste."
        return report
    try:
        endpoint = parse_endpoint(webhook_url)
    except ValueError:
        report["detail"] = "Configure TEAMS_WEBHOOK_URL com a URL HTTPS original em texto simples."
        return report

    try:
        status = post(endpoint, body)
    except (OSError, http.client.HTTPException):
        report.update(status="UNKNOWN", detail="Sem resposta HTTP conclusiva. Confira o histórico do fluxo.")
        return report
    report["http_status"] = status
    if 200 <= status < 300:
        report.update(status="ACCEPTED", detail="Webhook aceitou o POST. Publicação no chat aguarda confirmação.")
    else:
        report.update(status="FAILED", detail="Webhook retornou um status HTTP fora da faixa 2xx.")
    return report


def run(scenarios, payload_dir, report_dir, webhook_url):
    for index, scenario in enumerate(scenarios):
        report = send_one(payload_dir / scenario, scenario, webhook_url)
        destination = report_dir / scenario / "delivery-report.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        event = report["event_id"] or "indisponível"
        print(f"- {scenario} · `{event}` · **{report['status']}** · {report['detail']}")
        if report["status"] != "ACCEPTED":
            remaining = scenarios[index + 1:]
            if remaining:
                print("- **NOT_SENT** · " + ", ".join(remaining))
            return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=[*SCENARIOS, "all"], required=True)
    parser.add_argument("--payload-dir", type=Path, required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    args = parser.parse_args()
    scenarios = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    return run(scenarios, args.payload_dir, args.report_dir, os.environ.get("TEAMS_WEBHOOK_URL"))


if __name__ == "__main__":
    raise SystemExit(main())
