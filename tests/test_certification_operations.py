import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from certification.config import load_config
from certification.github import GitHubError
from certification.notifications import prepare, send_pending
from certification.orchestrator import edit_campaign, install_plans, step
from certification.plan import build_campaigns, validate_batch
from certification.state import State
from test_certification_plan import executor_snapshot, make_catalog
from watcher.__main__ import STATE_REF, git, read_state, update_remote

NOW = "2026-05-20T12:01:00Z"
EVIDENCE = "https://example.com/certification/actions/runs/12"


class MemoryState:
    def __init__(self):
        self.value = {"campaigns": {}, "notifications": {}}

    def mutate(self, change):
        self.value = change(copy.deepcopy(self.value))
        return copy.deepcopy(self.value)

    def snapshot(self):
        return None, None, copy.deepcopy(self.value)


class OperationsTests(unittest.TestCase):
    def setUp(self):
        config = load_config()
        for product in config["products"]:
            product["enabled"] = True
            product["executor"]["suite_revision"] = "a" * 40
        self.config = config
        self.store = MemoryState()
        catalog = make_catalog()
        self.plan, = build_campaigns(catalog, config, baseline=[], campaigns=[], resolve_executor=executor_snapshot)
        self.cid = self.plan["campaign_id"]
        self.first = self.plan["batches"][0]
        self.bid = self.first["batch_id"]
        install_plans(self.store, [self.plan], {}, config)

    def test_lost_dispatch_response_is_recovered_and_never_reposted(self):
        self.config["dispatch_enabled"] = True
        client = Mock()
        client.dispatch.side_effect = GitHubError()
        client.recover.return_value = None
        with patch("certification.orchestrator.utc_now", return_value=NOW):
            step(self.store, client, self.config)
            client.dispatch.assert_called_once_with(self.first)
            step(self.store, client, self.config)
            client.dispatch.assert_called_once()
            run = {"id": 42, "run_attempt": 1, "status": "in_progress"}
            client.recover.return_value = run
            client.get_run.return_value = run
            step(self.store, client, self.config)
            step(self.store, client, self.config)
        entry = self.store.value["campaigns"][self.cid]["batches"][self.bid]
        self.assertEqual(entry["run_id"], 42)
        client.get_run.assert_called_once_with(self.first, 42, NOW)
        client.dispatch.assert_called_once()

    def test_interruption_and_explicit_revision_do_not_retry_tests(self):
        self.config["dispatch_enabled"] = True
        client = Mock()
        edit_campaign(self.store, self.cid, "interrupt")
        step(self.store, client, self.config)
        client.dispatch.assert_not_called()
        first = prepare(self.store, EVIDENCE, campaign_id=self.cid, explicit=True)
        event = first["campaigns"][self.cid]["latest_event"]
        different_hosted_run = prepare(self.store, EVIDENCE + "3", campaign_id=self.cid, explicit=True)
        self.assertEqual(different_hosted_run["campaigns"][self.cid]["latest_event"], event)
        self.assertEqual(len(different_hosted_run["notifications"]), 1)

    @patch("certification.notifications.deliver")
    def test_retry_notification_keeps_event_and_transport_bytes(self, deliver):
        self.config["notifications_enabled"] = True
        edit_campaign(self.store, self.cid, "interrupt")
        prepared = prepare(self.store, EVIDENCE, campaign_id=self.cid, explicit=True)
        event = prepared["campaigns"][self.cid]["latest_event"]
        deliver.side_effect = [{"status": "UNKNOWN"}, {"status": "ACCEPTED"}]
        send_pending(self.store, self.config, "https://endpoint.invalid")
        send_pending(self.store, self.config, "https://endpoint.invalid")
        send_pending(self.store, self.config, "https://endpoint.invalid", event=event)
        deliver.assert_called_once()
        send_pending(self.store, self.config, "https://endpoint.invalid", event=event, retry_unknown=True)
        self.assertEqual(deliver.call_count, 2)
        self.assertEqual(deliver.call_args_list[0], deliver.call_args_list[1])
        row = self.store.value["notifications"][event]
        self.assertEqual(row["payload"]["event_id"], event)
        self.assertEqual([a["status"] for a in row["attempts"]], ["UNKNOWN", "ACCEPTED"])

    def test_repeat_preserves_earlier_attempt(self):
        campaign = self.store.value["campaigns"][self.cid]
        campaign["phase"] = "CLOSED"
        for batch in campaign["batches"].values():
            batch["status"] = "COLLECTED"
        edit_campaign(self.store, self.cid, "retry-tests", "maintenance-1")
        edit_campaign(self.store, self.cid, "retry-tests", "maintenance-1")
        self.assertEqual(len(self.store.value["campaigns"]), 2)
        repeated = next(c["plan"] for cid, c in self.store.value["campaigns"].items() if cid != self.cid)
        for original, batch in zip(self.plan["batches"], repeated["batches"], strict=True):
            validate_batch(batch)
            self.assertEqual(batch["attempt"], 2)
            self.assertNotEqual(batch["batch_id"], original["batch_id"])
            self.assertEqual(batch["executor"], original["executor"])


class StateTests(unittest.TestCase):
    def test_initialization_adds_sidecar_without_changing_catalog_and_rejects_foreign_instance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, watcher, controller, foreign = (root / name for name in ("origin", "watcher", "controller", "foreign"))
            for path in (remote, watcher, controller, foreign):
                path.mkdir()
            git("init", "--bare", directory=remote)
            git("init", directory=watcher)
            git("remote", "add", "origin", str(remote), directory=watcher)

            def add(state):
                state["window"].append("1.2.3")
                state["releases"]["1.2.3"] = {
                    "release": {"version": "1.2.3"}, "first_seen": {"mode": "public-live"},
                }
                return state

            _, catalog, first, _ = update_remote(watcher, add, write=True, token=None)
            local = State(controller, str(remote), STATE_REF, None, "https://example.com/central")
            second = local.initialize()
            self.assertNotEqual(first, second)
            self.assertEqual(local.initialize(), second)
            self.assertEqual(read_state(watcher), (second, catalog))
            self.assertEqual(local.snapshot()[2]["baseline_catalog_sha"], first)
            update_remote(watcher, lambda s: {**s, "window": []}, write=True, token=None)
            self.assertEqual(local.snapshot()[2]["baseline_catalog_sha"], first)
            other = State(foreign, str(remote), STATE_REF, None, "https://example.com/other")
            with self.assertRaisesRegex(ValueError, "different installation"):
                other.snapshot()
