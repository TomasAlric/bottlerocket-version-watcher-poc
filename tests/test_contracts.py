"""H72–H75. Contracts use synthetic fixture data throughout."""

import unittest
from copy import deepcopy

from watcher.contracts import (
    ContractError,
    make_notification,
    make_request,
    make_simulated_result,
    validate_notification,
    validate_request,
    validate_result,
)


POLICY = "policy-v1"
SUITE = "simulator-v1"
PROVENANCE = {
    "source": "fixture",
    "mode": "fixture",
    "observed_at": "2026-01-01T00:00:00Z",
    "code_revision": "a" * 40,
    "policy_revision": POLICY,
    "run_url": "https://github.com/example/test/actions/runs/1",
}
TARGET = {
    "orchestrator": "EKS",
    "scenario": "managed",
    "kubernetes_version": "1.32",
    "bottlerocket_version": "1.2.3",
    "variant": "aws-k8s-1.32",
    "architecture": "arm64",
    "region": "sa-east-1",
    "ami_id": "ami-0123456789abcdef0",
}
RELEASE = {
    "version": "1.2.3",
    "tag": "v1.2.3",
    "release_id": 21,
    "url": "https://github.com/example/test/releases/tag/v1.2.3",
    "published_at": "2025-12-31T23:00:00Z",
}


def request(target=TARGET, *, attempt=1, module=None, **changes):
    return make_request(
        target, **{
            "mode": "fixture",
            "policy_revision": POLICY,
            "suite_revision": SUITE,
            "origin": PROVENANCE,
            "attempt": attempt,
            "module": module,
            **changes,
        },
    )


def result(spec, outcome="SIMULATED_PASS"):
    return make_simulated_result(spec, outcome, evidence=PROVENANCE, summary="Synthetic fixture result")


class ContractTests(unittest.TestCase):
    def test_h72_request_and_success_round_trip(self):
        spec = request()
        validate_request(spec)
        success = result(spec)
        validate_result(spec, success)
        self.assertEqual(success["request_id"], spec["request_id"])
        self.assertEqual(success["target"]["ami_id"], TARGET["ami_id"])
        self.assertEqual(success["outcome"], "SIMULATED_PASS")
        polled_again = request(origin={**PROVENANCE, "observed_at": "2026-01-02T00:00:00Z"})
        self.assertEqual(spec["request_id"], polled_again["request_id"])
        self.assertEqual(spec["content_digest"], polled_again["content_digest"])
        retry = request(attempt=2)
        self.assertEqual(spec["correlation_id"], retry["correlation_id"])
        self.assertNotEqual(spec["request_id"], retry["request_id"])
        self.assertNotEqual(spec["content_digest"], retry["content_digest"])

    def test_h73_failure_absent_and_live_are_distinct(self):
        spec = request()
        failure = result(spec, "SIMULATED_FAIL")
        validate_result(spec, failure)
        self.assertEqual(failure["outcome"], "SIMULATED_FAIL")
        with self.assertRaises(ContractError):
            validate_result(spec, None)
        with self.assertRaises(ContractError):
            result(spec, "PASS")
        for mode in ("public-live", "aws-read-only"):
            live = request(mode=mode, origin={**PROVENANCE, "mode": mode})
            with self.subTest(mode=mode), self.assertRaises(ContractError):
                make_simulated_result(live, "SIMULATED_PASS", evidence=live["origin"], summary="Synthetic only")

    def test_h74_reject_mismatches_and_invalid_objects(self):
        spec = request(module={"repository": "example/module", "revision": "a" * 40})
        success = result(spec)
        incompatible = {
            "other attempt": {"attempt": 2},
            "other image": {"target": {**TARGET, "ami_id": "ami-12345678"}},
            "other architecture": {"target": {**TARGET, "architecture": "x86_64"}},
            "other policy": {"policy_revision": "other-policy"},
            "other suite": {"suite_revision": "other-suite"},
            "other ID": {"request_id": "request-" + "a" * 64},
            "different digest": {"content_digest": "a" * 64},
            "other module": {"module": {"repository": "example/module", "revision": "b" * 40}},
            "untrusted mode": {"mode": "public-live"},
            "malformed UTC": {"evidence": {**PROVENANCE, "observed_at": "2026-13-41T00:00:00Z"}},
            "unknown key": {"self_declared_corporate_execution": True},
        }
        for reason, values in incompatible.items():
            with self.subTest(reason=reason), self.assertRaises(ContractError):
                validate_result(spec, {**success, **values})
        with self.assertRaises(ContractError):
            validate_result(spec, "not JSON object")
        with self.assertRaises(ContractError):
            validate_request({**spec, "suite_revision": "changed"})
        with self.assertRaises(ContractError):
            request(module={"repository": "example/module", "revision": "main"})
        with self.assertRaises(ContractError):
            request({**TARGET, "ami_id": None})
        with self.assertRaises(ContractError):
            request({**TARGET, "kubernetes_version": "1.31"})
        with self.assertRaises(ContractError):
            request({**TARGET, "bottlerocket_version": "1.2.3-rc.1"})

    def test_h75_prepared_both_outcomes_and_deterministic_event(self):
        one, two = request(), request({**TARGET, "scenario": "karpenter"})
        success = result(one)
        failed = result(two, "SIMULATED_FAIL")
        first = make_notification(one, success, release=RELEASE, pending_targets=2)
        second = make_notification(two, failed, release=RELEASE)
        for event, outcome in [(first, "SIMULATED_PASS"), (second, "SIMULATED_FAIL")]:
            validate_notification(event)
            self.assertEqual(event["delivery"], "PREPARED")
            self.assertTrue(event["simulated"])
            self.assertEqual(event["outcome"], outcome)
        self.assertTrue(first["partial_coverage"])
        self.assertEqual(first["pending_targets"], 2)
        self.assertNotEqual(first["event_id"], second["event_id"])
        self.assertEqual(first["event_id"], make_notification(one, success, release=RELEASE)["event_id"])
        bad = deepcopy(first)
        bad["delivery"] = "SENT"
        with self.assertRaises(ContractError):
            validate_notification(bad)
        with self.assertRaises(ContractError):
            make_notification(one, success, release={**RELEASE, "version": "1.2.4"})


if __name__ == "__main__":
    unittest.main()
