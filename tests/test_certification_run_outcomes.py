import unittest
from copy import deepcopy
from json import dumps

from certification.consolidate import consolidate
from certification.evidence import read_archive
from teams_notifications.card import render_card
from teams_notifications.model import counts
from test_certification_github import WEB, archive_bytes, batch, metadata, outcome


DESTROYED = {"status": "DESTROYED", "destroy": {"status": "PASSED", "evidence_url": WEB}}


def consolidate_artifact(request, run, result):
    _, observed = read_archive(archive_bytes(result), None, request, run)
    campaign = {"campaign_id": request["campaign_id"], "release": {"version": "1.70.0"}, "batches": [request]}
    return consolidate(campaign, {request["batch_id"]: {"run": run, "result": observed}})


class RemoteConclusionTests(unittest.TestCase):
    def test_non_success_conclusion_blocks_an_all_passed_artifact(self):
        request = batch()
        for conclusion in ("failure", "cancelled", "timed_out"):
            with self.subTest(conclusion=conclusion):
                run = metadata(request, conclusion=conclusion)
                artifact = outcome(request, run)
                artifact["cleanup"] = DESTROYED
                consolidated = consolidate_artifact(request, run, artifact)
                self.assertEqual(counts(consolidated["targets"])["INCONCLUSIVE"], 1)
                self.assertEqual(counts(consolidated["targets"])["PASSED"], 0)
                self.assertEqual(consolidated["quality_gates"]["terraform_test"]["status"], "UNKNOWN")
                self.assertEqual(consolidated["cleanup"]["status"], "DESTROYED")
                self.assertNotIn("Certificação aprovada", dumps(render_card(consolidated), ensure_ascii=False))

    def test_failure_preserves_evidence_of_cleanup_failure_after_tests_pass(self):
        request = batch()
        run = metadata(request, conclusion="failure")
        consolidated = consolidate_artifact(request, run, outcome(request, run))
        self.assertEqual(counts(consolidated["targets"])["PASSED"], 1)
        self.assertEqual(consolidated["cleanup"]["status"], "FAILED")
        self.assertIn("Testes aprovados; limpeza falhou", dumps(render_card(consolidated), ensure_ascii=False))

    def test_failure_preserves_supported_mixed_target_results(self):
        request = batch()
        extra = deepcopy(request["targets"][0])
        extra["request_id"] = "request-" + "4" * 64
        extra["target"]["architecture"] = "x86_64"
        request["targets"].append(extra)
        run = metadata(request, conclusion="failure")
        artifact = outcome(request, run)
        artifact["targets"][1].update(outcome="FAILED", gates={
            "terraform_test": {"status": "FAILED", "evidence_url": WEB},
        })
        artifact["cleanup"] = DESTROYED
        consolidated = consolidate_artifact(request, run, artifact)
        self.assertEqual(counts(consolidated["targets"])["PASSED"], 1)
        self.assertEqual(counts(consolidated["targets"])["FAILED"], 1)
        self.assertIn("Certificação reprovada", dumps(render_card(consolidated), ensure_ascii=False))
