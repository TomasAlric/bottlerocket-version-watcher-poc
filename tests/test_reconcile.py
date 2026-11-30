import copy
import json
import tempfile
import unittest
from pathlib import Path

from watcher.__main__ import STATE_REF, git, read_state, update_remote
from watcher.contracts import digest
from watcher.matrix import load_policy
from watcher.reconcile import empty_state, reconcile
from watcher.sources import normalize_releases

ROOT = Path(__file__).resolve().parents[1]


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads((ROOT / "tests/fixtures/fixture.json").read_text())
        self.releases = normalize_releases(self.fixture["releases"])
        self.evidence = self.fixture["evidence"]
        self.policy = load_policy(ROOT / "config/watcher.json")
        self.origin = {
            "source": "fixture", "mode": "fixture", "observed_at": self.fixture["as_of"],
            "code_revision": "d" * 40, "policy_revision": digest(self.policy), "run_url": None,
        }

    def update(self, state=None, **options):
        arguments = {
            "evidence": self.evidence, "as_of": self.fixture["as_of"], "simulate": True,
        }
        return reconcile(
            empty_state("fixture") if state is None else state, self.releases, self.policy,
            self.origin, "b" * 64, **(arguments | options),
        )

    def test_h63_h65_history_and_patch_window(self):
        first = self.update()
        self.assertEqual(first["window"], ["99.10.10", "99.10.2", "99.10.1"])
        self.releases.insert(0, {**self.releases[0], "version": "99.10.11", "tag": "v99.10.11", "release_id": 81})
        second = self.update(first)
        self.assertEqual(second["window"], ["99.10.11", "99.10.10", "99.10.2"])
        self.assertIsNone(second["releases"]["99.10.1"]["window_position"])
        self.assertIn("99.9.0", second["releases"])
        self.assertTrue(second["releases"]["99.10.1"]["changes"])

    def test_h68_h69_changed_image_gets_new_pending_request(self):
        first = self.update()
        previous = next(row["current"] for row in first["combinations"].values()
                        if row["current"]["certification"] == "SIMULATED_PASS")
        target = previous["target"]
        parameter = previous["availability"]["parameter"]
        self.evidence["amis"][target["region"]][parameter]["ami_id"] = "ami-" + "f" * 17
        next_state = self.update(first, simulate=False)
        row = next(record["current"] for record in next_state["combinations"].values()
                   if record["current"]["request_id"] not in first["requests"] and record["current"]["request_id"])
        self.assertEqual(row["certification"], "PENDING")
        self.assertNotEqual(row["request_id"], previous["request_id"])
        self.assertEqual(next_state["requests"][previous["request_id"]]["result"]["outcome"], "SIMULATED_PASS")

    def test_h64_h72_h73_h75_noop_fixture_and_explicit_retry(self):
        first = self.update()
        self.assertEqual({e["outcome"] for e in first["events"].values()}, {"SIMULATED_PASS", "SIMULATED_FAIL"})
        self.assertTrue(any(row["result"] is None for row in first["requests"].values()))
        self.assertTrue(all(e["delivery"] == "PREPARED" and e["simulated"] for e in first["events"].values()))
        self.origin["observed_at"] = "2026-11-29T01:00:00Z"
        self.assertEqual(first, self.update(first))
        request_id = next(iter(first["requests"]))
        retried = self.update(first, retry_request_id=request_id)
        self.assertEqual(len(retried["requests"]), len(first["requests"]) + 1)
        self.assertEqual(retried["requests"][request_id], first["requests"][request_id])
        self.assertEqual(retried, self.update(retried, retry_request_id=request_id))

    def test_h70_collection_failure_preserves_catalog(self):
        state = self.update()
        original = copy.deepcopy(state)
        self.releases.clear()
        with self.assertRaisesRegex(ValueError, "empty"):
            self.update(state)
        self.assertEqual(state, original)

    def test_h71_and_target_limit(self):
        self.policy["max_targets"] = 1
        first = self.update()
        self.assertEqual(len(first["requests"]), 1)
        self.assertTrue(any(row["current"]["certification"] == "DEFERRED_BY_LIMIT"
                            for row in first["combinations"].values()))
        support = self.evidence["eks_support"]["sa-east-1"]
        support["versions"]["1.35"]["status"] = "EXTENDED_SUPPORT"
        second = self.update(first)
        self.assertEqual(first["window"], second["window"])
        self.assertTrue(any(row["history"] for row in second["combinations"].values()))

    def test_h77_modes_cannot_be_mixed(self):
        with self.assertRaisesRegex(ValueError, "Incompatible catalog"):
            self.update(empty_state("public-live"))


class GitPersistenceTests(unittest.TestCase):
    def test_h76_non_fast_forward_retries_from_new_state_and_failure_leaves_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            origin, left, right = [root / name for name in ("origin", "left", "right")]
            git("init", "--quiet", "--bare", str(origin), directory=root)
            for local in (left, right):
                git("init", "--quiet", str(local), directory=root)
                git("remote", "add", "origin", str(origin), directory=local)

            def add(catalog, version):
                catalog = copy.deepcopy(catalog)
                catalog["releases"][version] = {
                    "release": {"version": version}, "first_seen": {"mode": "public-live"},
                }
                return catalog

            update_remote(left, lambda state: add(state, "1.0.0"), write=True, token=None)
            injected = False

            def update_with_race(state):
                nonlocal injected
                if not injected:
                    injected = True
                    update_remote(right, lambda other: add(other, "1.1.0"), write=True, token=None)
                return add(state, "1.2.0")

            before, after, head, committed = update_remote(left, update_with_race, write=True, token=None)
            self.assertTrue(committed)
            self.assertEqual(set(before["releases"]), {"1.0.0", "1.1.0"})
            self.assertEqual(set(after["releases"]), {"1.0.0", "1.1.0", "1.2.0"})
            self.assertEqual(read_state(right), (head, after))
            with self.assertRaises(RuntimeError):
                update_remote(right, lambda state: self.interrupted(state), write=True, token=None)
            self.assertEqual(read_state(left), (head, after))
            self.assertEqual(update_remote(right, lambda state: state, write=True, token=None)[2:], (head, False))
            output = git("rev-list", "--count", STATE_REF, directory=origin).stdout.decode().strip()
            self.assertEqual(output, "3")

    @staticmethod
    def interrupted(state):
        state["releases"].clear()
        raise RuntimeError("Interruption before persistence")
