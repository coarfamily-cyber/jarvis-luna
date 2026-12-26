"""Safe merge-preserve updater for jarvis-luna -> my-style-book JSON feeds.

Protects manually curated data in `my-style-book/data/` from being overwritten by
the daily 03:45 KST `sync-to-stylebook.yml` automation:
- `styling_rules.json`: Preserves all `registeredLooks`, `registeredCosmetics`,
  `registeredAccessories`, curated `stylingArticles` (e.g., Outfit Idea Book /
  celeb looks), and curated `verifiedFormulas`, merging fresh RSS items cleanly
  with strict URL deduplication.
- `hair_trends.json`: Merges fresh hair trend matches with existing curated hair
  trends without shrinking or wiping curated rows.
- `style_trends.json`: Merges fresh `brandUpdates` and `youtubeUpdates` with
  existing entries under global URL deduplication (max 30 each).

Zero external dependencies (Python standard library only).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

MAX_HAIR_ITEMS = 60
MAX_STYLE_UPDATES = 30
MAX_STYLING_ARTICLES = 80
MAX_VERIFIED_FORMULAS = 50


def _norm_url(url: Any) -> str:
    return str(url or "").strip().rstrip("/").lower()


def _is_http_url(url: Any) -> bool:
    return isinstance(url, str) and url.strip().startswith(("http://", "https://"))


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _merge_by_id(existing: list[dict[str, Any]], fresh: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Preserve all existing curated entries by id and append any new fresh entries."""
    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in existing:
        if not isinstance(item, dict):
            continue
        iid = str(item.get("id") or "").strip()
        if iid and iid in seen_ids:
            continue
        if iid:
            seen_ids.add(iid)
        merged.append(item)
    for item in fresh:
        if not isinstance(item, dict):
            continue
        iid = str(item.get("id") or "").strip()
        if iid and iid in seen_ids:
            continue
        if iid:
            seen_ids.add(iid)
        merged.append(item)
    return merged


def merge_hair_trends(
    existing: dict[str, Any],
    fresh: dict[str, Any],
    *,
    max_items: int = MAX_HAIR_ITEMS,
) -> dict[str, Any]:
    """Merge fresh hair_trends with existing curated hair_trends without wiping curated items."""
    ex_items = existing.get("items") if isinstance(existing.get("items"), list) else []
    fr_items = fresh.get("items") if isinstance(fresh.get("items"), list) else []

    merged_items: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    seen_urls: set[str] = set()

    # Keep existing curated entries first, then append genuinely new fresh matches
    for bucket in (ex_items, fr_items):
        for item in bucket:
            if not isinstance(item, dict):
                continue
            url = item.get("sourceUrl") or item.get("url")
            if not _is_http_url(url):
                continue
            nu = _norm_url(url)
            name = str(item.get("name") or item.get("title") or "").strip()
            pair = (name, nu)
            if pair in seen_pairs or nu in seen_urls:
                continue
            seen_pairs.add(pair)
            seen_urls.add(nu)
            normalized = dict(item)
            normalized["sourceUrl"] = str(url).strip()
            merged_items.append(normalized)
            if len(merged_items) >= max_items:
                break
        if len(merged_items) >= max_items:
            break

    ex_ver = str(existing.get("schemaVersion") or "")
    fr_ver = str(fresh.get("schemaVersion") or "3.2")
    schema_ver = max(ex_ver, fr_ver) if ex_ver else fr_ver

    out: dict[str, Any] = {
        "schemaVersion": schema_ver,
        "updatedAt": fresh.get("updatedAt") or existing.get("updatedAt"),
        "source": existing.get("source") or fresh.get("source") or "jarvis-luna",
        "totalCount": len(merged_items),
        "items": merged_items,
    }
    if not merged_items and fresh.get("note"):
        out["note"] = fresh["note"]
    return out


def merge_style_trends(
    existing: dict[str, Any],
    fresh: dict[str, Any],
    *,
    max_updates: int = MAX_STYLE_UPDATES,
) -> dict[str, Any]:
    """Merge fresh style_trends with existing entries under strict global URL deduplication."""
    seen_urls: set[str] = set()
    brand_updates: list[dict[str, Any]] = []
    youtube_updates: list[dict[str, Any]] = []

    for src in (fresh, existing):
        for entry in src.get("brandUpdates") or []:
            if len(brand_updates) >= max_updates:
                break
            if not isinstance(entry, dict) or not _is_http_url(entry.get("url")):
                continue
            nu = _norm_url(entry["url"])
            if nu in seen_urls:
                continue
            seen_urls.add(nu)
            brand_updates.append(entry)

    for src in (fresh, existing):
        for entry in src.get("youtubeUpdates") or []:
            if len(youtube_updates) >= max_updates:
                break
            if not isinstance(entry, dict) or not _is_http_url(entry.get("url")):
                continue
            nu = _norm_url(entry["url"])
            if nu in seen_urls:
                continue
            seen_urls.add(nu)
            youtube_updates.append(entry)

    def _union_strs(a: Any, b: Any) -> list[str]:
        out: list[str] = []
        for seq in (a or [], b or []):
            if not isinstance(seq, list):
                continue
            for val in seq:
                s = str(val).strip()
                if s and s not in out:
                    out.append(s)
        return out

    beauty_kw = _union_strs(fresh.get("beautyKeywords"), existing.get("beautyKeywords"))
    fashion_kw = _union_strs(fresh.get("fashionKeywords"), existing.get("fashionKeywords"))

    return {
        "schemaVersion": fresh.get("schemaVersion") or existing.get("schemaVersion") or "3.2",
        "updatedAt": fresh.get("updatedAt") or existing.get("updatedAt"),
        "source": fresh.get("source") or existing.get("source") or "jarvis-luna",
        "beautyKeywords": beauty_kw,
        "fashionKeywords": fashion_kw,
        "brandUpdates": brand_updates,
        "youtubeUpdates": youtube_updates,
        "coverageNote": (
            f"Brand RSS updates={len(brand_updates)}; YouTube RSS updates={len(youtube_updates)} "
            f"(max {max_updates} each, URL-deduplicated, merge-preserved)."
        ),
    }


def merge_styling_rules(
    existing: dict[str, Any],
    fresh: dict[str, Any],
    *,
    max_articles: int = MAX_STYLING_ARTICLES,
    max_formulas: int = MAX_VERIFIED_FORMULAS,
) -> dict[str, Any]:
    """Merge fresh Team 15 styling_rules while strictly preserving curated collections."""
    # 1) Articles: keep fresh first, then preserve existing curated articles up to cap
    ex_arts = existing.get("stylingArticles") if isinstance(existing.get("stylingArticles"), list) else []
    fr_arts = fresh.get("stylingArticles") if isinstance(fresh.get("stylingArticles"), list) else []

    # Preserve non-standard curated sources (e.g. Outfit Idea Book, celeb refs) with highest priority
    merged_articles: list[dict[str, Any]] = []
    seen_art_urls: set[str] = set()

    for bucket in (ex_arts, fr_arts):
        for art in bucket:
            if len(merged_articles) >= max_articles:
                break
            if not isinstance(art, dict) or not _is_http_url(art.get("url")):
                continue
            nu = _norm_url(art["url"])
            if nu in seen_art_urls:
                continue
            seen_art_urls.add(nu)
            merged_articles.append(art)
        if len(merged_articles) >= max_articles:
            break

    # 2) Verified formulas: preserve existing baseline + curated extracted formulas, add new ones
    ex_forms = existing.get("verifiedFormulas") if isinstance(existing.get("verifiedFormulas"), list) else []
    fr_forms = fresh.get("verifiedFormulas") if isinstance(fresh.get("verifiedFormulas"), list) else []

    merged_formulas: list[dict[str, Any]] = []
    seen_formula_keys: set[tuple[str, str]] = set()
    for bucket in (ex_forms, fr_forms):
        for fm in bucket:
            if len(merged_formulas) >= max_formulas:
                break
            if not isinstance(fm, dict):
                continue
            origin = str(fm.get("origin") or "")
            if origin not in ("baseline_rule", "extracted_from_article"):
                continue
            if origin == "extracted_from_article" and not _is_http_url(fm.get("sourceUrl")):
                continue
            key = (origin, _norm_url(fm.get("sourceUrl")) if origin == "extracted_from_article" else str(fm.get("id") or fm.get("title") or ""))
            if key in seen_formula_keys:
                continue
            seen_formula_keys.add(key)
            merged_formulas.append(fm)
        if len(merged_formulas) >= max_formulas:
            break

    # 3) Curated registered collections (NEVER drop existing curated looks/cosmetics/accessories)
    reg_looks = _merge_by_id(
        existing.get("registeredLooks") if isinstance(existing.get("registeredLooks"), list) else [],
        fresh.get("registeredLooks") if isinstance(fresh.get("registeredLooks"), list) else [],
    )
    reg_cos = _merge_by_id(
        existing.get("registeredCosmetics") if isinstance(existing.get("registeredCosmetics"), list) else [],
        fresh.get("registeredCosmetics") if isinstance(fresh.get("registeredCosmetics"), list) else [],
    )
    reg_acc = _merge_by_id(
        existing.get("registeredAccessories") if isinstance(existing.get("registeredAccessories"), list) else [],
        fresh.get("registeredAccessories") if isinstance(fresh.get("registeredAccessories"), list) else [],
    )

    fresh_ok = int(fresh.get("magazineFeedsOk") or 0)
    use_fresh_probe = fresh_ok > 0 or not existing.get("magazineFeedStatus")

    out: dict[str, Any] = {
        "schemaVersion": fresh.get("schemaVersion") or existing.get("schemaVersion") or "1.0",
        "updatedAt": fresh.get("updatedAt") or existing.get("updatedAt"),
        "team": fresh.get("team") or existing.get("team") or "fashion_styling_curator",
        "teamLabel": fresh.get("teamLabel") or existing.get("teamLabel") or "패션 스타일링 큐레이터",
        "policy": fresh.get("policy") or existing.get("policy") or "public_rss_and_verified_official_channels_only",
        "totalCollected": len(merged_articles),
        "magazineFeedsOk": fresh_ok if use_fresh_probe else int(existing.get("magazineFeedsOk") or 0),
        "magazineFeedsTotal": int(fresh.get("magazineFeedsTotal") or existing.get("magazineFeedsTotal") or 0),
        "stylingArticles": merged_articles,
        "verifiedFormulas": merged_formulas,
        "magazineFeedStatus": (
            fresh.get("magazineFeedStatus") if use_fresh_probe else existing.get("magazineFeedStatus")
        ) or [],
    }
    if reg_looks:
        out["registeredLooks"] = reg_looks
        out["registeredLooksCount"] = len(reg_looks)
    if reg_cos:
        out["registeredCosmetics"] = reg_cos
        out["registeredCosmeticsCount"] = len(reg_cos)
    if reg_acc:
        out["registeredAccessories"] = reg_acc
        out["registeredAccessoriesCount"] = len(reg_acc)
    return out


def merge_feeds_directory(fresh_dir: Path, target_dir: Path) -> dict[str, Any]:
    """Merge fresh exported feeds into target_dir (my-style-book/data) without losing curated items."""
    fresh_dir = fresh_dir.resolve()
    target_dir = target_dir.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    summary: dict[str, Any] = {}

    fresh_hair = _read_json(fresh_dir / "hair_trends.json")
    if fresh_hair:
        merged_hair = merge_hair_trends(_read_json(target_dir / "hair_trends.json"), fresh_hair)
        _write_json_atomic(target_dir / "hair_trends.json", merged_hair)
        summary["hair_items"] = len(merged_hair["items"])

    fresh_style = _read_json(fresh_dir / "style_trends.json")
    if fresh_style:
        merged_style = merge_style_trends(_read_json(target_dir / "style_trends.json"), fresh_style)
        _write_json_atomic(target_dir / "style_trends.json", merged_style)
        summary["brand_updates"] = len(merged_style["brandUpdates"])
        summary["youtube_updates"] = len(merged_style["youtubeUpdates"])

    fresh_rules = _read_json(fresh_dir / "styling_rules.json")
    if fresh_rules:
        merged_rules = merge_styling_rules(_read_json(target_dir / "styling_rules.json"), fresh_rules)
        _write_json_atomic(target_dir / "styling_rules.json", merged_rules)
        summary["styling_articles"] = len(merged_rules["stylingArticles"])
        summary["verified_formulas"] = len(merged_rules["verifiedFormulas"])
        summary["registered_looks"] = len(merged_rules.get("registeredLooks") or [])
        summary["registered_cosmetics"] = len(merged_rules.get("registeredCosmetics") or [])
        summary["registered_accessories"] = len(merged_rules.get("registeredAccessories") or [])

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge-preserve JARVIS LUNA feeds into my-style-book/data.")
    parser.add_argument("--fresh-dir", type=Path, required=True, help="Freshly exported feeds dir (jarvis-luna/export).")
    parser.add_argument("--target-dir", type=Path, required=True, help="Target app data dir (my-style-book/data).")
    args = parser.parse_args(argv)
    res = merge_feeds_directory(args.fresh_dir, args.target_dir)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
