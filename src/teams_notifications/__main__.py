import argparse
import json
from pathlib import Path

from .card import LOGO, render_card, result
from .model import SCENARIOS, counts, event_id, load_fixture
from .transport import corporate_envelope, envelope, serialize, serialize_corporate, serialize_payload


def write_campaign(campaign, output, *, fixture=False, run_url=None, image_url=LOGO):
    card = render_card(campaign, run_url=run_url, image_url=image_url)
    coverage = counts(campaign["targets"])
    identifier = event_id(campaign)
    corporate = serialize_corporate(corporate_envelope(campaign, card))
    teams = envelope(card)
    personal = serialize_payload(teams) if fixture else serialize(teams)
    summary = (
        f"### {result(campaign, coverage)[1]}\n\n"
        + ("SIMULAÇÃO · " if campaign["simulated"] else "")
        + f"Bottlerocket {campaign['version']} · evento `{identifier}`\n\n"
        + f"- Certificação `{campaign['certification_id']}`\n"
        + f"- {len(campaign['targets'])} previstos · {coverage['PASSED']} aprovados · "
          f"{coverage['FAILED']} reprovados · {coverage['PENDING']} pendentes · "
          f"{coverage['NOT_RUN']} não executados · {coverage['INCONCLUSIVE']} inconclusivos\n"
        + f"- Cleanup · `{campaign['cleanup']['status']}`\n"
        + f"- `NOT_SENT` · {len(personal)} bytes (Teams) · {len(corporate)} bytes (HTTP genérico)\n"
    )
    destination = output / (campaign["scenario"] if fixture else campaign["certification_id"])
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in (("fixture.json" if fixture else "input.json", campaign), ("card.json", card)):
        (destination / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (destination / "payload.json").write_bytes(personal)
    (destination / "corporate-payload.json").write_bytes(corporate)
    (destination / "summary.md").write_text(summary, encoding="utf-8")
    return summary


def generate(scenario, output, **context):
    return write_campaign(load_fixture(scenario), output, fixture=True, **context)


def main():
    parser = argparse.ArgumentParser(description="Gera o Adaptive Card e os dois envelopes, sem envio.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--scenario", choices=[*SCENARIOS, "all"])
    source.add_argument("--input", type=Path, help="JSON consolidado da certificação")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--run-url", help="URL da execução a exibir no card")
    parser.add_argument("--image-url", default=LOGO, help="URL HTTPS pública do logo oficial")
    args = parser.parse_args()
    context = {"run_url": args.run_url, "image_url": args.image_url}
    try:
        if args.input:
            print(write_campaign(json.loads(args.input.read_bytes()), args.output, **context))
        else:
            for name in SCENARIOS if args.scenario == "all" else [args.scenario]:
                print(generate(name, args.output, **context))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Falha na geração dos cards. {exc}\n")


if __name__ == "__main__":
    main()
