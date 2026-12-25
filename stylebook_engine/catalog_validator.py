"""Integrity, catalog, asset, and truth-data validator for My style book."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

FAKE_DATA_PATTERNS = (
    "lorem ipsum",
    "dummy",
    "mock_data",
    "fake_data",
    "placeholder.example",
    "synthetic",
)


def is_valid_http_url(url: Any) -> bool:
    return isinstance(url, str) and url.startswith(("http://", "https://")) and len(url) >= 12


def is_valid_utc_iso(ts: Any) -> bool:
    if not isinstance(ts, str) or not ts.strip():
        return False
    try:
        parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return parsed.tzinfo is not None
    except ValueError:
        return False


def validate_stylebook_policy(policy: dict[str, Any]) -> dict[str, Any]:
    """Validate 9-step wizard config, shade luminance coverage (0-255), and cities."""
    issues: list[str] = []

    steps = policy.get("wizard_steps") or []
    step_nums = [s.get("step") for s in steps]
    if step_nums != list(range(1, 10)):
        issues.append(f"wizard_steps must cover 1..9 sequentially, got {step_nums}")

    shades = policy.get("skin_shades") or []
    covered: set[int] = set()
    overlaps = 0
    for s in shades:
        lo = int(s.get("luminance_min", -1))
        hi = int(s.get("luminance_max", -1))
        if lo < 0 or hi > 255 or lo > hi:
            issues.append(f"invalid luminance bounds for shade {s.get('code')}: {lo}..{hi}")
            continue
        for v in range(lo, hi + 1):
            if v in covered:
                overlaps += 1
            covered.add(v)
        undertones = s.get("undertones") or []
        if set(undertones) != {"쿨", "뉴트럴", "웜"}:
            issues.append(f"shade {s.get('code')} missing undertones: {undertones}")

    missing_lum = sorted(set(range(0, 256)) - covered)
    if missing_lum:
        issues.append(f"skin_shades luminance gap ({len(missing_lum)} values missing)")
    if overlaps:
        issues.append(f"skin_shades luminance overlap ({overlaps} overlapping values)")

    cities = policy.get("cities") or []
    if len(cities) < 5:
        issues.append(f"expected at least 5 Korean cities, got {len(cities)}")

    domain_teams = policy.get("domain_teams") or []
    domain_ids = [d.get("team_id") for d in domain_teams]
    if len(domain_teams) != 9 or len(set(domain_ids)) != 9:
        issues.append(f"expected 9 unique domain_teams in v3 policy, got {len(domain_teams)}")
    for d in domain_teams:
        if not d.get("rss_queries"):
            issues.append(f"domain team {d.get('team_id')} missing rss_queries")

    return {
        "passed": len(issues) == 0,
        "wizard_step_count": len(steps),
        "shade_count": len(shades),
        "city_count": len(cities),
        "domain_team_count": len(domain_teams),
        "required_asset_count": len(policy.get("required_pwa_assets") or []),
        "issues": issues,
    }


def sanitize_pwa_dir_label(pwa_dir: Path | None) -> str | None:
    """Never leak absolute local filesystem paths into public audit JSON."""
    if pwa_dir is None:
        return None
    name = pwa_dir.name.strip()
    return name or None


def validate_pwa_assets(pwa_dir: Path | None, required_assets: list[str]) -> dict[str, Any]:
    """Verify required WebP images, manifest, service worker, and index.html in my-style-book."""
    safe_pwa_label = sanitize_pwa_dir_label(pwa_dir)
    if pwa_dir is None or not pwa_dir.exists():
        return {
            "checked": False,
            "passed": True,
            "pwa_dir": safe_pwa_label,
            "present_count": 0,
            "missing_assets": [],
            "assets": [],
            "issues": [],
            "note": "Local sibling PWA checkout not mounted in this environment; skipped disk asset check.",
        }

    issues: list[str] = []
    missing_assets: list[str] = []
    asset_records: list[dict[str, Any]] = []

    for core_file in ("index.html", "manifest.json", "sw.js", "offline.html"):
        if not (pwa_dir / core_file).is_file():
            issues.append(f"missing core PWA file: {core_file}")

    for rel in required_assets:
        fp = pwa_dir / rel
        if not fp.is_file():
            missing_assets.append(rel)
            issues.append(f"missing required asset: {rel}")
            continue
        data = fp.read_bytes()
        if len(data) < 200:
            issues.append(f"asset unexpectedly tiny ({len(data)} bytes): {rel}")
        asset_records.append(
            {
                "path": rel,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest()[:16],
            }
        )

    sw_path = pwa_dir / "sw.js"
    sw_cache_version = None
    if sw_path.is_file():
        sw_text = sw_path.read_text(encoding="utf-8")
        m = re.search(r"CACHE_NAME\s*=\s*['\"]([^'\"]+)['\"]", sw_text)
        if m:
            sw_cache_version = m.group(1)
        else:
            issues.append("sw.js missing CACHE_NAME constant")

    return {
        "checked": True,
        "passed": len(issues) == 0,
        "pwa_dir": safe_pwa_label,
        "present_count": len(asset_records),
        "expected_count": len(required_assets),
        "missing_assets": missing_assets,
        "sw_cache_version": sw_cache_version,
        "assets": asset_records,
        "issues": issues,
    }


def validate_collected_items(items: list[dict[str, Any]], label: str) -> dict[str, Any]:
    """Enforce zero-fake-data, mandatory source_url, and mandatory UTC timestamp."""
    missing_fields = 0
    fake_hits = 0
    issues: list[str] = []

    for idx, item in enumerate(items):
        if not is_valid_http_url(item.get("source_url")):
            missing_fields += 1
            issues.append(f"{label}[{idx}] missing valid source_url")
        if not is_valid_utc_iso(item.get("collected_at")):
            missing_fields += 1
            issues.append(f"{label}[{idx}] missing valid UTC collected_at")

        blob = json.dumps(item, ensure_ascii=False).lower()
        for pat in FAKE_DATA_PATTERNS:
            if pat in blob:
                fake_hits += 1
                issues.append(f"{label}[{idx}] matched banned synthetic pattern '{pat}'")

    return {
        "label": label,
        "count": len(items),
        "missing_fields": missing_fields,
        "fake_hits": fake_hits,
        "passed": missing_fields == 0 and fake_hits == 0,
        "issues": issues,
    }


def validate_active_workflows_quarantined(repo_root: Path) -> dict[str, Any]:
    """Ensure no legacy Daiso/Shopify workflows remain active in .github/workflows/."""
    wf_dir = repo_root / ".github" / "workflows"
    active_ymls = sorted(p.name for p in wf_dir.glob("*.yml")) + sorted(p.name for p in wf_dir.glob("*.yaml"))
    legacy_leaks = [
        name for name in active_ymls
        if any(tok in name.lower() for tok in ("shopify", "daiso", "fx-readonly", "owned-"))
    ]
    return {
        "passed": len(legacy_leaks) == 0,
        "active_workflows": active_ymls,
        "legacy_leaks": legacy_leaks,
    }


def validate_cross_domain_uniqueness(domains_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Verify zero duplicate source URLs across all 9 independent domain teams."""
    seen: dict[str, str] = {}
    duplicates: list[dict[str, str]] = []
    for team_id, payload in domains_map.items():
        for item in payload.get("items") or []:
            norm = str(item.get("source_url") or "").strip().rstrip("/").lower()
            if not norm:
                continue
            if norm in seen and seen[norm] != team_id:
                duplicates.append({"url": norm, "first_team": seen[norm], "duplicate_team": team_id})
            else:
                seen[norm] = team_id
    return {
        "passed": len(duplicates) == 0,
        "unique_url_count": len(seen),
        "duplicate_count": len(duplicates),
        "duplicates": duplicates[:20],
    }
