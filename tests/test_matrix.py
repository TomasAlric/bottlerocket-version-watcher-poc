import copy
import json
import unittest
from pathlib import Path

from watcher.matrix import load_policy, plan_matrix, ssm_parameter, validate_policy


ROOT = Path(__file__).resolve().parents[1]


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.policy = load_policy(ROOT / "config/watcher.json")
        with (ROOT / "tests/fixtures/fixture.json").open() as source:
            self.fixture = json.load(source)
        self.latest = {"version": "99.10.10", "tag": "v99.10.10"}
        self.next = {"version": "99.10.2", "tag": "v99.10.2"}

    def plan(self, releases=None):
        return plan_matrix(
            releases or [self.latest], self.policy, self.fixture["evidence"], as_of=self.fixture["as_of"]
        )

    def test_live_does_not_guess_eks_version_or_ami(self):
        rows = plan_matrix([self.latest], self.policy)
        self.assertTrue(rows)
        for row in rows:
            target = row["target"]
            self.assertEqual(row["eligibility"]["status"], "UNKNOWN")
            self.assertEqual(row["availability"]["status"], "NOT_EXECUTED")
            self.assertIsNone(target["ami_id"])
            self.assertIsNone(target["kubernetes_version"])
            if target["orchestrator"] == "EKS":
                self.assertIsNone(target["variant"])
                self.assertIsNone(row["availability"]["parameter"])
            else:
                self.assertEqual(target["scenario"], "ec2")
                self.assertEqual(target["variant"], "aws-ecs-2")
                self.assertIn("/99.10.10/image_id", row["availability"]["parameter"])

    def test_h66_standard_support_and_evidence_expiry(self):
        accepted = [row for row in self.plan() if row["target"]["kubernetes_version"] == "1.35"]
        self.assertTrue(accepted)
        self.assertTrue(all(row["eligibility"]["status"] == "CONFIRMED" for row in accepted))
        self.assertTrue(all(row["eligibility"]["support"]["end_of_standard_support"] ==
                            "2027-05-01T00:00:00Z" for row in accepted))
        excluded = [row for row in self.plan() if row["target"]["kubernetes_version"] == "1.34"]
        self.assertTrue(excluded)
        self.assertTrue(all(row["eligibility"]["status"] == "EXCLUDED" for row in excluded))
        self.assertTrue(all(row["availability"]["status"] == "OUT_OF_SCOPE" for row in excluded))

        self.fixture["as_of"] = "2026-11-30T00:00:00Z"
        unknown = [row for row in self.plan() if row["target"]["orchestrator"] == "EKS"]
        self.assertTrue(unknown)
        self.assertTrue(all(row["eligibility"]["reason"] == "EKS_SUPPORT_STALE_OR_FUTURE" for row in unknown))

    def test_h66_end_of_standard_support_bounds_a_fresh_snapshot(self):
        support = self.fixture["evidence"]["eks_support"]["sa-east-1"]["versions"]
        support["1.35"]["end_of_standard_support"] = self.fixture["as_of"]
        rows = [row for row in self.plan() if row["target"]["kubernetes_version"] == "1.35"]
        self.assertTrue(rows)
        self.assertEqual({row["eligibility"]["status"] for row in rows}, {"UNKNOWN"})

    def test_h67_ec2_and_consumer_scenarios_have_distinct_axes(self):
        self.policy["regions"].append("us-east-1")
        self.policy["eks"]["flavors"].append("nvidia")
        rows = self.plan()
        ecs = [row for row in rows if row["target"]["orchestrator"] == "ECS"]
        self.assertEqual(len(ecs), 4)
        self.assertTrue(all(row["target"]["kubernetes_version"] is None for row in ecs))
        self.assertEqual({row["target"]["scenario"] for row in ecs}, {"ec2"})
        self.assertEqual({row["target"]["architecture"] for row in ecs}, {"x86_64", "arm64"})
        self.assertTrue(all(row["availability"]["status"] == "NOT_EXECUTED" for row in ecs
                            if row["target"]["region"] == "us-east-1"))
        eks = [row for row in rows if row["target"]["orchestrator"] == "EKS"]
        self.assertEqual({row["target"]["scenario"] for row in eks}, {"managed", "karpenter"})
        self.assertEqual({row["target"]["variant"] for row in eks if row["eligibility"]["status"] == "CONFIRMED"},
                         {"aws-k8s-1.35"})
        self.assertTrue(any(row["eligibility"]["reason"] == "VARIANT_NOT_IN_RELEASE_EVIDENCE" for row in eks
                            if row["target"]["variant"] == "aws-k8s-1.35-nvidia"))

    def test_h68_availability_can_advance_on_same_release(self):
        path = ssm_parameter("aws-k8s-1.35", "arm64", self.latest["version"])

        def managed_arm():
            return next(row for row in self.plan() if row["target"]["scenario"] == "managed"
                        and row["availability"]["parameter"] == path)

        self.assertEqual(managed_arm()["availability"]["status"], "PENDING")
        self.assertIsNone(managed_arm()["target"]["ami_id"])
        self.fixture["evidence"]["amis"]["sa-east-1"][path].update(status="CONFIRMED", ami_id="ami-00000000000000005")
        self.assertEqual(managed_arm()["availability"]["status"], "CONFIRMED")
        self.assertEqual(managed_arm()["target"]["ami_id"], "ami-00000000000000005")

    def test_h69_exact_path_and_no_ssm_version_confusion(self):
        self.assertEqual(ssm_parameter("aws-ecs-2", "x86_64", "99.10.10"),
                         "/aws/service/bottlerocket/aws-ecs-2/x86_64/99.10.10/image_id")
        for invalid in ("latest", "v99.10.10", "99.10.10-rc.1", "99.10.10+build"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ssm_parameter("aws-ecs-2", "x86_64", invalid)
        record = next(row for row in self.plan() if row["target"]["ami_id"])
        self.assertEqual(record["availability"]["parameter_version"], 4)
        self.assertEqual(record["target"]["bottlerocket_version"], self.latest["version"])

    def test_stable_semver_with_build_metadata_keeps_window_but_has_no_ssm_path(self):
        release = {"version": "99.10.10+build", "tag": "v99.10.10+build"}
        records = self.plan([release])
        ecs = next(row for row in records if row["target"]["orchestrator"] == "ECS")
        self.assertEqual(ecs["availability"]["reason"], "SSM_UNSUPPORTED_VERSION")
        self.assertIsNone(ecs["target"]["ami_id"])

    def test_h70_no_credentials_and_query_failure_are_distinct(self):
        statuses = {row["availability"]["status"] for row in self.plan([self.next])}
        self.assertTrue({"NOT_EXECUTED", "QUERY_ERROR", "CONFIRMED"}.issubset(statuses))

    def test_h71_eligibility_recomputed_from_new_support_and_policy(self):
        support = self.fixture["evidence"]["eks_support"]["sa-east-1"]["versions"]
        support["1.35"]["status"] = "EXTENDED_SUPPORT"
        self.policy["eks"]["scenarios"] = ["karpenter"]
        rows = [row for row in self.plan() if row["target"]["orchestrator"] == "EKS"]
        self.assertEqual({row["target"]["scenario"] for row in rows}, {"karpenter"})
        self.assertEqual({row["eligibility"]["status"] for row in rows}, {"EXCLUDED"})

    def test_variant_observation_cannot_cross_release_tags(self):
        self.fixture["evidence"]["release_variants"][self.latest["version"]]["tag"] = self.next["tag"]
        self.assertFalse(any(row["eligibility"]["status"] == "CONFIRMED" for row in self.plan()))

    def test_ami_observation_cannot_cross_parameters(self):
        path = ssm_parameter("aws-ecs-2", "x86_64", self.latest["version"])
        self.fixture["evidence"]["amis"]["sa-east-1"][path]["parameter"] = path.replace("99.10.10", "99.10.2")
        with self.assertRaisesRegex(ValueError, "exact parameter"):
            self.plan()

    def test_policy_rejects_unsupported_settings(self):
        for key, value in (("max_targets", True), ("window_size", 0), ("regions", ["bad/region"]),
                           ("architectures", ["aarch64"]), ("ecs", {"variants": ["fargate"]}),
                           ("module", {"repository": "a/b", "revision": "main"}),
                           ("eks", {"scenarios": ["managed", "managed"], "flavors": ["standard"]})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_policy({**copy.deepcopy(self.policy), key: value})


if __name__ == "__main__":
    unittest.main()
