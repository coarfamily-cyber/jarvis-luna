"""Compiles verified StyleBook JSON feeds, 11-team metrics, and recursive improvement audit."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .catalog_validator import (
    validate_active_workflows_quarantined,
    validate_collected_items,
    validate_pwa_assets,
    validate_stylebook_policy,
)
from .collect_style_knowledge import utc_now_iso

TEAM_METADATA = [
    ("skin_tone", "얼굴·피부톤 분석팀", "Step 2", "17~25호 휘도(0~255) 및 웜·뉴트럴·쿨 언더톤 판정 규칙 관리"),
    ("beauty_catalog", "화장품 호수·파우치팀", "Step 3", "피부 호수별 베이스·립·블러셔·아이 제품 카탈로그 및 톤 매칭"),
    ("body_fit", "신체 치수·핏 계산팀", "Step 1, 4", "남여 프로필 및 신체 치수 기반 사이즈·체형 스케일 계산"),
    ("mannequin_assets", "마네킹·실사 에셋팀", "Step 5", "남여 마네킹·착장·화장·악세사리 WebP 실사 에셋 무결성 관리"),
    ("weather_outfit", "날씨·코디 룰팀", "Step 6", "한국 5대 도시 Open-Meteo 실시간 기상 및 아우터·소재·신발 룰"),
    ("makeup_style", "메이크업·팬톤 매칭팀", "Step 7", "피부톤 × 의상 컬러 × TPO 6단계 메이크업 및 립 매크로 매칭"),
    ("accessory_bag", "악세사리·가방·신발팀", "Step 8", "날씨·TPO별 가방·신발·주얼리·시계 핀맵 추천 규칙 관리"),
    ("lookbook_render", "최종 실사 렌더링팀", "Step 9", "최종 실사 캐릭 합성 캔버스, PNG 저장, 스타일북 드로어 관리"),
    ("trend_knowledge", "K-뷰티·패션 지식수집팀", "전체", "K-뷰티·패션 RSS 및 가상피팅/컬러메트리 arXiv 논문 자동 수집"),
    ("quality_audit", "무결성·진실데이터 감사팀", "전체", "거짓/가짜 데이터 0건, 출처 URL, UTC 수집 시각 검증"),
    ("pwa_sync", "PWA 연동·배포팀", "전체", "live_feed.json 발행 및 coarfamily-cyber/my-style-book 연동"),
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
    beauty_data: dict[str, Any],
    fashion_data: dict[str, Any],
    arxiv_data: dict[str, Any],
    pwa_dir: Path | None = None,
) -> dict[str, Any]:
    out_dir = repo_root / "data" / "stylebook"
    prev_audit = _read_previous_audit(out_dir / "audit_report.json")

    policy_check = validate_stylebook_policy(policy)
    asset_check = validate_pwa_assets(pwa_dir, policy.get("required_pwa_assets") or [])
    wf_check = validate_active_workflows_quarantined(repo_root)

    weather_audit = validate_collected_items(weather_data.get("cities") or [], "weather_cities")
    beauty_audit = validate_collected_items(beauty_data.get("items") or [], "beauty_trends")
    fashion_audit = validate_collected_items(fashion_data.get("items") or [], "fashion_trends")
    arxiv_audit = validate_collected_items(arxiv_data.get("items") or [], "arxiv_papers")

    generated_at = utc_now_iso()

    # Build per-team honest measured status (no invented percentages)
    team_records: list[dict[str, Any]] = []
    for team_id, team_name, step_scope, role in TEAM_METADATA:
        measured_count = 0
        missing_count = 0
        failure_reasons: list[str] = []

        if team_id == "skin_tone":
            measured_count = policy_check["shade_count"]
            if not policy_check["passed"]:
                failure_reasons.extend([i for i in policy_check["issues"] if "shade" in i or "luminance" in i])
                missing_count = len(failure_reasons)
        elif team_id == "beauty_catalog":
            measured_count = len(beauty_data.get("items") or [])
            missing_count = beauty_audit["missing_fields"]
            if beauty_data.get("errors"):
                failure_reasons.extend(e["error"] for e in beauty_data["errors"])
        elif team_id == "body_fit":
            measured_count = policy_check["wizard_step_count"]
            if not policy_check["passed"]:
                failure_reasons.extend([i for i in policy_check["issues"] if "wizard" in i])
                missing_count = len(failure_reasons)
        elif team_id == "mannequin_assets":
            measured_count = asset_check["present_count"] if asset_check["checked"] else policy_check["required_asset_count"]
            missing_count = len(asset_check["missing_assets"])
            failure_reasons.extend(asset_check["issues"])
        elif team_id == "weather_outfit":
            measured_count = len(weather_data.get("cities") or [])
            missing_count = weather_audit["missing_fields"] + max(0, len(policy.get("cities") or []) - measured_count)
            if weather_data.get("errors"):
                failure_reasons.extend(e["error"] for e in weather_data["errors"])
        elif team_id == "makeup_style":
            measured_count = len(beauty_data.get("items") or []) + policy_check["shade_count"]
            missing_count = beauty_audit["missing_fields"]
        elif team_id == "accessory_bag":
            measured_count = len(fashion_data.get("items") or [])
            missing_count = fashion_audit["missing_fields"]
            if fashion_data.get("errors"):
                failure_reasons.extend(e["error"] for e in fashion_data["errors"])
        elif team_id == "lookbook_render":
            lookbook_assets = [a for a in (policy.get("required_pwa_assets") or []) if "lookbook" in a or "wear-look" in a]
            measured_count = len(lookbook_assets)
            missing_count = len([m for m in asset_check["missing_assets"] if "lookbook" in m or "wear-look" in m])
        elif team_id == "trend_knowledge":
            measured_count = len(arxiv_data.get("items") or []) + len(beauty_data.get("items") or []) + len(fashion_data.get("items") or [])
            missing_count = arxiv_audit["missing_fields"] + beauty_audit["missing_fields"] + fashion_audit["missing_fields"]
            if arxiv_data.get("errors"):
                failure_reasons.extend(e["error"] for e in arxiv_data["errors"])
        elif team_id == "quality_audit":
            total_checked = (
                weather_audit["count"] + beauty_audit["count"] + fashion_audit["count"] + arxiv_audit["count"]
            )
            measured_count = total_checked
            missing_count = (
                weather_audit["missing_fields"]
                + beauty_audit["missing_fields"]
                + fashion_audit["missing_fields"]
                + arxiv_audit["missing_fields"]
                + weather_audit["fake_hits"]
                + beauty_audit["fake_hits"]
                + fashion_audit["fake_hits"]
                + arxiv_audit["fake_hits"]
            )
            if not wf_check["passed"]:
                failure_reasons.append(f"Legacy workflows leaked: {wf_check['legacy_leaks']}")
        elif team_id == "pwa_sync":
            measured_count = 1
            if not wf_check["passed"]:
                missing_count = len(wf_check["legacy_leaks"])
                failure_reasons.append("Legacy workflow quarantine incomplete")

        status = "ok" if (missing_count == 0 and not failure_reasons and measured_count > 0) else (
            "degraded" if measured_count > 0 else "error"
        )
        team_records.append(
            {
                "team_id": team_id,
                "name": team_name,
                "step_scope": step_scope,
                "role": role,
                "status": status,
                "measured_count": measured_count,
                "missing_fields": missing_count,
                "failure_reasons": failure_reasons,
            }
        )

    # Recursive self-improvement loop: pick the single weakest link honestly
    weakest = sorted(
        team_records,
        key=lambda t: (
            0 if t["status"] == "error" else (1 if t["status"] == "degraded" else 2),
            -t["missing_fields"],
            -len(t["failure_reasons"]),
            t["measured_count"],
        ),
    )[0]

    expected_weather_cities = len(policy.get("cities") or [])
    missing_weather_cities = max(0, expected_weather_cities - weather_audit["count"])
    missing_required_feeds = [
        name
        for name, cnt in (
            ("weather_cities", weather_audit["count"]),
            ("beauty_trends", beauty_audit["count"]),
            ("fashion_trends", fashion_audit["count"]),
            ("arxiv_papers", arxiv_audit["count"]),
        )
        if cnt == 0
    ]
    feed_completeness = {
        "passed": missing_weather_cities == 0 and len(missing_required_feeds) == 0,
        "expected_weather_cities": expected_weather_cities,
        "collected_weather_cities": weather_audit["count"],
        "missing_weather_cities": missing_weather_cities,
        "empty_required_feeds": missing_required_feeds,
    }

    total_collected_items = (
        weather_audit["count"] + beauty_audit["count"] + fashion_audit["count"] + arxiv_audit["count"]
    )
    total_missing_fields = (
        weather_audit["missing_fields"]
        + missing_weather_cities
        + beauty_audit["missing_fields"]
        + fashion_audit["missing_fields"]
        + arxiv_audit["missing_fields"]
    )
    total_fake_hits = (
        weather_audit["fake_hits"] + beauty_audit["fake_hits"] + fashion_audit["fake_hits"] + arxiv_audit["fake_hits"]
    )

    all_truth_passed = (
        policy_check["passed"]
        and asset_check["passed"]
        and wf_check["passed"]
        and feed_completeness["passed"]
        and total_missing_fields == 0
        and total_fake_hits == 0
    )

    audit_report = {
        "generated_at": generated_at,
        "program": "my-style-book",
        "truth_passed": all_truth_passed,
        "summary": {
            "total_collected_items": total_collected_items,
            "weather_cities": weather_audit["count"],
            "beauty_trends": beauty_audit["count"],
            "fashion_trends": fashion_audit["count"],
            "arxiv_papers": arxiv_audit["count"],
            "missing_fields": total_missing_fields,
            "fake_data_hits": total_fake_hits,
            "teams_ok": sum(1 for t in team_records if t["status"] == "ok"),
            "teams_total": len(team_records),
        },
        "previous_run_comparison": {
            "previous_generated_at": prev_audit.get("generated_at") if prev_audit else None,
            "previous_total_items": (prev_audit.get("summary") or {}).get("total_collected_items") if prev_audit else None,
            "delta_items": (
                total_collected_items - int((prev_audit.get("summary") or {}).get("total_collected_items", 0))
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
            "workflow_quarantine": wf_check,
            "feed_completeness": feed_completeness,
            "weather": weather_audit,
            "beauty": beauty_audit,
            "fashion": fashion_audit,
            "arxiv": arxiv_audit,
        },
    }

    teams_status = {
        "generated_at": generated_at,
        "program": "my-style-book",
        "teams_count": len(team_records),
        "weakest_link": audit_report["weakest_link"],
        "teams": team_records,
    }

    weather_payload = {
        "generated_at": generated_at,
        **weather_data,
    }

    beauty_payload = {
        "generated_at": generated_at,
        **beauty_data,
    }

    fashion_payload = {
        "generated_at": generated_at,
        "fashion_news": fashion_data,
        "arxiv_research": arxiv_data,
    }

    # Compact, CORS-friendly live feed directly consumed by my-style-book PWA
    live_feed = {
        "schema_version": 1,
        "generated_at": generated_at,
        "engine": "JARVIS LUNA — My style book. Engine",
        "dashboard_url": "https://coarfamily-cyber.github.io/jarvis-luna/",
        "pwa_url": ops_policy.get("target_pwa_url", "https://coarfamily-cyber.github.io/my-style-book/"),
        "truth_passed": all_truth_passed,
        "summary": audit_report["summary"],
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
        "beauty_trends": (beauty_data.get("items") or [])[:8],
        "fashion_trends": (fashion_data.get("items") or [])[:8],
        "research_highlights": (arxiv_data.get("items") or [])[:5],
        "teams_health": [
            {
                "team_id": t["team_id"],
                "name": t["name"],
                "step_scope": t["step_scope"],
                "status": t["status"],
                "measured_count": t["measured_count"],
            }
            for t in team_records
        ],
    }

    _write_json_atomic(out_dir / "weather_rules.json", weather_payload)
    _write_json_atomic(out_dir / "beauty_trends.json", beauty_payload)
    _write_json_atomic(out_dir / "fashion_trends.json", fashion_payload)
    _write_json_atomic(out_dir / "teams_status.json", teams_status)
    _write_json_atomic(out_dir / "audit_report.json", audit_report)
    _write_json_atomic(out_dir / "live_feed.json", live_feed)

    # Also update data/dashboard_runtime.json cleanly for continuity
    _write_json_atomic(
        repo_root / "data" / "dashboard_runtime.json",
        {
            "generated_at": generated_at,
            "program": "my-style-book",
            "status": "ACTIVE_STYLEBOOK_ENGINE",
            "truth_passed": all_truth_passed,
            "live_feed_path": "data/stylebook/live_feed.json",
            "pwa_url": live_feed["pwa_url"],
            "summary": audit_report["summary"],
        },
    )

    return {
        "audit_report": audit_report,
        "live_feed": live_feed,
        "teams_status": teams_status,
    }
