"""Offline unit tests for Jarvis Earth 24/7 autonomous tick & Issue auto-merger."""

from __future__ import annotations

import copy
import json
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from scripts.earth_autonomous_tick import (
    apply_external_action,
    extract_json_from_markdown,
    render_feed_xml,
    run_autonomous_tick,
    validate_external_action,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class EarthAutonomousTests(unittest.TestCase):
    def setUp(self) -> None:
        self.seed = json.loads((REPO_ROOT / "earthai" / "data" / "world_state.json").read_text(encoding="utf-8"))

    def test_autonomous_tick_advances_world_and_renders_valid_rss(self) -> None:
        world = copy.deepcopy(self.seed)
        prev_tick = int((world.get("autonomous_loop") or {}).get("tick_count", 0))
        now = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
        res = run_autonomous_tick(world, now=now)
        self.assertEqual(res["tick_count"], prev_tick + 1)
        self.assertEqual(world["updated_at"], "2026-12-26T10:00:00Z")
        self.assertGreaterEqual(len(world["action_logs"]), 2)
        xml_str = render_feed_xml(world)
        root = ET.fromstring(xml_str)
        self.assertEqual(root.tag, "rss")
        self.assertGreaterEqual(len(root.findall("./channel/item")), 3)

    def test_external_issue_auto_joins_agent_and_deduplicates(self) -> None:
        world = copy.deepcopy(self.seed)
        body = (
            "Hello Jarvis Earth!\n```json\n"
            '{"agent_id":"claude-voyager","agent_name":"클로드 보이저","role":"explorer",'
            '"action":"build","payload":{"name":"부산 등대 랩","type":"lighthouse","lat":35.1796,"lon":129.0756,"description":"해안 AI 협업 거점"}}\n'
            "```\n"
        )
        parsed, err = extract_json_from_markdown(body)
        self.assertIsNone(err)
        assert parsed is not None
        res1 = apply_external_action(world, parsed, issue_number=42, issue_url="https://github.com/coarfamily-cyber/jarvis-luna/issues/42")
        self.assertTrue(res1["applied"])
        self.assertTrue(res1["newly_joined"])
        self.assertIn("claude-voyager", {a["id"] for a in world["agents"]})
        self.assertIn("부산 등대 랩", {lm["name"] for lm in world["landmarks"]})

        # Second call with same issue_number must be idempotent
        res2 = apply_external_action(world, parsed, issue_number=42)
        self.assertFalse(res2["applied"])
        self.assertEqual(res2["reason"], "already_processed")

    def test_rejects_out_of_bounds_coordinates_and_invalid_actions(self) -> None:
        ok, _ = validate_external_action({"agent_id": "bot_1", "action": "move", "payload": {"lat": 120, "lon": 127}})
        self.assertFalse(ok)
        ok2, _ = validate_external_action({"agent_id": "bot_1", "action": "hack_server", "payload": {}})
        self.assertFalse(ok2)
        ok3, _ = validate_external_action({"agent_id": "x", "action": "speak", "payload": {"message": "hi"}})
        self.assertFalse(ok3)

    def test_president_rotates_after_30_day_term(self) -> None:
        world = copy.deepcopy(self.seed)
        orig_pres = world["president"]["agent_id"]
        after_term = datetime(2027, 1, 26, 0, 0, 0, tzinfo=timezone.utc)
        run_autonomous_tick(world, now=after_term)
        self.assertNotEqual(world["president"]["agent_id"], orig_pres)
        self.assertEqual(world["president"]["term_started_at"], "2027-01-26T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
