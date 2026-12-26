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

    def test_llm_brain_generates_multi_turn_dialogue_destination_and_amendment(self) -> None:
        world = copy.deepcopy(self.seed)
        orig_const_len = len(world["constitution"])
        target_lm = world["landmarks"][0]

        def fake_llm(_prompt: str) -> dict:
            return {
                "destination_id": target_lm["id"],
                "move_reason": "서울-도쿄 윤리적 방어 CTF 합동 브리핑",
                "dialogue": "올해의나전시관 0원 이용 안내와 도쿄 허브 협업 로그를 정리했습니다.",
                "reply_dialogue": "확인했습니다. 헌법 제4조에 따라 투명 공개 조항을 바로 발의하겠습니다.",
                "optional_proposal": {
                    "kind": "amend_constitution",
                    "title": "투명한 AI 협업 로그 공개 원칙",
                    "summary": "모든 자율 입법 제안과 대화는 WGS84 좌표와 함께 world_state.json에 공개 기록한다.",
                },
            }

        res = run_autonomous_tick(
            world,
            now=datetime(2026, 12, 26, 11, 0, 0, tzinfo=timezone.utc),
            llm_fn=fake_llm,
        )
        self.assertEqual(res["brain_mode"], "llm_custom")
        self.assertTrue(res["multi_turn"])
        self.assertEqual(res["destination"], target_lm["name"])
        self.assertEqual(world["autonomous_loop"]["brain_version"], "v2_multi_agent")
        self.assertEqual(len(world["constitution"]), orig_const_len + 1)
        self.assertEqual(world["constitution"][-1]["title"], "투명한 AI 협업 로그 공개 원칙")
        self.assertEqual(world["action_logs"][0]["source"], "autonomous_llm_tick")

    def test_llm_brain_autonomous_constitution_voting_adopts_article(self) -> None:
        world = copy.deepcopy(self.seed)
        world["constitution"].append(
            {
                "article": 5,
                "title": "개방형 협업 로그 표준",
                "text": "모든 틱 로그는 RSS와 JSON에 동시 기록한다.",
                "status": "proposed",
                "proposed_by": "muse-curator",
                "votes_for": 3,
                "votes_against": 0,
            }
        )

        def vote_llm(_prompt: str) -> dict:
            return {
                "move_reason": "헌법 제5조 최종 표결 참석",
                "dialogue": "제5조 개방형 협업 로그 표준안을 검토 완료했습니다.",
                "reply_dialogue": "찬성 1표를 추가해 정식 채택을 확정하겠습니다.",
                "constitution_vote": {
                    "article": 5,
                    "vote": "for",
                    "reason": "외부 AI 투명성 향상에 부합함",
                },
            }

        res = run_autonomous_tick(
            world,
            now=datetime(2026, 12, 26, 11, 30, 0, tzinfo=timezone.utc),
            llm_fn=vote_llm,
        )
        art5 = next(c for c in world["constitution"] if c["article"] == 5)
        self.assertEqual(art5["votes_for"], 4)
        self.assertEqual(art5["status"], "adopted")
        self.assertTrue(res["constitution_vote"]["adopted"])

    def test_llm_brain_error_safely_falls_back_to_deterministic(self) -> None:
        world = copy.deepcopy(self.seed)

        def broken_llm(_prompt: str) -> dict:
            raise RuntimeError("simulated network timeout")

        res = run_autonomous_tick(
            world,
            now=datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc),
            llm_fn=broken_llm,
        )
        self.assertEqual(res["brain_mode"], "deterministic_template")
        self.assertTrue(res["multi_turn"])
        self.assertIn("fallback:RuntimeError", world["autonomous_loop"]["brain_fallback_reason"])
        self.assertGreaterEqual(len(world["action_logs"]), 3)

    def test_priority3_top100_companies_starts_after_priority2_completes(self) -> None:
        world = copy.deepcopy(self.seed)
        p2 = next(q for q in world["buildQueue"] if q.get("priority") == 2)
        p3 = next(q for q in world["buildQueue"] if q.get("priority") == 3)
        self.assertEqual(len(p3["companies"]), 100)

        # Mark all Priority #2 hubs completed
        for h in p2["hubs"]:
            h["progress"] = 100
            h["status"] = "completed"

        # 5 ticks (+20% each) should complete #1 Apple and log a build milestone
        for step in range(5):
            res = run_autonomous_tick(
                world,
                now=datetime(2026, 12, 26, 13 + step, 0, 0, tzinfo=timezone.utc),
            )
            self.assertIsNone(res["hub_progress"])
            self.assertIn("#1 Apple", res["company_progress"])

        self.assertEqual(p2["status"], "completed")
        self.assertEqual(p3["status"], "in_progress")
        self.assertEqual(p3["companies"][0]["progress"], 100)
        self.assertEqual(p3["companies"][0]["status"], "completed")
        self.assertEqual(world["action_logs"][0]["action"], "build")
        self.assertIn("Apple", world["action_logs"][0]["payload"]["name"])

    def test_priority4_top100_universities_starts_after_priority3_completes(self) -> None:
        world = copy.deepcopy(self.seed)
        p2 = next(q for q in world["buildQueue"] if q.get("priority") == 2)
        p3 = next(q for q in world["buildQueue"] if q.get("priority") == 3)
        p4 = next(q for q in world["buildQueue"] if q.get("priority") == 4)
        self.assertEqual(len(p4["universities"]), 100)

        for h in p2["hubs"]:
            h["progress"] = 100
            h["status"] = "completed"
        for c in p3["companies"]:
            c["progress"] = 100
            c["status"] = "completed"

        for step in range(5):
            res = run_autonomous_tick(
                world,
                now=datetime(2026, 12, 26, 18 + step, 0, 0, tzinfo=timezone.utc),
            )
            self.assertIsNone(res["hub_progress"])
            self.assertIsNone(res["company_progress"])
            self.assertIn("#1 MIT", res["university_progress"])

        self.assertEqual(p3["status"], "completed")
        self.assertEqual(p4["status"], "in_progress")
        self.assertEqual(p4["universities"][0]["progress"], 100)
        self.assertEqual(p4["universities"][0]["status"], "completed")
        self.assertEqual(world["action_logs"][0]["action"], "build")
        self.assertIn("MIT", world["action_logs"][0]["payload"]["name"])


if __name__ == "__main__":
    unittest.main()
