"""Offline unit tests for JARVIS LUNA — My style book. Engine v3 (14 Independent Teams)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from stylebook_engine.build_stylebook_feed import build_all_artifacts
from stylebook_engine.catalog_validator import (
    validate_active_workflows_quarantined,
    validate_collected_items,
    validate_cross_domain_uniqueness,
    validate_pwa_assets,
    validate_stylebook_policy,
)
from stylebook_engine.collect_domain_trends import build_brand_rss_queries, collect_all_domain_trends
from stylebook_engine.collect_youtube_feeds import collect_youtube_channel_feeds
from stylebook_engine.render_spec_validator import validate_render_spec
from stylebook_engine.collect_style_knowledge import (
    collect_korea_weather,
    derive_weather_style_rule,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _rss_for(slug: str) -> bytes:
    return (
        f"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>Trend {slug}</title>
            <link>https://news.google.com/rss/articles/{slug}</link>
            <pubDate>Fri, 25 Dec 2026 09:00:00 GMT</pubDate>
          </item>
          <item>
            <title>Shared Duplicate</title>
            <link>https://news.google.com/rss/articles/shared-dup</link>
            <pubDate>Fri, 25 Dec 2026 09:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""
    ).encode("utf-8")


def _arxiv_for(aid: str) -> bytes:
    return (
        f"""<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>https://arxiv.org/abs/{aid}</id>
            <published>2026-12-24T12:00:00Z</published>
            <title>Paper {aid}</title>
            <summary>Method summary.</summary>
            <author><name>Kim</name></author>
          </entry>
        </feed>"""
    ).encode("utf-8")


def _sample_weather() -> bytes:
    return json.dumps(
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


class StyleBookEngineV2Tests(unittest.TestCase):
    def test_v2_policy_has_7_unique_domains_and_quarantine(self) -> None:
        policy = json.loads((REPO_ROOT / "config" / "stylebook_policy.json").read_text(encoding="utf-8"))
        pol_res = validate_stylebook_policy(policy)
        self.assertTrue(pol_res["passed"], pol_res["issues"])
        self.assertEqual(pol_res["domain_team_count"], 9)

        wf_res = validate_active_workflows_quarantined(REPO_ROOT)
        self.assertTrue(wf_res["passed"], f"Legacy workflows leaked: {wf_res['legacy_leaks']}")

    def test_cross_domain_dedupe_and_11_team_independent_counts(self) -> None:
        policy = json.loads((REPO_ROOT / "config" / "stylebook_policy.json").read_text(encoding="utf-8"))
        ops_policy = json.loads((REPO_ROOT / "config" / "jarvis_operations_policy.json").read_text(encoding="utf-8"))

        counter = {"rss": 0, "ax": 0}

        def fixture_fetcher(url: str) -> bytes:
            if "arxiv.org" in url:
                counter["ax"] += 1
                return _arxiv_for(f"2612.0000{counter['ax']}v1")
            counter["rss"] += 1
            return _rss_for(f"item-{counter['rss']}")

        bundle = collect_all_domain_trends(policy["domain_teams"], fetcher=fixture_fetcher)
        # Shared URL must only be kept ONCE across all 7 domains
        self.assertGreater(bundle["total_duplicates_dropped"], 0)
        dedupe = validate_cross_domain_uniqueness(bundle["domains"])
        self.assertTrue(dedupe["passed"], dedupe["duplicates"])

        weather = collect_korea_weather(policy["cities"], fetcher=lambda _u: _sample_weather(), sleeper=lambda _: None)

        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td)
            (tmp_root / ".github" / "workflows").mkdir(parents=True)
            (tmp_root / ".github" / "workflows" / "stylebook-engine-sync.yml").write_text("name: ok\n", encoding="utf-8")

            built = build_all_artifacts(
                repo_root=tmp_root,
                policy=policy,
                ops_policy=ops_policy,
                weather_data=weather,
                domain_bundle=bundle,
                pwa_dir=None,
            )
            audit = built["audit_report"]
            self.assertTrue(audit["truth_passed"], audit["checks"])
            self.assertEqual(built["teams_status"]["teams_count"], 14)
            self.assertEqual(len(built["live_feed"]["domains"]), 9)
            self.assertEqual(
                audit["summary"]["total_domain_items"],
                sum(audit["summary"]["domain_counts"].values()),
            )
            # Every dedicated domain JSON must exist
            for cfg in policy["domain_teams"]:
                self.assertTrue((tmp_root / cfg["output_file"]).is_file(), cfg["output_file"])
            self.assertTrue((tmp_root / "data" / "stylebook" / "render_manifest.json").is_file())

    def test_pwa_dir_path_is_sanitized(self) -> None:
        fake_abs = Path("/home/antigravity/coarfamily-cyber/my-style-book")
        res = validate_pwa_assets(fake_abs, ["assets/a.webp"])
        self.assertEqual(res["pwa_dir"], "my-style-book")
        self.assertNotIn("/home/", str(res["pwa_dir"]))

    def test_weather_retries_on_429_and_succeeds(self) -> None:
        attempts = {"n": 0}
        sleeps: list[float] = []

        def flaky(url: str) -> bytes:
            attempts["n"] += 1
            if attempts["n"] <= 2:
                raise urllib.error.HTTPError(url, 429, "Too Many Requests", hdrs=None, fp=io.BytesIO(b""))
            return _sample_weather()

        res = collect_korea_weather(
            [{"id": "seoul", "name": "서울", "lat": 37.5665, "lon": 126.9780}],
            fetcher=flaky,
            max_retries=3,
            base_backoff_sec=0.5,
            inter_city_delay_sec=0.0,
            sleeper=sleeps.append,
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(attempts["n"], 3)
        self.assertEqual(sleeps, [0.5, 1.0])

    def test_missing_weather_or_empty_domain_fails_truth_passed_loudly(self) -> None:
        policy = json.loads((REPO_ROOT / "config" / "stylebook_policy.json").read_text(encoding="utf-8"))
        ops_policy = json.loads((REPO_ROOT / "config" / "jarvis_operations_policy.json").read_text(encoding="utf-8"))

        def always_429(url: str) -> bytes:
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", hdrs=None, fp=io.BytesIO(b""))

        weather = collect_korea_weather(policy["cities"], fetcher=always_429, max_retries=0, sleeper=lambda _: None)
        bundle = collect_all_domain_trends(policy["domain_teams"], dry_run=True)

        with tempfile.TemporaryDirectory() as td:
            tmp_root = Path(td)
            (tmp_root / ".github" / "workflows").mkdir(parents=True)
            (tmp_root / ".github" / "workflows" / "stylebook-engine-sync.yml").write_text("name: ok\n", encoding="utf-8")
            built = build_all_artifacts(
                repo_root=tmp_root,
                policy=policy,
                ops_policy=ops_policy,
                weather_data=weather,
                domain_bundle=bundle,
                pwa_dir=None,
            )
            audit = built["audit_report"]
            self.assertFalse(audit["truth_passed"])
            self.assertEqual(audit["summary"]["weather_cities"], 0)
            self.assertEqual(len(audit["checks"]["feed_completeness"]["empty_domain_teams"]), 9)
            self.assertEqual(audit["summary"]["missing_fields"], 14)  # 5 cities + 9 empty domains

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

    def test_weather_rule_covers_rain_and_cold(self) -> None:
        cold_rain = derive_weather_style_rule(temp_c=2.0, weather_code=63, humidity=82.0, wind_kmh=28.0)
        self.assertTrue(cold_rain["is_wet"])
        self.assertEqual(cold_rain["layer_tier"], "한파·보온")


    def test_render_spec_validator_checks_poster_and_masks_path(self) -> None:
        policy = json.loads((REPO_ROOT / "config" / "stylebook_policy.json").read_text(encoding="utf-8"))
        manifest = validate_render_spec(policy, pwa_dir=Path("/home/antigravity/coarfamily-cyber/my-style-book"))
        self.assertTrue(manifest["passed"], manifest["issues"])
        self.assertEqual(manifest["poster"]["width"], 900)
        self.assertEqual(manifest["poster"]["height"], 1200)
        self.assertEqual(manifest["thumbnails"]["pwa_dir"], "my-style-book")
        self.assertNotIn("/home/", str(manifest["thumbnails"]["pwa_dir"]))
        self.assertFalse(manifest["vertex_tryon_interface"]["enabled"])

        bad_policy = json.loads(json.dumps(policy))
        bad_policy["render_spec"]["poster_width"] = 800
        bad_policy["render_spec"]["vertex_tryon_interface"]["enabled"] = True
        bad_manifest = validate_render_spec(bad_policy)
        self.assertFalse(bad_manifest["passed"])


    def test_brand_sources_queries_include_requested_brands(self) -> None:
        bs = json.loads((REPO_ROOT / "config" / "brand_sources.json").read_text(encoding="utf-8"))
        self.assertEqual(len(bs["beauty_brands"]), 8)
        self.assertGreaterEqual(len(bs["fashion_brands"]), 7)
        self.assertIn("moir_seoul", {b.get("id") for b in bs["fashion_brands"]})
        yt_channels = bs["youtube_channels"]
        self.assertIsInstance(yt_channels, list)
        seen_cids: set[str] = set()
        for ch in yt_channels:
            cid = str(ch.get("channel_id") or "")
            self.assertRegex(cid, r"^UC[0-9A-Za-z_-]{20,}$")
            self.assertNotIn("xxx", cid.lower())
            self.assertTrue(ch.get("verified_via"), f"missing verified_via on {ch.get('id')}")
            self.assertNotIn(cid, seen_cids)
            seen_cids.add(cid)
        q_lip = build_brand_rss_queries("lipstick", bs)
        joined_lip = " ".join(q_lip)
        for name in ("샤넬뷰티", "올리브영", "디올뷰티", "입생로랑뷰티", "헤라", "롬앤", "에스쁘아"):
            self.assertIn(name, joined_lip)
        q_fash = build_brand_rss_queries("fashion_design", bs)
        joined_fash = " ".join(q_fash)
        for name in ("프라다", "미우미우", "생로랑", "무신사", "29CM", "COS"):
            self.assertIn(name, joined_fash)

    def test_youtube_rss_parsing_retry_and_dedupe(self) -> None:
        cid = "UC12345678901234567890ab"
        sample_yt = f"""<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
          <entry>
            <yt:videoId>vid001</yt:videoId>
            <title>2026 Makeup Routine</title>
            <published>2026-12-25T08:00:00+00:00</published>
            <author><name>Official Channel</name></author>
            <link rel="alternate" href="https://www.youtube.com/watch?v=vid001"/>
          </entry>
        </feed>""".encode("utf-8")

        attempts = {"n": 0}
        sleeps: list[float] = []

        def flaky_yt(url: str) -> bytes:
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise urllib.error.HTTPError(url, 429, "Too Many Requests", hdrs=None, fp=io.BytesIO(b""))
            return sample_yt

        seen = {"https://www.youtube.com/watch?v=other"}
        res = collect_youtube_channel_feeds(
            [{"name": "Official", "channel_id": cid, "domain_teams": ["beauty_global_trends"], "enabled": True}],
            fetcher=flaky_yt,
            seen_urls=seen,
            sleeper=sleeps.append,
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["count"], 1)
        self.assertEqual(attempts["n"], 2)
        self.assertEqual(len(sleeps), 1)
        self.assertIn("https://www.youtube.com/watch?v=vid001", seen)


if __name__ == "__main__":
    unittest.main()
