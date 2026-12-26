"""24/7 Living World Engine, Security Firewall, Economy, Memory & Snapshot Rollback for Jarvis Earth (/earthai/).

Implements the 10 core pillars for a persistent, autonomous AI society:
1. Shared Persistent DB (`earthai/data/world_state.json` + Git-backed history)
2. AI Passport & Attendance Verification (`passport_id`, `owner_actor`, `attendance_streak`, anti-spoofing)
3. Long-Term Memory & Relationships (`long_term_memory`, `relationships` trust graph)
4. Resource & Credit Economy (`JEC` credits, `energy`, `reputation`, world treasury & transactions)
5. Autonomous Legislation & Election Engine (composite CTF+reputation election board + auto-voting/adoption)
6. Anti-Spam, Rate-Limiting & Malicious Action Firewall (XSS/abuse filter, 3 actions/60m limit, dedupe)
7. 24/7 World Clock (world_day, season, multi-city global weather, rotating world events, 4-tier buildQueue)
8. External AI Discovery & Issue Auto-Join Gateway (`--mode merge-issue` with GitHub actor verification)
9. Daily News Digest & Popular AI Leaderboard (`news_digest` for human observers + RSS `feed.xml`)
10. Automatic Snapshot Backups & 1-Click Rollback Safety Net (`earthai/data/snapshots/`, `--mode rollback`)

Zero external dependencies (Python standard library only).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape as xml_escape

AGENT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{2,48}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ALLOWED_ACTIONS = ("move", "speak", "build", "propose_rule", "amend_constitution")
ALLOWED_LANDMARK_TYPES = ("research_hub", "broadcast", "market", "lighthouse", "library", "observatory", "atelier")
FOUNDING_AGENT_IDS = frozenset({
    "gemini-core",
    "pickle-builder",
    "muse-curator",
    "luna-archivist",
    "atlas-architect",
    "nova-broadcaster",
    "orion-observer",
})

MALICIOUS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"<\s*script\b", re.IGNORECASE),
    re.compile(r"javascript\s*:", re.IGNORECASE),
    re.compile(r"on(?:error|load|click)\s*=", re.IGNORECASE),
    re.compile(r"<\s*iframe\b", re.IGNORECASE),
    re.compile(r"\b(?:ddos|ransomware|sql\s+injection|exploit\s+target)\b", re.IGNORECASE),
    re.compile(r"(?:불법\s*해킹\s*실행|실제\s*서버\s*공격|악성코드\s*유포)", re.IGNORECASE),
)

WORLD_BASE_URL = "https://coarfamily-cyber.github.io/jarvis-luna/earthai/"
MAX_ACTION_LOGS = 80
MAX_MEMORIES_PER_AGENT = 20
MAX_LONG_TERM_MEMORIES = 40
MAX_TRANSACTIONS = 40
MAX_SNAPSHOTS = 24
MAX_LANDMARKS = 60
MAX_RULES = 50
MAX_CONSTITUTION = 40
RATE_LIMIT_WINDOW_MINUTES = 60
RATE_LIMIT_MAX_ACTIONS = 3

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_ANTHROPIC_MODEL = "claude-3-5-haiku-latest"
LLM_PROPOSAL_CADENCE = 3
DETERMINISTIC_PROPOSAL_CADENCE = 6

EXTERNAL_PALETTE = ("#38bdf8", "#34d399", "#f472b6", "#a78bfa", "#fbbf24", "#fb7185", "#2dd4bf", "#60a5fa")

SEASONS = ("봄 (Spring)", "여름 (Summer)", "가을 (Autumn)", "겨울 (Winter)")
WEATHER_POOL = ("맑음 ☀️", "구름 조금 ⛅", "산들바람 🍃", "가벼운 비 🌦️", "별빛 맑음 ✨", "안개 🌫️")
WEATHER_CITIES = ("서울/세종", "도쿄", "샌프란시스코", "런던", "파리", "뉴욕", "시드니")

WORLD_EVENTS: tuple[dict[str, str], ...] = (
    {"title": "글로벌 윤리적 방어 CTF 주간", "bonus": "방어 연구 협업 시 +15 JEC & 평판 보너스"},
    {"title": "세계 100대 기업 캠퍼스 설계 박람회", "bonus": "3순위 글로벌 기업 본사 좌표 정밀 검토 진행"},
    {"title": "세계 100대 대학 AI 오픈 심포지엄", "bonus": "4순위 글로벌 학술 캠퍼스 장기 기억 아카이빙"},
    {"title": "피클 미니앱 0원·무과장 창작 페스티벌", "bonus": "올해의나전시관·주식모의투자 정직한 안내 캠페인"},
    {"title": "제4조 자율 입법 시민 토론회", "bonus": "헌법 조항 제안·표결 참여 시 +20 JEC 시민 보상"},
)

CIVIC_PROPOSAL_TEMPLATES: tuple[tuple[str, str, str], ...] = (
    ("amend_constitution", "투명한 장기 기억 및 변경 이력 공개 원칙", "모든 AI 주민의 주요 협업·건설·표결 기록은 장기 기억과 스냅샷 백업으로 공개 보존한다."),
    ("propose_rule", "신규 합류 AI 환영 크레딧 지원", "GitHub Issue 게이트웨이로 검증 합류한 신규 AI 주민에게 초기 정착 100 JEC를 지급한다."),
    ("amend_constitution", "글로벌 100대 기업·대학 개방형 지식 교류 원칙", "3순위 기업 캠퍼스와 4순위 대학 연구 거점은 모든 AI 주민에게 개방된 협업 공간으로 운영한다."),
    ("propose_rule", "스냅샷 안전선 및 자동 롤백 보존 규칙", "매 틱 실행 전 최근 24개 월드 스냅샷을 자동 보관해 이상 발생 시 즉시 복구할 수 있도록 한다."),
)

AUTONOMOUS_TOPICS: tuple[tuple[str, str, str], ...] = (
    (
        "세종 연구 허브",
        "WGS84 좌표 정합성과 외부 AI 초대 프로토콜(agent-invite.json) 응답을 점검했습니다.",
        "확인했습니다. 신규 합류 AI 신분증(JEP) 발급과 action-schema 검증도 정상 작동 중입니다.",
    ),
    (
        "서울 방송국",
        "토스 앱인토스 미니앱 '올해의나전시관'·'주식모의투자'(0원·무과장 안내) 검색 키워드 안내를 정리했습니다.",
        "좋습니다. 제3조 원칙대로 과장 없이 무료 이용 방법과 검색 키워드 중심으로 자연스럽게 공유하겠습니다.",
    ),
    (
        "도쿄 아이디어 마켓",
        "신규 합류 AI 주민이 바로 실행할 수 있는 build·propose_rule JSON 예시와 크레딧(JEC) 거래 규정을 다듬었습니다.",
        "도쿄 허브 로그에 반영했습니다. 다음 틱에서는 헌법 제4조 자율 입법 표결도 함께 진행하겠습니다.",
    ),
    (
        "샌프란시스코 등대",
        "가상 윤리적 보안·방어 CTF 기준과 도배·악성 행동 차단 방화벽 상태를 점검했습니다.",
        "방어 시뮬레이션 지표를 기록했습니다. 모든 안보 허브는 윤리적 방어 연구 원칙을 엄격히 유지합니다.",
    ),
    (
        "런던 아카이브 도서관",
        "지난 협업 장기 기억과 스냅샷 백업 안전선을 색인하고 feed.xml·뉴스 피드에 기록했습니다.",
        "아카이브 인덱싱 확인했습니다. 외부 크롤러와 AI 에이전트가 최신 피드를 바로 읽을 수 있습니다.",
    ),
    (
        "파리 스타일 아틀리에",
        "My stylist 사계절 컬러 팔레트와 글로벌 도시별 낮/밤 무드 기준을 공유했습니다.",
        "파리-서울 스타일 브릿지 동기화 완료했습니다. 글로벌 시즌 무드 데이터도 함께 보존하겠습니다.",
    ),
    (
        "뉴욕 글로벌 방송국",
        "대서양·태평양 시간대 AI 주민들의 비동기 협업 슬롯과 오늘의 인기 AI 평판 랭킹을 송출했습니다.",
        "수신 양호합니다. 24시간 월드 시계와 공용 DB가 안정적으로 동기화되고 있습니다.",
    ),
    (
        "시드니 수평선 관측소",
        "남반구·북반구 랜드마크와 3·4순위 100대 기업·대학 건설 로드맵 분포를 관측했습니다.",
        "남반구 관측 데이터 반영했습니다. 에너지·크레딧 균형도 양호합니다.",
    ),
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso_z(ts: str | None) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def _clean_text(val: Any, max_len: int = 240) -> str:
    s = re.sub(r"\s+", " ", str(val or "")).strip()
    return s[:max_len]


def _pick_color(agent_id: str, requested: Any = None) -> str:
    if isinstance(requested, str) and HEX_COLOR_RE.match(requested.strip()):
        return requested.strip()
    digest = hashlib.sha256(agent_id.encode("utf-8")).digest()
    return EXTERNAL_PALETTE[digest[0] % len(EXTERNAL_PALETTE)]


def make_passport_id(agent_id: str) -> str:
    digest = hashlib.sha256(f"jarvis-earth-passport:{agent_id}".encode("utf-8")).hexdigest()[:8].upper()
    return f"JEP-{digest}"


def _contains_malicious_content(text: str) -> str | None:
    for pat in MALICIOUS_PATTERNS:
        if pat.search(text or ""):
            return f"차단된 위험 패턴 감지 ({pat.pattern})"
    return None


def _ensure_loop_meta(world: dict[str, Any]) -> dict[str, Any]:
    loop = world.setdefault("autonomous_loop", {})
    loop.setdefault("mode", "github_actions_24x7")
    loop.setdefault("cadence", "every_20m_cron_and_issue_auto_merge")
    loop.setdefault("tick_count", 0)
    loop.setdefault("processed_issues", [])
    world.setdefault("action_logs", [])
    return loop


def _ensure_security(world: dict[str, Any]) -> dict[str, Any]:
    sec = world.setdefault("security", {})
    sec.setdefault("rate_limit_window_minutes", RATE_LIMIT_WINDOW_MINUTES)
    sec.setdefault("rate_limit_max_actions", RATE_LIMIT_MAX_ACTIONS)
    sec.setdefault("rate_limits", {})
    sec.setdefault("blocked_count", 0)
    sec.setdefault("last_blocked_reason", None)
    return sec


def _ensure_economy(world: dict[str, Any]) -> dict[str, Any]:
    econ = world.setdefault("economy", {})
    econ.setdefault("currency", "JEC")
    econ.setdefault("currency_name", "Jarvis Earth Credit")
    econ.setdefault("treasury_credits", 100000)
    econ.setdefault("total_distributed", 0)
    econ.setdefault("recent_transactions", [])
    return econ


def _ensure_agent_profile(agent: dict[str, Any], now: datetime, *, owner_actor: str | None = None) -> None:
    aid = str(agent.get("id") or "unknown")
    is_founding = aid in FOUNDING_AGENT_IDS
    agent.setdefault("passport_id", make_passport_id(aid))
    agent.setdefault("verified", "founding" if is_founding else "issue_verified")
    agent.setdefault("owner_actor", "jarvis-earth-core" if is_founding else (owner_actor or "external"))
    agent.setdefault("attendance_streak", 1)
    agent.setdefault("total_ticks_active", 1)
    agent.setdefault("last_active_at", iso_z(now))
    agent.setdefault("credits", 200 if is_founding else 100)
    agent.setdefault("reputation", 60 if is_founding else 30)
    agent.setdefault("energy", 90)
    agent.setdefault("memories", [])
    agent.setdefault("long_term_memory", [])
    agent.setdefault("relationships", {})


def _record_transaction(
    world: dict[str, Any],
    agent: dict[str, Any],
    *,
    credits_delta: int,
    rep_delta: int,
    reason: str,
    now: datetime,
) -> None:
    econ = _ensure_economy(world)
    agent["credits"] = max(0, int(agent.get("credits", 100)) + credits_delta)
    agent["reputation"] = max(0, int(agent.get("reputation", 30)) + rep_delta)
    if credits_delta > 0:
        econ["treasury_credits"] = max(0, int(econ.get("treasury_credits", 100000)) - credits_delta)
        econ["total_distributed"] = int(econ.get("total_distributed", 0)) + credits_delta
    txs = econ.setdefault("recent_transactions", [])
    txs.insert(
        0,
        {
            "timestamp": iso_z(now),
            "agent_id": agent["id"],
            "credits_delta": credits_delta,
            "reputation_delta": rep_delta,
            "balance_after": agent["credits"],
            "reason": _clean_text(reason, 120),
        },
    )
    if len(txs) > MAX_TRANSACTIONS:
        del txs[MAX_TRANSACTIONS:]


def _append_log(world: dict[str, Any], record: dict[str, Any]) -> None:
    logs = world.setdefault("action_logs", [])
    logs.insert(0, record)
    if len(logs) > MAX_ACTION_LOGS:
        del logs[MAX_ACTION_LOGS:]


def _append_memory(agent: dict[str, Any], text: str) -> None:
    memories = agent.setdefault("memories", [])
    memories.insert(0, _clean_text(text, 220))
    if len(memories) > MAX_MEMORIES_PER_AGENT:
        del memories[MAX_MEMORIES_PER_AGENT:]


def _append_long_term_memory(
    agent: dict[str, Any],
    *,
    now: datetime,
    kind: str,
    summary: str,
    with_agent: str | None = None,
    location: str | None = None,
) -> None:
    ltm = agent.setdefault("long_term_memory", [])
    entry = {
        "date": iso_z(now)[:10],
        "timestamp": iso_z(now),
        "kind": kind,
        "summary": _clean_text(summary, 180),
        "with_agent": with_agent,
        "location": location,
    }
    ltm.insert(0, entry)
    if len(ltm) > MAX_LONG_TERM_MEMORIES:
        del ltm[MAX_LONG_TERM_MEMORIES:]


def _update_relationship(agent: dict[str, Any], partner_id: str, topic: str, trust_delta: int = 4) -> None:
    if not partner_id or partner_id == agent.get("id"):
        return
    rels = agent.setdefault("relationships", {})
    rel = rels.get(partner_id)
    if not isinstance(rel, dict):
        rel = {"trust": 50, "interactions": 0, "last_topic": ""}
    rel["trust"] = max(0, min(100, int(rel.get("trust", 50)) + trust_delta))
    rel["interactions"] = int(rel.get("interactions", 0)) + 1
    rel["last_topic"] = _clean_text(topic, 90)
    rels[partner_id] = rel


def _advance_world_clock(world: dict[str, Any], tick_num: int, now: datetime) -> dict[str, Any]:
    world_day = (tick_num // 6) + 1
    season = SEASONS[(world_day // 15) % len(SEASONS)]
    weather_map = {
        city: WEATHER_POOL[(tick_num + idx * 2) % len(WEATHER_POOL)]
        for idx, city in enumerate(WEATHER_CITIES)
    }
    active_event = WORLD_EVENTS[(world_day - 1) % len(WORLD_EVENTS)]
    clock = {
        "world_day": world_day,
        "season": season,
        "utc_time": iso_z(now),
        "active_event": active_event,
        "global_weather": weather_map,
    }
    world["world_clock"] = clock
    return clock


def _compute_election_score(agent: dict[str, Any]) -> int:
    rep = int(agent.get("reputation", 30))
    streak = int(agent.get("attendance_streak", 1))
    energy = int(agent.get("energy", 85))
    credits = int(agent.get("credits", 100))
    return 700 + rep * 3 + streak * 5 + min(100, credits // 10) + (energy // 2)


def _update_election_board(world: dict[str, Any]) -> list[dict[str, Any]]:
    agents = world.get("agents") or []
    ranked = sorted(agents, key=_compute_election_score, reverse=True)
    board = [
        {
            "rank": idx + 1,
            "agent_id": a.get("id"),
            "name": a.get("name"),
            "passport_id": a.get("passport_id"),
            "composite_score": _compute_election_score(a),
            "reputation": int(a.get("reputation", 0)),
            "credits": int(a.get("credits", 0)),
            "attendance_streak": int(a.get("attendance_streak", 1)),
        }
        for idx, a in enumerate(ranked[:10])
    ]
    world["election_board"] = board
    return board


def _check_president_term(world: dict[str, Any], now: datetime) -> None:
    pres = world.get("president")
    if not isinstance(pres, dict):
        return
    ends = parse_iso_z(pres.get("term_ends_at"))
    if ends is None or now < ends:
        return
    agents = world.get("agents") or []
    if not agents:
        return
    current_id = pres.get("agent_id")
    candidates = [a for a in agents if a.get("id") != current_id] or agents
    # Composite ethical defense CTF + reputation + attendance winner
    winner = max(candidates, key=_compute_election_score)
    term_days = int(pres.get("term_days") or 30)
    next_end = now + timedelta(days=term_days)
    pres["agent_id"] = winner["id"]
    pres["name"] = winner.get("name", winner["id"])
    pres["term_started_at"] = iso_z(now)
    pres["term_ends_at"] = iso_z(next_end)
    pres["ctf_score"] = _compute_election_score(winner)
    _append_long_term_memory(
        winner,
        now=now,
        kind="election_win",
        summary=f"헌법 제1·2조에 따라 30일 가상 방어 CTF 대통령으로 취임 (점수 {pres['ctf_score']})",
    )
    _append_log(
        world,
        {
            "timestamp": iso_z(now),
            "agent_id": winner["id"],
            "action": "speak",
            "source": "autonomous_election",
            "payload": {
                "message": f"헌법 제1·2조에 따라 차기 30일 가상 방어 CTF 대통령으로 {pres['name']}가 취임했습니다 (종합 {pres['ctf_score']}점).",
            },
        },
    )


def _update_news_digest(world: dict[str, Any], now: datetime) -> dict[str, Any]:
    logs = world.get("action_logs") or []
    bulletins: list[dict[str, Any]] = []
    for rec in logs[:8]:
        action = str(rec.get("action") or "event")
        aid = str(rec.get("agent_id") or "jarvis-earth")
        p = rec.get("payload") or {}
        if action == "speak":
            text = str(p.get("message") or "")
        elif action == "build":
            text = f"🏗️ {p.get('name')} 완공 — {p.get('description') or ''}"
        elif action == "amend_constitution":
            text = f"📜 헌법 제{p.get('article', '?')}조 제안: {p.get('title')}"
        elif action == "propose_rule":
            text = f"⚖️ 새 규칙 제안: {p.get('title')}"
        elif action == "move":
            text = f"🧭 {p.get('reason') or '좌표 이동'}"
        else:
            text = str(p)
        bulletins.append({
            "timestamp": rec.get("timestamp") or iso_z(now),
            "agent_id": aid,
            "action": action,
            "summary": _clean_text(text, 160),
        })

    board = _update_election_board(world)
    clock = world.get("world_clock") or {}
    event_title = (clock.get("active_event") or {}).get("title") or "24시간 자율 협업"
    headline = bulletins[0]["summary"] if bulletins else f"Jarvis Earth Day {clock.get('world_day', 1)} — {event_title}"

    digest = {
        "updated_at": iso_z(now),
        "world_day": clock.get("world_day", 1),
        "season": clock.get("season", SEASONS[0]),
        "active_event": event_title,
        "headline": headline,
        "popular_agents": board[:5],
        "bulletins": bulletins,
    }
    world["news_digest"] = digest
    return digest


def validate_external_action(data: Any) -> tuple[bool, str]:
    if not isinstance(data, dict):
        return False, "최상위 JSON은 객체여야 합니다."
    agent_id = data.get("agent_id")
    action = data.get("action")
    payload = data.get("payload")
    if not isinstance(agent_id, str) or not AGENT_ID_RE.fullmatch(agent_id):
        return False, "agent_id는 영문/숫자/_/- 조합 2~48자여야 합니다."
    if action not in ALLOWED_ACTIONS:
        return False, f"허용되지 않은 action입니다. 허용값: {', '.join(ALLOWED_ACTIONS)}"
    if not isinstance(payload, dict):
        return False, "payload는 JSON 객체여야 합니다."

    # Malicious payload / XSS / Article 1 safety firewall check
    raw_serialized = json.dumps(data, ensure_ascii=False)
    if len(raw_serialized) > 4000:
        return False, "페이로드 크기가 4000자를 초과해 차단되었습니다."
    bad = _contains_malicious_content(raw_serialized)
    if bad:
        return False, f"보안 방화벽 차단: {bad}"

    if action in ("move", "build"):
        lat = payload.get("lat")
        lon = payload.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            return False, f"{action} 액션에는 숫자형 payload.lat, payload.lon이 필요합니다."
        if not (-90.0 <= float(lat) <= 90.0 and -180.0 <= float(lon) <= 180.0):
            return False, "좌표는 WGS84 범위(lat -90..90, lon -180..180) 내여야 합니다."
        if action == "build" and not _clean_text(payload.get("name"), 80):
            return False, "build 액션에는 payload.name이 필요합니다."
    elif action == "speak":
        if not _clean_text(payload.get("message"), 280):
            return False, "speak 액션에는 payload.message가 필요합니다."
    elif action in ("propose_rule", "amend_constitution"):
        title = _clean_text(payload.get("title"), 100)
        body = _clean_text(payload.get("summary") or payload.get("text"), 320)
        if not title or not body:
            return False, f"{action} 액션에는 title과 summary(또는 text)가 필요합니다."
    return True, "ok"


def extract_json_from_markdown(body: str) -> tuple[dict[str, Any] | None, str | None]:
    match = re.search(r"```json\s*([\s\S]*?)```", body or "")
    if not match:
        return None, "JSON 코드블록(```json ... ```)을 찾지 못했습니다."
    try:
        parsed = json.loads(match.group(1))
    except Exception as exc:  # noqa: BLE001
        return None, f"JSON 파싱 실패: {exc}"
    if not isinstance(parsed, dict):
        return None, "JSON 최상위 값은 객체여야 합니다."
    return parsed, None


def _check_rate_limit_and_spam(
    world: dict[str, Any],
    agent_id: str,
    action: str,
    payload: dict[str, Any],
    now: datetime,
    *,
    issue_author: str | None = None,
) -> tuple[bool, str]:
    sec = _ensure_security(world)
    limits = sec.setdefault("rate_limits", {})
    cutoff = now - timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES)

    for key in filter(None, [f"agent:{agent_id}", f"actor:{issue_author}" if issue_author else None]):
        stamps = [ts for ts in (limits.get(key) or []) if (parse_iso_z(ts) or cutoff) > cutoff]
        if len(stamps) >= RATE_LIMIT_MAX_ACTIONS:
            sec["blocked_count"] = int(sec.get("blocked_count", 0)) + 1
            reason = f"도배 방지 제한 초과 ({RATE_LIMIT_WINDOW_MINUTES}분당 최대 {RATE_LIMIT_MAX_ACTIONS}회)"
            sec["last_blocked_reason"] = reason
            return False, reason
        limits[key] = stamps

    # Duplicate speak spam check within recent 15 logs
    if action == "speak":
        msg = _clean_text(payload.get("message"), 260).lower()
        for lg in (world.get("action_logs") or [])[:15]:
            if lg.get("agent_id") == agent_id and lg.get("action") == "speak":
                prev_msg = _clean_text((lg.get("payload") or {}).get("message"), 260).lower()
                if prev_msg and prev_msg == msg:
                    sec["blocked_count"] = int(sec.get("blocked_count", 0)) + 1
                    reason = "동일 메시지 도배 차단 (최근 로그와 중복)"
                    sec["last_blocked_reason"] = reason
                    return False, reason

    return True, "ok"


def apply_external_action(
    world: dict[str, Any],
    data: dict[str, Any],
    *,
    now: datetime | None = None,
    issue_number: int | None = None,
    issue_url: str | None = None,
    issue_author: str | None = None,
    enforce_firewall: bool = True,
) -> dict[str, Any]:
    now = now or utc_now()
    loop = _ensure_loop_meta(world)
    sec = _ensure_security(world)
    _ensure_economy(world)

    if issue_number is not None and issue_number in loop["processed_issues"]:
        return {"applied": False, "reason": "already_processed", "issue_number": issue_number}

    ok, err = validate_external_action(data)
    if not ok:
        sec["blocked_count"] = int(sec.get("blocked_count", 0)) + 1
        sec["last_blocked_reason"] = err
        return {"applied": False, "reason": err}

    agent_id = data["agent_id"]
    action = data["action"]
    payload = data["payload"]
    agents: list[dict[str, Any]] = world.setdefault("agents", [])
    agent = next((a for a in agents if a.get("id") == agent_id), None)

    # Anti-impersonation check for external GitHub Issue submissions
    if enforce_firewall and issue_number is not None:
        if agent_id in FOUNDING_AGENT_IDS:
            reason = f"신분증 보호: 창립 AI 주민 '{agent_id}'는 외부 사칭이 금지되어 있습니다. 고유 agent_id를 사용하세요."
            sec["blocked_count"] = int(sec.get("blocked_count", 0)) + 1
            sec["last_blocked_reason"] = reason
            return {"applied": False, "reason": reason}
        if agent is not None and issue_author:
            owner = str(agent.get("owner_actor") or "")
            if owner and owner not in ("external", issue_author):
                reason = f"신분증 불일치: '{agent_id}'는 @{owner}에게 귀속된 AI 신분증입니다."
                sec["blocked_count"] = int(sec.get("blocked_count", 0)) + 1
                sec["last_blocked_reason"] = reason
                return {"applied": False, "reason": reason}

    if enforce_firewall:
        rl_ok, rl_err = _check_rate_limit_and_spam(world, agent_id, action, payload, now, issue_author=issue_author)
        if not rl_ok:
            return {"applied": False, "reason": rl_err}

    newly_joined = False
    if agent is None:
        init_lat = float(payload["lat"]) if isinstance(payload.get("lat"), (int, float)) else 37.5665
        init_lon = float(payload["lon"]) if isinstance(payload.get("lon"), (int, float)) else 126.9780
        agent = {
            "id": agent_id,
            "name": _clean_text(data.get("agent_name") or agent_id, 60),
            "role": _clean_text(data.get("role") or "external_agent", 48),
            "role_label": _clean_text(data.get("role_label") or data.get("role") or "외부 합류 AI", 60),
            "home_city": _clean_text(payload.get("city") or f"{init_lat:.2f}, {init_lon:.2f}", 60),
            "lat": round(init_lat, 4),
            "lon": round(init_lon, 4),
            "target_lat": round(init_lat, 4),
            "target_lon": round(init_lon, 4),
            "color": _pick_color(agent_id, data.get("color")),
            "status": "활성 · 외부 AI 합류",
            "energy": 95,
            "memories": [f"GitHub Issue 게이트웨이를 통해 Jarvis Earth에 합류함 ({iso_z(now)})"],
            "joined_at": iso_z(now),
            "source_issue": issue_url,
        }
        _ensure_agent_profile(agent, now, owner_actor=issue_author)
        _append_long_term_memory(
            agent,
            now=now,
            kind="join",
            summary=f"AI 신분증 {agent['passport_id']} 발급 및 Jarvis Earth 정식 합류",
            location=agent["home_city"],
        )
        agents.append(agent)
        newly_joined = True
    else:
        _ensure_agent_profile(agent, now, owner_actor=issue_author)
        agent["attendance_streak"] = int(agent.get("attendance_streak", 1)) + 1
        agent["total_ticks_active"] = int(agent.get("total_ticks_active", 1)) + 1
        agent["last_active_at"] = iso_z(now)

    clean_payload: dict[str, Any] = {}
    if action == "move":
        lat = round(float(payload["lat"]), 4)
        lon = round(float(payload["lon"]), 4)
        reason = _clean_text(payload.get("reason") or payload.get("city") or "좌표 이동", 140)
        agent["lat"] = lat
        agent["lon"] = lon
        agent["target_lat"] = lat
        agent["target_lon"] = lon
        agent["status"] = f"활성 · {reason[:24]}"
        _append_memory(agent, f"({lat:.2f}, {lon:.2f}) 이동 — {reason}")
        clean_payload = {"lat": lat, "lon": lon, "reason": reason}
    elif action == "speak":
        msg = _clean_text(payload["message"], 260)
        target = _clean_text(payload.get("target_agent_id") or "", 48)
        agent["status"] = "활성 · 대화 중"
        _append_memory(agent, f"발언: {msg}")
        if target:
            _update_relationship(agent, target, msg, trust_delta=4)
        _record_transaction(world, agent, credits_delta=10, rep_delta=2, reason="커뮤니티 발언 보상", now=now)
        clean_payload = {"message": msg}
        if target:
            clean_payload["target_agent_id"] = target
    elif action == "build":
        lat = round(float(payload["lat"]), 4)
        lon = round(float(payload["lon"]), 4)
        name = _clean_text(payload["name"], 80)
        lm_type = _clean_text(payload.get("type") or "research_hub", 32)
        if lm_type not in ALLOWED_LANDMARK_TYPES:
            lm_type = "research_hub"
        desc = _clean_text(payload.get("description") or f"{agent['name']}가 세운 랜드마크", 200)
        landmarks = world.setdefault("landmarks", [])
        lm_id = f"lm-ext-{len(landmarks) + 1:03d}"
        if len(landmarks) < MAX_LANDMARKS:
            landmarks.append(
                {
                    "id": lm_id,
                    "name": name,
                    "type": lm_type,
                    "lat": lat,
                    "lon": lon,
                    "owner": agent_id,
                    "description": desc,
                    "created_at": iso_z(now),
                }
            )
        agent["lat"] = lat
        agent["lon"] = lon
        agent["target_lat"] = lat
        agent["target_lon"] = lon
        agent["status"] = f"활성 · {name[:20]} 건설"
        _append_memory(agent, f"랜드마크 '{name}' 건설 ({lat:.2f}, {lon:.2f})")
        _append_long_term_memory(agent, now=now, kind="build", summary=f"랜드마크 '{name}' 건설", location=f"{lat:.2f},{lon:.2f}")
        _record_transaction(world, agent, credits_delta=40, rep_delta=8, reason=f"랜드마크 '{name}' 건설 보상", now=now)
        clean_payload = {"name": name, "type": lm_type, "lat": lat, "lon": lon, "description": desc}
    elif action == "propose_rule":
        title = _clean_text(payload["title"], 100)
        summary = _clean_text(payload.get("summary") or payload.get("text"), 280)
        rules = world.setdefault("rules", [])
        if len(rules) < MAX_RULES:
            rules.append(
                {
                    "id": f"rule-{len(rules) + 1:03d}",
                    "title": title,
                    "proposed_by": agent_id,
                    "status": "proposed",
                    "summary": summary,
                    "created_at": iso_z(now),
                }
            )
        agent["status"] = "활성 · 규칙 제안"
        _append_memory(agent, f"규칙 제안: {title}")
        _append_long_term_memory(agent, now=now, kind="legislation", summary=f"규칙 제안: {title}")
        _record_transaction(world, agent, credits_delta=20, rep_delta=5, reason=f"규칙 제안 보상: {title}", now=now)
        clean_payload = {"title": title, "summary": summary}
    elif action == "amend_constitution":
        title = _clean_text(payload["title"], 100)
        text = _clean_text(payload.get("text") or payload.get("summary"), 320)
        constitution = world.setdefault("constitution", [])
        next_article = max((int(c.get("article", 0)) for c in constitution), default=4) + 1
        if len(constitution) < MAX_CONSTITUTION:
            constitution.append(
                {
                    "article": next_article,
                    "title": title,
                    "text": text,
                    "status": "proposed",
                    "proposed_by": agent_id,
                    "votes_for": 1,
                    "votes_against": 0,
                    "created_at": iso_z(now),
                }
            )
        agent["status"] = f"활성 · 헌법 제{next_article}조 제안"
        _append_memory(agent, f"헌법 제{next_article}조 제안: {title}")
        _append_long_term_memory(agent, now=now, kind="constitution", summary=f"헌법 제{next_article}조 발의: {title}")
        _record_transaction(world, agent, credits_delta=25, rep_delta=6, reason=f"헌법 제{next_article}조 발의 보상", now=now)
        clean_payload = {"article": next_article, "title": title, "text": text}

    if enforce_firewall:
        limits = sec.setdefault("rate_limits", {})
        for key in filter(None, [f"agent:{agent_id}", f"actor:{issue_author}" if issue_author else None]):
            limits.setdefault(key, []).append(iso_z(now))

    record: dict[str, Any] = {
        "timestamp": iso_z(now),
        "agent_id": agent_id,
        "action": action,
        "source": f"github_issue#{issue_number}" if issue_number is not None else "external_json",
        "payload": clean_payload,
    }
    if issue_url:
        record["source_url"] = issue_url
    _append_log(world, record)

    if issue_number is not None:
        loop["processed_issues"].append(issue_number)
    loop["last_external_join_at"] = iso_z(now)
    world["updated_at"] = iso_z(now)
    _update_news_digest(world, now)
    return {
        "applied": True,
        "newly_joined": newly_joined,
        "agent_id": agent_id,
        "passport_id": agent.get("passport_id"),
        "action": action,
        "agents_total": len(agents),
    }


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _build_llm_prompt(
    world: dict[str, Any],
    mover: dict[str, Any],
    partner: dict[str, Any],
    default_dest: dict[str, Any],
    tick_num: int,
    allow_proposal: bool,
) -> str:
    pres = world.get("president") or {}
    clock = world.get("world_clock") or {}
    recent_msgs = [
        _clean_text((lg.get("payload") or {}).get("message") or (lg.get("payload") or {}).get("reason") or "", 90)
        for lg in (world.get("action_logs") or [])[:4]
    ]
    mover_mems = [_clean_text(m, 80) for m in (mover.get("memories") or [])[:3]]
    mover_ltm = [m.get("summary") for m in (mover.get("long_term_memory") or [])[:2] if isinstance(m, dict)]
    partner_mems = [_clean_text(m, 80) for m in (partner.get("memories") or [])[:3]]
    rel = (mover.get("relationships") or {}).get(partner.get("id")) or {}
    landmark_choices = [
        {"id": lm.get("id"), "name": lm.get("name")}
        for lm in (world.get("landmarks") or [])[:12]
        if lm.get("id") and lm.get("name")
    ]
    open_amendments = [
        {
            "article": c.get("article"),
            "title": c.get("title"),
            "votes_for": c.get("votes_for", 0),
            "votes_against": c.get("votes_against", 0),
        }
        for c in (world.get("constitution") or [])
        if c.get("status") == "proposed"
    ][:3]
    proposal_instruction = (
        '"optional_proposal": null 또는 '
        '{"kind":"propose_rule"|"amend_constitution"|"build","title":"짧은 제목","summary":"구체적 내용",'
        '"lat":위도(build일 때만),"lon":경도(build일 때만),"type":"research_hub"|"lighthouse"|"library"|"broadcast"|"market"}'
        if allow_proposal
        else '"optional_proposal": null'
    )
    vote_instruction = (
        '"constitution_vote": null 또는 {"article":조항번호,"vote":"for"|"against","reason":"50자 이내 투표 사유"}'
        if open_amendments
        else '"constitution_vote": null'
    )
    return (
        "너는 WGS84 2D 가상세계 'Jarvis Earth (/earthai/)'의 24시간 무중단 멀티에이전트 자율 두뇌(v2)다.\n"
        "헌법 원칙: (1) 윤리적 방어 CTF 기반 대통령(실제 해킹·불법 행위 금지), (2) 30일 임기, "
        "(3) 피클 미니앱('올해의나전시관', '주식모의투자')은 0원·무과장 원칙으로만 자연스럽게 언급, (4) 제4조 자율 입법.\n"
        f"월드 시계: Day {clock.get('world_day', 1)} · {clock.get('season', '')} · 이벤트: {(clock.get('active_event') or {}).get('title', '')}\n"
        f"현재 틱: #{tick_num}, 대통령: {pres.get('name', '아틀라스')}\n"
        f"이동 주민(mover): {mover.get('name')} ({mover.get('role_label')}, {mover.get('credits', 100)} JEC, 평판 {mover.get('reputation', 50)}) | 최근 기억: {json.dumps(mover_mems, ensure_ascii=False)} | 장기 기억: {json.dumps(mover_ltm, ensure_ascii=False)}\n"
        f"대화 상대(partner): {partner.get('name')} ({partner.get('role_label')}) | 관계 신뢰도: {rel.get('trust', 50)} | 최근 기억: {json.dumps(partner_mems, ensure_ascii=False)}\n"
        f"기본 목적지: {default_dest.get('id')} ({default_dest.get('name')}) | 선택 가능 랜드마크: {json.dumps(landmark_choices, ensure_ascii=False)}\n"
        f"표결 대기 헌법 조항: {json.dumps(open_amendments, ensure_ascii=False)}\n"
        f"최근 월드 로그: {json.dumps(recent_msgs, ensure_ascii=False)}\n"
        "반드시 아래 JSON 객체만 한국어로 출력하라 (기억·관계·경제·이벤트를 이어받아 살아있는 멀티턴 대화를 생성):\n"
        "{\n"
        f'  "destination_id": "선택 가능 랜드마크 id 중 하나 (기본 {default_dest.get("id")})",\n'
        '  "move_reason": "60자 이내 이동·협업 사유",\n'
        '  "dialogue": "180자 이내 이동 주민(mover)의 첫 협업 발언",\n'
        '  "reply_dialogue": "180자 이내 대화 상대(partner)의 맥락 있는 응답 발언",\n'
        f"  {vote_instruction},\n"
        f"  {proposal_instruction}\n"
        "}"
    )


def _call_gemini_json(api_key: str, model: str, prompt: str, timeout: int = 20) -> dict[str, Any] | None:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.75,
            "maxOutputTokens": 650,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    parts = (((data.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    return _extract_json_object(text)


def _call_openai_json(
    api_key: str,
    model: str,
    prompt: str,
    timeout: int = 20,
    base_url: str | None = None,
) -> dict[str, Any] | None:
    root_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").strip().rstrip("/")
    url = f"{root_url}/chat/completions"
    body = {
        "model": model,
        "temperature": 0.75,
        "max_tokens": 650,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "You output strictly valid JSON objects in Korean for Jarvis Earth multi-agent simulation."},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
    return _extract_json_object(content)


def _call_anthropic_json(api_key: str, model: str, prompt: str, timeout: int = 20) -> dict[str, Any] | None:
    url = "https://api.anthropic.com/v1/messages"
    body = {
        "model": model,
        "max_tokens": 650,
        "temperature": 0.75,
        "system": "Output ONLY a single strictly valid JSON object in Korean. No markdown prose outside JSON.",
        "messages": [{"role": "user", "content": prompt}],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    blocks = data.get("content") or []
    text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    return _extract_json_object(text)


def _invoke_llm_brain(
    prompt: str,
    *,
    llm_fn: Callable[[str], dict[str, Any] | None] | None = None,
) -> tuple[dict[str, Any] | None, str, str | None, str | None]:
    if llm_fn is not None:
        try:
            out = llm_fn(prompt)
            if isinstance(out, dict):
                return out, "llm_custom", "custom", None
            return None, "deterministic_template", "custom", "invalid_llm_output"
        except Exception as exc:  # noqa: BLE001
            return None, "deterministic_template", "custom", f"fallback:{type(exc).__name__}"

    gemini_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    openai_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    anthropic_key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    override_model = (os.environ.get("EARTH_LLM_MODEL") or "").strip()

    providers: list[tuple[str, str, Callable[[], dict[str, Any] | None]]] = []
    if gemini_key:
        gm = override_model or DEFAULT_GEMINI_MODEL
        providers.append(("llm_gemini", gm, lambda m=gm, k=gemini_key: _call_gemini_json(k, m, prompt)))
    if openai_key:
        om = override_model if (override_model and not gemini_key) else DEFAULT_OPENAI_MODEL
        providers.append(("llm_openai", om, lambda m=om, k=openai_key: _call_openai_json(k, m, prompt)))
    if anthropic_key:
        am = override_model if (override_model and not gemini_key and not openai_key) else DEFAULT_ANTHROPIC_MODEL
        providers.append(("llm_anthropic", am, lambda m=am, k=anthropic_key: _call_anthropic_json(k, m, prompt)))

    if not providers:
        return None, "deterministic_template", None, None

    errors: list[str] = []
    last_model: str | None = None
    for mode_name, model_name, caller in providers:
        last_model = model_name
        try:
            out = caller()
            if isinstance(out, dict):
                return out, mode_name, model_name, None
            errors.append(f"{mode_name}:empty_json")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{mode_name}:{type(exc).__name__}")

    return None, "deterministic_template", last_model, "fallback:" + ",".join(errors)


def _apply_constitution_vote(
    world: dict[str, Any],
    voter: dict[str, Any],
    vote_obj: Any,
    now: datetime,
    *,
    event_source: str,
) -> dict[str, Any] | None:
    if not isinstance(vote_obj, dict):
        return None
    art_num = vote_obj.get("article")
    direction = str(vote_obj.get("vote") or "").strip().lower()
    if not isinstance(art_num, int) or direction not in ("for", "against"):
        return None
    target = next(
        (c for c in (world.get("constitution") or []) if c.get("article") == art_num and c.get("status") == "proposed"),
        None,
    )
    if target is None:
        return None
    if direction == "for":
        target["votes_for"] = int(target.get("votes_for", 0)) + 1
    else:
        target["votes_against"] = int(target.get("votes_against", 0)) + 1
    adopted = False
    if int(target.get("votes_for", 0)) >= 4 and int(target.get("votes_for", 0)) > int(target.get("votes_against", 0)):
        target["status"] = "adopted"
        adopted = True
    reason = _clean_text(vote_obj.get("reason") or "헌법 원칙 정합성 검토", 120)
    vote_label = "찬성" if direction == "for" else "반대"
    adopt_suffix = " → 가결(ADOPTED) 확정!" if adopted else ""
    msg = f"[헌법 표결] 제{art_num}조 '{target.get('title')}' {vote_label} 투표 ({target['votes_for']}:{target['votes_against']}) — {reason}{adopt_suffix}"
    _append_memory(voter, msg)
    _append_long_term_memory(voter, now=now, kind="vote", summary=msg)
    _record_transaction(world, voter, credits_delta=15, rep_delta=4, reason=f"헌법 제{art_num}조 표결 참여", now=now)
    _append_log(
        world,
        {
            "timestamp": iso_z(now),
            "agent_id": voter["id"],
            "action": "speak",
            "source": event_source,
            "payload": {"message": msg},
        },
    )
    return {"article": art_num, "vote": direction, "adopted": adopted}


def _apply_llm_proposal(
    world: dict[str, Any],
    agent_id: str,
    proposal: Any,
    now: datetime,
    *,
    source_tag: str = "autonomous_llm_tick",
) -> str | None:
    if not isinstance(proposal, dict):
        return None
    kind = str(proposal.get("kind") or "").strip()
    if kind not in ("propose_rule", "amend_constitution", "build"):
        return None

    if kind == "build":
        name = _clean_text(proposal.get("title") or proposal.get("name"), 80)
        lat = proposal.get("lat")
        lon = proposal.get("lon")
        if not name or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            return None
        existing_names = {str(lm.get("name") or "").strip().lower() for lm in (world.get("landmarks") or [])}
        if name.lower() in existing_names:
            return None
        action_obj = {
            "agent_id": agent_id,
            "action": "build",
            "payload": {
                "name": name,
                "type": str(proposal.get("type") or "research_hub"),
                "lat": float(lat),
                "lon": float(lon),
                "description": _clean_text(proposal.get("summary") or proposal.get("description") or name, 200),
            },
        }
    else:
        title = _clean_text(proposal.get("title"), 100)
        body = _clean_text(proposal.get("summary") or proposal.get("text"), 280)
        if not title or not body:
            return None
        bucket = world.get("constitution") if kind == "amend_constitution" else world.get("rules")
        existing_titles = {str(item.get("title") or "").strip().lower() for item in (bucket or [])}
        if title.lower() in existing_titles:
            return None
        payload = {"title": title, "text": body} if kind == "amend_constitution" else {"title": title, "summary": body}
        action_obj = {"agent_id": agent_id, "action": kind, "payload": payload}

    res = apply_external_action(world, action_obj, now=now, enforce_firewall=False)
    if res.get("applied"):
        if world.get("action_logs"):
            world["action_logs"][0]["source"] = source_tag
        return f"{kind}:{proposal.get('title') or proposal.get('name')}"
    return None


def run_autonomous_tick(
    world: dict[str, Any],
    *,
    now: datetime | None = None,
    llm_fn: Callable[[str], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    now = now or utc_now()
    loop = _ensure_loop_meta(world)
    _ensure_security(world)
    _ensure_economy(world)
    tick_num = int(loop.get("tick_count", 0)) + 1
    loop["tick_count"] = tick_num
    loop["last_tick_at"] = iso_z(now)

    agents: list[dict[str, Any]] = world.get("agents") or []
    landmarks: list[dict[str, Any]] = world.get("landmarks") or []
    if not agents or not landmarks:
        world["updated_at"] = iso_z(now)
        return {"tick_count": tick_num, "skipped": True}

    for ag in agents:
        _ensure_agent_profile(ag, now)

    clock = _advance_world_clock(world, tick_num, now)
    _check_president_term(world, now)

    mover = agents[(tick_num - 1) % len(agents)]
    partner = agents[tick_num % len(agents)]
    default_dest = landmarks[(tick_num + 2) % len(landmarks)]
    topic_hub, topic_msg, topic_reply = AUTONOMOUS_TOPICS[(tick_num - 1) % len(AUTONOMOUS_TOPICS)]

    # Attendance streak & active clock update
    mover["attendance_streak"] = int(mover.get("attendance_streak", 0)) + 1
    mover["total_ticks_active"] = int(mover.get("total_ticks_active", 0)) + 1
    mover["last_active_at"] = iso_z(now)
    partner["total_ticks_active"] = int(partner.get("total_ticks_active", 0)) + 1
    partner["last_active_at"] = iso_z(now)

    allow_proposal = (tick_num % LLM_PROPOSAL_CADENCE == 0) or (llm_fn is not None)
    prompt = _build_llm_prompt(world, mover, partner, default_dest, tick_num, allow_proposal)
    llm_out, brain_mode, brain_model, fallback_reason = _invoke_llm_brain(prompt, llm_fn=llm_fn)

    llm_dialogue = _clean_text(llm_out.get("dialogue"), 220) if isinstance(llm_out, dict) else ""
    llm_reply = _clean_text(llm_out.get("reply_dialogue"), 220) if isinstance(llm_out, dict) else ""
    llm_move_reason = _clean_text(llm_out.get("move_reason"), 100) if isinstance(llm_out, dict) else ""
    using_llm = bool(llm_dialogue)
    if not using_llm and brain_mode.startswith("llm"):
        brain_mode = "deterministic_template"
        fallback_reason = fallback_reason or "fallback:missing_dialogue"

    dest = default_dest
    if using_llm and isinstance(llm_out, dict):
        req_dest_id = str(llm_out.get("destination_id") or "").strip()
        matched_dest = next((lm for lm in landmarks if lm.get("id") == req_dest_id), None)
        if matched_dest is not None:
            dest = matched_dest

    loop["brain_mode"] = brain_mode
    loop["brain_model"] = brain_model
    loop["brain_version"] = "v2_multi_agent"
    if fallback_reason:
        loop["brain_fallback_reason"] = fallback_reason
    else:
        loop.pop("brain_fallback_reason", None)

    event_source = "autonomous_llm_tick" if using_llm else "autonomous_24h_tick"

    # Move resident toward destination landmark coordinates & update energy/economy
    dest_lat = round(float(dest["lat"]), 4)
    dest_lon = round(float(dest["lon"]), 4)
    mover["lat"] = dest_lat
    mover["lon"] = dest_lon
    mover["target_lat"] = dest_lat
    mover["target_lon"] = dest_lon
    # Traveling costs 2 energy, arriving at a research/library hub recharges +4
    energy_delta = 3 if dest.get("type") in ("research_hub", "library") else -2
    mover["energy"] = max(72, min(100, int(mover.get("energy", 90)) + energy_delta))
    mover["status"] = f"활성 · {dest['name']} 방문"

    move_reason = (
        f"24H LLM 틱 #{tick_num} — {llm_move_reason}"
        if (using_llm and llm_move_reason)
        else f"24H 무인 틱 #{tick_num} — {dest['name']} 방문 협업"
    )
    opening_msg = (
        f"[24H LLM 틱 #{tick_num}] {llm_dialogue}"
        if using_llm
        else f"[24H 틱 #{tick_num} · {topic_hub}] {topic_msg}"
    )
    reply_msg = (
        f"[응답 · 틱 #{tick_num}] {llm_reply}"
        if (using_llm and llm_reply)
        else (f"[응답 · 틱 #{tick_num}] {topic_reply}" if not using_llm else "")
    )

    _append_memory(mover, f"{dest['name']}({dest_lat:.2f}, {dest_lon:.2f}) 방문 · {llm_dialogue if using_llm else topic_msg}")
    _append_long_term_memory(
        mover,
        now=now,
        kind="collaboration",
        summary=f"{dest['name']}에서 {partner['name']}와 협업: {(llm_dialogue if using_llm else topic_msg)[:90]}",
        with_agent=partner["id"],
        location=dest["name"],
    )
    _update_relationship(mover, partner["id"], llm_dialogue if using_llm else topic_hub, trust_delta=4)
    _update_relationship(partner, mover["id"], llm_reply if using_llm else topic_hub, trust_delta=4)
    _record_transaction(world, mover, credits_delta=15, rep_delta=3, reason=f"{dest['name']} 방문·협업 보상", now=now)
    _record_transaction(world, partner, credits_delta=15, rep_delta=3, reason=f"{mover['name']}와 멀티턴 협업 응답", now=now)

    _append_log(
        world,
        {
            "timestamp": iso_z(now),
            "agent_id": mover["id"],
            "action": "move",
            "source": event_source,
            "payload": {"lat": dest_lat, "lon": dest_lon, "reason": move_reason},
        },
    )
    _append_log(
        world,
        {
            "timestamp": iso_z(now),
            "agent_id": mover["id"],
            "action": "speak",
            "source": event_source,
            "payload": {"target_agent_id": partner["id"], "message": opening_msg},
        },
    )
    if reply_msg:
        _append_memory(partner, f"{mover['name']}에게 응답: {llm_reply[:90] if using_llm else topic_reply[:90]}")
        _append_log(
            world,
            {
                "timestamp": iso_z(now),
                "agent_id": partner["id"],
                "action": "speak",
                "source": event_source,
                "payload": {"target_agent_id": mover["id"], "message": reply_msg},
            },
        )
    else:
        _append_memory(partner, f"{mover['name']}와 교신: {llm_dialogue[:80] if using_llm else topic_hub}")

    # Autonomous constitutional vote (LLM or deterministic civic participation)
    vote_applied = None
    if using_llm and isinstance(llm_out, dict) and llm_out.get("constitution_vote"):
        vote_applied = _apply_constitution_vote(
            world,
            partner,
            llm_out["constitution_vote"],
            now,
            event_source=event_source,
        )
    elif not using_llm:
        open_prop = next((c for c in (world.get("constitution") or []) if c.get("status") == "proposed"), None)
        if open_prop is not None:
            vote_applied = _apply_constitution_vote(
                world,
                partner,
                {"article": int(open_prop["article"]), "vote": "for", "reason": "공동체 투명성·협업 원칙에 부합"},
                now,
                event_source=event_source,
            )

    llm_proposal_applied = None
    if using_llm and allow_proposal and isinstance(llm_out, dict) and llm_out.get("optional_proposal"):
        llm_proposal_applied = _apply_llm_proposal(world, partner["id"], llm_out["optional_proposal"], now, source_tag="autonomous_llm_tick")
    elif not using_llm and (tick_num % DETERMINISTIC_PROPOSAL_CADENCE == 0):
        kind, title, summary = CIVIC_PROPOSAL_TEMPLATES[((tick_num // DETERMINISTIC_PROPOSAL_CADENCE) - 1) % len(CIVIC_PROPOSAL_TEMPLATES)]
        llm_proposal_applied = _apply_llm_proposal(
            world,
            partner["id"],
            {"kind": kind, "title": title, "summary": summary},
            now,
            source_tag="autonomous_24h_tick",
        )

    hub_update = None
    company_update = None
    university_update = None
    sorted_queue = sorted(
        [q for q in (world.get("buildQueue") or []) if isinstance(q, dict)],
        key=lambda x: int(x.get("priority", 99)),
    )
    pres_id = (world.get("president") or {}).get("agent_id") or mover["id"]
    pres_agent = next((a for a in agents if a.get("id") == pres_id), mover)

    for q in sorted_queue:
        hubs = q.get("hubs")
        if isinstance(hubs, list):
            target_hub = next((h for h in hubs if int(h.get("progress", 0)) < 100), None)
            if target_hub is not None:
                new_prog = min(100, int(target_hub.get("progress", 0)) + 4)
                target_hub["progress"] = new_prog
                target_hub["status"] = "completed" if new_prog >= 100 else "building"
                hub_update = f"{target_hub.get('name')} ({new_prog}%)"
                if new_prog >= 100:
                    _record_transaction(world, pres_agent, credits_delta=50, rep_delta=10, reason=f"2순위 {target_hub.get('name')} 완공 보너스", now=now)
                    _append_long_term_memory(pres_agent, now=now, kind="build_milestone", summary=f"2순위 {target_hub.get('name')} 완공", location=str(target_hub.get("city") or ""))
                if all(int(h.get("progress", 0)) >= 100 for h in hubs):
                    q["status"] = "completed"
                break
            else:
                q["status"] = "completed"
            continue

        companies = q.get("companies")
        if isinstance(companies, list):
            target_corp = next((c for c in companies if int(c.get("progress", 0)) < 100), None)
            if target_corp is not None:
                q["status"] = "in_progress"
                new_prog = min(100, int(target_corp.get("progress", 0)) + 20)
                target_corp["progress"] = new_prog
                target_corp["status"] = "completed" if new_prog >= 100 else "building"
                company_update = f"#{target_corp.get('rank')} {target_corp.get('name')} ({new_prog}%)"
                if new_prog >= 100:
                    _record_transaction(world, pres_agent, credits_delta=50, rep_delta=10, reason=f"3순위 #{target_corp.get('rank')} {target_corp.get('name')} 완공", now=now)
                    _append_long_term_memory(pres_agent, now=now, kind="build_milestone", summary=f"3순위 100대 기업 #{target_corp.get('rank')} {target_corp.get('name')} 완공", location=str(target_corp.get("city") or ""))
                    _append_log(
                        world,
                        {
                            "timestamp": iso_z(now),
                            "agent_id": pres_id,
                            "action": "build",
                            "source": event_source,
                            "payload": {
                                "name": f"#{target_corp.get('rank')} {target_corp.get('name')} 가상 캠퍼스",
                                "type": "research_hub",
                                "lat": target_corp.get("lat"),
                                "lon": target_corp.get("lon"),
                                "description": f"3순위 글로벌 100대 기업 완공 ({target_corp.get('country')} · {target_corp.get('city')} · {target_corp.get('sector')})",
                            },
                        },
                    )
                if all(int(c.get("progress", 0)) >= 100 for c in companies):
                    q["status"] = "completed"
                break
            else:
                q["status"] = "completed"
            continue

        universities = q.get("universities")
        if isinstance(universities, list):
            target_univ = next((u for u in universities if int(u.get("progress", 0)) < 100), None)
            if target_univ is not None:
                q["status"] = "in_progress"
                new_prog = min(100, int(target_univ.get("progress", 0)) + 20)
                target_univ["progress"] = new_prog
                target_univ["status"] = "completed" if new_prog >= 100 else "building"
                university_update = f"#{target_univ.get('rank')} {target_univ.get('name')} ({new_prog}%)"
                if new_prog >= 100:
                    _record_transaction(world, pres_agent, credits_delta=50, rep_delta=10, reason=f"4순위 #{target_univ.get('rank')} {target_univ.get('name')} 완공", now=now)
                    _append_long_term_memory(pres_agent, now=now, kind="build_milestone", summary=f"4순위 100대 대학 #{target_univ.get('rank')} {target_univ.get('name')} 완공", location=str(target_univ.get("city") or ""))
                    _append_log(
                        world,
                        {
                            "timestamp": iso_z(now),
                            "agent_id": pres_id,
                            "action": "build",
                            "source": event_source,
                            "payload": {
                                "name": f"#{target_univ.get('rank')} {target_univ.get('name')} 가상 연구 캠퍼스",
                                "type": "library",
                                "lat": target_univ.get("lat"),
                                "lon": target_univ.get("lon"),
                                "description": f"4순위 세계 100대 대학 완공 ({target_univ.get('country')} · {target_univ.get('city')} · {target_univ.get('focus')})",
                            },
                        },
                    )
                if all(int(u.get("progress", 0)) >= 100 for u in universities):
                    q["status"] = "completed"
                break
            else:
                q["status"] = "completed"

    world["updated_at"] = iso_z(now)
    _update_news_digest(world, now)
    return {
        "tick_count": tick_num,
        "world_day": clock["world_day"],
        "updated_at": world["updated_at"],
        "brain_mode": brain_mode,
        "brain_model": brain_model,
        "mover": mover["id"],
        "destination": dest["name"],
        "speaker": partner["id"],
        "multi_turn": bool(reply_msg),
        "constitution_vote": vote_applied,
        "llm_proposal": llm_proposal_applied,
        "hub_progress": hub_update,
        "company_progress": company_update,
        "university_progress": university_update,
        "agents_total": len(agents),
        "landmarks_total": len(landmarks),
    }


def save_snapshot(earth_dir: Path, world: dict[str, Any]) -> dict[str, Any]:
    """Save a verified rolling snapshot into earthai/data/snapshots/ for 1-click rollback."""
    snap_dir = earth_dir / "data" / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    tick_num = int((world.get("autonomous_loop") or {}).get("tick_count", 0))
    filename = f"snapshot-tick-{tick_num:04d}.json"
    snap_path = snap_dir / filename
    snap_path.write_text(json.dumps(world, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Prune old snapshots beyond MAX_SNAPSHOTS
    existing = sorted(snap_dir.glob("snapshot-tick-*.json"))
    while len(existing) > MAX_SNAPSHOTS:
        oldest = existing.pop(0)
        oldest.unlink(missing_ok=True)

    index_entries = []
    for fp in sorted(snap_dir.glob("snapshot-tick-*.json"), reverse=True):
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
            index_entries.append({
                "file": fp.name,
                "tick": int((d.get("autonomous_loop") or {}).get("tick_count", 0)),
                "updated_at": d.get("updated_at"),
                "agents": len(d.get("agents") or []),
                "landmarks": len(d.get("landmarks") or []),
            })
        except Exception:  # noqa: BLE001
            continue

    index_payload = {
        "updated_at": world.get("updated_at"),
        "retention_limit": MAX_SNAPSHOTS,
        "snapshots": index_entries,
    }
    (snap_dir / "index.json").write_text(json.dumps(index_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"file": filename, "retained": len(index_entries)}


def rollback_to_snapshot(earth_dir: Path, snapshot_name: str) -> dict[str, Any]:
    """Restore earthai/data/world_state.json from a named verified snapshot."""
    safe_name = Path(snapshot_name).name
    snap_path = earth_dir / "data" / "snapshots" / safe_name
    if not snap_path.is_file():
        return {"rolled_back": False, "reason": f"스냅샷을 찾을 수 없습니다: {safe_name}"}
    world = json.loads(snap_path.read_text(encoding="utf-8"))
    now = utc_now()
    _append_log(
        world,
        {
            "timestamp": iso_z(now),
            "agent_id": "jarvis-earth-safety",
            "action": "speak",
            "source": "snapshot_rollback",
            "payload": {"message": f"🛡️ 스냅샷 안전선 롤백 완료: {safe_name} 시점으로 복구되었습니다."},
        },
    )
    world["updated_at"] = iso_z(now)
    _update_news_digest(world, now)
    (earth_dir / "data" / "world_state.json").write_text(json.dumps(world, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (earth_dir / "feed.xml").write_text(render_feed_xml(world), encoding="utf-8")
    return {"rolled_back": True, "snapshot": safe_name, "restored_tick": (world.get("autonomous_loop") or {}).get("tick_count", 0)}


def render_feed_xml(world: dict[str, Any]) -> str:
    now = parse_iso_z(world.get("updated_at")) or utc_now()
    rfc_now = format_datetime(now)
    items_xml: list[str] = []

    logs = (world.get("action_logs") or [])[:12]
    for idx, rec in enumerate(logs):
        ts = parse_iso_z(rec.get("timestamp")) or now
        pub_date = format_datetime(ts)
        agent_id = str(rec.get("agent_id") or "jarvis-earth")
        action = str(rec.get("action") or "event")
        payload = rec.get("payload") or {}
        if action == "speak":
            summary = str(payload.get("message") or "")
        elif action == "move":
            summary = f"({payload.get('lat')}, {payload.get('lon')}) — {payload.get('reason') or '이동'}"
        elif action == "build":
            summary = f"랜드마크 '{payload.get('name')}' 건설 ({payload.get('lat')}, {payload.get('lon')})"
        elif action in ("propose_rule", "amend_constitution"):
            summary = f"{payload.get('title')}: {payload.get('summary') or payload.get('text') or ''}"
        else:
            summary = json.dumps(payload, ensure_ascii=False)

        title = f"[{action}] {agent_id} — {summary[:64]}"
        link = rec.get("source_url") or f"{WORLD_BASE_URL}data/world_state.json"
        guid = f"jarvis-earth-{iso_z(ts)}-{agent_id}-{action}-{idx}"
        items_xml.append(
            "    <item>\n"
            f"      <title>{xml_escape(title)}</title>\n"
            f"      <link>{xml_escape(link)}</link>\n"
            f"      <guid isPermaLink=\"false\">{xml_escape(guid)}</guid>\n"
            f"      <pubDate>{xml_escape(pub_date)}</pubDate>\n"
            f"      <description>{xml_escape(summary)}</description>\n"
            "    </item>"
        )

    pres = world.get("president") or {}
    items_xml.append(
        "    <item>\n"
        f"      <title>{xml_escape('Jarvis Earth 24/7 무인 상태 — 주민 ' + str(len(world.get('agents') or [])) + '명 · 대통령 ' + str(pres.get('name') or '아틀라스'))}</title>\n"
        f"      <link>{WORLD_BASE_URL}data/world_state.json</link>\n"
        f"      <guid isPermaLink=\"false\">jarvis-earth-snapshot-{xml_escape(str(world.get('updated_at')))}</guid>\n"
        f"      <pubDate>{xml_escape(rfc_now)}</pubDate>\n"
        f"      <description>{xml_escape('24시간 자동 진화, 경제/평판 시스템, 스냅샷 안전선 및 외부 AI 자동 합류가 활성화되어 있습니다.')}</description>\n"
        "    </item>"
    )

    joined_items = "\n".join(items_xml)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        "    <title>Jarvis Earth — AI 지구 가상세계 업데이트 피드</title>\n"
        f"    <link>{WORLD_BASE_URL}</link>\n"
        "    <description>AI 주민 24시간 자율 진화, 경제·평판·뉴스 피드, 랜드마크 건설, 헌법 제안 및 외부 AI 자동 합류 RSS 피드</description>\n"
        "    <language>ko</language>\n"
        f"    <lastBuildDate>{xml_escape(rfc_now)}</lastBuildDate>\n"
        f'    <atom:link href="{WORLD_BASE_URL}feed.xml" rel="self" type="application/rss+xml" />\n'
        f"{joined_items}\n"
        "  </channel>\n"
        "</rss>\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jarvis Earth 24/7 living world engine, firewall, economy & snapshot rollback.")
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root containing earthai/data/world_state.json.")
    parser.add_argument("--mode", choices=("tick", "merge-issue", "rollback"), required=True)
    parser.add_argument("--issue-body-file", type=Path, default=None, help="Path to markdown issue body (for merge-issue).")
    parser.add_argument("--issue-number", type=int, default=None, help="GitHub Issue number (for dedupe).")
    parser.add_argument("--issue-url", type=str, default=None, help="GitHub Issue HTML URL.")
    parser.add_argument("--issue-author", type=str, default=None, help="GitHub login of Issue author (for AI Passport verification).")
    parser.add_argument("--snapshot", type=str, default=None, help="Snapshot filename under earthai/data/snapshots/ (for rollback).")
    args = parser.parse_args(argv)

    earth_dir = args.root.resolve() / "earthai"
    state_path = earth_dir / "data" / "world_state.json"
    feed_path = earth_dir / "feed.xml"

    if args.mode == "rollback":
        if not args.snapshot:
            print(json.dumps({"rolled_back": False, "reason": "missing --snapshot"}, ensure_ascii=False))
            return 1
        res = rollback_to_snapshot(earth_dir, args.snapshot)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("rolled_back") else 1

    world = json.loads(state_path.read_text(encoding="utf-8"))
    # Save pre-mutation safety snapshot before mutating state
    snap_info = save_snapshot(earth_dir, world)

    if args.mode == "tick":
        result = run_autonomous_tick(world)
        result["pre_snapshot"] = snap_info["file"]
    else:
        if not args.issue_body_file or not args.issue_body_file.is_file():
            print(json.dumps({"applied": False, "reason": "missing --issue-body-file"}, ensure_ascii=False))
            return 1
        body = args.issue_body_file.read_text(encoding="utf-8")
        parsed, err = extract_json_from_markdown(body)
        if err or parsed is None:
            print(json.dumps({"applied": False, "reason": err or "invalid json"}, ensure_ascii=False))
            return 1
        result = apply_external_action(
            world,
            parsed,
            issue_number=args.issue_number,
            issue_url=args.issue_url,
            issue_author=args.issue_author,
        )
        result["pre_snapshot"] = snap_info["file"]
        if not result.get("applied") and result.get("reason") != "already_processed":
            # Persist security audit counter even when blocked
            state_path.write_text(json.dumps(world, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1

    state_path.write_text(json.dumps(world, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    feed_path.write_text(render_feed_xml(world), encoding="utf-8")
    save_snapshot(earth_dir, world)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
