import json
import unittest

from certification.consolidate import consolidate
from teams_notifications.card import render_card
from teams_notifications.model import counts
from teams_notifications.transport import corporate_envelope, serialize_corporate

URL = "https://github.example.invalid/example-org/modules-eks/actions/runs/100"
CENTRAL = "https://github.example.invalid/example-org/watcher/actions/runs/500"


def planned(orchestrator, scenario, *, index=0, required=("terraform_test",)):
    return {"request_id": f"{orchestrator}-{index}", "required_gates": required, "target": {
        "orchestrator": orchestrator, "scenario": scenario, "region": "sa-east-1",
        "architecture": "x86_64", "bottlerocket_version": "1.70.0", "ami_id": "ami-01234567890123456",
        "variant": "aws-ecs-2" if orchestrator == "ECS" else "aws-k8s-1.35",
        "kubernetes_version": "1.35" if orchestrator == "EKS" else None,
    }}


def record(target, outcome, *, cleanup=None, conclusion="success", gates=True):
    return {
        "run": {"id": 100, "run_attempt": 2, "status": "completed", "conclusion": conclusion,
                "html_url": URL, "run_started_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:20:31Z"},
        "result": {"targets": [{"request_id": target["request_id"], "outcome": outcome,
                                "gates": {"terraform_test": {"status": outcome, "evidence_url": URL}} if gates else {}}],
                   "cleanup": cleanup or {"status": "DESTROYED", "destroy": {"status": "PASSED", "evidence_url": URL}}},
    }


class ConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.eks = planned("EKS", "managed")
        self.ecs = planned("ECS", "ec2")
        self.campaign = {
            "campaign_id": "campaign-test",
            "release": {"version": "1.70.0", "tag": "v1.70.0",
                        "url": "https://github.com/bottlerocket-os/bottlerocket/releases/tag/v1.70.0"},
            "batches": [{"batch_id": "eks", "targets": [self.eks]},
                        {"batch_id": "ecs", "targets": [self.ecs]}],
        }

    def test_success_in_one_product_failure_in_another_preserve_denominator(self):
        consolidated = consolidate(self.campaign, {
            "eks": record(self.eks, "PASSED"),
            "ecs": record(self.ecs, "FAILED", conclusion="failure"),
        }, execution_url=CENTRAL, evidence_url=CENTRAL)
        self.assertEqual(counts(consolidated["targets"]),
                         {"PASSED": 1, "FAILED": 1, "PENDING": 0, "NOT_RUN": 0, "INCONCLUSIVE": 0})
        self.assertEqual(consolidated["quality_gates"]["terraform_test"]["status"], "FAILED")
        self.assertEqual(consolidated["duration_seconds"], 1231)
        self.assertEqual(consolidated["cleanup"]["status"], "DESTROYED")
        self.assertNotIn("residual_resources", consolidated["cleanup"])
        card = render_card(consolidated)
        text = json.dumps(card, ensure_ascii=False)
        self.assertIn("Certificação reprovada", text)
        self.assertIn("Managed Node Groups", text)
        self.assertIn(URL + "/attempts/2", text)
        self.assertIn(CENTRAL, text)
        self.assertNotIn("SIMULAÇÃO", text)
        serialize_corporate(corporate_envelope(consolidated, card))

    def test_omitted_result_during_poll_and_timeout_are_not_approval(self):
        pending = consolidate(self.campaign, {"eks": record(self.eks, "PASSED")})
        self.assertEqual(pending["state"], "IN_PROGRESS")
        self.assertEqual(counts(pending["targets"])["PENDING"], 1)
        records = {"eks": record(self.eks, "PASSED", gates=False),
                   "ecs": {"run": {"status": "completed", "conclusion": "timed_out"}}}
        ended = consolidate(self.campaign, records)
        self.assertEqual(counts(ended["targets"])["INCONCLUSIVE"], 2)
        self.assertEqual(ended["cleanup"]["status"], "UNKNOWN")
        self.assertIn("Certificação inconclusiva", json.dumps(render_card(ended), ensure_ascii=False))
        cancelled = {"status": "completed", "conclusion": "cancelled"}
        final = consolidate(self.campaign, {"eks": {"run": cancelled}, "ecs": {"run": cancelled}}, partial=True)
        self.assertEqual(final["state"], "CANCELLED")
        self.assertEqual(counts(final["targets"])["INCONCLUSIVE"], 2)

    def test_retention_recovery_and_mixed_cleanup_failure(self):
        recovered = {
            "status": "RECOVERED", "destroy": {"status": "FAILED", "evidence_url": URL},
            "janitor": {"status": "PASSED", "evidence_url": URL},
        }
        kept = {"status": "KEPT", "retention": {"reason": "Retenção autorizada", "evidence_url": URL}}
        records = {"eks": record(self.eks, "PASSED", cleanup=recovered),
                   "ecs": record(self.ecs, "PASSED", cleanup=kept)}
        consolidated = consolidate(self.campaign, records)
        self.assertEqual(consolidated["cleanup"]["status"], "KEPT")
        self.assertIn("recovery_evidence", consolidated["cleanup"])
        self.assertIn("Retenção autorizada", json.dumps(render_card(consolidated), ensure_ascii=False))
        records["ecs"] = record(self.ecs, "PASSED")
        self.assertEqual(consolidate(self.campaign, records)["cleanup"]["status"], "RECOVERED")
        records["ecs"] = record(self.ecs, "PASSED", cleanup={"status": "FAILED"})
        failed = consolidate(self.campaign, records)
        self.assertEqual(failed["cleanup"]["status"], "FAILED")
        self.assertIn("Testes aprovados; limpeza falhou", json.dumps(render_card(failed), ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
