"""Build independent Teams and Power Automate envelopes for the same card."""

import json
import re

from jsonschema import Draft202012Validator

from .card import BANNER
from .model import ROOT, SCENARIOS, event_id, https_url

MEDIA_TYPE = "application/vnd.microsoft.card.adaptive"
MAX_BYTES = 20 * 1024
FLOW_VALIDATOR = Draft202012Validator(
    json.loads((ROOT / "schemas/certification-card-power-automate-v1.json").read_bytes())
)


def envelope(card):
    return {"type": "message", "attachments": [{"contentType": MEDIA_TYPE, "contentUrl": None, "content": card}]}


def corporate_envelope(campaign, card):
    payload = {"schema_version": "1", "event_id": event_id(campaign),
               "certification_id": campaign["certification_id"], "adaptive_card": card}
    FLOW_VALIDATOR.validate(payload)
    return payload


def identifiers(payload):
    body = payload["attachments"][0]["content"]["body"]
    banner = next(item for item in body if item.get("id") == "simulation")
    label = banner["items"][0]
    if banner["type"] != "Container" or label["type"] != "TextBlock" or label["text"] != BANNER:
        raise ValueError("Aviso de simulação inválido.")
    return label["id"], body[0]["id"]


def serialize(data):
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(body) > MAX_BYTES:
        raise ValueError("O payload ultrapassa o teto interno de 20 KiB.")
    return body


def serialize_payload(payload):
    if not isinstance(payload, dict) or set(payload) != {"type", "attachments"} or payload["type"] != "message":
        raise ValueError("Envelope Teams inválido.")
    attachments = payload["attachments"]
    if not isinstance(attachments, list) or len(attachments) != 1:
        raise ValueError("Esperado exatamente um anexo.")
    attachment = attachments[0]
    if (not isinstance(attachment, dict) or set(attachment) != {"contentType", "contentUrl", "content"}
            or attachment["contentType"] != MEDIA_TYPE or attachment["contentUrl"] is not None):
        raise ValueError("Anexo Teams inválido.")
    card = attachment["content"]
    if not isinstance(card, dict) or card.get("type") != "AdaptiveCard" or card.get("version") != "1.2":
        raise ValueError("Esperado AdaptiveCard versão 1.2.")
    try:
        scenario, event = identifiers(payload)
        actions = card["actions"]
        if (scenario not in SCENARIOS or not re.fullmatch(r"cert-[0-9a-f]{64}", event)
                or not isinstance(actions, list) or len(actions) > 2
                or any(a["type"] != "Action.OpenUrl" for a in actions)):
            raise ValueError("Card fora do perfil de teste pessoal.")
        for action in actions:
            https_url(action["url"])
    except (KeyError, TypeError, IndexError, ValueError, AttributeError, StopIteration):
        raise ValueError("Identificação, aviso de simulação ou ações do card inválidos.") from None
    return serialize(payload)


def serialize_corporate(payload):
    if not FLOW_VALIDATOR.is_valid(payload):
        raise ValueError("Envelope HTTP genérico inválido.")
    try:
        card = payload["adaptive_card"]
        actions = card["actions"]
        if (card["body"][0]["id"] != payload["event_id"]
                or not isinstance(actions, list) or len(actions) > 2):
            raise ValueError("Identificação ou ações inconsistentes.")
        for action in actions:
            if action["type"] != "Action.OpenUrl":
                raise ValueError("Ação não autorizada no cartão.")
            https_url(action["url"])
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ValueError("Cartão incompatível com o transporte.") from None
    return serialize(payload)
