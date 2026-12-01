import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from certification.github import GitHubError
from examples.adapter import admit, build_result
from watcher.contracts import digest


def identities():
    executor = {
        "repository": "example-org/modules-eks", "repository_id": 42,
        "workflow": "certify-bottlerocket.yml", "workflow_id": 7, "workflow_ref": "refs/heads/main",
        "workflow_sha": "a" * 40, "module_repository": "example-org/modules-eks",
        "module_ref": "v1.2.3", "module_sha": "b" * 40, "suite_revision": "c" * 40, "retention": "DESTROY",
    }
    requested = {
        "request_id": "request-" + "e" * 64, "required_gates": ["terraform_test"],
        "target": {"orchestrator": "EKS", "scenario": "managed", "kubernetes_version": "1.36",
                   "bottlerocket_version": "1.2.3", "variant": "aws-k8s-1.36", "architecture": "arm64",
                   "region": "sa-east-1", "ami_id": "ami-f0123456"},
    }
    request = {
        "schema_version": "1", "batch_id": "batch-" + "d" * 64, "campaign_id": "campaign-" + "f" * 64,
        "executor": executor, "attempt": 1, "targets": [requested], "policy_revision": "e" * 64,
    }
    environment = {
        "GITHUB_ACTOR": "example-automation", "GITHUB_TRIGGERING_ACTOR": "example-automation",
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_REPOSITORY": executor["repository"], "GITHUB_REPOSITORY_ID": "42", "GITHUB_SHA": executor["workflow_sha"],
        "GITHUB_REF": executor["workflow_ref"], "GITHUB_WORKFLOW_SHA": executor["workflow_sha"],
        "GITHUB_WORKFLOW_REF": f"{executor['repository']}/.github/workflows/{executor['workflow']}@{executor['workflow_ref']}",
        "CERTIFICATION_PRODUCT": "EKS", "CERTIFICATION_EXECUTOR_WORKFLOW": executor["workflow"],
        "CERTIFICATION_EXECUTOR_REF": executor["workflow_ref"], "CERTIFICATION_DISPATCH_ACTOR": "example-automation",
        "CERTIFICATION_MODULE_REPOSITORY": executor["module_repository"],
        "CERTIFICATION_SUITE_REVISION": executor["suite_revision"],
    }
    return request, environment


class AdapterTests(unittest.TestCase):
    def test_atomic_reference_creation_and_duplicate_admission(self):
        request, environment = identities()
        path = f"refs/heads/certification-admission/{request['batch_id']}"
        client = Mock()
        client._get.side_effect = [GitHubError(404), {"tree": {"sha": "1" * 40}}, {"ref": path}]
        client._request.side_effect = [(201, {"sha": "2" * 40}),
                                       (201, {"ref": path, "object": {"sha": "2" * 40}})]
        admit(client, request, environment)
        marker = json.loads(client._request.call_args_list[0].args[1]["message"])
        self.assertEqual(marker, {"request_digest": digest(request), "batch_id": request["batch_id"],
                                  "run_id": 1, "run_attempt": 1})
        self.assertEqual(client._request.call_args_list[0].args[1]["parents"], [environment["GITHUB_SHA"]])
        self.assertEqual(client._request.call_args_list[1].args[1], {"ref": path, "sha": "2" * 40})
        with self.assertRaisesRegex(ValueError, "already admitted"):
            admit(client, request, {**environment, "GITHUB_RUN_ID": "2"})
        self.assertEqual(client._request.call_count, 2)

    def test_reference_creator_wins_when_both_workers_read_missing_ref(self):
        request, environment = identities()
        path = f"refs/heads/certification-admission/{request['batch_id']}"
        client = Mock()
        tree = {"tree": {"sha": "1" * 40}}
        client._get.side_effect = [GitHubError(404), tree, GitHubError(404), tree]
        client._request.side_effect = [
            (201, {"sha": "2" * 40}), (201, {"ref": path, "object": {"sha": "2" * 40}}),
            (201, {"sha": "3" * 40}), GitHubError(422),
        ]
        admit(client, request, environment)
        with self.assertRaises(GitHubError) as rejected:
            admit(client, request, {**environment, "GITHUB_RUN_ID": "2"})
        self.assertEqual(rejected.exception.status, 422)
        self.assertEqual(client._request.call_args_list[3].args[0], "/repos/example-org/modules-eks/git/refs")

    def test_ref_actor_and_native_rerun_fail_before_admission(self):
        request, environment = identities()
        client = Mock()
        for key, changed in (("GITHUB_REF", "refs/heads/another"), ("GITHUB_TRIGGERING_ACTOR", "someone-else"),
                             ("GITHUB_RUN_ATTEMPT", "2")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                admit(client, request, {**environment, key: changed})
        client._get.assert_not_called()

    def test_no_test_observation_does_not_manufacture_success_and_cleanup_is_independent(self):
        request, environment = identities()
        with tempfile.TemporaryDirectory() as temporary:
            observations = Path(temporary)
            result = build_result(request, environment, observations)
            self.assertEqual(result["targets"], [])
            self.assertEqual(result["cleanup"], {"status": "UNKNOWN"})
            self.assertNotIn("consumed_module_sha", result)
            cleaned = {"status": "DESTROYED", "destroy": {"status": "PASSED",
                       "evidence_url": "https://example.com/cleanup"}}
            (observations / "cleanup.json").write_text(json.dumps(cleaned), encoding="utf-8")
            result = build_result(request, environment, observations)
            self.assertEqual(result["targets"], [])
            self.assertEqual(result["cleanup"], cleaned)
