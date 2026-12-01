import json
import tempfile
import unittest
from pathlib import Path

from teams_notifications.__main__ import generate, write_campaign
from teams_notifications.card import BANNER, render_card
from teams_notifications.model import SCENARIOS, counts, event_id, load_fixture, validate_campaign
from teams_notifications.transport import MAX_BYTES, corporate_envelope, envelope, identifiers, serialize_payload

RUN = "https://github.example.invalid/example-org/modules-eks/actions/runs/100/attempts/1"


class TeamsCardTests(unittest.TestCase):
    def test_five_fixtures_match_the_matrix_and_both_transports(self):
        expected = {
            "success": ((18, 0, 0, 0, 0), "DESTROYED", "Certificação aprovada"),
            "certification_failed": ((16, 2, 0, 0, 0), "DESTROYED", "Certificação reprovada"),
            "partial": ((12, 0, 6, 0, 0), "UNKNOWN", "Certificação parcial"),
            "cleanup_failed": ((18, 0, 0, 0, 0), "FAILED", "Testes aprovados; limpeza falhou"),
            "cancelled": ((4, 0, 0, 14, 0), "UNKNOWN", "Execução cancelada"),
        }
        with tempfile.TemporaryDirectory() as directory:
            for scenario in SCENARIOS:
                with self.subTest(scenario=scenario):
                    root = Path(directory) / scenario
                    summary = generate(scenario, root.parent, run_url=RUN)
                    campaign = json.loads((root / "fixture.json").read_bytes())
                    targets = campaign["targets"]
                    self.assertTrue(campaign["simulated"])
                    self.assertEqual(len(targets), 18)
                    self.assertEqual({t["region"] for t in targets}, {"sa-east-1"})
                    for product, group, versions in (
                        ("EKS", "Managed Node Group", ("1.34", "1.35", "1.36", "1.37")),
                        ("EKS", "Karpenter", ("1.34", "1.35", "1.36", "1.37")),
                        ("ECS", "EC2", (None,)),
                    ):
                        actual = {(t.get("kubernetes"), t["architecture"]) for t in targets
                                  if (t["product"], t["scenario"]) == (product, group)}
                        self.assertEqual(actual, {(v, a) for v in versions for a in ("arm64", "x86_64")})
                    coverage, cleanup, title = expected[scenario]
                    self.assertEqual(tuple(counts(targets).values()), coverage)
                    self.assertEqual(campaign["cleanup"]["status"], cleanup)

                    card = json.loads((root / "card.json").read_bytes())
                    teams = (root / "payload.json").read_bytes()
                    flow = (root / "corporate-payload.json").read_bytes()
                    self.assertEqual(card["type"], "AdaptiveCard")
                    self.assertEqual(card["version"], "1.2")
                    self.assertEqual(json.loads(teams), envelope(card))
                    self.assertEqual(json.loads(flow), corporate_envelope(campaign, card))
                    self.assertLessEqual(max(len(teams), len(flow)), MAX_BYTES)
                    self.assertEqual(serialize_payload(json.loads(teams)), teams)
                    self.assertEqual(identifiers(json.loads(teams)), (scenario, event_id(campaign)))
                    visible = json.dumps(card, ensure_ascii=False)
                    for label in (BANNER, title, cleanup, "Continuous Infrastructure Certification",
                                  "Compatibility Matrix", "Quality Gates", "Execution Details",
                                  "Infrastructure Cleanup", "Containers Products · Automated Certification"):
                        self.assertIn(label, visible)
                    if scenario != "success":
                        self.assertNotIn("Certificação aprovada", visible)
                    if scenario == "partial":
                        self.assertIn("Sem falhas nas combinações concluídas; cobertura incompleta", visible)
                    for target in targets:
                        if target["outcome"] == "FAILED":
                            self.assertIn(target["detail"].rstrip("."), visible)
                    self.assertIn(event_id(campaign), summary)
                    self.assertIn("NOT_SENT", summary)

    def test_contradictions_are_rejected(self):
        duplicate = load_fixture("partial")
        duplicate["targets"][1] = duplicate["targets"][0]
        missing = load_fixture("partial")
        del missing["targets"][-1]["outcome"]
        ended = load_fixture("partial")
        ended["state"] = "COMPLETED"
        misleading_counts = load_fixture("partial")
        misleading_counts["counts"] = {"PASSED": 18}
        unproved_inventory = load_fixture("success")
        unproved_inventory["cleanup"]["residual_resources"] = {"count": 0}
        for campaign in (duplicate, missing, ended, misleading_counts, unproved_inventory):
            with self.assertRaises(ValueError):
                validate_campaign(campaign)

    def test_production_input_drives_matrix_and_links_without_fixture_values(self):
        campaign = {
            "schema_version": "1", "certification_id": "release-1",
            "simulated": False, "version": "v2.9.1", "certification_type": "Validação de AMI",
            "state": "COMPLETED", "cleanup": {"status": "UNKNOWN"},
            "targets": [{"product": "ECS", "scenario": "EC2", "architecture": "arm64",
                         "region": "eu-central-1", "outcome": "PASSED"}],
            "links": {"execution": RUN, "evidence": [{"title": "Critérios", "url": RUN}]},
        }
        card = render_card(campaign)
        contents = json.dumps(card, ensure_ascii=False)
        for label in ("SIMULAÇÃO", "Dados de teste", "v1.70.0", "Recursos residuais", "Kubernetes", "Duração",
                      "Certificação aprovada", "EKS"):
            self.assertNotIn(label, contents)
        for label in ("v2.9.1", "Validação de AMI", "1 alvo previsto", "eu", "Critérios",
                      "Sem evidência informada", "Testes aprovados; verificação dos gates incompleta"):
            self.assertIn(label, contents)
        self.assertEqual(card["actions"], [{"type": "Action.OpenUrl", "title": "Execução", "url": RUN}])
        with tempfile.TemporaryDirectory() as directory:
            write_campaign(campaign, Path(directory))
            payload = json.loads((Path(directory) / "release-1/corporate-payload.json").read_bytes())
            self.assertEqual(payload["adaptive_card"], card)
        with self.assertRaises(ValueError):
            serialize_payload(envelope(card))
        campaign["quality_gates"] = {"terraform_test": {"status": "FAILED"}}
        self.assertIn("Certificação reprovada em Quality Gates", json.dumps(render_card(campaign), ensure_ascii=False))

    def test_cleanup_kept_recovered_and_inventory(self):
        campaign = load_fixture("success")
        campaign["cleanup"] = {"status": "KEPT", "destroy": {"status": "NOT_RUN"}}
        held = json.dumps(render_card(campaign), ensure_ascii=False)
        self.assertIn("KEPT", held)
        self.assertIn("Testes aprovados; infraestrutura mantida", held)
        self.assertNotIn("Recursos residuais", held)
        self.assertNotIn("Certificação aprovada", held)
        campaign["cleanup"] = {
            "status": "RECOVERED", "destroy": {"status": "FAILED"},
            "janitor": {"status": "PASSED"}, "destroy_retry": {"status": "NOT_RUN"},
            "residual_resources": {"count": 0, "evidence_url": RUN},
        }
        recovered = json.dumps(render_card(campaign), ensure_ascii=False)
        for label in ("RECOVERED", "Destroy** · Falhou", "Janitor** · Aprovado",
                      "Destroy Retry** · Não executado", "Recursos residuais** · 0", "Inventário"):
            self.assertIn(label, recovered)
        campaign["cleanup"]["residual_resources"]["count"] = 1
        with self.assertRaises(ValueError):
            render_card(campaign)

    def test_determinism_and_no_links_inferred(self):
        campaign = load_fixture("success")
        original = render_card(campaign, run_url=RUN)
        campaign["targets"].reverse()
        self.assertEqual(original, render_card(campaign, run_url=RUN))
        self.assertEqual(original["actions"][0]["url"], RUN)
        self.assertEqual(render_card(campaign)["actions"], original["actions"][-1:])
        campaign["duration_seconds"] += 1
        self.assertNotEqual(original["body"][0]["id"], event_id(campaign))

    def test_large_matrix_compacts_display_but_preserves_coverage(self):
        campaign = load_fixture("certification_failed")
        campaign["targets"] = [
            {"product": f"Produto {n}", "scenario": "Validação", "architecture": "arm64",
             "region": "sa-east-1", "outcome": "FAILED", "detail": f"Falha do alvo {n}"}
            for n in range(60)
        ]
        campaign["links"]["evidence"] = [{"title": "Consolidado da campanha", "url": RUN}]
        card = render_card(campaign)
        content = json.dumps(card, ensure_ascii=False)
        self.assertIn("60 alvos previstos", content)
        self.assertIn("Mais 57 alvos reprovados", content)
        self.assertIn("Outros 54 produtos e cenários", content)
        self.assertIn("Consolidado da campanha", content)
        self.assertNotIn("Falha do alvo 59", content)
        self.assertLessEqual(len(serialize_payload(envelope(card))), MAX_BYTES)

    def test_byte_limit_and_simulation_banner(self):
        payload = envelope(render_card(load_fixture("success")))
        card = payload["attachments"][0]["content"]
        card["body"].append({"type": "TextBlock", "text": "ç" * (MAX_BYTES // 2)})
        with self.assertRaisesRegex(ValueError, "20 KiB"):
            serialize_payload(payload)
        card["body"].pop()
        banner = next(item for item in card["body"] if item.get("id") == "simulation")
        banner["items"][0]["text"] = ""
        with self.assertRaises(ValueError):
            serialize_payload(payload)
