import argparse
import json
from pathlib import Path

from .card import LOGO, TITLES, render_card
from .model import OUTCOMES, SCENARIOS, event_id, load_fixture
from .transport import envelope, serialize_payload


def generate(scenario, output, *, revision=None, run_url=None, image_url=LOGO):
    fixture = load_fixture(scenario)
    card = render_card(fixture, revision=revision, run_url=run_url, image_url=image_url)
    data = serialize_payload(envelope(card))
    passed, failed, pending, not_run = (fixture["counts"][k] for k in OUTCOMES)
    summary = (
        f"### {TITLES[scenario][1]}\n\n"
        f"SIMULAÇÃO — POC pessoal · Bottlerocket {fixture['version']}\n\n"
        f"- Cenário `{scenario}` · evento `{event_id(fixture)}`\n"
        f"- {fixture['planned']} previstas · {passed} aprovadas · {failed} reprovadas · "
        f"{pending} pendentes · {not_run} não executadas\n"
        f"- Duração simulada da campanha · {fixture['duration_minutes']} min\n"
        f"- Limpeza simulada · `{fixture['cleanup']}`\n"
        f"- Geração · `NOT_SENT` · {len(data)} bytes no envelope HTTP\n"
    )
    if run_url:
        summary += f"- [Execução da POC de notificação]({run_url})\n"
    destination = output / scenario
    destination.mkdir(parents=True, exist_ok=False)
    for filename, obj in (("fixture.json", fixture), ("card.json", card)):
        (destination / filename).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (destination / "payload.json").write_bytes(data)
    (destination / "summary.md").write_text(summary + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description="Gera cards de simulação em diretórios novos, sem envio.")
    parser.add_argument("--scenario", required=True, choices=[*SCENARIOS, "all"])
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--run-url", help="URL da execução desta POC")
    parser.add_argument("--revision", help="SHA do commit publicado que contém as fixtures")
    parser.add_argument("--image-url", default=LOGO, help="URL HTTPS pública do logo oficial")
    args = parser.parse_args()
    try:
        for name in SCENARIOS if args.scenario == "all" else [args.scenario]:
            print(generate(name, args.output, run_url=args.run_url, revision=args.revision, image_url=args.image_url))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Falha na geração dos cards. {exc}\n")


if __name__ == "__main__":
    main()
