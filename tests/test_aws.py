"""AWS evidence stays separate from simulated runtime results."""

import json
import unittest
from pathlib import Path
from unittest.mock import Mock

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

    def test_aws_reconciliation_reuses_public_catalog_and_keeps_simulation_explicit(self):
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
        origin = {
            "source": "https://example.test/releases", "mode": "aws-read-only", "observed_at": OBSERVED,
            "code_revision": "test", "policy_revision": "policy",
        }
        previous = reconcile(empty_state("public-live"), releases, POLICY, {**origin, "mode": "public-live"}, "suite")
        result = reconcile(previous, releases, POLICY, origin, "suite", evidence=observed,
                           simulate=True, as_of=OBSERVED)
        self.assertEqual(result["releases"][release["version"]]["first_seen"]["mode"], "public-live")
        self.assertEqual(len(result["requests"]), 2)
        self.assertTrue(all(event["simulated"] and event["delivery"] == "PREPARED"
                            for event in result["events"].values()))
        self.assertEqual(
            result, reconcile(result, releases, POLICY, origin, "suite", evidence=observed,
                              simulate=True, as_of=OBSERVED)
        )

    def test_sts_must_match_the_role_account_and_session(self):
        role = "bottlerocket-version-watcher-poc-role"
        self.client.call.return_value = {
            "Account": "123456789012", "Arn": f"arn:aws:sts::123456789012:assumed-role/{role}/watcher-1-1",
        }
        verify_role(self.client, f"arn:aws:iam::123456789012:role/{role}", "watcher-1-1")
        with self.assertRaisesRegex(DiscoveryError, "expected dedicated role session"):
            verify_role(self.client, f"arn:aws:iam::123456789012:role/{role}", "watcher-2-1")
