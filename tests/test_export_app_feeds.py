"""Offline unit tests for scripts/export_app_feeds.py (v3.2 app bridge)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.export_app_feeds import export_app_feeds


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class ExportAppFeedsTests(unittest.TestCase):
    def test_exports_hair_and_style_trends_with_dedupe_and_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_json(
                root / "config" / "brand_sources.json",
                {
                    "beauty_brands": [
                        {"id": "hera", "name_ko": "헤라", "name_en": "HERA", "enabled": True},
                        {"id": "romand", "name_ko": "롬앤", "name_en": "rom&nd", "enabled": True},
                    ],
                    "fashion_brands": [
                        {"id": "prada", "name_ko": "프라다", "name_en": "Prada", "enabled": True},
                    ],
                    "youtube_channels": [],
                },
            )
            _write_json(
                root / "data" / "stylebook" / "domains" / "hair_trends.json",
                {
                    "items": [
                        {
                            "domain_team": "hair_design",
                            "title": "2026 여성 단발 보브 · 허쉬컷 인기 스타일",
                            "publisher": "Beauty Mag",
                            "source_url": "https://example.kr/hair-1",
                            "published_at": "2026-12-25T10:00:00Z",
                        },
                        {
                            "domain_team": "hair_design",
                            "title": "남성 리프컷과 애즈펌 얼굴형 추천",
                            "publisher": "Style Daily",
                            "source_url": "https://example.kr/hair-2",
                            "published_at": "2026-12-25T09:00:00Z",
                        },
                    ]
                },
            )
            # 35 brand items + 1 duplicate URL to verify dedupe & max 30 cap
            brand_items = [
                {
                    "domain_team": "lipstick",
                    "title": f"헤라 글로시 립스틱 신상 #{i}",
                    "source_url": f"https://example.kr/brand-{i}",
                    "published_at": f"2026-12-25T08:{i:02d}:00Z",
                }
                for i in range(35)
            ]
            brand_items.append(
                {
                    "domain_team": "fashion_design",
                    "title": "프라다 실루엣 트렌치 배색 코디",
                    "source_url": "https://example.kr/brand-0",  # duplicate URL!
                    "published_at": "2026-12-25T07:00:00Z",
                }
            )
            _write_json(root / "data" / "stylebook" / "domains" / "lipstick_trends.json", {"items": brand_items})
            _write_json(
                root / "data" / "stylebook" / "domains" / "fashion_design_trends.json",
                {
                    "items": [
                        {
                            "domain_team": "fashion_design",
                            "title": "프라다 미니멀 로퍼 실루엣 코디",
                            "source_url": "https://example.kr/fashion-prada",
                            "published_at": "2026-12-25T11:00:00Z",
                        }
                    ]
                },
            )
            _write_json(
                root / "data" / "stylebook" / "domains" / "youtube_trends.json",
                {
                    "items": [
                        {
                            "channel_name": "Official Hair",
                            "title": "가르마펌 손질법 튜토리얼",
                            "source_url": "https://www.youtube.com/watch?v=abc123",
                            "published_at": "2026-12-25T12:00:00Z",
                        },
                        {
                            "channel_name": "Official Hair",
                            "title": "중복 URL 테스트",
                            "source_url": "https://example.kr/fashion-prada",  # cross-source dup!
                            "published_at": "2026-12-25T12:01:00Z",
                        },
                    ]
                },
            )

            res = export_app_feeds(root, root / "export")
            hair_path = root / "export" / "hair_trends.json"
            style_path = root / "export" / "style_trends.json"
            self.assertTrue(hair_path.is_file())
            self.assertTrue(style_path.is_file())

            hair = res["hair_trends"]
            self.assertEqual(hair["schemaVersion"], "3.2")
            self.assertEqual(hair["source"], "jarvis-luna")
            names = {i["name"] for i in hair["items"]}
            self.assertTrue({"단발 보브", "허쉬컷", "리프컷", "애즈펌", "가르마펌"}.issubset(names))
            for item in hair["items"]:
                self.assertIn(item["gender"], ("female", "male"))
                self.assertTrue(item["sourceUrl"].startswith("https://"))
                self.assertIsInstance(item["faceShapes"], list)

            style = res["style_trends"]
            self.assertEqual(style["schemaVersion"], "3.2")
            self.assertEqual(style["source"], "jarvis-luna")
            self.assertEqual(len(style["brandUpdates"]), 30)  # capped at 30
            self.assertEqual(len(style["youtubeUpdates"]), 1)  # cross-source dup dropped
            self.assertIn("립스틱", style["beautyKeywords"])
            self.assertIn("실루엣", style["fashionKeywords"])

    def test_empty_inputs_return_honest_empty_lists_without_fake_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            res = export_app_feeds(root, root / "export")
            hair = res["hair_trends"]
            style = res["style_trends"]
            self.assertEqual(hair["items"], [])
            self.assertIn("note", hair)
            self.assertEqual(style["brandUpdates"], [])
            self.assertEqual(style["youtubeUpdates"], [])
            self.assertIn("zero fake rows", style["coverageNote"])

    def test_repo_brand_sources_has_no_fake_youtube_ids(self) -> None:
        bs_path = Path(__file__).resolve().parent.parent / "config" / "brand_sources.json"
        if bs_path.is_file():
            bs = json.loads(bs_path.read_text(encoding="utf-8"))
            channels = bs.get("youtube_channels")
            self.assertIsInstance(channels, list)
            seen: set[str] = set()
            for ch in channels:
                cid = str(ch.get("channel_id") or "")
                self.assertRegex(cid, r"^UC[0-9A-Za-z_-]{20,}$")
                self.assertNotIn("xxx", cid.lower())
                self.assertTrue(ch.get("verified_via"), f"missing verified_via for {ch.get('id')}")
                self.assertNotIn(cid, seen)
                seen.add(cid)


if __name__ == "__main__":
    unittest.main()
