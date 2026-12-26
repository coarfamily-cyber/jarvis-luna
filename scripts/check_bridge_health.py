"""1-second health validator for jarvis-luna <-> my-style-book JSON bridge."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

CHANNEL_ID_RE = re.compile(r"^UC[0-9A-Za-z_-]{20,}$")


def _norm_url(url: Any) -> str:
    return str(url or "").strip().rstrip("/").lower()


def _is_http_url(url: Any) -> bool:
    return isinstance(url, str) and url.strip().startswith(("http://", "https://"))


def check_bridge_health(
    export_dir: Path,
    brand_sources_path: Path | None = None,
    *,
    require_nonempty: bool = False,
) -> dict[str, Any]:
    issues: list[str] = []
    hair_path = export_dir / "hair_trends.json"
    style_path = export_dir / "style_trends.json"

    hair: dict[str, Any] = {}
    style: dict[str, Any] = {}

    if not hair_path.is_file():
        issues.append(f"missing {hair_path.name}")
    else:
        try:
            hair = json.loads(hair_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            issues.append(f"invalid JSON in {hair_path.name}: {exc}")

    if not style_path.is_file():
        issues.append(f"missing {style_path.name}")
    else:
        try:
            style = json.loads(style_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            issues.append(f"invalid JSON in {style_path.name}: {exc}")

    if hair:
        for key in ("schemaVersion", "updatedAt", "source", "items"):
            if key not in hair:
                issues.append(f"hair_trends.json missing required key '{key}'")
        if not isinstance(hair.get("items"), list):
            issues.append("hair_trends.json 'items' must be a list")

    if style:
        for key in ("schemaVersion", "updatedAt", "source", "beautyKeywords", "fashionKeywords", "brandUpdates", "youtubeUpdates", "coverageNote"):
            if key not in style:
                issues.append(f"style_trends.json missing required key '{key}'")
        for lk in ("brandUpdates", "youtubeUpdates"):
            if not isinstance(style.get(lk), list):
                issues.append(f"style_trends.json '{lk}' must be a list")

    # Duplicate URL & URL validity check across style_trends brandUpdates + youtubeUpdates
    seen_style: set[str] = set()
    dup_count = 0
    for lk, url_key in (("brandUpdates", "url"), ("youtubeUpdates", "url")):
        for idx, entry in enumerate(style.get(lk) or []):
            u = entry.get(url_key)
            if not _is_http_url(u):
                issues.append(f"style_trends.{lk}[{idx}] invalid URL: {u!r}")
                continue
            norm = _norm_url(u)
            if norm in seen_style:
                dup_count += 1
                issues.append(f"duplicate URL across style_trends: {norm}")
            seen_style.add(norm)

    # hair_trends URL validity & (name, url) dedupe
    seen_hair_pairs: set[tuple[str, str]] = set()
    for idx, item in enumerate(hair.get("items") or []):
        u = item.get("sourceUrl")
        if not _is_http_url(u):
            issues.append(f"hair_trends.items[{idx}] invalid sourceUrl: {u!r}")
            continue
        pair = (str(item.get("name") or ""), _norm_url(u))
        if pair in seen_hair_pairs:
            dup_count += 1
            issues.append(f"duplicate (name, sourceUrl) in hair_trends: {pair}")
        seen_hair_pairs.add(pair)

    hair_count = len(hair.get("items") or []) if isinstance(hair.get("items"), list) else 0
    brand_count = len(style.get("brandUpdates") or []) if isinstance(style.get("brandUpdates"), list) else 0
    yt_count = len(style.get("youtubeUpdates") or []) if isinstance(style.get("youtubeUpdates"), list) else 0

    if require_nonempty and (hair_count + brand_count + yt_count) == 0:
        issues.append("all exported feed lists are empty (overwrite guard triggered)")

    yt_channel_issues = 0
    if brand_sources_path is not None and brand_sources_path.is_file():
        try:
            bs = json.loads(brand_sources_path.read_text(encoding="utf-8"))
            for idx, ch in enumerate(bs.get("youtube_channels") or []):
                if not ch.get("enabled", True):
                    continue
                cid = str(ch.get("channel_id") or "").strip()
                if not CHANNEL_ID_RE.match(cid):
                    yt_channel_issues += 1
                    issues.append(f"brand_sources.youtube_channels[{idx}] invalid/fake channel_id: {cid!r}")
        except Exception as exc:  # noqa: BLE001
            issues.append(f"invalid JSON in {brand_sources_path.name}: {exc}")


    # Optional 15th-team styling_rules.json validation (when present in export_dir)
    styling_path = export_dir / "styling_rules.json"
    styling_count = 0
    formula_count = 0
    if styling_path.is_file():
        try:
            sr = json.loads(styling_path.read_text(encoding="utf-8"))
            for key in ("schemaVersion", "updatedAt", "team", "totalCollected", "stylingArticles", "verifiedFormulas"):
                if key not in sr:
                    issues.append(f"styling_rules.json missing required key '{key}'")
            arts = sr.get("stylingArticles") or []
            forms = sr.get("verifiedFormulas") or []
            if not isinstance(arts, list) or not isinstance(forms, list):
                issues.append("styling_rules.json lists must be arrays")
            else:
                styling_count = len(arts)
                formula_count = len(forms)
                seen_sr: set[str] = set()
                for idx, a in enumerate(arts):
                    u = a.get("url")
                    if not _is_http_url(u):
                        issues.append(f"styling_rules.stylingArticles[{idx}] invalid URL: {u!r}")
                        continue
                    nu = _norm_url(u)
                    if nu in seen_sr:
                        dup_count += 1
                        issues.append(f"duplicate URL in styling_rules: {nu}")
                    seen_sr.add(nu)
                for idx, fm in enumerate(forms):
                    org = fm.get("origin")
                    if org not in ("baseline_rule", "extracted_from_article"):
                        issues.append(f"styling_rules.verifiedFormulas[{idx}] invalid origin: {org!r}")
                    if org == "extracted_from_article" and not _is_http_url(fm.get("sourceUrl")):
                        issues.append(f"styling_rules.verifiedFormulas[{idx}] missing valid sourceUrl")
        except Exception as exc:  # noqa: BLE001
            issues.append(f"invalid JSON in {styling_path.name}: {exc}")

    registered_looks_count = 0
    if styling_path.is_file():
        try:
            sr2 = json.loads(styling_path.read_text(encoding="utf-8"))
            rlooks = sr2.get("registeredLooks") or []
            if isinstance(rlooks, list):
                registered_looks_count = len(rlooks)
                seen_rl_ids: set[str] = set()
                for idx, lk in enumerate(rlooks):
                    lid = lk.get("id")
                    if not lid or lid in seen_rl_ids:
                        issues.append(f"registeredLooks[{idx}] missing/duplicate id: {lid!r}")
                    seen_rl_ids.add(str(lid))
                    for req_k in ("title", "category", "celeb_ref", "source_url", "source_type", "outer", "top", "bottom", "shoes", "acc", "metal", "lip_hex", "lip_name", "tone", "hair", "weather", "tpo", "fallback_asset"):
                        if not lk.get(req_k):
                            issues.append(f"registeredLooks[{idx}] missing required field '{req_k}'")
                    if not _is_http_url(lk.get("source_url")):
                        issues.append(f"registeredLooks[{idx}] invalid source_url: {lk.get('source_url')!r}")
        except Exception as exc:  # noqa: BLE001
            issues.append(f"registeredLooks validation error: {exc}")

    return {
        "passed": len(issues) == 0,
        "hair_items": hair_count,
        "brand_updates": brand_count,
        "youtube_updates": yt_count,
        "styling_articles": styling_count,
        "verified_formulas": formula_count,
        "registered_looks": registered_looks_count,
        "duplicate_urls": dup_count,
        "invalid_youtube_channels": yt_channel_issues,
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate jarvis-luna <-> my-style-book bridge JSON feeds.")
    parser.add_argument("--export-dir", type=Path, default=Path("export"), help="Directory containing hair_trends.json and style_trends.json.")
    parser.add_argument("--brand-sources", type=Path, default=Path("config/brand_sources.json"), help="Path to config/brand_sources.json.")
    parser.add_argument("--require-nonempty", action="store_true", help="Fail if all exported lists are empty (protects target repo from wipe).")
    args = parser.parse_args(argv)

    result = check_bridge_health(
        args.export_dir.resolve(),
        args.brand_sources.resolve() if args.brand_sources else None,
        require_nonempty=args.require_nonempty,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
