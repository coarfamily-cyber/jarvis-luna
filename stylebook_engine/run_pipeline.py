"""CLI entry point for JARVIS LUNA — My style book. Engine."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .build_stylebook_feed import build_all_artifacts
from .catalog_validator import (
    validate_active_workflows_quarantined,
    validate_pwa_assets,
    validate_stylebook_policy,
)
from .collect_style_knowledge import (
    collect_arxiv_papers,
    collect_google_news_queries,
    collect_korea_weather,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run JARVIS LUNA StyleBook data & validation pipeline.")
    parser.add_argument("--root", type=Path, default=Path("."), help="Path to jarvis-luna repository root.")
    parser.add_argument("--pwa-dir", type=Path, default=None, help="Optional path to sibling my-style-book checkout.")
    parser.add_argument(
        "--offline-validate-only",
        action="store_true",
        help="Validate policy, workflow quarantine, and local PWA assets without external network calls.",
    )
    args = parser.parse_args(argv)

    root = args.root.resolve()
    policy = json.loads((root / "config" / "stylebook_policy.json").read_text(encoding="utf-8"))
    ops_policy = json.loads((root / "config" / "jarvis_operations_policy.json").read_text(encoding="utf-8"))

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
        }
        print(json.dumps(res, ensure_ascii=False, indent=2))
        ok = res["policy"]["passed"] and res["workflow_quarantine"]["passed"] and res["pwa_assets"]["passed"]
        return 0 if ok else 1

    sources = policy.get("knowledge_sources") or {}
    weather_data = collect_korea_weather(policy.get("cities") or [])
    beauty_data = collect_google_news_queries(sources.get("beauty_rss_queries") or [], category="k_beauty_trends")
    fashion_data = collect_google_news_queries(sources.get("fashion_rss_queries") or [], category="fashion_styling")
    arxiv_data = collect_arxiv_papers(sources.get("arxiv_queries") or [])

    built = build_all_artifacts(
        repo_root=root,
        policy=policy,
        ops_policy=ops_policy,
        weather_data=weather_data,
        beauty_data=beauty_data,
        fashion_data=fashion_data,
        arxiv_data=arxiv_data,
        pwa_dir=pwa_dir,
    )
    audit = built["audit_report"]
    print(json.dumps(audit["summary"], ensure_ascii=False, indent=2))
    print(f"truth_passed={audit['truth_passed']} weakest_link={audit['weakest_link']['team_id']}")
    return 0 if audit["truth_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
