"""AWS evidence stays separate from simulated runtime results."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from watcher import __main__ as cli

from watcher.aws import AwsCliError, REGION, _image_observation, collect_observations, verify_role
from watcher.matrix import load_policy
from watcher.reconcile import empty_state, reconcile
from watcher.sources import DiscoveryError, normalize_releases

ROOT = Path(__file__).resolve().parents[1]
OBSERVED = "2026-11-30T01:25:00Z"
POLICY = load_policy(ROOT / "config/watcher.json")
AMI = "ami-0123456789abcdef0"


class AwsEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(meta=Mock(region_name=REGION))
        self.client.describe_cluster_versions.return_value = {
            "clusterVersions": [{"clusterVersion": "1.34", "versionStatus": "STANDARD_SUPPORT"}],
        }
        self.client.get_parameter.side_effect = lambda **args: {
            "Parameter": {"Name": args["Name"], "Value": AMI, "Version": 2}
        }
        self.client.describe_image.return_value = [{
            "ImageId": AMI, "Architecture": "arm64", "State": "available", "Public": True,
            "ImageOwnerAlias": "amazon",
        }]
        self.target = {
            "region": REGION, "bottlerocket_version": "1.2.3", "variant": "aws-ecs-2",
            "architecture": "arm64",
        }

    def test_ssm_hit_requires_ec2_validation(self):
        result = _image_observation(self.client, self.target, OBSERVED)
        self.assertEqual((result["discovered_ami_id"], result["ami_id"]), (AMI, AMI))
        self.client.get_parameter.assert_called_once_with(
            Name="/aws/service/bottlerocket/aws-ecs-2/arm64/1.2.3/image_id", WithDecryption=False,
        )
        self.client.describe_image.return_value[0]["Architecture"] = "x86_64"
        result = _image_observation(self.client, self.target, OBSERVED)
        self.assertEqual((result["discovered_ami_id"], result["ami_id"], result["reason"]),
                         (AMI, None, "EC2_IMAGE_IDENTITY_MISMATCH"))
        self.client.describe_image.side_effect = AwsCliError("InvalidAMIID.NotFound")
        self.assertEqual(_image_observation(self.client, self.target, OBSERVED)["reason"], "EC2_IMAGE_NOT_FOUND")

    def test_ssm_only_preview_retains_mapping_without_ec2_availability(self):
        result = _image_observation(self.client, self.target, OBSERVED, verify_ec2=False)
        self.assertEqual(result["status"], "PENDING")
        self.assertEqual(result["discovered_ami_id"], AMI)
        self.assertIsNone(result["ami_id"])
        self.client.describe_image.assert_not_called()

    def observations(self):
        fixture = json.loads((ROOT / "tests/fixtures/fixture.json").read_text())
        releases = normalize_releases(fixture["releases"])[:1]
        release = releases[0]
        evidence = {"release_variants": {
            release["version"]: {
                "tag": release["tag"], "status": "CONFIRMED", "source": "test",
                "variants": ["aws-k8s-1.34"],
            },
        }}
        observed = collect_observations(releases, POLICY, evidence, OBSERVED, client_factory=lambda _: self.client)
        self.assertEqual(self.client.get_parameter.call_count, 2)
        self.client.describe_cluster_versions.assert_called_once_with(versionStatus="STANDARD_SUPPORT", maxResults=100)
        return releases, observed

    def test_region_config_requires_an_explicit_metadata_scope(self):
        releases, evidence = self.observations()
        policy = {**POLICY, "regions": [REGION, "us-east-1"]}
        with self.assertRaisesRegex(ValueError, "authorized metadata regions"):
            collect_observations(releases, policy, evidence, OBSERVED, client_factory=lambda _: self.client)
        other = Mock(meta=Mock(region_name="us-east-1"))
        other.describe_cluster_versions.return_value = self.client.describe_cluster_versions.return_value
        other.get_parameter.side_effect = self.client.get_parameter.side_effect
        other.describe_image.return_value = self.client.describe_image.return_value
        new = collect_observations(releases, policy, evidence, OBSERVED,
                                   allowed_regions=policy["regions"],
                                   client_factory={REGION: self.client, "us-east-1": other}.__getitem__)
        self.assertEqual(set(new["amis"]), set(policy["regions"]))
        self.assertEqual(set(cli.aws_summary(new)["regions"]), set(policy["regions"]))

    def test_enterprise_installation_token_stays_out_of_upstream_requests(self):
        with (patch.dict("os.environ", {"GITHUB_API_URL": "https://git.example.com/api/v3",
                                       "GH_TOKEN": "installation-only"}, clear=True),
              patch.object(cli, "discover_releases", return_value=[]) as releases,
              patch.object(cli, "discover_variants", return_value={}) as variants):
            cli.discovery(POLICY, {"mode": "public-live"})
            releases.assert_called_once_with(None)
            variants.assert_called_once_with([], None)
            with patch.dict("os.environ", {"BOTTLEROCKET_UPSTREAM_TOKEN": "upstream-only"}):
                cli.discovery(POLICY, {"mode": "public-live"})
                releases.assert_called_with("upstream-only")

    def origin(self):
        return {
            "source": "https://example.test/releases", "mode": "aws-read-only", "observed_at": OBSERVED,
            "code_revision": "test", "policy_revision": "policy",
        }

    def test_aws_reconciliation_preserves_pending_and_processes_deferred_targets(self):
        releases, observed = self.observations()
        origin = self.origin()
        public_origin = {**origin, "mode": "public-live"}
        policy = {**POLICY, "max_targets": 1}
        previous = reconcile(
            empty_state("public-live"), releases, policy, public_origin, "suite", evidence=observed, as_of=OBSERVED,
        )
        self.assertFalse(previous["requests"])
        first = reconcile(previous, releases, policy, origin, "suite", evidence=observed, as_of=OBSERVED)
        self.assertEqual(first["releases"][releases[0]["version"]]["first_seen"]["mode"], "public-live")
        self.assertEqual(len(first["requests"]), 1)
        self.assertIn("DEFERRED_BY_LIMIT", {entry["current"]["certification"] for entry in first["combinations"].values()})

        refreshed = copy.deepcopy(observed)
        observed_again = "2026-11-30T02:25:00Z"
        refreshed["eks_support"][REGION].update(observed_at=observed_again, valid_until="2026-11-30T08:25:00Z")
        for image in refreshed["amis"][REGION].values():
            image["observed_at"] = observed_again
        refresh_origin = {**origin, "observed_at": observed_again}
        second = reconcile(
            first, releases, policy, refresh_origin, "suite", evidence=refreshed, as_of=observed_again,
        )
        self.assertEqual(len(second["requests"]), 2)
        self.assertEqual(len({row["request"]["correlation_id"] for row in second["requests"].values()}), 2)
        self.assertEqual({key: second["requests"][key] for key in first["requests"]}, first["requests"])
        self.assertFalse(second["events"])
        self.assertTrue(all(row["result"] is None for row in second["requests"].values()))
        self.assertNotIn("DEFERRED_BY_LIMIT", {entry["current"]["certification"] for entry in second["combinations"].values()})

        self.assertEqual(
            second, reconcile(second, releases, policy, refresh_origin, "suite", evidence=refreshed, as_of=observed_again),
        )
        with self.assertRaisesRegex(ValueError, "isolated fixture"):
            reconcile(second, releases, policy, origin, "suite", evidence=observed, simulate=True, as_of=OBSERVED)

    def test_aws_cli_dry_run_keeps_requests_pending(self):
        releases, observed = self.observations()
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "out"
            with (
                patch.dict("os.environ", {"GITHUB_ACTIONS": "false"}),
                patch("sys.argv", ["watcher", "--mode", "aws-read-only", "--dry-run", "--output", str(output)]),
                patch.object(cli, "discovery", return_value=(releases, observed)),
                patch.object(cli, "provenance", return_value=self.origin()),
                patch.object(cli, "write_summary"),
            ):
                self.assertEqual(cli.main(), 0)
            report = json.loads((output / "run-summary.json").read_text())
            self.assertEqual(report["certification"].get("PENDING"), 2)
            self.assertEqual(report["new_events"], 0)
            self.assertTrue(report["dry_run"])
            self.assertFalse(list(output.glob("requests/*/test-result.json")))

    def test_sts_must_match_the_role_account_and_session(self):
        role = "containers-products-bottlerocket-watcher"
        self.client.call.return_value = {
            "Account": "123456789012", "Arn": f"arn:aws:sts::123456789012:assumed-role/{role}/watcher-1-1",
        }
        verify_role(self.client, f"arn:aws:iam::123456789012:role/{role}", "watcher-1-1")
        with self.assertRaisesRegex(DiscoveryError, "expected dedicated role session"):
            verify_role(self.client, f"arn:aws:iam::123456789012:role/{role}", "watcher-2-1")
