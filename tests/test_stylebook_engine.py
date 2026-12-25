"""Offline unit tests for JARVIS LUNA — My style book. Engine."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from stylebook_engine.build_stylebook_feed import build_all_artifacts
from stylebook_engine.catalog_validator import (
    validate_active_workflows_quarantined,
    validate_collected_items,
    validate_stylebook_policy,
)
from stylebook_engine.collect_style_knowledge import (
    collect_arxiv_papers,
    collect_google_news_queries,
    collect_korea_weather,
    derive_weather_style_rule,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class StyleBookEngineTests(unittest.TestCase):
    def test_policy_and_quarantine_are_valid(self) -> None:
        policy = json.loads((REPO_ROOT / "config" / "stylebook_policy.json").read_text(encoding="utf-8"))
        pol_res = validate_stylebook_policy(policy)
        self.assertTrue(pol_res["passed"], pol_res["issues"])
        self.assertEqual(pol_res["wizard_step_count"], 9)
        self.assertEqual(pol_res["shade_count"], 5)

        wf_res = validate_active_workflows_quarantined(REPO_ROOT)
        self.assertTrue(wf_res["passed"], f"Legacy workflows leaked: {wf_res['legacy_leaks']}")
        self.assertIn("stylebook-engine-sync.yml", wf_res["active_workflows"])
        self.assertIn("stylebook-offline-ci.yml", wf_res["active_workflows"])

    def test_weather_rule_covers_rain_and_cold(self) -> None:
        cold_rain = derive_weather_style_rule(temp_c=2.0, weather_code=63, humidity=82.0, wind_kmh=28.0)
        self.assertTrue(cold_rain["is_wet"])
        self.assertEqual(cold_rain["layer_tier"], "한파·보온")
        self.assertIn("비·눈 OK", cold_rain["item_tags"])
        self.assertIn("세미매트", cold_rain["makeup_finish"])
        self.assertIn("강풍", cold_rain["wind_note"])

        warm_clear = derive_weather_style_rule(temp_c=28.5, weather_code=0, humidity=30.0, wind_kmh=8.0)
        self.assertFalse(warm_clear["is_wet"])
        self.assertEqual(warm_clear["layer_tier"], "여름·통기")
        self.assertIn("글로우", warm_clear["makeup_finish"])

    def test_collectors_and_feed_builder_offline_fixtures(self) -> None:
        policy = json.loads((REPO_ROOT / "config" / "stylebook_policy.json").read_text(encoding="utf-8"))
        ops_policy = json.loads((REPO_ROOT / "config" / "jarvis_operations_policy.json").read_text(encoding="utf-8"))

        sample_weather_json = json.dumps(
            {
                "current": {
                    "time": "2026-12-25T15:00",
                    "temperature_2m": 3.4,
                    "relative_humidity_2m": 48,
                    "weather_code": 1,
                    "wind_speed_10m": 11.2,
                }
            }
        ).encode("utf-8")
        sample_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>2026 K-Beauty Shade Trend</title>
            <link>https://news.google.com/rss/articles/real-item-1</link>
            <pubDate>Fri, 25 Dec 2026 09:00:00 GMT</pubDate>
            <source url="https://example.kr">Vogue Korea</source>
          </item>
        </channel></rss>"""
        sample_arxiv = b"""<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>https://arxiv.org/abs/2612.00001v1</id>
            <published>2026-12-24T12:00:00Z</published>
            <title>Accurate Virtual Try-On for Daily Garments</title>
            <summary>Method for preserving garment geometry and skin tone fidelity.</summary>
            <author><name>J. Kim</name></author>
          </entry>
        </feed>"""

        weather = collect_korea_weather(policy["cities"], fetcher=lambda _url: sample_weather_json)
        beauty = collect_google_news_queries(["q1"], category="k_beauty_trends", fetcher=lambda _url: sample_rss)
        fashion = collect_google_news_queries(["q2"], category="fashion_styling", fetcher=lambda _url: sample_rss)
        arxiv = collect_arxiv_papers(["virtual try-on"], fetcher=lambda _url: sample_arxiv)

        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td)
            (tmp_root / ".github" / "workflows").mkdir(parents=True)
            (tmp_root / ".github" / "workflows" / "stylebook-engine-sync.yml").write_text("name: ok\n", encoding="utf-8")

            built = build_all_artifacts(
                repo_root=tmp_root,
                policy=policy,
                ops_policy=ops_policy,
                weather_data=weather,
                beauty_data=beauty,
                fashion_data=fashion,
                arxiv_data=arxiv,
                pwa_dir=None,
            )
            self.assertTrue(built["audit_report"]["truth_passed"])
            self.assertEqual(built["teams_status"]["teams_count"], 11)
            self.assertEqual(len(built["live_feed"]["weather_by_city"]), 5)
            self.assertTrue((tmp_root / "data" / "stylebook" / "live_feed.json").is_file())

    def test_truth_validator_rejects_missing_url_and_fake_patterns(self) -> None:
        bad = validate_collected_items(
            [
                {"title": "ok", "source_url": "not-a-url", "collected_at": "bad-ts"},
                {"title": "Lorem ipsum test", "source_url": "https://example.org/a", "collected_at": "2026-12-25T00:00:00Z"},
            ],
            "bad_test",
        )
        self.assertFalse(bad["passed"])
        self.assertGreaterEqual(bad["missing_fields"], 2)
        self.assertEqual(bad["fake_hits"], 1)


if __name__ == "__main__":
    unittest.main()
