"""CLI entry point for JARVIS LUNA — My style book. Engine v3 (14 Independent Teams)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .build_stylebook_feed import build_all_artifacts
from .catalog_validator import (
    validate_active_workflows_quarantined,
    validate_pwa_assets,
    validate_stylebook_policy,
)
from .collect_domain_trends import collect_all_domain_trends
from .collect_youtube_feeds import collect_youtube_channel_feeds
from .collect_style_knowledge import collect_korea_weather
from .render_spec_validator import validate_render_spec


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run JARVIS LUNA StyleBook v3 14-team pipeline.")
    parser.add_argument("--root", type=Path, default=Path("."), help="Path to jarvis-luna repository root.")
    parser.add_argument("--pwa-dir", type=Path, default=None, help="Optional path to sibling my-style-book checkout.")
    parser.add_argument(
        "--offline-validate-only",
        action="store_true",
        help="Validate policy, workflow quarantine, and local PWA assets without external network calls.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Skip external network requests while building empty-safe domain output schema.",
    )
    args = parser.parse_args(argv)

    root = args.root.resolve()
    policy = json.loads((root / "config" / "stylebook_policy.json").read_text(encoding="utf-8"))
    ops_policy = json.loads((root / "config" / "jarvis_operations_policy.json").read_text(encoding="utf-8"))
    brand_sources_path = root / "config" / "brand_sources.json"
    brand_sources = json.loads(brand_sources_path.read_text(encoding="utf-8")) if brand_sources_path.is_file() else {}

    pwa_dir = args.pwa_dir.resolve() if args.pwa_dir else None
    if pwa_dir is None:
        sibling = root.parent / "my-style-book"
        if sibling.is_dir():
            pwa_dir = sibling

    if args.offline_validate_only:
        res = {
            "policy": validate_stylebook_policy(policy),
            "workflow_quarantine": validate_active_workflows_quarantined(root),
            "pwa_assets": validate_pwa_assets(pwa_dir, policy.get("required_pwa_assets") or []),
            "render_manifest": validate_render_spec(policy, pwa_dir=pwa_dir),
        }
        print(json.dumps(res, ensure_ascii=False, indent=2))
        ok = res["policy"]["passed"] and res["workflow_quarantine"]["passed"] and res["pwa_assets"]["passed"] and res["render_manifest"]["passed"]
        return 0 if ok else 1

    if args.dry_run:
        weather_data = {"source": "open-meteo", "status": "dry_run", "count": 0, "cities": [], "errors": [], "collected_at": None}
    else:
        weather_data = collect_korea_weather(policy.get("cities") or [])

    shared_seen_urls: set[str] = set()
    domain_bundle = collect_all_domain_trends(
        policy.get("domain_teams") or [],
        brand_sources=brand_sources,
        dry_run=args.dry_run,
        seen_urls=shared_seen_urls,
    )
    youtube_data = collect_youtube_channel_feeds(
        brand_sources.get("youtube_channels") or [],
        dry_run=args.dry_run,
        seen_urls=shared_seen_urls,
    )

    built = build_all_artifacts(
        repo_root=root,
        policy=policy,
        ops_policy=ops_policy,
        weather_data=weather_data,
        domain_bundle=domain_bundle,
        brand_sources=brand_sources,
        youtube_data=youtube_data,
        pwa_dir=pwa_dir,
    )
    audit = built["audit_report"]
    print(json.dumps(audit["summary"], ensure_ascii=False, indent=2))
    print(f"truth_passed={audit['truth_passed']} weakest_link={audit['weakest_link']['team_id']}")
    return 0 if audit["truth_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
