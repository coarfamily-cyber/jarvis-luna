"""Dedicated 9-domain real trend collector with brand RSS queries & cross-domain URL dedupe.

Each domain team owns:
- dedicated search queries + auto-injected brand queries from config/brand_sources.json
  (public Google News RSS only — zero direct shopping mall scraping)
- dedicated output file under data/stylebook/domains/<domain>_trends.json
- strictly unique source URLs across all 9 domains (zero double counting)
"""

from __future__ import annotations

from typing import Any, Callable

from .collect_style_knowledge import (
    collect_arxiv_papers,
    collect_google_news_queries,
    http_get_bytes,
    utc_now_iso,
)

DOMAIN_BRAND_KEYWORDS = {
    "hair_design": "헤어",
    "foundation_base": "파운데이션 쿠션",
    "lipstick": "립스틱 립틴트",
    "eyeshadow_eye": "아이섀도우",
    "accessories_bags_shoes": "가방 신발",
    "jewelry": "쥬얼리",
    "fashion_design": "패션 코디",
    "beauty_global_trends": "뷰티 신제품",
    "fashion_global_trends": "패션 트렌드",
}


def _normalize_url(url: str | None) -> str:
    return (url or "").strip().rstrip("/").lower()


def build_brand_rss_queries(
    team_id: str,
    brand_sources: dict[str, Any] | None,
    *,
    max_queries: int = 3,
) -> list[str]:
    """Generate grouped Google News RSS queries for enabled brands mapped to team_id."""
    if not brand_sources:
        return []
    matched_names: list[str] = []
    for bucket in ("beauty_brands", "fashion_brands"):
        for brand in brand_sources.get(bucket) or []:
            if not brand.get("enabled", True):
                continue
            if team_id in (brand.get("domain_teams") or []):
                name = str(brand.get("name_ko") or brand.get("name_en") or "").strip()
                if name and name not in matched_names:
                    matched_names.append(name)
    if not matched_names:
        return []

    topic_kw = DOMAIN_BRAND_KEYWORDS.get(team_id, "트렌드")
    # Batch 3-4 brand names per OR query so Google News RSS stays fast and polite
    queries: list[str] = []
    chunk_size = 4
    for i in range(0, len(matched_names), chunk_size):
        group = matched_names[i : i + chunk_size]
        or_expr = " OR ".join(f'"{g}"' if " " in g else g for g in group)
        queries.append(f"({or_expr}) {topic_kw}")
        if len(queries) >= max_queries:
            break
    return queries


def collect_all_domain_trends(
    domain_teams: list[dict[str, Any]],
    *,
    brand_sources: dict[str, Any] | None = None,
    rss_limit_per_query: int = 5,
    arxiv_limit: int = 3,
    dry_run: bool = False,
    seen_urls: set[str] | None = None,
    fetcher: Callable[[str], bytes] = http_get_bytes,
) -> dict[str, Any]:
    """Collect trends independently for each configured domain team with global URL dedupe."""
    seen_global_urls = seen_urls if seen_urls is not None else set()
    domains: dict[str, dict[str, Any]] = {}
    duplicate_drops = 0

    for team in domain_teams:
        team_id = team["team_id"]
        base_queries = list(team.get("rss_queries") or [])
        brand_queries = build_brand_rss_queries(team_id, brand_sources)
        rss_queries = base_queries + brand_queries
        arxiv_query = team.get("arxiv_query")
        output_file = team.get("output_file") or f"data/stylebook/domains/{team_id}_trends.json"

        if dry_run:
            domains[team_id] = {
                "team_id": team_id,
                "name": team.get("name", team_id),
                "step_scope": team.get("step_scope", ""),
                "output_file": output_file,
                "brand_queries": brand_queries,
                "status": "dry_run",
                "count": 0,
                "rss_count": 0,
                "arxiv_count": 0,
                "duplicates_dropped": 0,
                "items": [],
                "errors": [],
                "collected_at": None,
            }
            continue

        rss_res = collect_google_news_queries(
            rss_queries,
            category=team_id,
            limit_per_query=rss_limit_per_query,
            fetcher=fetcher,
        )
        errors = list(rss_res.get("errors") or [])

        arxiv_items: list[dict[str, Any]] = []
        if arxiv_query:
            ax_res = collect_arxiv_papers(
                [arxiv_query],
                limit_per_query=arxiv_limit,
                fetcher=fetcher,
            )
            arxiv_items = list(ax_res.get("items") or [])
            errors.extend(ax_res.get("errors") or [])

        unique_items: list[dict[str, Any]] = []
        dropped_here = 0
        rss_kept = 0
        arxiv_kept = 0

        for item in rss_res.get("items") or []:
            norm = _normalize_url(item.get("source_url"))
            if not norm or norm in seen_global_urls:
                dropped_here += 1
                continue
            seen_global_urls.add(norm)
            unique_items.append({**item, "domain_team": team_id, "source_kind": "news_rss"})
            rss_kept += 1

        for item in arxiv_items:
            norm = _normalize_url(item.get("source_url"))
            if not norm or norm in seen_global_urls:
                dropped_here += 1
                continue
            seen_global_urls.add(norm)
            unique_items.append({**item, "domain_team": team_id, "source_kind": "arxiv"})
            arxiv_kept += 1

        duplicate_drops += dropped_here
        status = "ok" if unique_items and not errors else ("partial" if unique_items else "error")

        domains[team_id] = {
            "team_id": team_id,
            "name": team.get("name", team_id),
            "step_scope": team.get("step_scope", ""),
            "output_file": output_file,
            "brand_queries": brand_queries,
            "status": status,
            "count": len(unique_items),
            "rss_count": rss_kept,
            "arxiv_count": arxiv_kept,
            "duplicates_dropped": dropped_here,
            "items": unique_items,
            "errors": errors,
            "collected_at": utc_now_iso() if unique_items else None,
        }

    return {
        "generated_at": utc_now_iso(),
        "dry_run": dry_run,
        "domain_count": len(domains),
        "total_unique_items": sum(d["count"] for d in domains.values()),
        "total_duplicates_dropped": duplicate_drops,
        "domains": domains,
    }
