import io
import json
import unittest
from copy import deepcopy
from hashlib import sha256
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock
from zipfile import ZipFile

from certification.evidence import MAX_RESULT_BYTES, read_archive, validate_result
from certification.github import GitHub, GitHubError
from watcher.contracts import digest

REPO = "example-org/modules-eks"
REF = "refs/heads/certification"
WORKFLOW = "certify-bottlerocket.yml"
SHA = "a" * 40
MODULE = "b" * 40
SUITE = "c" * 40
POLICY = "d" * 64
REQUESTED = "2026-01-01T12:00:01Z"
STARTED = "2026-01-01T12:00:08Z"
ENDED = "2026-01-01T12:00:25Z"
WEB = f"https://github.com/{REPO}/actions/runs"


def batch():
    return {
        "schema_version": "1",
        "campaign_id": "campaign-" + "1" * 64,
        "batch_id": "batch-" + "2" * 64,
        "attempt": 1,
        "policy_revision": POLICY,
        "executor": {
            "repository": REPO, "repository_id": 12, "workflow": WORKFLOW, "workflow_id": 47,
            "workflow_ref": REF, "workflow_sha": SHA, "module_repository": REPO,
            "module_ref": "v3.2.1", "module_sha": MODULE, "suite_revision": SUITE, "retention": "DESTROY",
        },
        "targets": [{
            "request_id": "request-" + "3" * 64,
            "target": {
                "bottlerocket_version": "1.70.0", "orchestrator": "EKS", "scenario": "managed",
                "kubernetes_version": "1.36", "variant": "aws-k8s-1.36", "architecture": "arm64",
                "region": "sa-east-1", "ami_id": "ami-1234abcd",
            },
            "required_gates": ["terraform_test"],
        }],
    }


def metadata(request, *, run_id=30, run_attempt=1, **changes):
    return {
        "event": "workflow_dispatch", "display_title": f"Certification {request['batch_id']}",
        "workflow_id": 47, "path": f".github/workflows/{WORKFLOW}", "head_branch": "certification",
        "head_sha": SHA, "repository": {"id": 12}, "head_repository": {"id": 12},
        "created_at": REQUESTED, "updated_at": ENDED, "run_started_at": STARTED,
        "id": run_id, "run_attempt": run_attempt, "html_url": f"{WEB}/{run_id}",
        "status": "completed", "conclusion": "failure",
        **changes,
    }


def outcome(request, run):
    return {
        "schema_version": "1",
        **{key: request[key] for key in ("campaign_id", "batch_id", "attempt", "policy_revision")},
        "request_digest": digest(request),
        "executor": {
            **{key: request["executor"][key] for key in ("repository", "workflow", "workflow_ref", "workflow_sha")},
            "run_id": run["id"], "run_attempt": run["run_attempt"],
        },
        "module_repository": REPO, "module_ref": "v3.2.1", "consumed_module_sha": MODULE,
        "suite_revision": SUITE, "observed_at": ENDED,
        "targets": [{
            "request_id": record["request_id"], "target": deepcopy(record["target"]), "outcome": "PASSED",
            "observed_ami_id": record["target"]["ami_id"], "evidence_url": f"{WEB}/{run['id']}",
            "gates": {"terraform_test": {"status": "PASSED", "evidence_url": f"{WEB}/{run['id']}"}},
        } for record in request["targets"]],
        "cleanup": {"status": "FAILED", "destroy": {"status": "FAILED", "evidence_url": f"{WEB}/{run['id']}"}},
    }


def archive_bytes(value, filename="result.json"):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(filename, value if isinstance(value, bytes) else json.dumps(value))
    return buffer.getvalue()


class GitHubTests(unittest.TestCase):
    def setUp(self):
        self.github = GitHub("https://api.github.com", "2026-03-10", "test-token")
        self.batch = batch()

    def test_latest_stable_module_annotation_and_snapshot_across_executors(self):
        expected_ref = {"ref": REF, "object": {"type": "commit", "sha": SHA}}
        tag = "v3.2.1"
        tag_ref = {"ref": f"refs/tags/{tag}", "object": {"type": "tag", "sha": "e" * 40}}
        prefix = f"/repos/{REPO}"
        responses = {
            prefix: {"full_name": REPO, "id": 12},
            f"{prefix}/actions/workflows/{WORKFLOW}": {"id": 47, "state": "active",
                                                      "path": f".github/workflows/{WORKFLOW}"},
            f"{prefix}/git/ref/heads/certification": expected_ref,
            f"{prefix}/contents/.github/workflows/{WORKFLOW}?ref={SHA}": {
                "path": f".github/workflows/{WORKFLOW}", "type": "file",
            },
            f"{prefix}/releases/latest": {"tag_name": tag, "draft": False, "prerelease": False},
            f"{prefix}/git/ref/tags/{tag}": tag_ref,
            f"{prefix}/git/tags/{'e' * 40}": {"object": {"type": "commit", "sha": MODULE}},
        }
        self.github._get = Mock(side_effect=responses.__getitem__)
        executor = {key: self.batch["executor"][key] for key in
                    ("repository", "workflow", "workflow_ref", "module_repository", "suite_revision", "retention")}
        executor["module_selection"] = {"strategy": "latest_stable"}
        self.assertEqual(self.github.resolve_executor(executor), self.batch["executor"])
        self.github.resolve_executor({**executor, "retention": "KEEP"})
        calls = [call.args[0] for call in self.github._get.call_args_list]
        self.assertEqual(calls.count(f"{prefix}/releases/latest"), 1)

    def test_dispatch_uses_returned_id_and_preserves_unknown_response(self):
        self.github._ref_sha = Mock(side_effect=[SHA, GitHubError(404)] * 4)
        self.github._request = Mock(side_effect=[(200, {"workflow_run_id": 31}), (204, b""),
                                                (200, {}), GitHubError()])
        self.assertEqual(self.github.dispatch(self.batch), 31)
        self.assertIsNone(self.github.dispatch(self.batch))
        for _ in range(2):
            with self.assertRaises(GitHubError) as info:
                self.github.dispatch(self.batch)
            self.assertIsNone(info.exception.status)
        call = self.github._request.call_args_list[0]
        self.assertEqual(call.args[0], f"/repos/{REPO}/actions/workflows/47/dispatches")
        self.assertEqual(call.args[1]["ref"], "certification")
        self.assertEqual(json.loads(call.args[1]["inputs"]["request_json"]), self.batch)

    def test_dispatch_ref_changes_and_ambiguous_branch_tag_fail_before_post(self):
        for refs in ([MODULE], [SHA, MODULE]):
            self.github._ref_sha = Mock(side_effect=refs)
            self.github._request = Mock()
            with self.assertRaises(ValueError):
                self.github.dispatch(self.batch)
            self.github._request.assert_not_called()

    def test_recovers_unique_run_with_concurrent_runs_and_rejects_two_matches(self):
        relevant = metadata(self.batch, run_id=33)
        unrelated = metadata(self.batch, run_id=34, display_title="Another dispatch")
        old = metadata(self.batch, run_id=29, created_at="2026-01-01T11:59:00Z")
        foreign = metadata(self.batch, run_id=36, head_repository={"id": 91})
        self.github._get = Mock(return_value={"workflow_runs": [unrelated, old, foreign, relevant]})
        observed = self.github.recover(self.batch, REQUESTED)
        self.assertEqual(observed["id"], 33)
        query = parse_qs(urlsplit(self.github._get.call_args.args[0]).query)
        self.assertIn("created", query)
        self.assertEqual(query["head_sha"], [SHA])

        self.github._get.return_value["workflow_runs"].append(metadata(self.batch, run_id=35))
        self.github.admitted_run = Mock(return_value=None)
        with self.assertRaisesRegex(ValueError, "ambígua"):
            self.github.recover(self.batch, REQUESTED)

    def test_durable_admission_resolves_duplicate_with_the_frozen_attempt(self):
        admitted = metadata(self.batch)
        duplicate = metadata(self.batch, run_id=31)
        marker = {
            "sha": MODULE,
            "parents": [{"sha": SHA}],
            "message": json.dumps({"batch_id": self.batch["batch_id"], "run_id": 30, "run_attempt": 1,
                                   "request_digest": digest(self.batch)}),
        }
        self.github._ref_sha = Mock(return_value=MODULE)

        def response(path):
            if "/workflows/" in path:
                return {"workflow_runs": [duplicate, admitted]}
            if path.endswith(MODULE):
                return marker
            return admitted

        self.github._get = Mock(side_effect=response)
        run = self.github.recover(self.batch, REQUESTED)
        self.assertEqual(run["id"], 30)
        self.assertEqual(run["run_attempt"], 1)
        self.github._ref_sha.assert_called_once_with(REPO, "heads",
                                                      f"certification-admission/{self.batch['batch_id']}")
        marker["parents"] = [{"sha": "f" * 40}]
        with self.assertRaisesRegex(ValueError, "admissão"):
            self.github.admitted_run(self.batch, REQUESTED)

    def test_returned_id_requires_full_run_identity(self):
        self.github._get = Mock(return_value=metadata(self.batch))
        self.assertEqual(self.github.get_run(self.batch, 30, REQUESTED)["html_url"], f"{WEB}/30/attempts/1")
        changed = metadata(self.batch, head_sha=MODULE)
        self.github._get.return_value = changed
        with self.assertRaises(ValueError):
            self.github.get_run(self.batch, 30, REQUESTED)

    def prepare_artifact(self, run):
        row = {
            "id": 27, "name": f"certification-result-{self.batch['batch_id']}-{run['run_attempt']}",
            "expired": False, "created_at": ENDED,
            "workflow_run": {"id": 30, "repository_id": 12, "head_repository_id": 12,
                             "head_sha": SHA, "head_branch": "certification"},
        }
        raw = archive_bytes(outcome(self.batch, run))
        row["size_in_bytes"] = len(raw)
        row["digest"] = f"sha256:{sha256(raw).hexdigest()}"
        base = f"/repos/{REPO}/actions"
        responses = {
            f"{base}/runs/30/attempts/{run['run_attempt']}": run,
            f"{base}/runs/30/artifacts": {"artifacts": [row]},
            f"{base}/artifacts/27": row,
        }
        self.github._get = Mock(side_effect=lambda url: responses[url.split("?")[0]])
        self.github._request = Mock(return_value=(200, raw))
        return row

    def test_collects_exact_artifact_id_for_failed_run_attempt(self):
        run = metadata(self.batch, run_attempt=2, conclusion="failure")
        row = self.prepare_artifact(run)
        record = self.github.collect(self.batch, run)
        self.assertEqual(record["artifact_id"], 27)
        self.assertEqual(record["artifact_digest"], row["digest"])
        self.assertEqual(record["result"]["executor"]["run_attempt"], 2)
        self.github._request.assert_called_once_with(f"/repos/{REPO}/actions/artifacts/27/zip", binary=True)

    def test_missing_and_cross_repository_artifacts(self):
        run = metadata(self.batch, conclusion="cancelled")
        row = self.prepare_artifact(run)
        row["expired"] = True
        self.assertIsNone(self.github.collect(self.batch, run))
        row["expired"] = False
        row["workflow_run"]["head_repository_id"] = 91
        with self.assertRaisesRegex(ValueError, "Proveniência"):
            self.github.collect(self.batch, run)
        self.github._request.assert_not_called()

    def test_signed_download_has_no_token_and_respects_timeout(self):
        opener = Mock()
        github = GitHub("https://api.github.com", "2026-03-10", "tests-only", opener=opener, timeout=9)
        signed = "https://artifact.example.invalid/blob?sig=confidential"
        opener.open.side_effect = [
            HTTPError("https://api.github.com", 302, "", {"Location": signed}, io.BytesIO()),
            URLError("network error"),
        ]
        with self.assertRaisesRegex(GitHubError, "sem resposta conclusiva"):
            github._request("/archive/zip", binary=True)
        calls = opener.open.call_args_list
        self.assertEqual(calls[0].args[0].get_header("Authorization"), "Bearer tests-only")
        self.assertIsNone(calls[1].args[0].get_header("Authorization"))
        self.assertEqual(calls[1].kwargs["timeout"], 9)

    def test_rate_limit_preserves_retry_after_without_response_body(self):
        opener = Mock()
        opener.open.side_effect = HTTPError("https://api.github.com", 429, "",
                                            {"Retry-After": "42"}, io.BytesIO(b"secret"))
        github = GitHub("https://api.github.com", "2026-03-10", "", opener=opener)
        with self.assertRaises(GitHubError) as info:
            github._get("/example")
        self.assertEqual(info.exception.status, 429)
        self.assertEqual(info.exception.retry_after, 42)
        self.assertNotIn("secret", str(info.exception))

    def test_permissions_rejection_differs_from_secondary_rate_limit(self):
        for body, delay in ((b"Secondary rate limit", 60), (b"Resource not accessible", None)):
            with self.subTest(delay=delay):
                opener = Mock()
                opener.open.side_effect = HTTPError("https://api.github.com", 403, "", {}, io.BytesIO(body))
                github = GitHub("https://api.github.com", "2026-03-10", "", opener=opener)
                with self.assertRaises(GitHubError) as info:
                    github._get("/example")
                self.assertEqual(info.exception.status, 403)
                self.assertEqual(info.exception.retry_after, delay)
                self.assertNotIn(body.decode(), str(info.exception))


class OperationalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.batch = batch()
        self.run = metadata(self.batch)
        self.result = outcome(self.batch, self.run)

    def test_validated_target_and_independent_failed_cleanup(self):
        validate_result(self.result, self.batch, self.run)
        self.assertEqual(self.result["targets"][0]["outcome"], "PASSED")
        self.assertEqual(self.result["cleanup"]["status"], "FAILED")

    def test_rejects_wrong_attempt_target_module_and_missing_gate(self):
        for field in ("run_attempt", "request_id", "observed_ami_id", "gates", "consumed_module_sha"):
            with self.subTest(field=field):
                result = deepcopy(self.result)
                if field == "run_attempt":
                    result["executor"][field] = 2
                elif field == "consumed_module_sha":
                    result[field] = SHA
                else:
                    del result["targets"][0][field]
                with self.assertRaises(ValueError):
                    validate_result(result, self.batch, self.run)

    def test_rejects_recovered_without_evidence_and_retention_without_policy(self):
        self.result["cleanup"] = {"status": "RECOVERED", "destroy": {"status": "FAILED", "evidence_url": WEB}}
        with self.assertRaises(ValueError):
            validate_result(self.result, self.batch, self.run)
        self.result["cleanup"]["janitor"] = {"status": "PASSED", "evidence_url": WEB}
        validate_result(self.result, self.batch, self.run)
        self.result["cleanup"] = {"status": "KEPT", "retention": {"reason": "approved", "evidence_url": WEB}}
        with self.assertRaises(ValueError):
            validate_result(self.result, self.batch, self.run)

    def test_archive_rejects_ambiguous_json_traversal_and_large_file(self):
        for raw in (
            b"invalid zip", archive_bytes(self.result, "../result.json"),
            archive_bytes(b'{"targets":[],"targets":[]}'), archive_bytes(b"x" * (MAX_RESULT_BYTES + 1)),
        ):
            with self.assertRaises(ValueError):
                read_archive(raw, None, self.batch, self.run)
        raw = archive_bytes(self.result)
        with self.assertRaisesRegex(ValueError, "Digest"):
            read_archive(raw, "sha256:" + "0" * 64, self.batch, self.run)
