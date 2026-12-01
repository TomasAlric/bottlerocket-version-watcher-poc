"""Envio manual de cards de simulação ao webhook de teste do Teams."""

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
from .transport import identifiers, serialize_corporate, serialize_payload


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


def post(endpoint, body, *, authorization=None, read_confirmation=False):
    connection = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=15)
    path = endpoint.path or "/"
    if endpoint.query:
        path += "?" + endpoint.query
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if authorization:
        headers["Authorization"] = authorization
    try:
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        reply = None
        if (read_confirmation and response.status in (200, 201)
                and response.getheader("Content-Type", "").split(";")[0].strip().lower() == "application/json"):
            data = response.read(4097)
            if len(data) <= 4096:
                try:
                    reply = json.loads(data)
                except (ValueError, RecursionError):
                    pass
        return response.status, reply
    finally:
        connection.close()


def deliver(payload, webhook_url, *, transport, authorization=None):
    report = {
        "event_id": None,
        "observed_at_utc": datetime.now(timezone.utc).isoformat(),
        "http_status": None,
        "status": "BLOCKED",
    }
    try:
        if transport == "power_automate":
            body = serialize_corporate(payload)
            report["event_id"] = payload["event_id"]
        elif transport == "teams_webhook":
            body = serialize_payload(payload)
            report["event_id"] = identifiers(payload)[1]
        else:
            raise ValueError("Transporte inválido")
        report["payload_sha256"] = hashlib.sha256(body).hexdigest()
    except (KeyError, ValueError, TypeError):
        report["detail"] = "Payload incompatível com o transporte selecionado."
        return report
    try:
        endpoint = parse_endpoint(webhook_url)
        if authorization and not re.fullmatch(r"Bearer [A-Za-z0-9._~+/-]+={0,2}", authorization):
            raise ValueError("Autorização inválida")
    except (ValueError, TypeError):
        report["detail"] = "Configure a URL HTTPS e a autenticação do destino selecionado."
        return report
    try:
        status, reply = post(endpoint, body, authorization=authorization,
                             read_confirmation=transport == "power_automate")
    except (OSError, http.client.HTTPException, ValueError):
        report.update(status="UNKNOWN", detail="Sem resposta HTTP conclusiva. Confira o histórico do fluxo.")
        return report
    report["http_status"] = status
    if 200 <= status < 300:
        publication_id = reply.get("publication_id") if isinstance(reply, dict) else None
        if (isinstance(publication_id, str)
                and re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", publication_id)
                and reply.get("event_id") == report["event_id"] and reply.get("status") == "DELIVERED"):
            report.update(status="DELIVERED", publication_id=publication_id,
                          detail="Fluxo confirmou a publicação correlacionada pelo evento.")
        else:
            report.update(status="ACCEPTED", detail="Webhook aceitou o POST. Publicação no chat aguarda confirmação.")
    elif status == 408 or status >= 500:
        report.update(status="UNKNOWN", detail="Resposta HTTP inconclusiva. Confira o histórico do fluxo.")
    else:
        report.update(status="FAILED", detail="Webhook rejeitou o POST.")
    return report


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
        if identifiers(payload) != (scenario, report["event_id"]):
            raise ValueError("Identificadores divergentes")
    except (OSError, ValueError, KeyError, TypeError, IndexError, StopIteration, AttributeError):
        report["detail"] = "Artefato inválido, ausente ou incompatível com os dados de teste."
        return report
    report.update(deliver(payload, webhook_url, transport="teams_webhook"))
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
