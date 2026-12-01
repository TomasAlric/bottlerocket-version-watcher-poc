import copy
import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from certification.config import load_config
from certification.consolidate import consolidate
from certification.notifications import prepare
from certification.orchestrator import edit_campaign, install_plans, step
from certification.plan import build_campaigns, refresh_waiting
from teams_notifications.model import counts
from test_certification_operations import EVIDENCE, MemoryState, NOW
from test_certification_plan import ORIGIN, VERSION, executor_snapshot
from watcher.contracts import digest
from watcher.matrix import load_policy, ssm_parameter
from watcher.reconcile import empty_state, reconcile

ROOT = Path(__file__).resolve().parents[1]
REGION = "sa-east-1"
MINORS = ("1.34", "1.35", "1.36", "1.37")
EKS_VARIANTS = tuple(f"aws-k8s-{minor}" for minor in MINORS)
ECS_VARIANT = "aws-ecs-2"


class ReleaseScopeTests(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy(ROOT / "config/watcher.json")
        self.config = load_config()
        for product in self.config["products"]:
            product["enabled"] = True
            product["executor"]["suite_revision"] = "a" * 40
        self.store = MemoryState()
        self.catalog = empty_state("aws-read-only")
        self.release = {"version": VERSION, "tag": f"v{VERSION}", "url": "https://example.com/releases/1.2.3"}
        self.resolve = Mock(side_effect=executor_snapshot)
        self.client = Mock()
        self.client.dispatch.side_effect = lambda _: self.client.dispatch.call_count
        self.ecs_fails = False
        self.client.get_run.side_effect = lambda batch, run_id, _: self.finished(batch, run_id)
        self.client.admitted_run.side_effect = self.admitted
        self.client.collect.side_effect = self.verified

    def finished(self, batch, run_id):
        failed = self.ecs_fails and batch["targets"][0]["target"]["orchestrator"] == "ECS"
        return {"id": run_id, "run_attempt": 1, "status": "completed", "conclusion": "failure" if failed else "success"}

    def admitted(self, batch, _):
        entry = self.store.value["campaigns"][batch["campaign_id"]]["batches"][batch["batch_id"]]
        return self.finished(batch, entry["run_id"])

    def collect(self, ami_variants, *, support=True):
        variants = (*EKS_VARIANTS, ECS_VARIANT)
        evidence = {
            "release_variants": {VERSION: {"tag": f"v{VERSION}", "status": "CONFIRMED",
                                          "source": "https://example.com/variants", "variants": list(variants)}},
            "eks_support": {REGION: {"status": "CONFIRMED", "source": "https://example.com/support",
                                     "observed_at": ORIGIN["observed_at"], "valid_until": "2026-05-21T00:00:00Z",
                                     "versions": {minor: {"status": "STANDARD_SUPPORT"} for minor in MINORS}}}
            if support else {},
            "amis": {REGION: {
                ssm_parameter(variant, arch, VERSION): {"status": "CONFIRMED", "ami_id": f"ami-{index:08x}"}
                for index, (variant, arch) in enumerate(
                    (v, a) for v in variants for a in self.policy["architectures"]
                ) if variant in ami_variants
            }},
        }
        self.catalog = reconcile(self.catalog, [self.release], self.policy, {**ORIGIN, "policy_revision": digest(self.policy)},
                                 "c" * 40, evidence=evidence, as_of=NOW)

    def scan(self, baseline=(), **selection):
        before = {cid: entry["plan"] for cid, entry in self.store.value["campaigns"].items()}
        plans = build_campaigns(self.catalog, self.config, baseline=baseline, campaigns=before.values(),
                                resolve_executor=self.resolve, **selection)
        install_plans(self.store, plans, before, self.config)
        return plans

    def verified(self, batch, run):
        rows = [{"request_id": target["request_id"], "outcome": "PASSED",
                 "gates": {gate: {"status": "PASSED"} for gate in target["required_gates"]}}
                for target in batch["targets"]]
        if run["conclusion"] == "failure":
            rows[0]["outcome"] = "FAILED"
            rows[0]["gates"]["terraform_test"]["status"] = "FAILED"
        return {"result": {"targets": rows, "cleanup": {"status": "DESTROYED", "destroy": {"status": "PASSED"}}}}

    def conclude_batches(self):
        self.config["dispatch_enabled"] = True
        for _ in range(24):
            step(self.store, self.client, self.config)
            if all(row["status"] == "COLLECTED" for entry in self.store.value["campaigns"].values()
                   for row in entry["batches"].values()):
                return
        self.fail("Available batches did not finish")

    def test_watcher_emits_twelve_then_six_for_one_frozen_release(self):
        self.collect((*EKS_VARIANTS, ECS_VARIANT))
        self.assertEqual(len(self.catalog["requests"]), 12)
        first, = self.scan()
        self.assertEqual(len(first["waiting_targets"]), 6)
        self.assertEqual(len(consolidate(first, {})["targets"]), 18)
        self.assertEqual(self.scan(), [])
        self.conclude_batches()
        self.assertEqual(prepare(self.store, EVIDENCE)["notifications"], {})

        self.collect((*EKS_VARIANTS, ECS_VARIANT))
        self.assertEqual(len(self.catalog["requests"]), 18)
        amended, = self.scan()
        self.assertEqual(amended["campaign_id"], first["campaign_id"])
        self.assertEqual(amended["batches"][:len(first["batches"])], first["batches"])
        self.assertEqual(amended["waiting_targets"], {})
        self.assertEqual(len(self.store.value["campaigns"]), 1)
        self.assertEqual(self.scan(), [])
        self.conclude_batches()
        state = prepare(self.store, EVIDENCE)
        entry = state["campaigns"][first["campaign_id"]]
        self.assertEqual(entry["phase"], "CLOSED")
        self.assertEqual(counts(entry["published_material"]["targets"])["PASSED"], 18)
        self.assertEqual(len(state["notifications"]), 1)
        self.assertEqual(len(prepare(self.store, EVIDENCE)["notifications"]), 1)
        self.assertEqual(self.client.dispatch.call_count, len(amended["batches"]))

    def test_late_ecs_ami_interruption_resume_and_explicit_failed_update(self):
        self.collect(EKS_VARIANTS)
        first, = self.scan()
        cid = first["campaign_id"]
        self.collect(EKS_VARIANTS)
        self.scan()
        self.conclude_batches()
        ready = self.store.value["campaigns"][cid]
        self.assertEqual(len(ready["plan"]["waiting_targets"]), 2)
        self.assertTrue(all(slot["target"]["ami_id"] is None for slot in ready["plan"]["waiting_targets"].values()))
        self.assertEqual(prepare(self.store, EVIDENCE)["notifications"], {})

        edit_campaign(self.store, cid, "interrupt")
        interrupted = prepare(self.store, EVIDENCE, campaign_id=cid, explicit=True)
        old_event, = interrupted["notifications"]
        self.assertEqual(interrupted["campaigns"][cid]["published_material"]["state"], "INCONCLUSIVE")
        self.assertEqual(counts(interrupted["campaigns"][cid]["published_material"]["targets"])["NOT_RUN"], 2)
        old_batches = copy.deepcopy(interrupted["campaigns"][cid]["batches"])

        # A later controller invocation resumes from the saved state.
        self.store.value = copy.deepcopy(interrupted)
        self.store.value["notifications"][old_event]["status"] = "ACCEPTED"
        edit_campaign(self.store, cid, "resume")
        self.collect((*EKS_VARIANTS, ECS_VARIANT))
        previous = self.store.value["campaigns"][cid]["plan"]
        amended = refresh_waiting(previous, self.catalog, [], self.config["limits"])
        install_plans(self.store, [amended], {cid: previous}, self.config)
        self.assertEqual(self.scan(), [])
        self.assertEqual({bid: self.store.value["campaigns"][cid]["batches"][bid] for bid in old_batches}, old_batches)
        self.ecs_fails = True
        self.conclude_batches()
        self.assertEqual(set(prepare(self.store, EVIDENCE)["notifications"]), {old_event})

        revised = prepare(self.store, EVIDENCE, campaign_id=cid, explicit=True)
        self.assertEqual(len(revised["notifications"]), 2)
        self.assertEqual(revised["notifications"][old_event]["status"], "ACCEPTED")
        entry = revised["campaigns"][cid]
        self.assertEqual(entry["revision"], 2)
        self.assertEqual(counts(entry["published_material"]["targets"])["FAILED"], 1)
        self.assertEqual(len(entry["published_material"]["targets"]), 18)
        self.assertNotIn("Certificação aprovada", json.dumps(
            revised["notifications"][entry["latest_event"]]["payload"], ensure_ascii=False))
        self.assertEqual(self.client.dispatch.call_count, len(entry["batches"]))
        self.assertEqual(len(prepare(self.store, EVIDENCE + "/2", campaign_id=cid, explicit=True)["notifications"]), 2)

    def test_unknown_matrix_prevents_automatic_start_but_allows_an_explicit_target(self):
        self.collect([ECS_VARIANT], support=False)
        self.assertEqual(self.scan(), [])
        request = next(iter(self.catalog["requests"]))
        manual, = self.scan(selection="backlog", request_ids=[request])
        self.assertEqual(manual["scope"], "selected")
        self.assertEqual(manual["waiting_targets"], {})
        self.conclude_batches()
        state = prepare(self.store, EVIDENCE)
        payload = state["notifications"][state["campaigns"][manual["campaign_id"]]["latest_event"]]["payload"]
        self.assertIn("escopo de alvos selecionados", json.dumps(payload, ensure_ascii=False))
        self.assertEqual(len(state["campaigns"][manual["campaign_id"]]["published_material"]["targets"]), 1)

    def test_legacy_backlog_is_visible_but_needs_explicit_selection(self):
        self.collect((*EKS_VARIANTS, ECS_VARIANT))
        baseline = tuple(self.catalog["requests"])
        self.assertEqual(self.scan(baseline), [])
        self.collect((*EKS_VARIANTS, ECS_VARIANT))
        first, = self.scan(baseline)
        self.assertEqual(first["scope"], "release")
        self.assertEqual(len(first["waiting_targets"]), 12)
        self.assertEqual(self.scan(baseline), [])
        self.assertIsNone(refresh_waiting(first, self.catalog, baseline, self.config["limits"]))
        amended, = self.scan(baseline, selection="backlog", versions=[VERSION])
        self.assertEqual(amended["campaign_id"], first["campaign_id"])
        self.assertEqual(amended["waiting_targets"], {})

    def test_full_scope_over_limit_is_never_split_into_independent_campaigns(self):
        self.collect((*EKS_VARIANTS, ECS_VARIANT))
        self.config["limits"]["max_targets_per_campaign"] = 12
        with self.assertRaisesRegex(ValueError, "exceeds max_targets_per_campaign"):
            self.scan()
        self.assertEqual(self.store.value["campaigns"], {})
