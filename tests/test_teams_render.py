import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from teams_poc.__main__ import generate
from teams_poc.card import BANNER, REPOSITORY, TITLES, render_card
from teams_poc.model import SCENARIOS, event_id, load_fixture, validate_fixture
from teams_poc.transport import MAX_BYTES, envelope, identifiers, serialize_payload


class TeamsCardTests(unittest.TestCase):
    def test_every_example_is_traceable_from_input_to_wire(self):
        with TemporaryDirectory() as temporary:
            for scenario in SCENARIOS:
                with self.subTest(scenario=scenario):
                    root = Path(temporary)
                    summary = generate(scenario, root)
                    directory = root / scenario
                    fixture = json.loads((directory / "fixture.json").read_bytes())
                    card = json.loads((directory / "card.json").read_bytes())
                    content = (directory / "payload.json").read_bytes()
                    payload = json.loads(content)
                    self.assertEqual(card["type"], "AdaptiveCard")
                    self.assertNotIn("attachments", card)
                    self.assertEqual(payload, {"type": "message", "attachments": [{
                        "contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": card,
                    }]})
                    self.assertLessEqual(len(content), MAX_BYTES)
                    self.assertEqual(serialize_payload(payload), content)
                    self.assertEqual(identifiers(payload), (scenario, event_id(fixture)))
                    self.assertEqual(card["body"][0]["text"], "Containers Products")
                    self.assertEqual(card["body"][2]["items"][0]["text"], BANNER)
                    self.assertIn(TITLES[scenario][1], card["body"][3]["text"])
                    self.assertIn(event_id(fixture), summary)
                    self.assertIn("NOT_SENT", summary)
                    self.assertEqual((directory / "summary.md").read_text().strip(), summary.strip())

    def test_mismatched_counts_missing_result_and_duplicate_target_are_rejected(self):
        changed = load_fixture("partial")
        changed["counts"].update({"PASSED": 13, "PENDING": 5})
        missing = load_fixture("partial")
        del missing["targets"][-1]["outcome"]
        duplicate = load_fixture("partial")
        duplicate["targets"][1] = duplicate["targets"][0]
        planned = load_fixture("partial")
        planned["planned"] = 17
        for fixture in (changed, missing, duplicate, planned):
            with self.assertRaises(ValueError):
                render_card(fixture)

    def test_global_success_requires_complete_tests_and_completed_cleanup(self):
        for scenario in ("partial", "cancelled", "cleanup_failed", "certification_failed"):
            with self.subTest(scenario=scenario):
                fixture = load_fixture(scenario)
                card = render_card(fixture)
                contents = json.dumps(card, ensure_ascii=False)
                self.assertNotIn("Certificação aprovada", contents)
                self.assertIn(fixture["cleanup"], contents)
                if scenario == "partial":
                    self.assertIn("Sem falhas nas combinações concluídas; cobertura incompleta", contents)
                if scenario == "cleanup_failed":
                    self.assertIn("Ação operacional necessária", contents)
                if scenario == "certification_failed":
                    for target in fixture["targets"]:
                        if target["outcome"] == "FAILED":
                            self.assertIn(target["detail"], contents)
                fixture["scenario"] = "success"
                with self.assertRaises(ValueError):
                    validate_fixture(fixture)

    def test_card_and_event_are_deterministic_with_explicit_run_context(self):
        fixture = load_fixture("success")
        context = {"run_url": f"{REPOSITORY}/actions/runs/1/attempts/2", "revision": "a" * 40}
        card = render_card(fixture, **context)
        self.assertEqual(card, render_card(load_fixture("success"), **context))
        self.assertEqual([a["url"] for a in card["actions"]], [
            context["run_url"], f"{REPOSITORY}/blob/{context['revision']}/fixtures/teams/success.json",
            "https://github.com/bottlerocket-os/bottlerocket/releases/tag/v1.70.0",
        ])
        minimal = render_card(fixture)
        self.assertEqual(minimal["actions"], card["actions"][-1:])
        self.assertEqual(identifiers(envelope(card)), identifiers(envelope(minimal)))
        fixture["duration_minutes"] += 1
        self.assertNotEqual(event_id(fixture), event_id(load_fixture("success")))

    def test_payload_limit_uses_utf8_bytes_and_simulation_banner_is_required(self):
        payload = envelope(render_card(load_fixture("success")))
        card = payload["attachments"][0]["content"]
        card["body"].append({"type": "TextBlock", "text": "ç" * (MAX_BYTES // 2)})
        with self.assertRaisesRegex(ValueError, "20 KiB"):
            serialize_payload(payload)
        card["body"].pop()
        card["body"][2]["items"][0]["text"] = ""
        with self.assertRaises(ValueError):
            serialize_payload(payload)
