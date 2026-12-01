"""Serialize the Teams webhook envelope to the bytes used for the POST."""

import json
import re

from .card import BANNER
from .model import SCENARIOS

MEDIA_TYPE = "application/vnd.microsoft.card.adaptive"
MAX_BYTES = 20 * 1024


def envelope(card):
    return {"type": "message", "attachments": [{"contentType": MEDIA_TYPE, "contentUrl": None, "content": card}]}


def identifiers(payload):
    header, product = payload["attachments"][0]["content"]["body"][:2]
    return product["id"], header["id"]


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
        banner = card["body"][2]["items"][0]["text"]
        actions = card["actions"]
        informative = isinstance(actions, list) and 1 <= len(actions) <= 3 and all(
            a["type"] == "Action.OpenUrl" and a["url"].startswith("https://") for a in actions)
        valid = (scenario in SCENARIOS and re.fullmatch(r"poc05a-[0-9a-f]{24}", event)
                 and banner == BANNER and informative)
    except (KeyError, TypeError, IndexError, ValueError, AttributeError):
        valid = False
    if not valid:
        raise ValueError("Identificação, aviso de simulação ou ações do card inválidos.")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("O payload ultrapassa o teto interno de 20 KiB.")
    return data
