import copy
import unittest
from unittest.mock import Mock

from certification.config import load_config, validate_config
from certification.plan import build_campaigns, eligible_requests, validate_batch
from watcher.contracts import make_request

VERSION = "1.2.3"
POLICY = "a" * 64
ORIGIN = {
    "mode": "aws-read-only", "policy_revision": POLICY, "observed_at": "2026-05-20T12:00:00Z",
    "source": "https://example.com/releases", "code_revision": "b" * 40,
}


def make_catalog():
    catalog = {
        "window": [VERSION],
        "releases": {VERSION: {"release": {"version": VERSION, "url": "https://example.com/releases/1.2.3"}}},
        "combinations": {},
        "requests": {},
    }
    for service, scenario, kube, arch, ami in (
        ("EKS", "managed", "1.34", "arm64", "ami-ff123456"),
        ("EKS", "managed", "1.34", "x86_64", "ami-f0123456"),
        ("EKS", "karpenter", "1.36", "arm64", "ami-f1123456"),
        ("ECS", "ec2", None, "x86_64", "ami-f2123456"),
    ):
        target = {
            "orchestrator": service, "scenario": scenario, "kubernetes_version": kube,
            "bottlerocket_version": VERSION, "variant": f"aws-k8s-{kube}" if kube else "aws-ecs-2",
            "architecture": arch, "region": "sa-east-1", "ami_id": ami,
        }
        request = make_request(target, mode="aws-read-only", origin=ORIGIN, policy_revision=POLICY,
                               suite_revision="c" * 40)
        request_id = request["request_id"]
        catalog["requests"][request_id] = {"request": request, "result": None}
        catalog["combinations"][request_id] = {
            "active": True,
            "current": {
                "request_id": request_id,
                "target": target,
                "eligibility": {"status": "CONFIRMED"},
                "availability": {"status": "CONFIRMED"},
            },
        }
    return catalog


def executor_snapshot(settings):
    executor = {k: v for k, v in settings.items() if k != "module_selection"}
    return {
        **executor, "repository_id": 7 if executor["repository"].endswith("-eks") else 8,
        "workflow_id": 9, "workflow_sha": "d" * 40, "module_sha": "e" * 40, "module_ref": "v2.3.4",
    }


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.catalog = make_catalog()
        self.config = load_config()
        for product in self.config["products"]:
            product["enabled"] = True
            product["executor"]["suite_revision"] = "a" * 40
        self.resolver = Mock(side_effect=executor_snapshot)

    def plan(self, *, baseline=(), campaigns=(), **selection):
        return build_campaigns(
            self.catalog, self.config, baseline=baseline, campaigns=campaigns,
            resolve_executor=self.resolver, **selection,
        )

    def test_default_config_disables_external_effects(self):
        defaults = load_config()
        self.assertFalse(defaults["dispatch_enabled"])
        self.assertFalse(defaults["notifications_enabled"])
        self.assertEqual(defaults["limits"]["max_parallel"], 1)
        self.assertEqual([product["id"] for product in defaults["products"]],
                         ["eks-managed", "eks-karpenter", "ecs-ec2"])
        self.config["dispatch_enabled"] = True
        with self.assertRaisesRegex(ValueError, "authorized destinations"):
            validate_config(self.config)
        self.config["dispatch_enabled"] = False
        validate_config(self.config)
        self.config["products"].append({**self.config["products"][0], "id": "overlap"})
        with self.assertRaisesRegex(ValueError, "overlapping"):
            validate_config(self.config)

    def test_campaign_batches_version_and_scenarios_with_pinned_module_snapshot(self):
        self.config["limits"]["max_targets_per_batch"] = 1
        before = copy.deepcopy(self.catalog)
        campaigns = self.plan()
        self.assertEqual(len(campaigns), 1)
        campaign = campaigns[0]
        self.assertEqual(campaign["version"], VERSION)
        self.assertEqual(campaign["release"]["html_url"], "https://example.com/releases/1.2.3")
        self.assertEqual(len(campaign["batches"]), 4)
        self.assertEqual(self.resolver.call_count, 2)
        self.assertEqual(self.catalog, before)
        for batch in campaign["batches"]:
            validate_batch(batch)
            self.assertEqual(batch["executor"]["module_sha"], "e" * 40)
            self.assertEqual(batch["executor"]["module_ref"], "v2.3.4")
            self.assertEqual(batch["executor"]["workflow_ref"], "refs/heads/main")
            self.assertEqual(len(batch["targets"]), 1)
            self.assertEqual(batch["attempt"], 1)
        self.assertEqual(self.plan(campaigns=campaigns), [])

    def test_activation_keeps_existing_backlog_outside_incremental_selection(self):
        baseline = list(self.catalog["requests"])
        self.assertEqual(self.plan(baseline=baseline), [])
        self.resolver.assert_not_called()
        with self.assertRaisesRegex(ValueError, "explicit"):
            self.plan(selection="backlog", baseline=baseline)
        chosen = baseline[0]
        planned = self.plan(selection="backlog", request_ids=[chosen], baseline=baseline)
        self.assertEqual(len(planned[0]["material_ids"]), 1)
        self.assertEqual(planned[0]["batches"][0]["targets"][0]["request_id"], chosen)
        self.assertEqual(self.plan(baseline=baseline, campaigns=planned), [])

    def test_material_change_replans_but_branch_head_only_does_not(self):
        first = self.plan()
        self.resolver.side_effect = lambda settings: {**executor_snapshot(settings), "workflow_sha": "f" * 40}
        self.assertEqual(self.plan(campaigns=first), [])
        self.resolver.side_effect = lambda settings: {**executor_snapshot(settings), "module_sha": "1" * 40,
                                                      "module_ref": "v2.3.5"}
        updated = self.plan(campaigns=first)
        self.assertNotEqual(first[0]["campaign_id"], updated[0]["campaign_id"])
        self.assertEqual(first[0]["batches"][0]["executor"]["module_sha"], "e" * 40)
        self.assertEqual(updated[0]["batches"][0]["executor"]["module_sha"], "1" * 40)

    def test_regression_operation_is_deliberate_bounded_and_idempotent(self):
        first = self.plan()
        with self.assertRaisesRegex(ValueError, "operation ID"):
            self.plan(campaigns=first, selection="regression", versions=["window"])
        next_run = self.plan(campaigns=first, selection="regression", versions=["window"], operation_id="change-123")
        self.assertNotEqual(first[0]["campaign_id"], next_run[0]["campaign_id"])
        self.assertEqual(self.plan(campaigns=first + next_run, selection="regression", versions=["window"],
                                   operation_id="change-123"), [])
        self.config["limits"]["max_targets_per_campaign"] = 2
        with self.assertRaisesRegex(ValueError, "Selected scope exceeds"):
            self.plan(selection="regression", versions=["window"], operation_id="change-456")

    def test_unavailable_stale_and_mismatched_catalog_rows(self):
        first, second, third, fourth = self.catalog["combinations"].values()
        first["current"]["availability"]["status"] = "NOT_EXECUTED"
        second["active"] = False
        third["current"]["eligibility"]["status"] = "UNKNOWN"
        self.assertEqual(list(eligible_requests(self.catalog)), [fourth["current"]["request_id"]])
        fourth["current"]["target"] = {**fourth["current"]["target"], "region": "us-east-1"}
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.plan()
