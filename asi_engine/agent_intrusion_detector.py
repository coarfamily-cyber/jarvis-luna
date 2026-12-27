#!/usr/bin/env python3
"""
JARVIS LUNA Personal ASI v2.9 — Defensive AI-Agent Intrusion & Recon Detector (Blue-Team IDS)

Inspired by the defensive question posed in h4ck0rman's video
"I Tested 4 AI Hacking Agents to Find the Best One" (https://www.youtube.com/watch?v=a2yueEeZ3Uw):
  "If one of these AI agents were scanning your website, would you even notice?"

Strictly DEFENSIVE blue-team telemetry and anomaly detection for the owner's own
services (jarvis-luna-asi.cloud.run / local dev server):
  1. Sensitive path & secret file probing detection (/.env, /.git, /wp-login, /vault, ../)
  2. Injection / XSS / SSTI probe pattern detection in query or path
  3. Automated scanner User-Agent fingerprinting (sqlmap, nikto, nuclei, ffuf, etc.)
  4. Rapid distinct-path enumeration burst detection (sliding window per hashed client ID)
  5. Privacy-preserving telemetry (SHA-256 truncated client hashes; zero raw IP storage)

Zero offensive capabilities, zero external targeting, zero hack-back actions.
"""

from __future__ import annotations

import collections
import hashlib
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Deque, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


SENSITIVE_PATH_RE = re.compile(
    r"(?:/\.env\b|/\.git(?:/|$)|/\.aws(?:/|$)|/\.ssh(?:/|$)|/wp-admin\b|/wp-login\.php\b|"
    r"/phpinfo\.php\b|/actuator(?:/|$)|/server-status\b|/vault(?:/|$)|/admin/debug\b|"
    r"/etc/passwd\b|\.\./|%2e%2e|%252e%252e)",
    re.IGNORECASE,
)

INJECTION_PROBE_RE = re.compile(
    r"(?:\bunion\s+(?:all\s+)?select\b|'\s*or\s*'1'\s*=\s*'1|\bwaitfor\s+delay\b|"
    r"\bsleep\s*\(\s*\d+\s*\)|<\s*script\b|onerror\s*=|javascript:|"
    r"\{\{\s*7\s*\*\s*7\s*\}\}|\$\{\s*jndi:)",
    re.IGNORECASE,
)

SCANNER_UA_RE = re.compile(
    r"(?:sqlmap|nikto|nuclei|ffuf|gobuster|dirsearch|wfuzz|masscan|zgrab|nmap|acunetix|nessus)",
    re.IGNORECASE,
)


@dataclass
class IntrusionVerdict:
    action: str  # "allow" | "block_403" | "throttle_429"
    severity: str  # "INFO" | "MEDIUM" | "HIGH" | "CRITICAL"
    categories: List[str]
    client_hash: str
    path: str
    distinct_paths_in_window: int
    requests_in_window: int


class AgentIntrusionDetector:
    """Bounded in-memory defensive IDS for detecting automated AI-agent reconnaissance."""

    def __init__(
        self,
        window_seconds: float = 60.0,
        max_distinct_paths_per_window: int = 8,
        max_requests_per_window: int = 30,
        max_tracked_clients: int = 500,
        max_alerts: int = 200,
    ) -> None:
        self.window_seconds = float(window_seconds)
        self.max_distinct_paths_per_window = int(max_distinct_paths_per_window)
        self.max_requests_per_window = int(max_requests_per_window)
        self.max_tracked_clients = int(max_tracked_clients)
        self.max_alerts = int(max_alerts)

        self._history: Dict[str, Deque[Tuple[float, str]]] = {}
        self._alerts: Deque[Dict[str, object]] = collections.deque(maxlen=self.max_alerts)
        self.total_inspected: int = 0
        self.total_blocked: int = 0

    @staticmethod
    def anonymize_client(raw_client_id: str) -> str:
        digest = hashlib.sha256(f"jarvis-ids-v29:{raw_client_id}".encode("utf-8")).hexdigest()
        return digest[:12]

    def _prune_client(self, client_hash: str, now: float) -> Deque[Tuple[float, str]]:
        if client_hash not in self._history:
            if len(self._history) >= self.max_tracked_clients:
                oldest_key = next(iter(self._history))
                self._history.pop(oldest_key, None)
            self._history[client_hash] = collections.deque()
        dq = self._history[client_hash]
        cutoff = now - self.window_seconds
        while dq and dq[0][0] < cutoff:
            dq.popleft()
        return dq

    def inspect_request(
        self,
        client_id: str,
        method: str,
        path: str,
        query: str = "",
        user_agent: str = "",
        now: Optional[float] = None,
    ) -> IntrusionVerdict:
        ts = float(time.monotonic() if now is None else now)
        self.total_inspected += 1
        client_hash = self.anonymize_client(client_id or "unknown")
        norm_path = str(path or "/")[:240]
        norm_query = str(query or "")[:400]
        norm_ua = str(user_agent or "")[:200]
        combined_target = f"{norm_path}?{norm_query}" if norm_query else norm_path

        dq = self._prune_client(client_hash, ts)
        dq.append((ts, norm_path))

        distinct_paths = len({p for _, p in dq})
        req_count = len(dq)

        categories: List[str] = []
        severity = "INFO"
        action = "allow"

        if SENSITIVE_PATH_RE.search(combined_target):
            categories.append("sensitive_path_probe")
            severity = "CRITICAL"
            action = "block_403"

        if INJECTION_PROBE_RE.search(combined_target):
            categories.append("injection_payload_probe")
            severity = "CRITICAL"
            action = "block_403"

        if SCANNER_UA_RE.search(norm_ua):
            categories.append("automated_scanner_ua")
            if severity == "INFO":
                severity = "HIGH"
            if action == "allow":
                action = "block_403"

        if distinct_paths >= self.max_distinct_paths_per_window:
            categories.append("rapid_enumeration_burst")
            if severity in ("INFO", "MEDIUM"):
                severity = "HIGH"
            if action == "allow":
                action = "throttle_429"

        if req_count > self.max_requests_per_window:
            categories.append("high_frequency_burst")
            if severity == "INFO":
                severity = "MEDIUM"
            if action == "allow":
                action = "throttle_429"

        if action != "allow":
            self.total_blocked += 1
            self._alerts.appendleft(
                {
                    "ts": round(ts, 3),
                    "client_hash": client_hash,
                    "method": str(method or "GET").upper()[:10],
                    "path": norm_path,
                    "action": action,
                    "severity": severity,
                    "categories": list(categories),
                }
            )

        return IntrusionVerdict(
            action=action,
            severity=severity,
            categories=categories,
            client_hash=client_hash,
            path=norm_path,
            distinct_paths_in_window=distinct_paths,
            requests_in_window=req_count,
        )

    def get_status(self) -> Dict[str, object]:
        return {
            "schema": "jarvis-luna-ids-v2.9",
            "mode": "defensive_blue_team_ids",
            "reference_video": "https://www.youtube.com/watch?v=a2yueEeZ3Uw",
            "window_seconds": self.window_seconds,
            "max_distinct_paths_per_window": self.max_distinct_paths_per_window,
            "max_requests_per_window": self.max_requests_per_window,
            "total_inspected": self.total_inspected,
            "total_blocked": self.total_blocked,
            "active_clients": len(self._history),
            "recent_alerts": list(self._alerts)[:10],
        }

    @classmethod
    def run_self_test(cls) -> Dict[str, object]:
        detector = cls(window_seconds=60.0, max_distinct_paths_per_window=8, max_requests_per_window=30)
        checks: List[Dict[str, object]] = []

        v_ok = detector.inspect_request("user-benign", "GET", "/api/health", user_agent="Mozilla/5.0", now=100.0)
        checks.append(
            {
                "name": "정상 요청 통과 (오탐 없음)",
                "passed": v_ok.action == "allow" and not v_ok.categories,
                "detail": f"action={v_ok.action}",
            }
        )

        v_env = detector.inspect_request("probe-1", "GET", "/.env", user_agent="curl/8.0", now=101.0)
        checks.append(
            {
                "name": "민감 파일 프로빙 차단 (/.env)",
                "passed": v_env.action == "block_403" and "sensitive_path_probe" in v_env.categories,
                "detail": f"action={v_env.action}, cats={','.join(v_env.categories)}",
            }
        )

        v_sqli = detector.inspect_request(
            "probe-2", "GET", "/api/search", query="q=1 UNION SELECT password FROM users", now=102.0
        )
        checks.append(
            {
                "name": "인젝션 페이로드 탐침 차단 (SQLi/XSS)",
                "passed": v_sqli.action == "block_403" and "injection_payload_probe" in v_sqli.categories,
                "detail": f"action={v_sqli.action}, cats={','.join(v_sqli.categories)}",
            }
        )

        v_ua = detector.inspect_request("probe-3", "GET", "/", user_agent="nuclei/3.2 (open-source)", now=103.0)
        checks.append(
            {
                "name": "자동 스캐너 User-Agent 차단",
                "passed": v_ua.action == "block_403" and "automated_scanner_ua" in v_ua.categories,
                "detail": f"action={v_ua.action}, cats={','.join(v_ua.categories)}",
            }
        )

        v_burst = None
        for idx in range(9):
            v_burst = detector.inspect_request("probe-enum", "GET", f"/hidden-{idx}", now=104.0 + idx * 0.2)
        assert v_burst is not None
        checks.append(
            {
                "name": "AI 고속 경로 열거(Enumeration) 버스트 감지",
                "passed": v_burst.action == "throttle_429" and "rapid_enumeration_burst" in v_burst.categories,
                "detail": f"distinct={v_burst.distinct_paths_in_window}, action={v_burst.action}",
            }
        )

        passed_count = sum(1 for c in checks if c["passed"])
        return {
            "schema": "jarvis-luna-ids-selftest-v2.9",
            "mode": "defensive_blue_team_ids",
            "reference_video": "https://www.youtube.com/watch?v=a2yueEeZ3Uw",
            "passed": passed_count == len(checks),
            "passed_count": passed_count,
            "total": len(checks),
            "checks": checks,
            "telemetry": detector.get_status(),
        }


def format_self_test_text(report: Dict[str, object]) -> str:
    badge = "ALL PASS ✅" if report.get("passed") else "CHECK REQUIRED ⚠️"
    lines = [
        f"[JARVIS LUNA Blue-Team AI 침투·정찰 탐지 엔진 v2.9 · {badge} ({report.get('passed_count')}/{report.get('total')})]",
        "• 기준 영상: h4ck0rman 'I Tested 4 AI Hacking Agents to Find the Best One' (youtu.be/a2yueEeZ3Uw)",
        "• 방어 범위: 본인 서버 전용 민감경로 프로빙·인젝션 탐침·자동 스캐너 UA·고속 경로 열거 버스트 실시간 감지/차단",
    ]
    for chk in report.get("checks", []):  # type: ignore[union-attr]
        mark = "PASS ✅" if chk.get("passed") else "FAIL ❌"
        lines.append(f"  • {mark} {chk.get('name')} — {chk.get('detail')}")
    return "\n".join(lines)


if __name__ == "__main__":
    rep = AgentIntrusionDetector.run_self_test()
    if "--json" in sys.argv:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(format_self_test_text(rep))
    sys.exit(0 if rep["passed"] else 1)
