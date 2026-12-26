"""Export slim, deduplicated, zero-fake-data JSON feeds for My style book. PWA.

Reads collected domain & YouTube RSS JSON files produced by stylebook_engine under
data/stylebook/domains/ and writes two ready-to-fetch static feeds:
- export/hair_trends.json
- export/style_trends.json

Iron rules:
- Zero fake data or fabricated URLs.
- Only extract hairstyles/brands/videos present in actual collected items.
- Global URL deduplication; max 30 latest updates per feed list.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "3.2"
MAX_UPDATES = 30

# Real Korean hairstyle dictionary mapped to metadata (gender, length, tag, faceShapes, season)
HAIR_KEYWORD_RULES: list[dict[str, Any]] = [
    {"id": "bob", "match": ("단발 보브", "보브컷", "보브"), "gender": "female", "name": "단발 보브", "length": "short", "tag": "클래식", "faceShapes": ["계란형", "둥근형", "하트형"], "season": "사계절"},
    {"id": "tassel", "match": ("태슬컷", "태슬 컷"), "gender": "female", "name": "태슬컷", "length": "short", "tag": "시크·일자", "faceShapes": ["계란형", "긴얼굴형"], "season": "사계절"},
    {"id": "hush", "match": ("허쉬컷", "허쉬 컷"), "gender": "female", "name": "허쉬컷", "length": "medium", "tag": "트렌디·레이어", "faceShapes": ["둥근형", "각진형"], "season": "사계절"},
    {"id": "layered", "match": ("레이어드컷", "레이어드 컷", "레이어드"), "gender": "female", "name": "레이어드컷", "length": "long", "tag": "내추럴·볼륨", "faceShapes": ["계란형", "둥근형", "각진형"], "season": "사계절"},
    {"id": "build_perm", "match": ("빌드펌", "빌드 펌"), "gender": "female", "name": "빌드펌", "length": "medium", "tag": "페미닌·S컬", "faceShapes": ["계란형", "각진형", "긴얼굴형"], "season": "가을·겨울"},
    {"id": "medium_bob", "match": ("중단발", "거지존", "어깨단발"), "gender": "female", "name": "중단발 트렌드", "length": "medium", "tag": "내추럴·데일리", "faceShapes": ["계란형", "둥근형", "하트형"], "season": "사계절"},
    {"id": "short_bob", "match": ("단발 트렌드", "단발 스타일", "최신 단발", "단발"), "gender": "female", "name": "단발 트렌드", "length": "short", "tag": "트렌드·산뜻", "faceShapes": ["계란형", "하트형", "긴얼굴형"], "season": "봄·여름"},
    {"id": "leaf", "match": ("리프컷", "리프 컷"), "gender": "male", "name": "리프컷", "length": "medium", "tag": "내추럴·트렌드", "faceShapes": ["계란형", "긴얼굴형"], "season": "가을·겨울"},
    {"id": "garmaperm", "match": ("가르마펌", "가르마 펌"), "gender": "male", "name": "가르마펌", "length": "medium", "tag": "댄디·볼륨", "faceShapes": ["계란형", "둥근형"], "season": "사계절"},
    {"id": "asperm", "match": ("애즈펌", "애즈 펌"), "gender": "male", "name": "애즈펌", "length": "medium", "tag": "부드러운·인기", "faceShapes": ["계란형", "둥근형", "각진형"], "season": "사계절"},
    {"id": "guile", "match": ("가일컷", "가일 컷"), "gender": "male", "name": "가일컷", "length": "short", "tag": "포멀·샤프", "faceShapes": ["계란형", "둥근형"], "season": "사계절"},
    {"id": "ivyleague", "match": ("아이비리그컷", "아이비리그 컷"), "gender": "male", "name": "아이비리그컷", "length": "short", "tag": "깔끔·스포티", "faceShapes": ["계란형", "각진형"], "season": "봄·여름"},
    {"id": "mens_trend", "match": ("남자 헤어", "남성 헤어", "남자친구", "남자 스타일"), "gender": "male", "name": "남자 헤어 트렌드", "length": "short", "tag": "댄디·트렌드", "faceShapes": ["계란형", "둥근형", "각진형"], "season": "사계절"},
    {"id": "tailored_balance", "match": ("테일러드 밸런스", "2026 F/W 헤어"), "gender": "female", "name": "테일러드 밸런스 (F/W)", "length": "medium", "tag": "얼굴비율·컨투어", "faceShapes": ["계란형", "둥근형", "긴얼굴형"], "season": "가을·겨울"},
    {"id": "personal_hair", "match": ("퍼스널 헤어", "AI 헤어", "헤어 컨설팅"), "gender": "female", "name": "퍼스널 헤어 컨설팅", "length": "medium", "tag": "맞춤·얼굴형", "faceShapes": ["계란형", "둥근형", "각진형", "하트형"], "season": "사계절"},
]

BEAUTY_TREND_KEYWORDS = (
    "파운데이션", "쿠션", "립스틱", "립틴트", "글로시", "매트", "아이섀도우",
    "블러셔", "언더톤", "퍼스널컬러", "웜톤", "쿨톤", "뉴트럴", "세미매트", "글로우",
)
FASHION_TREND_KEYWORDS = (
    "실루엣", "오버핏", "트렌치", "롱코트", "니트", "데님", "로퍼",
    "부츠", "스카프", "미니멀", "올드머니", "레더", "캐시미어", "배색", "톤온톤",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _norm_url(url: Any) -> str:
    return str(url or "").strip().rstrip("/").lower()


def _is_valid_url(url: Any) -> bool:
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


def _extract_sort_key(item: dict[str, Any]) -> str:
    return str(item.get("published_at") or item.get("collected_at") or "")


def _short_id(prefix: str, url: str) -> str:
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}-{digest}"


def _build_brand_alias_map(brand_sources: dict[str, Any]) -> list[tuple[str, tuple[str, ...]]]:
    aliases: list[tuple[str, tuple[str, ...]]] = []
    for bucket in ("beauty_brands", "fashion_brands"):
        for brand in brand_sources.get(bucket) or []:
            if not brand.get("enabled", True):
                continue
            label = str(brand.get("name_ko") or brand.get("name_en") or "").strip()
            names = tuple(
                n.strip()
                for n in (brand.get("name_ko"), brand.get("name_en"))
                if isinstance(n, str) and n.strip()
            )
            if label and names:
                aliases.append((label, names))
    return aliases


def _detect_brand(text: str, alias_map: list[tuple[str, tuple[str, ...]]]) -> str | None:
    low = text.lower()
    for label, names in alias_map:
        for nm in names:
            if nm.lower() in low:
                return label
    return None


def _extract_keywords(texts: list[str], vocabulary: tuple[str, ...]) -> list[str]:
    joined = " ".join(texts).lower()
    found: list[str] = []
    for kw in vocabulary:
        if kw.lower() in joined and kw not in found:
            found.append(kw)
    return found


def export_app_feeds(
    repo_root: Path,
    out_dir: Path | None = None,
    *,
    max_updates: int = MAX_UPDATES,
) -> dict[str, Any]:
    """Build export/hair_trends.json and export/style_trends.json from collected real JSONs."""
    root = repo_root.resolve()
    target_dir = (out_dir or (root / "export")).resolve()
    domains_dir = root / "data" / "stylebook" / "domains"
    brand_sources = _read_json(root / "config" / "brand_sources.json")
    alias_map = _build_brand_alias_map(brand_sources)

    all_domain_items: list[dict[str, Any]] = []
    youtube_raw_items: list[dict[str, Any]] = []

    if domains_dir.is_dir():
        for fp in sorted(domains_dir.glob("*.json")):
            payload = _read_json(fp)
            if fp.name == "youtube_trends.json":
                youtube_raw_items.extend(payload.get("items") or [])
            else:
                all_domain_items.extend(payload.get("items") or [])

    # Sort newest first (best effort on ISO/RFC date strings)
    all_domain_items.sort(key=_extract_sort_key, reverse=True)
    youtube_raw_items.sort(key=_extract_sort_key, reverse=True)

    now = utc_now_iso()

    # 1) Build hair_trends.json (real keyword matches only; zero fabrication)
    hair_items: list[dict[str, Any]] = []
    seen_hair_pairs: set[tuple[str, str]] = set()
    candidate_hair_sources = list(all_domain_items) + list(youtube_raw_items)

    for raw in candidate_hair_sources:
        url = str(raw.get("source_url") or "").strip()
        if not _is_valid_url(url):
            continue
        title = str(raw.get("title") or "").strip()
        summary = str(raw.get("summary") or raw.get("description") or "").strip()
        haystack = f"{title} {summary}"
        pub = raw.get("published_at") or raw.get("collected_at")
        source_label = str(raw.get("publisher") or raw.get("channel_name") or raw.get("source_kind") or "rss").strip()

        for rule in HAIR_KEYWORD_RULES:
            if any(re.search(re.escape(m), haystack, re.IGNORECASE) for m in rule["match"]):
                pair = (rule["id"], _norm_url(url))
                if pair in seen_hair_pairs:
                    continue
                seen_hair_pairs.add(pair)
                hair_items.append(
                    {
                        "id": _short_id(rule["id"], url),
                        "gender": rule["gender"],
                        "name": rule["name"],
                        "length": rule["length"],
                        "tag": rule["tag"],
                        "faceShapes": list(rule["faceShapes"]),
                        "season": rule["season"],
                        "source": source_label,
                        "sourceUrl": url,
                        "publishedAt": pub,
                    }
                )
                if len(hair_items) >= max_updates:
                    break
        if len(hair_items) >= max_updates:
            break

    hair_payload: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "updatedAt": now,
        "source": "jarvis-luna",
        "items": hair_items,
    }
    if not hair_items:
        hair_payload["note"] = "No verified hairstyle keyword matches found in collected RSS/YouTube feeds; zero fake rows generated."

    # 2) Build style_trends.json (global URL dedupe across brandUpdates & youtubeUpdates, capped at 30)
    seen_style_urls: set[str] = set()
    beauty_texts: list[str] = []
    fashion_texts: list[str] = []
    brand_updates: list[dict[str, Any]] = []
    youtube_updates: list[dict[str, Any]] = []

    for raw in all_domain_items:
        url = str(raw.get("source_url") or "").strip()
        if not _is_valid_url(url):
            continue
        norm = _norm_url(url)
        title = str(raw.get("title") or "").strip()
        summary = str(raw.get("summary") or "").strip()
        cat = str(raw.get("domain_team") or raw.get("category") or "")
        text_blob = f"{title} {summary}"
        if any(tok in cat for tok in ("foundation", "lipstick", "eyeshadow", "beauty")):
            beauty_texts.append(text_blob)
        if any(tok in cat for tok in ("fashion", "accessories", "jewelry")):
            fashion_texts.append(text_blob)

        if norm in seen_style_urls:
            continue
        brand = _detect_brand(text_blob, alias_map)
        if brand and len(brand_updates) < max_updates:
            seen_style_urls.add(norm)
            brand_updates.append(
                {
                    "brand": brand,
                    "title": title,
                    "url": url,
                    "publishedAt": raw.get("published_at") or raw.get("collected_at"),
                }
            )

    for raw in youtube_raw_items:
        url = str(raw.get("source_url") or "").strip()
        if not _is_valid_url(url):
            continue
        norm = _norm_url(url)
        if norm in seen_style_urls:
            continue
        if len(youtube_updates) >= max_updates:
            break
        seen_style_urls.add(norm)
        title = str(raw.get("title") or "").strip()
        beauty_texts.append(title)
        fashion_texts.append(title)
        youtube_updates.append(
            {
                "channel": str(raw.get("channel_name") or raw.get("channel_id") or "").strip(),
                "title": title,
                "url": url,
                "publishedAt": raw.get("published_at") or raw.get("collected_at"),
            }
        )

    yt_channels_cfg = [c for c in (brand_sources.get("youtube_channels") or []) if c.get("enabled", True)]
    if not brand_updates and not youtube_updates:
        coverage = "No brand or YouTube RSS items available yet; zero fake rows generated."
    elif not yt_channels_cfg:
        coverage = (
            f"Brand RSS updates={len(brand_updates)}; YouTube RSS skipped "
            "(no verified UC... channel IDs configured in config/brand_sources.json)."
        )
    else:
        coverage = f"Brand RSS updates={len(brand_updates)}; YouTube RSS updates={len(youtube_updates)} (max {max_updates} each, URL-deduplicated)."

    style_payload: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "updatedAt": now,
        "source": "jarvis-luna",
        "beautyKeywords": _extract_keywords(beauty_texts, BEAUTY_TREND_KEYWORDS),
        "fashionKeywords": _extract_keywords(fashion_texts, FASHION_TREND_KEYWORDS),
        "brandUpdates": brand_updates,
        "youtubeUpdates": youtube_updates,
        "coverageNote": coverage,
    }

    _write_json_atomic(target_dir / "hair_trends.json", hair_payload)
    _write_json_atomic(target_dir / "style_trends.json", style_payload)

    return {"hair_trends": hair_payload, "style_trends": style_payload, "out_dir": str(target_dir)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export v3.2 My style book. app JSON feeds.")
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root path.")
    parser.add_argument("--out", type=Path, default=None, help="Output dir (default: <root>/export).")
    args = parser.parse_args(argv)
    res = export_app_feeds(args.root, args.out)
    print(
        json.dumps(
            {
                "hair_items": len(res["hair_trends"]["items"]),
                "brand_updates": len(res["style_trends"]["brandUpdates"]),
                "youtube_updates": len(res["style_trends"]["youtubeUpdates"]),
                "beauty_keywords": len(res["style_trends"]["beautyKeywords"]),
                "fashion_keywords": len(res["style_trends"]["fashionKeywords"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
