"""Render certification input as an informational Adaptive Card 1.2."""

import re
from itertools import groupby

from .model import CLEANUP_STEPS, GATES, OUTCOMES, counts, event_id, https_url, target_key, validate_campaign

LOGO = "https://avatars.githubusercontent.com/u/61023959?s=200&v=4"
BANNER = "SIMULAÇÃO — Dados de teste"
LABELS = dict(zip(OUTCOMES, ("Aprovados", "Reprovados", "Pendentes", "Não executados", "Inconclusivos")))
OBSERVATIONS = {
    "PASSED": "Aprovado", "FAILED": "Falhou", "PENDING": "Pendente",
    "NOT_RUN": "Não executado", "UNKNOWN": "Desconhecido", "NOT_APPLICABLE": "Não se aplica",
}
CLEANUP = {
    "DESTROYED": ("✅", "Destruição concluída", "good"),
    "FAILED": ("⚠️", "Falha na limpeza. Ação operacional necessária", "attention"),
    "UNKNOWN": ("🟡", "Desfecho da limpeza desconhecido", "default"),
    "KEPT": ("📌", "Infraestrutura mantida intencionalmente", "default"),
    "RECOVERED": ("🔧", "Limpeza recuperada após falha", "good"),
}


def text(value, **style):
    return {"type": "TextBlock", "text": value, "wrap": True, **style}


def literal(value):
    return re.sub(r"([\\`*_{}\[\]()#<>~])", r"\\\1", " ".join(value.split()))


def link(title, url):
    # Percent-encode parentheses for the Markdown link destination.
    return f"[{literal(title)}]({url.replace('(', '%28').replace(')', '%29')})"


def section(title, items):
    return {"type": "Container", "spacing": "medium", "separator": True, "items": [
        text(title, weight="bolder", size="medium"), *items,
    ]}


def result(campaign, coverage):
    if campaign["state"] == "CANCELLED":
        return "⏹️", "Execução cancelada", "default"
    if coverage["FAILED"]:
        return "❌", "Certificação reprovada", "attention"
    if campaign["state"] == "INCONCLUSIVE" or coverage["INCONCLUSIVE"]:
        return "🟡", "Certificação inconclusiva", "default"
    if coverage["PENDING"] == len(campaign["targets"]):
        return "🟡", "Certificação pendente", "default"
    if coverage["NOT_RUN"] == len(campaign["targets"]):
        return "⚪", "Certificação não executada", "default"
    if campaign["state"] == "IN_PROGRESS" or coverage["PENDING"] or coverage["NOT_RUN"]:
        return "🟡", "Certificação parcial", "default"
    gates = campaign.get("quality_gates", {})
    observed = [gates.get(key, {}).get("status") for key in GATES
                if gates.get(key, {}).get("required", True)]
    if "FAILED" in observed:
        return "❌", "Certificação reprovada em Quality Gates", "attention"
    cleanup = campaign["cleanup"]["status"]
    if cleanup == "FAILED":
        return "⚠️", "Testes aprovados; limpeza falhou", "attention"
    if any(status not in ("PASSED", "NOT_APPLICABLE") for status in observed):
        return "🟡", "Testes aprovados; verificação dos gates incompleta", "default"
    return {
        "DESTROYED": ("✅", "Certificação aprovada", "good"),
        "UNKNOWN": ("🟡", "Testes aprovados; limpeza sem confirmação", "default"),
        "KEPT": ("📌", "Testes aprovados; infraestrutura mantida", "default"),
        "RECOVERED": ("🔧", "Certificação aprovada após recuperação da limpeza", "good"),
    }[cleanup]


def status_row(icon, title, color, size="default"):
    return {"type": "ColumnSet", "columns": [
        {"type": "Column", "width": "auto", "items": [text(icon, size=size, color=color)]},
        {"type": "Column", "width": "stretch", "items": [text(title, size=size, weight="bolder")]},
    ]}


def planned(total):
    return "1 alvo previsto" if total == 1 else f"{total} alvos previstos"


def metric_row(coverage, keys):
    return {"type": "ColumnSet", "spacing": "small", "columns": [
        {"type": "Column", "width": "stretch", "items": [
            text(str(coverage[key]), size="large", weight="bolder"),
            text(LABELS[key], spacing="none"),
        ]}
        for key in keys
    ]}


def matrix(targets):
    rows = []
    groups = [(identity, list(group)) for identity, group in groupby(
        targets, key=lambda t: (t["product"], t["scenario"]))
    ]
    displayed = groups[:6]
    if len(groups) > 6:
        remaining = [target for _, group in groups[6:] for target in group]
        displayed.append(((f"Outros {len(groups) - 6} produtos e cenários", ""), remaining))
    for labels, members in displayed:
        coverage = counts(members)
        breaks = " · ".join(
            f"{number}\u00a0{LABELS[key].lower().removesuffix('s') if number == 1 else LABELS[key].lower()}"
            for key, number in coverage.items() if number
        )
        name = " · ".join(value for value in labels if value)
        rows += [text(literal(name), weight="bolder", spacing="small"),
                 text(f"{planned(len(members))} · {breaks}", spacing="none", isSubtle=True)]
    failures = [target for target in targets if target["outcome"] == "FAILED"]
    for target in failures[:3]:
        identity = [target["product"], target["scenario"], target.get("kubernetes"),
                    target.get("variant"), target["architecture"], target["region"]]
        name = literal(" · ".join(value for value in identity if value))
        detail = f" · {literal(target['detail'])}" if "detail" in target else ""
        rows.append(text(f"❌ {name}{detail}", spacing="small"))
    if len(failures) > 3:
        rows.append(text(f"Mais {len(failures) - 3} alvos reprovados no total da matriz.", spacing="small"))
    return rows


def observation_row(name, observation):
    value = OBSERVATIONS[observation["status"]] if observation else "Sem evidência informada"
    if observation and observation.get("required") is False and observation["status"] != "NOT_APPLICABLE":
        value += " · Opcional"
    if observation and "evidence_url" in observation:
        value += " · " + link("Evidência", observation["evidence_url"])
    return text(f"**{name}** · {value}", spacing="small")


def details(campaign, targets, event):
    fields = {
        "Kubernetes": sorted({t["kubernetes"] for t in targets if "kubernetes" in t},
                             key=lambda version: tuple(map(int, version.split(".")))),
        "Arquiteturas": sorted({t["architecture"] for t in targets}),
        "Regiões": sorted({t["region"] for t in targets}),
        "Ambiente": [campaign["environment"]] if "environment" in campaign else [],
    }
    if "duration_seconds" in campaign:
        minutes, seconds = divmod(campaign["duration_seconds"], 60)
        fields["Duração simulada" if campaign["simulated"] else "Duração"] = [f"{minutes} min {seconds} s"]
    rows = [text(f"**{name}** · {literal(', '.join(values[:6]))}", spacing="small")
            for name, values in fields.items() if values]
    for name, values in fields.items():
        if len(values) > 6:
            rows.append(text(f"Mais {len(values) - 6} valores em {name}.", spacing="small"))
    evidence = campaign.get("links", {}).get("evidence", [])
    rows.extend(text(link(item["title"], item["url"]), spacing="small") for item in evidence)
    certification_id = campaign["certification_id"]
    if len(certification_id) > 36:
        certification_id = f"{certification_id[:21]}…{certification_id[-8:]}"
    identity = f"Certificação · {literal(certification_id)}"
    if "revision" in campaign:
        identity += f" · Revisão {campaign['revision']}"
    rows.append(text(identity, size="small", isSubtle=True))
    # Break the digest without creating a horizontally unwrappable word in narrow clients.
    rows.append(text(f"Evento · {event[:21]}…{event[-8:]}", size="small", isSubtle=True, spacing="none"))
    return rows


def cleanup_details(cleanup):
    status = cleanup["status"]
    icon, description, color = CLEANUP[status]
    rows = [status_row(icon, f"{status} · {description}", color)]
    rows.extend(observation_row(label, cleanup[key]) for key, label in CLEANUP_STEPS.items() if key in cleanup)
    if len(cleanup.get("batch_summary", {})) > 1:
        states = " · ".join(f"{label} {amount}" for label, amount in sorted(cleanup["batch_summary"].items()))
        rows.append(text(f"**Lotes** · {states}", spacing="small"))
    if "retention" in cleanup:
        retention = cleanup["retention"]
        rows.append(text(f"**Retenção** · {literal(retention['reason'])} · "
                         + link("Evidência", retention["evidence_url"]), spacing="small"))
    if "recovery_evidence" in cleanup:
        recovery = cleanup["recovery_evidence"]
        rows.append(text(link("Falha inicial", recovery["failure_url"]) + " · "
                         + link("Recuperação", recovery["recovery_url"]), spacing="small"))
    if "residual_resources" in cleanup:
        residual = cleanup["residual_resources"]
        rows.append(text(f"**Recursos residuais** · {residual['count']} · "
                         + link("Inventário", residual["evidence_url"]), spacing="small"))
    return rows


def render_card(campaign, *, image_url=LOGO, run_url=None):
    validate_campaign(campaign)
    https_url(image_url)
    if run_url is not None:
        https_url(run_url)
    identifier = event_id(campaign)
    targets = sorted(campaign["targets"], key=target_key)
    coverage = counts(targets)
    icon, title, color = result(campaign, coverage)
    logo = {"type": "Image", "url": image_url, "altText": "Logo do Bottlerocket", "width": "64px"}
    body = [
        text("Containers Products", size="extraLarge", weight="bolder", id=identifier),
        text("Continuous Infrastructure Certification", spacing="none", isSubtle=True),
        {"type": "ColumnSet", "spacing": "medium", "columns": [
            {"type": "Column", "width": "auto", "items": [logo]},
            {"type": "Column", "width": "stretch", "verticalContentAlignment": "center", "items": [
                text("Bottlerocket " + literal(campaign["version"]), size="large", weight="bolder"),
                text(literal(campaign["certification_type"]), spacing="small"),
            ]},
        ]},
    ]
    if campaign["simulated"]:
        body.append({"type": "Container", "style": "emphasis", "id": "simulation", "items": [
            text(BANNER, weight="bolder", id=campaign.get("scenario", "simulation-label")),
        ]})
    body.append(status_row(icon, title, color, size="large"))
    if campaign["state"] == "IN_PROGRESS" and coverage["PASSED"] and not coverage["FAILED"]:
        body.append(text("Sem falhas nas combinações concluídas; cobertura incompleta", spacing="small"))
    gates = campaign.get("quality_gates", {})
    body.extend([
        section(f"Cobertura · {planned(len(targets))}", [
            metric_row(coverage, OUTCOMES[:2]), metric_row(coverage, OUTCOMES[2:4]),
            *([metric_row(coverage, ("INCONCLUSIVE",))] if coverage["INCONCLUSIVE"] else []),
        ]),
        section("Compatibility Matrix", matrix(targets)),
        section("Quality Gates", [observation_row(label, gates.get(key)) for key, label in GATES.items()]),
        section("Execution Details", details(campaign, targets, identifier)),
        section("Infrastructure Cleanup", cleanup_details(campaign["cleanup"])),
        text("Containers Products · Automated Certification", separator=True, size="small", isSubtle=True),
    ])
    links = campaign.get("links", {})
    actions = [
        {"type": "Action.OpenUrl", "title": label, "url": url}
        for label, url in (("Execução", run_url or links.get("execution")), ("Notas oficiais", links.get("release_notes")))
        if url
    ]
    return {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard",
            "version": "1.2", "body": body, "actions": actions}
