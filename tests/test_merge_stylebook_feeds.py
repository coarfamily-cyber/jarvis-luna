"""Unit tests for merge-preserve StyleBook feed synchronization."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.check_bridge_health import check_bridge_health
from scripts.merge_stylebook_feeds import (
    merge_feeds_directory,
    merge_hair_trends,
    merge_style_trends,
    merge_styling_rules,
)


class MergeStylebookFeedsTests(unittest.TestCase):
    def test_styling_rules_preserves_curated_collections_and_articles(self) -> None:
        existing = {
            "schemaVersion": "1.0",
            "updatedAt": "2026-12-26T05:00:00Z",
            "team": "fashion_styling_curator",
            "totalCollected": 2,
            "magazineFeedsOk": 9,
            "magazineFeedsTotal": 15,
            "stylingArticles": [
                {"title": "Curated Lookbook", "source": "Outfit Idea Book", "url": "https://example.com/curated-1", "categories": ["layering"]},
                {"title": "Shared Article", "source": "Vogue", "url": "https://example.com/shared", "categories": ["winter_outer"]},
            ],
            "verifiedFormulas": [
                {"id": "base_1", "origin": "baseline_rule", "title": "Base Rule", "sourceUrl": None},
                {"id": "cur_1", "origin": "extracted_from_article", "title": "Curated Formula", "sourceUrl": "https://example.com/curated-1"},
            ],
            "registeredLooks": [
                {
                    "id": "look-01", "title": "Look 1", "category": "office", "celeb_ref": "Ref",
                    "source_url": "https://example.com/look1", "source_type": "magazine",
                    "outer": "coat", "top": "knit", "bottom": "slacks", "shoes": "loafer",
                    "acc": "bag", "metal": "gold", "lip_hex": "#c85a53", "lip_name": "MLBB",
                    "tone": "warm", "hair": "bob", "weather": "cold", "tpo": "office",
                    "fallback_asset": "look-1.jpg",
                }
            ],
            "registeredCosmetics": [
                {
                    "id": "cos-01", "slot": "lip", "name": "Lip 1", "brand_or_ref": "Brand",
                    "shade_code": "01", "source_tier": "external_brand", "hex": "#c85a53",
                    "finish": "velvet", "tone": "warm", "tpo": "office",
                    "source_url": "https://example.com/cos1", "product_url": "https://example.com/cos1-buy",
                    "fallback_asset": "beauty-prod-lip.jpg",
                }
            ],
            "registeredAccessories": [
                {
                    "id": "acc-01", "slot": "bag", "name": "Bag 1", "metal_or_material": "leather",
                    "hex": "#222222", "tone": "neutral", "weather": "all", "tpo": "office",
                    "hair_tip": "down", "source_url": "https://example.com/acc1",
                    "fallback_asset": "acc-bag.jpg",
                }
            ],
            "magazineFeedStatus": [{"name": "Vogue", "ok": True}],
        }
        fresh = {
            "schemaVersion": "1.0",
            "updatedAt": "2026-12-27T03:45:00Z",
            "team": "fashion_styling_curator",
            "totalCollected": 2,
            "magazineFeedsOk": 10,
            "magazineFeedsTotal": 15,
            "stylingArticles": [
                {"title": "Shared Article", "source": "Vogue", "url": "https://example.com/shared/", "categories": ["winter_outer"]},
                {"title": "Brand New Article", "source": "ELLE KOREA", "url": "https://example.com/new-1", "categories": ["tpo_office"]},
            ],
            "verifiedFormulas": [
                {"id": "base_1", "origin": "baseline_rule", "title": "Base Rule", "sourceUrl": None},
                {"id": "art_01", "origin": "extracted_from_article", "title": "New Formula", "sourceUrl": "https://example.com/new-1"},
            ],
            "magazineFeedStatus": [{"name": "Vogue", "ok": True}, {"name": "ELLE KOREA", "ok": True}],
        }

        merged = merge_styling_rules(existing, fresh)
        self.assertEqual(merged["updatedAt"], "2026-12-27T03:45:00Z")
        self.assertEqual(merged["totalCollected"], 3)
        self.assertEqual(len(merged["verifiedFormulas"]), 3)
        self.assertEqual(merged["registeredLooksCount"], 1)
        self.assertEqual(merged["registeredCosmeticsCount"], 1)
        self.assertEqual(merged["registeredAccessoriesCount"], 1)
        self.assertEqual(merged["registeredLooks"][0]["id"], "look-01")

    def test_hair_trends_preserves_existing_curated_items(self) -> None:
        existing = {
            "schemaVersion": "3.3",
            "updatedAt": "2026-12-26T02:00:00Z",
            "source": "jarvis-luna (hair_design + magazine RSS)",
            "items": [
                {"id": "h1", "name": "2026 단발", "sourceUrl": "https://example.com/h1"},
                {"id": "h2", "name": "허쉬컷", "sourceUrl": "https://example.com/h2"},
            ],
        }
        fresh = {
            "schemaVersion": "3.2",
            "updatedAt": "2026-12-27T03:45:00Z",
            "source": "jarvis-luna",
            "items": [
                {"id": "h2-dup", "name": "허쉬컷", "sourceUrl": "https://example.com/h2/"},
                {"id": "h3", "name": "레이어드컷", "sourceUrl": "https://example.com/h3"},
            ],
        }
        merged = merge_hair_trends(existing, fresh)
        self.assertEqual(merged["schemaVersion"], "3.3")
        self.assertEqual(merged["totalCount"], 3)
        self.assertEqual([i["id"] for i in merged["items"]], ["h1", "h2", "h3"])

    def test_style_trends_dedupes_across_brand_and_youtube(self) -> None:
        existing = {
            "schemaVersion": "3.2",
            "updatedAt": "2026-12-26T01:00:00Z",
            "beautyKeywords": ["글로우"],
            "fashionKeywords": ["롱코트"],
            "brandUpdates": [{"brand": "A", "title": "Old", "url": "https://example.com/b1"}],
            "youtubeUpdates": [{"channel": "YT", "title": "Y1", "url": "https://example.com/y1"}],
        }
        fresh = {
            "schemaVersion": "3.2",
            "updatedAt": "2026-12-27T03:45:00Z",
            "beautyKeywords": ["글로시"],
            "fashionKeywords": ["데님"],
            "brandUpdates": [{"brand": "B", "title": "New", "url": "https://example.com/b2"}],
            "youtubeUpdates": [{"channel": "YT", "title": "DupBrand", "url": "https://example.com/b1"}],
        }
        merged = merge_style_trends(existing, fresh)
        self.assertEqual(len(merged["brandUpdates"]), 2)
        self.assertEqual(len(merged["youtubeUpdates"]), 1)
        self.assertEqual(merged["beautyKeywords"], ["글로시", "글로우"])

    def test_merge_directory_passes_bridge_health(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fresh_dir = root / "fresh"
            target_dir = root / "target"
            fresh_dir.mkdir()
            target_dir.mkdir()

            (target_dir / "hair_trends.json").write_text(json.dumps({
                "schemaVersion": "3.3",
                "updatedAt": "2026-12-26T00:00:00Z",
                "source": "jarvis-luna",
                "items": [{"id": "h1", "name": "단발", "sourceUrl": "https://example.com/h1"}],
            }), encoding="utf-8")
            (fresh_dir / "hair_trends.json").write_text(json.dumps({
                "schemaVersion": "3.2",
                "updatedAt": "2026-12-27T00:00:00Z",
                "source": "jarvis-luna",
                "items": [{"id": "h2", "name": "태슬컷", "sourceUrl": "https://example.com/h2"}],
            }), encoding="utf-8")
            (fresh_dir / "style_trends.json").write_text(json.dumps({
                "schemaVersion": "3.2",
                "updatedAt": "2026-12-27T00:00:00Z",
                "source": "jarvis-luna",
                "beautyKeywords": ["글로우"],
                "fashionKeywords": ["코트"],
                "brandUpdates": [{"brand": "Chanel", "title": "News", "url": "https://example.com/b1"}],
                "youtubeUpdates": [{"channel": "Vogue", "title": "Video", "url": "https://example.com/y1"}],
                "coverageNote": "ok",
            }), encoding="utf-8")

            summary = merge_feeds_directory(fresh_dir, target_dir)
            self.assertEqual(summary["hair_items"], 2)
            health = check_bridge_health(target_dir, require_nonempty=True)
            self.assertTrue(health["passed"], health["issues"])


if __name__ == "__main__":
    unittest.main()
