"""Compiles v3 14-team StyleBook feeds (9 unique domain teams + 5 core engine teams)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .catalog_validator import (
    validate_active_workflows_quarantined,
    validate_collected_items,
    validate_cross_domain_uniqueness,
    validate_pwa_assets,
    validate_stylebook_policy,
)
from .collect_style_knowledge import utc_now_iso
from .render_spec_validator import validate_render_spec

CORE_TEAM_METADATA = [
    ("weather_outfit", "날씨·코디 룰", "Step 6", "한국 5대 도시 Open-Meteo 실시간 기상 및 아우터·소재·신발 룰"),
    ("visual_assets", "비주얼·에셋", "Step 5, 9", "마네킹·발색·제품 WebP 실사 에셋 체크섬 무결성 관리"),
    ("lookbook_render", "최종 실사 렌더링팀", "Step 9", "900x1200 룩북 포스터 스펙·썸네일 체크섬·Vertex AI Try-On 계약 검증"),
    ("quality_audit", "무결성 감사", "전체", "출처 URL·도메인 간 중복 제거·필수 피드 누락 실패 처리"),
    ("pwa_sync", "PWA 연동·배포", "전체", "My style book.용 live_feed.json 발행 및 Pages 배포"),
]


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _read_previous_audit(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def build_all_artifacts(
    repo_root: Path,
    policy: dict[str, Any],
    ops_policy: dict[str, Any],
    weather_data: dict[str, Any],
    domain_bundle: dict[str, Any],
    brand_sources: dict[str, Any] | None = None,
    youtube_data: dict[str, Any] | None = None,
    pwa_dir: Path | None = None,
) -> dict[str, Any]:
    out_dir = repo_root / "data" / "stylebook"
    prev_audit = _read_previous_audit(out_dir / "audit_report.json")
    generated_at = utc_now_iso()

    domain_teams_cfg = policy.get("domain_teams") or []
    domains_map = domain_bundle.get("domains") or {}

    policy_check = validate_stylebook_policy(policy)
    asset_check = validate_pwa_assets(pwa_dir, policy.get("required_pwa_assets") or [])
    wf_check = validate_active_workflows_quarantined(repo_root)
    weather_audit = validate_collected_items(weather_data.get("cities") or [], "weather_cities")
    dedupe_check = validate_cross_domain_uniqueness(domains_map)
    render_manifest = validate_render_spec(policy, pwa_dir=pwa_dir)
    yt_payload = youtube_data or {
        "source": "youtube-rss",
        "status": "skipped_no_channels",
        "channel_count": 0,
        "count": 0,
        "duplicates_dropped": 0,
        "items": [],
        "errors": [],
        "collected_at": None,
    }
    yt_audit = validate_collected_items(yt_payload.get("items") or [], "youtube_trends")
    bs = brand_sources or {}
    brand_summary = {
        "beauty_brand_count": sum(1 for b in (bs.get("beauty_brands") or []) if b.get("enabled", True)),
        "fashion_brand_count": sum(1 for b in (bs.get("fashion_brands") or []) if b.get("enabled", True)),
        "youtube_channel_count": sum(1 for c in (bs.get("youtube_channels") or []) if c.get("enabled", True)),
        "policy": bs.get("policy", "public_rss_only_no_direct_mall_scraping"),
    }

    domain_audits: dict[str, dict[str, Any]] = {}
    empty_domains: list[str] = []
    domain_missing_fields = 0
    domain_fake_hits = 0
    domain_total_items = 0
    team_records: list[dict[str, Any]] = []

    # 1..7: Independent domain collection teams (zero double counting)
    for cfg in domain_teams_cfg:
        tid = cfg["team_id"]
        ddata = domains_map.get(tid) or {
            "team_id": tid,
            "name": cfg.get("name", tid),
            "step_scope": cfg.get("step_scope", ""),
            "output_file": cfg.get("output_file", f"data/stylebook/domains/{tid}_trends.json"),
            "status": "error",
            "count": 0,
            "items": [],
            "errors": [{"error": "missing domain collection output"}],
        }
        items = ddata.get("items") or []
        audit = validate_collected_items(items, f"domain:{tid}")
        domain_audits[tid] = audit
        domain_total_items += audit["count"]
        domain_missing_fields += audit["missing_fields"]
        domain_fake_hits += audit["fake_hits"]

        errors = [str(e.get("error", e)) if isinstance(e, dict) else str(e) for e in (ddata.get("errors") or [])]
        if audit["count"] == 0:
            empty_domains.append(tid)
            if not errors:
                errors.append(f"0 collected items for required domain '{tid}'")

        missing_count = audit["missing_fields"] + (1 if audit["count"] == 0 else 0)
        status = "ok" if (audit["passed"] and audit["count"] > 0 and not errors) else (
            "degraded" if audit["count"] > 0 else "error"
        )
        team_records.append(
            {
                "team_id": tid,
                "name": cfg.get("name", tid),
                "group": "domain_collector",
                "step_scope": cfg.get("step_scope", ""),
                "output_file": ddata.get("output_file", cfg.get("output_file")),
                "status": status,
                "measured_count": audit["count"],
                "duplicates_dropped": int(ddata.get("duplicates_dropped", 0)),
                "missing_fields": missing_count,
                "failure_reasons": errors + audit["issues"],
            }
        )

        # Write dedicated per-domain JSON
        out_path = repo_root / str(cfg.get("output_file") or f"data/stylebook/domains/{tid}_trends.json")
        _write_json_atomic(out_path, {"generated_at": generated_at, **ddata})

    expected_weather_cities = len(policy.get("cities") or [])
    missing_weather_cities = max(0, expected_weather_cities - weather_audit["count"])

    total_unique_collected = domain_total_items + weather_audit["count"]
    total_missing_fields = (
        weather_audit["missing_fields"]
        + missing_weather_cities
        + domain_missing_fields
        + len(empty_domains)
    )
    total_fake_hits = weather_audit["fake_hits"] + domain_fake_hits

    feed_completeness = {
        "passed": missing_weather_cities == 0 and len(empty_domains) == 0,
        "expected_weather_cities": expected_weather_cities,
        "collected_weather_cities": weather_audit["count"],
        "missing_weather_cities": missing_weather_cities,
        "empty_domain_teams": empty_domains,
    }

    # 8..11: Core engine teams
    for tid, name, step_scope, role in CORE_TEAM_METADATA:
        measured_count = 0
        missing_count = 0
        failure_reasons: list[str] = []
        output_file = ""

        if tid == "weather_outfit":
            measured_count = weather_audit["count"]
            missing_count = weather_audit["missing_fields"] + missing_weather_cities
            output_file = "data/stylebook/weather_rules.json"
            if weather_data.get("errors"):
                failure_reasons.extend(str(e.get("error", e)) for e in weather_data["errors"])
            failure_reasons.extend(weather_audit["issues"])
        elif tid == "visual_assets":
            measured_count = asset_check["present_count"] if asset_check["checked"] else policy_check["required_asset_count"]
            missing_count = len(asset_check["missing_assets"])
            output_file = "data/stylebook/audit_report.json#checks.pwa_assets"
            failure_reasons.extend(asset_check["issues"])
        elif tid == "lookbook_render":
            thumbs = render_manifest["thumbnails"]
            measured_count = thumbs["present_count"]
            missing_count = len(thumbs["missing"])
            output_file = "data/stylebook/render_manifest.json"
            failure_reasons.extend(render_manifest["issues"])
        elif tid == "quality_audit":
            measured_count = total_unique_collected
            missing_count = total_missing_fields + total_fake_hits + dedupe_check["duplicate_count"]
            output_file = "data/stylebook/audit_report.json"
            if not dedupe_check["passed"]:
                failure_reasons.append(f"Cross-domain duplicate URLs detected: {dedupe_check['duplicate_count']}")
            if not wf_check["passed"]:
                failure_reasons.append(f"Legacy workflows leaked: {wf_check['legacy_leaks']}")
            if empty_domains:
                failure_reasons.append(f"Empty domain teams: {empty_domains}")
            if missing_weather_cities > 0:
                failure_reasons.append(f"Missing weather cities: {missing_weather_cities}/{expected_weather_cities}")
        elif tid == "pwa_sync":
            measured_count = 1
            output_file = "data/stylebook/live_feed.json"
            if not wf_check["passed"]:
                missing_count = len(wf_check["legacy_leaks"])
                failure_reasons.append("Legacy workflow quarantine incomplete")

        status = "ok" if (missing_count == 0 and not failure_reasons and measured_count > 0) else (
            "degraded" if (measured_count > 0 and tid != "quality_audit") else (
                "degraded" if (tid == "quality_audit" and missing_count > 0 and measured_count > 0) else "error"
            )
        )
        team_records.append(
            {
                "team_id": tid,
                "name": name,
                "group": "core_engine",
                "step_scope": step_scope,
                "role": role,
                "output_file": output_file,
                "status": status,
                "measured_count": measured_count,
                "missing_fields": missing_count,
                "failure_reasons": failure_reasons,
            }
        )

    weakest = sorted(
        team_records,
        key=lambda t: (
            0 if t["status"] == "error" else (1 if t["status"] == "degraded" else 2),
            -t["missing_fields"],
            -len(t["failure_reasons"]),
            t["measured_count"],
        ),
    )[0]

    all_truth_passed = (
        policy_check["passed"]
        and asset_check["passed"]
        and wf_check["passed"]
        and dedupe_check["passed"]
        and render_manifest["passed"]
        and feed_completeness["passed"]
        and total_missing_fields == 0
        and total_fake_hits == 0
        and yt_audit["passed"]
        and yt_payload.get("status") != "error"
    )

    domain_counts = {cfg["team_id"]: domain_audits[cfg["team_id"]]["count"] for cfg in domain_teams_cfg}

    summary = {
        "total_collected_items": total_unique_collected,
        "total_domain_items": domain_total_items,
        "weather_cities": weather_audit["count"],
        "youtube_videos": yt_audit["count"],
        "domain_counts": domain_counts,
        "cross_domain_duplicates_dropped": int(domain_bundle.get("total_duplicates_dropped", 0)),
        "missing_fields": total_missing_fields + yt_audit["missing_fields"],
        "fake_data_hits": total_fake_hits + yt_audit["fake_hits"],
        "teams_ok": sum(1 for t in team_records if t["status"] == "ok"),
        "teams_total": len(team_records),
    }

    audit_report = {
        "schema_version": 3,
        "generated_at": generated_at,
        "program": "my-style-book",
        "truth_passed": all_truth_passed,
        "summary": summary,
        "previous_run_comparison": {
            "previous_generated_at": prev_audit.get("generated_at") if prev_audit else None,
            "previous_total_items": (prev_audit.get("summary") or {}).get("total_collected_items") if prev_audit else None,
            "delta_items": (
                total_unique_collected - int((prev_audit.get("summary") or {}).get("total_collected_items", 0))
                if prev_audit and (prev_audit.get("summary") or {}).get("total_collected_items") is not None
                else None
            ),
        },
        "weakest_link": {
            "team_id": weakest["team_id"],
            "team_name": weakest["name"],
            "status": weakest["status"],
            "measured_count": weakest["measured_count"],
            "missing_fields": weakest["missing_fields"],
            "failure_reasons": weakest["failure_reasons"],
        },
        "checks": {
            "policy": policy_check,
            "pwa_assets": asset_check,
            "render_manifest": render_manifest,
            "workflow_quarantine": wf_check,
            "cross_domain_uniqueness": dedupe_check,
            "feed_completeness": feed_completeness,
            "weather": weather_audit,
            "youtube": yt_audit,
            "domains": domain_audits,
        },
    }

    teams_status = {
        "schema_version": 3,
        "generated_at": generated_at,
        "program": "my-style-book",
        "teams_count": len(team_records),
        "weakest_link": audit_report["weakest_link"],
        "teams": team_records,
    }

    # Build live_feed.json with explicit "domains" section for My style book. PWA
    domains_live = {
        cfg["team_id"]: {
            "name": cfg.get("name", cfg["team_id"]),
            "step_scope": cfg.get("step_scope", ""),
            "count": domain_audits[cfg["team_id"]]["count"],
            "items": (domains_map.get(cfg["team_id"], {}).get("items") or [])[:6],
        }
        for cfg in domain_teams_cfg
    }

    live_feed = {
        "schema_version": 3,
        "generated_at": generated_at,
        "engine": "JARVIS LUNA — My style book. Engine v3.1 (14 Teams + Brand & YouTube RSS)",
        "dashboard_url": "https://coarfamily-cyber.github.io/jarvis-luna/",
        "pwa_url": ops_policy.get("target_pwa_url", "https://coarfamily-cyber.github.io/my-style-book/"),
        "truth_passed": all_truth_passed,
        "summary": summary,
        "weather_by_city": {
            c["city_id"]: {
                "city_name": c["city_name"],
                "temperature_c": c["temperature_c"],
                "humidity_pct": c["humidity_pct"],
                "wind_kmh": c["wind_kmh"],
                "weather_code": c["weather_code"],
                "observed_local_time": c["observed_local_time"],
                "style_rule": c["style_rule"],
                "source_url": c["source_url"],
                "collected_at": c["collected_at"],
            }
            for c in (weather_data.get("cities") or [])
        },
        "domains": domains_live,
        "brand_sources": brand_summary,
        "youtube_trends": {
            "status": yt_payload.get("status"),
            "count": yt_audit["count"],
            "items": (yt_payload.get("items") or [])[:8],
        },
        "render_spec": {
            "passed": render_manifest["passed"],
            "poster": render_manifest["poster"],
            "vertex_tryon_interface": render_manifest["vertex_tryon_interface"],
        },
        "teams_health": [
            {
                "team_id": t["team_id"],
                "name": t["name"],
                "group": t["group"],
                "step_scope": t["step_scope"],
                "status": t["status"],
                "measured_count": t["measured_count"],
            }
            for t in team_records
        ],
    }

    _write_json_atomic(out_dir / "weather_rules.json", {"generated_at": generated_at, **weather_data})
    _write_json_atomic(out_dir / "render_manifest.json", render_manifest)
    _write_json_atomic(out_dir / "domains" / "youtube_trends.json", {"generated_at": generated_at, **yt_payload})
    _write_json_atomic(out_dir / "teams_status.json", teams_status)
    _write_json_atomic(out_dir / "audit_report.json", audit_report)
    _write_json_atomic(out_dir / "live_feed.json", live_feed)

    _write_json_atomic(
        repo_root / "data" / "dashboard_runtime.json",
        {
            "schema_version": 3,
            "generated_at": generated_at,
            "program": "my-style-book",
            "status": "ACTIVE_STYLEBOOK_ENGINE_V3_1",
            "truth_passed": all_truth_passed,
            "live_feed_path": "data/stylebook/live_feed.json",
            "pwa_url": live_feed["pwa_url"],
            "summary": summary,
        },
    )

    return {
        "audit_report": audit_report,
        "live_feed": live_feed,
        "teams_status": teams_status,
        "render_manifest": render_manifest,
    }
