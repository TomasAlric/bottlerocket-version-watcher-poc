import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from teams_notifications import sender
from teams_notifications.card import render_card
from teams_notifications.model import load_fixture
from teams_notifications.transport import corporate_envelope

ROOT = Path(__file__).resolve().parents[1]
CANARY = "segredo-canario-exclusivo"
ENDPOINT = f"https://teams.example.invalid/path%2Ffixture?api=1&sig={CANARY}"


class SenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.payloads = Path(temp.name)
        subprocess.run(
            [sys.executable, "-m", "teams_notifications", "--scenario", "all", "--output", temp.name],
            cwd=ROOT, check=True, stdout=subprocess.DEVNULL,
        )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.reports = Path(self.temp.name) / "reports"

    def invoke(self, scenario="success", endpoint=ENDPOINT, payloads=None):
        argv = ["sender", "--scenario", scenario, "--payload-dir", str(payloads or self.payloads),
                "--report-dir", str(self.reports)]
        stream = io.StringIO()
        with (patch.dict(os.environ, {"TEAMS_WEBHOOK_URL": endpoint}, clear=True),
              patch.object(sys, "argv", argv), redirect_stdout(stream), redirect_stderr(stream)):
            code = sender.main()
        reports = {}
        for file in self.reports.glob("*/delivery-report.json"):
            raw = file.read_text()
            self.assertNotIn(CANARY, raw)
            self.assertNotIn("teams.example.invalid", raw)
            reports[file.parent.name] = json.loads(raw)
        self.assertNotIn(CANARY, stream.getvalue())
        self.assertNotIn("teams.example.invalid", stream.getvalue())
        return code, reports, stream.getvalue()

    @patch("teams_notifications.sender.http.client.HTTPSConnection")
    def test_accepted_is_only_http_acceptance_and_batch_is_sequential(self, connect):
        connection = connect.return_value
        connection.getresponse.return_value.status = 202
        code, reports, _ = self.invoke("all")
        self.assertEqual(code, 0)
        self.assertEqual(set(reports), set(sender.SCENARIOS))
        self.assertEqual(connection.request.call_count, 5)
        sent = []
        for call in connection.request.call_args_list:
            self.assertEqual(call.args, ("POST", f"/path%2Ffixture?api=1&sig={CANARY}"))
            self.assertEqual(call.kwargs["headers"]["Content-Type"], "application/json; charset=utf-8")
            body = call.kwargs["body"]
            self.assertLessEqual(len(body), 20 * 1024)
            scenario, event = sender.identifiers(json.loads(body))
            self.assertEqual(reports[scenario]["event_id"], event)
            self.assertEqual(reports[scenario]["status"], "ACCEPTED")
            self.assertEqual(reports[scenario]["http_status"], 202)
            sent.append(scenario)
        self.assertEqual(sent[0], "success")
        self.assertEqual(len(set(sent)), 5)
        self.assertEqual(connection.close.call_count, 5)
        self.assertGreater(connect.call_args.kwargs["timeout"], 0)

    @patch("teams_notifications.sender.http.client.HTTPSConnection")
    def test_rejection_and_redirect_stop_after_success_scenario(self, connect):
        connection = connect.return_value
        for status in (403, 307):
            with self.subTest(status=status):
                connection.reset_mock()
                connection.getresponse.return_value.status = status
                connection.getresponse.return_value.reason = ENDPOINT
                code, reports, output = self.invoke("all")
                self.assertEqual(code, 1)
                self.assertEqual(list(reports), ["success"])
                self.assertEqual(reports["success"]["status"], "FAILED")
                self.assertEqual(reports["success"]["http_status"], status)
                self.assertIn("NOT_SENT", output)
                connection.request.assert_called_once()
                connection.getresponse.return_value.read.assert_not_called()

    @patch("teams_notifications.sender.http.client.HTTPSConnection")
    def test_timeout_is_unknown_and_never_retried(self, connect):
        connection = connect.return_value
        connection.getresponse.side_effect = TimeoutError(ENDPOINT)
        code, reports, _ = self.invoke("all")
        self.assertEqual(code, 1)
        self.assertEqual(list(reports), ["success"])
        self.assertEqual(reports["success"]["status"], "UNKNOWN")
        self.assertIsNone(reports["success"]["http_status"])
        connection.request.assert_called_once()

    @patch("teams_notifications.sender.http.client.HTTPSConnection")
    def test_invalid_or_missing_secret_blocks_before_connection(self, connect):
        for endpoint in ("", ENDPOINT.replace("https:", "http:"), f"[flow]({ENDPOINT})",
                         ENDPOINT + "\n", ENDPOINT + "#fragment", "https://invalid:port/path"):
            with self.subTest(kind="configuração inválida"):
                code, reports, _ = self.invoke(endpoint=endpoint)
                self.assertEqual(code, 1)
                self.assertEqual(reports["success"]["status"], "BLOCKED")
                self.assertIsNotNone(reports["success"]["event_id"])
        connect.assert_not_called()

    @patch("teams_notifications.sender.http.client.HTTPSConnection")
    def test_tampered_or_oversize_payload_blocked_before_post(self, connect):
        payloads = Path(self.temp.name) / "source"
        directory = payloads / "success"
        directory.mkdir(parents=True)
        (directory / "fixture.json").write_bytes((self.payloads / "success" / "fixture.json").read_bytes())
        payload = json.loads((self.payloads / "success" / "payload.json").read_bytes())
        payload["attachments"][0]["content"]["body"].append({"type": "TextBlock", "text": "á" * 11_000})
        different = json.loads((self.payloads / "partial" / "payload.json").read_bytes())
        for invalid in (payload, different, {"adaptive_card": {}}):
            (directory / "payload.json").write_text(json.dumps(invalid))
            code, reports, _ = self.invoke(payloads=payloads)
            self.assertEqual(code, 1)
            self.assertEqual(reports["success"]["status"], "BLOCKED")
        connect.assert_not_called()


class CorporateSenderTests(unittest.TestCase):
    def setUp(self):
        fixture = load_fixture("success")
        self.payload = corporate_envelope(fixture, render_card(fixture))

    @patch("teams_notifications.sender.http.client.HTTPSConnection")
    def test_publication_requires_correlated_receipt(self, connect):
        reply = connect.return_value.getresponse.return_value
        reply.getheader.return_value = "application/json; charset=utf-8"
        receipt = {"event_id": self.payload["event_id"], "status": "DELIVERED", "publication_id": "msg-42"}
        for status, body, expected in (
            (200, receipt, "DELIVERED"),
            (200, {**receipt, "event_id": "different"}, "ACCEPTED"),
            (200, {**receipt, "publication_id": ENDPOINT}, "ACCEPTED"),
            (202, receipt, "ACCEPTED"),
            (401, {}, "FAILED"),
            (504, {}, "UNKNOWN"),
        ):
            with self.subTest(status=status, expected=expected):
                connect.reset_mock()
                reply.status = status
                reply.read.return_value = json.dumps(body).encode()
                report = sender.deliver(self.payload, ENDPOINT, transport="power_automate",
                                        authorization=f"Bearer {CANARY}")
                self.assertEqual(report["status"], expected)
                self.assertNotIn(CANARY, json.dumps(report))
                connect.return_value.request.assert_called_once()
                sent = connect.return_value.request.call_args.kwargs
                self.assertEqual(sent["headers"]["Authorization"], f"Bearer {CANARY}")
                self.assertEqual(json.loads(sent["body"]), self.payload)
                self.assertEqual(report.get("publication_id"), "msg-42" if expected == "DELIVERED" else None)

    @patch("teams_notifications.sender.http.client.HTTPSConnection")
    def test_wrong_transport_and_injected_authorization_do_not_call_https(self, connect):
        wrong = sender.deliver(self.payload, ENDPOINT, transport="teams_webhook")
        self.assertEqual(wrong["status"], "BLOCKED")
        invalid = sender.deliver(self.payload, ENDPOINT, transport="power_automate",
                                 authorization=f"Bearer {CANARY}\r\nInjected: yes")
        self.assertEqual(invalid["status"], "BLOCKED")
        self.assertNotIn(CANARY, json.dumps(invalid))
        connect.assert_not_called()


class WorkflowTests(unittest.TestCase):
    def test_secret_and_sender_require_explicit_send_on_main(self):
        workflow = (ROOT / ".github/workflows/test-teams-notification.yml").read_text()
        generate, send = workflow.split("\n  send:\n")
        trigger = workflow.split("\non:\n")[1].split("\npermissions:")[0]
        self.assertEqual([line.strip() for line in trigger.splitlines() if line.startswith("  ")
                          and not line.startswith("   ")], ["workflow_dispatch:"])
        self.assertIn("default: false", trigger.split("      send:\n")[1])
        self.assertNotIn("secrets.", generate)
        self.assertNotIn("teams_notifications.sender", generate)
        self.assertIn("    if: inputs.send && github.ref_type == 'branch' && github.ref_name == (vars.WATCHER_CONTROL_BRANCH || github.event.repository.default_branch)\n", send)
        self.assertIn("    needs: generate\n", send)
        self.assertIn("artifact-ids: ${{ needs.generate.outputs.payload_artifact }}", send)
        self.assertEqual(workflow.count("secrets."), 1)
        self.assertIn("          TEAMS_WEBHOOK_URL: ${{ secrets.TEAMS_TEST_WEBHOOK_URL }}", send)
        self.assertNotIn("id-token", workflow)
        self.assertNotIn("contents: write", workflow)
        self.assertEqual(workflow.count("persist-credentials: false"), workflow.count("actions/checkout@"))
