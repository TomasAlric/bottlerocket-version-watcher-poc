"""Render a validated campaign with Adaptive Cards 1.2 host styles."""

import re
from collections import Counter
from urllib.parse import urlsplit

from .model import OUTCOMES, PRODUCTS, event_id, validate_fixture

REPOSITORY = "https://github.com/TomasAlric/bottlerocket-version-watcher-poc"
LOGO = "https://avatars.githubusercontent.com/u/61023959?s=200&v=4"
BANNER = "SIMULAÇÃO — POC pessoal"
TITLES = {
    "success": ("✅", "Certificação aprovada — simulação"),
    "certification_failed": ("❌", "Certificação reprovada — simulação"),
    "partial": ("🟡", "Certificação parcial — simulação"),
    "cleanup_failed": ("⚠️", "Testes aprovados; limpeza falhou — simulação"),
    "cancelled": ("⏹️", "Execução cancelada — simulação"),
}
CLEANUP = {
    "DESTROYED": ("✅", "Destruição concluída"),
    "FAILED": ("⚠️", "Falha na limpeza. Ação operacional necessária"),
    "UNKNOWN": ("🟡", "Desfecho da limpeza desconhecido"),
}


def text(value, **style):
    return {"type": "TextBlock", "text": value, "wrap": True, **style}


def heading(title):
    return text(title, weight="bolder", separator=True, spacing="medium")


def render_card(fixture, *, image_url=LOGO, run_url=None, revision=None):
    validate_fixture(fixture)
    if not isinstance(image_url, str) or any(c.isspace() for c in image_url):
        raise ValueError("A imagem precisa de uma URL HTTPS.")
    url = urlsplit(image_url)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None:
        raise ValueError("A imagem precisa de uma URL HTTPS pública.")

    scenario = fixture["scenario"]
    event = event_id(fixture)
    mark, title = TITLES[scenario]
    logo = {"type": "Image", "url": image_url, "altText": "Logo do Bottlerocket", "width": "36px"}
    body = [
        text("Containers Products", size="extraLarge", weight="bolder", id=event),
        {"type": "ColumnSet", "id": scenario, "columns": [
            {"type": "Column", "width": "auto", "items": [logo]},
            {"type": "Column", "width": "stretch", "verticalContentAlignment": "center",
             "items": [text("Bottlerocket " + fixture["version"], size="medium", weight="bolder")]},
        ]},
        {"type": "Container", "style": "emphasis", "items": [text(BANNER, weight="bolder")]},
        text(f"{mark}  {title}", weight="bolder", size="large"),
        heading("Cobertura da campanha"),
    ]
    passed, failed, pending, not_run = (fixture["counts"][k] for k in OUTCOMES)
    body += [
        text(f"{fixture['planned']} previstas · {passed} aprovadas · {failed} reprovadas · "
             f"{pending} pendentes · {not_run} não executadas", spacing="small"),
        heading("Produtos e cenários"),
    ]
    labels = ("aprovada", "reprovada", "pendente", "não executada")
    for product, name in PRODUCTS.items():
        totals = Counter(t["outcome"] for t in fixture["targets"] if t["product"] == product)
        coverage = ", ".join(
            f"{totals[k]} {label if totals[k] == 1 else label + 's'}"
            for k, label in zip(OUTCOMES, labels) if totals[k]
        )
        body.append(text(f"**{name}** · {coverage}", spacing="small"))

    targets = fixture["targets"]
    versions = sorted({t["kubernetes"] for t in targets if t["kubernetes"]})
    arch = sorted({t["architecture"] for t in targets})
    regions = sorted({t["region"] for t in targets})
    body += [
        text(f"Kubernetes (EKS) {', '.join(versions)} · {' e '.join(arch)}", spacing="medium"),
        text(f"{' · '.join(regions)}\n\nDuração simulada da campanha · {fixture['duration_minutes']} min",
             spacing="small"),
    ]
    if failed:
        body.append(heading("Alvos reprovados"))
        for t in targets:
            if t["outcome"] == "FAILED":
                body.append(text(f"**{PRODUCTS[t['product']]}** · {t['architecture']} · {t['region']}\n\n{t['detail']}",
                                 spacing="small"))
    elif pending:
        body.append(text("Sem falhas nas combinações concluídas; cobertura incompleta",
                         separator=True, weight="bolder"))
    elif not_run:
        body.append(text(f"{not_run} combinações ficaram sem execução após o cancelamento.",
                         separator=True, weight="bolder"))
    cleanup = fixture["cleanup"]
    symbol, description = CLEANUP[cleanup]
    body += [
        heading("Limpeza simulada"),
        text(f"{symbol} {cleanup} · {description}", spacing="small", weight="bolder"),
        text(f"{scenario} · {event}", size="small", isSubtle=True, spacing="medium"),
    ]

    actions = []
    if run_url is not None:
        if not re.fullmatch(re.escape(REPOSITORY) + r"/actions/runs/[1-9]\d*(/attempts/[1-9]\d*)?", run_url):
            raise ValueError("Esperada uma URL de execução da POC neste repositório.")
        actions.append({"type": "Action.OpenUrl", "title": "Run da POC", "url": run_url})
    if revision is not None:
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError("Informe o SHA completo e publicado da fixture.")
        actions.append({"type": "Action.OpenUrl", "title": "Cenário", "url":
                        f"{REPOSITORY}/blob/{revision}/fixtures/teams/{scenario}.json"})
    actions.append({"type": "Action.OpenUrl", "title": "Notas oficiais", "url":
                    "https://github.com/bottlerocket-os/bottlerocket/releases/tag/" + fixture["version"]})
    return {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard",
            "version": "1.2", "body": body, "actions": actions}
