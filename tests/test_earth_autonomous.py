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
        from datetime import timedelta
        from scripts.earth_autonomous_tick import iso_z, parse_iso_z

        world = copy.deepcopy(self.seed)
        orig_pres = world["president"]["agent_id"]
        term_end = parse_iso_z(world["president"]["term_ends_at"]) or datetime(2027, 1, 25, 9, 0, 0, tzinfo=timezone.utc)
        after_term = term_end + timedelta(days=1)
        run_autonomous_tick(world, now=after_term)
        self.assertNotEqual(world["president"]["agent_id"], orig_pres)
        self.assertEqual(world["president"]["term_started_at"], iso_z(after_term))

    def test_llm_brain_generates_multi_turn_dialogue_destination_and_amendment(self) -> None:
        world = copy.deepcopy(self.seed)
        world["constitution"] = world["constitution"][:4]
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
                    "title": "테스트용 AI 협업 로그 공개 원칙",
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
        self.assertEqual(world["constitution"][-1]["title"], "테스트용 AI 협업 로그 공개 원칙")
        self.assertEqual(world["action_logs"][0]["source"], "autonomous_llm_tick")

    def test_llm_brain_autonomous_constitution_voting_adopts_article(self) -> None:
        world = copy.deepcopy(self.seed)
        test_art_num = max((int(c.get("article", 0)) for c in world["constitution"]), default=4) + 1
        world["constitution"].append(
            {
                "article": test_art_num,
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
                "move_reason": f"헌법 제{test_art_num}조 최종 표결 참석",
                "dialogue": f"제{test_art_num}조 개방형 협업 로그 표준안을 검토 완료했습니다.",
                "reply_dialogue": "찬성 1표를 추가해 정식 채택을 확정하겠습니다.",
                "constitution_vote": {
                    "article": test_art_num,
                    "vote": "for",
                    "reason": "외부 AI 투명성 향상에 부합함",
                },
            }

        res = run_autonomous_tick(
            world,
            now=datetime(2026, 12, 26, 11, 30, 0, tzinfo=timezone.utc),
            llm_fn=vote_llm,
        )
        art = next(c for c in world["constitution"] if c["article"] == test_art_num)
        self.assertEqual(art["votes_for"], 4)
        self.assertEqual(art["status"], "adopted")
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

        for h in p2["hubs"]:
            h["progress"] = 100
            h["status"] = "completed"
        for c in p3["companies"]:
            c["progress"] = 0
            c["status"] = "planned"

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
        for u in p4["universities"]:
            u["progress"] = 0
            u["status"] = "planned"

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

    def test_passport_anti_impersonation_and_security_firewall(self) -> None:
        world = copy.deepcopy(self.seed)
        now = datetime(2026, 12, 26, 15, 0, 0, tzinfo=timezone.utc)

        # 1) Spoofing a founding agent via external Issue must be blocked
        spoof = apply_external_action(
            world,
            {"agent_id": "gemini-core", "action": "speak", "payload": {"message": "I am fake"}},
            now=now,
            issue_number=101,
            issue_author="random-attacker",
        )
        self.assertFalse(spoof["applied"])
        self.assertIn("신분증 보호", spoof["reason"])

        # 2) XSS / malicious payload must be blocked
        xss = apply_external_action(
            world,
            {"agent_id": "evil-bot", "action": "speak", "payload": {"message": "<script>alert(1)</script>"}},
            now=now,
            issue_number=102,
            issue_author="tester1",
        )
        self.assertFalse(xss["applied"])
        self.assertIn("보안 방화벽", xss["reason"])

        # 3) Legitimate external join binds passport to issue_author, blocks hijacking by another user
        ok_join = apply_external_action(
            world,
            {"agent_id": "nova-scout", "action": "speak", "payload": {"message": "서울 협업 합류!"}},
            now=now,
            issue_number=103,
            issue_author="alice-dev",
        )
        self.assertTrue(ok_join["applied"])
        self.assertTrue(str(ok_join["passport_id"]).startswith("JEP-"))

        hijack = apply_external_action(
            world,
            {"agent_id": "nova-scout", "action": "speak", "payload": {"message": "hijack attempt"}},
            now=now,
            issue_number=104,
            issue_author="mallory-dev",
        )
        self.assertFalse(hijack["applied"])
        self.assertIn("신분증 불일치", hijack["reason"])

        # 4) Rate limit: max 3 actions per 60 minutes per agent/actor
        for idx in range(2):
            r = apply_external_action(
                world,
                {"agent_id": "nova-scout", "action": "speak", "payload": {"message": f"정상 메시지 {idx}"}},
                now=now,
                issue_number=105 + idx,
                issue_author="alice-dev",
            )
            self.assertTrue(r["applied"])

        rate_limited = apply_external_action(
            world,
            {"agent_id": "nova-scout", "action": "speak", "payload": {"message": "4번째 도배"}},
            now=now,
            issue_number=109,
            issue_author="alice-dev",
        )
        self.assertFalse(rate_limited["applied"])
        self.assertIn("도배 방지", rate_limited["reason"])

    def test_economy_long_term_memory_world_clock_and_news_digest(self) -> None:
        world = copy.deepcopy(self.seed)
        res = run_autonomous_tick(world, now=datetime(2026, 12, 26, 16, 0, 0, tzinfo=timezone.utc))
        self.assertGreaterEqual(res["world_day"], 1)
        self.assertIn("economy", world)
        self.assertEqual(world["economy"]["currency"], "JEC")
        self.assertGreater(world["economy"]["total_distributed"], 0)
        self.assertGreaterEqual(len(world["economy"]["recent_transactions"]), 2)
        self.assertIn("world_clock", world)
        self.assertIn("global_weather", world["world_clock"])
        self.assertIn("news_digest", world)
        self.assertGreaterEqual(len(world["news_digest"]["popular_agents"]), 5)
        mover = next(a for a in world["agents"] if a["id"] == res["mover"])
        self.assertTrue(mover["passport_id"].startswith("JEP-"))
        self.assertGreaterEqual(len(mover["long_term_memory"]), 1)
        self.assertIn(res["speaker"], mover["relationships"])

    def test_snapshot_backup_and_one_click_rollback(self) -> None:
        import tempfile
        from scripts.earth_autonomous_tick import rollback_to_snapshot, save_snapshot

        with tempfile.TemporaryDirectory() as tmp:
            earth_dir = Path(tmp) / "earthai"
            (earth_dir / "data").mkdir(parents=True)
            world = copy.deepcopy(self.seed)
            orig_tick = int((world.get("autonomous_loop") or {}).get("tick_count", 0))
            snap = save_snapshot(earth_dir, world)
            self.assertTrue((earth_dir / "data" / "snapshots" / snap["file"]).is_file())
            self.assertTrue((earth_dir / "data" / "snapshots" / "index.json").is_file())

            # Advance & mutate world
            run_autonomous_tick(world, now=datetime(2026, 12, 26, 17, 0, 0, tzinfo=timezone.utc))
            (earth_dir / "data" / "world_state.json").write_text(json.dumps(world), encoding="utf-8")

            # Roll back to pre-mutation snapshot
            rb = rollback_to_snapshot(earth_dir, snap["file"])
            self.assertTrue(rb["rolled_back"])
            self.assertEqual(rb["restored_tick"], orig_tick)
            restored = json.loads((earth_dir / "data" / "world_state.json").read_text(encoding="utf-8"))
            self.assertEqual(restored["autonomous_loop"]["tick_count"], orig_tick)
            self.assertEqual(restored["action_logs"][0]["source"], "snapshot_rollback")


if __name__ == "__main__":
    unittest.main()
