#!/usr/bin/env python3
"""
JARVIS LUNA Defensive Bug-Triage & Independent Patch Verification Loop (ASI v2.8).

Inspired by the defensive Detect -> Propose Patch -> Independent Verify loop discussed in:
  - "버그 찾고 고치고 스스로 공격까지 — 오픈AI GPT-6.2 사이버" (https://www.youtube.com/watch?v=8DLqxh_l5Wc)
Strictly scoped to white-box, defensive quality & security hardening of the user's OWN repository:
  1. Detect: AST bug-pattern scan (syntax errors, bare except, mutable defaults), HTML/JS balance &
     index.html sync check, and registered-tools.json catalog schema validation.
  2. Propose Safe Patch: Emits actionable, human-reviewable remediation hints (never silently mutating code).
  3. Independent Verify: Cross-checks against SecurityVerificationHarness (A+ gate) and WSP determinism.
"""

from __future__ import annotations

import ast
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from asi_engine.security_verifier import SecurityVerificationHarness
from asi_engine.weight_space_compiler import WeightSpaceCompiler
from scripts.jarvis_issue_autoregister import validate_catalog


@dataclass
class BugFinding:
    file: str
    line: int
    kind: str
    severity: str
    message: str
    suggested_patch: str


class PatchVerificationEngine:
    """Runs defensive Detect -> Propose Patch -> Independent Verify on the local workspace."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = Path(repo_root).resolve()

    def scan_active_python_bugs(self) -> List[BugFinding]:
        findings: List[BugFinding] = []
        active_files: List[Path] = []
        asi_dir = self.repo_root / "asi_engine"
        if asi_dir.is_dir():
            active_files.extend(sorted(asi_dir.glob("*.py")))
        auto_reg = self.repo_root / "scripts" / "jarvis_issue_autoregister.py"
        if auto_reg.is_file():
            active_files.append(auto_reg)

        for fpath in active_files:
            rel = str(fpath.relative_to(self.repo_root))
            src = fpath.read_text(encoding="utf-8", errors="ignore")
            try:
                tree = ast.parse(src, filename=rel)
            except SyntaxError as exc:
                findings.append(
                    BugFinding(
                        file=rel,
                        line=int(exc.lineno or 1),
                        kind="syntax_error",
                        severity="CRITICAL",
                        message=f"Python syntax error: {exc.msg}",
                        suggested_patch="구문 오류 줄을 수정한 뒤 python3 -m py_compile 로 재검증하세요.",
                    )
                )
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is None:
                    findings.append(
                        BugFinding(
                            file=rel,
                            line=int(getattr(node, "lineno", 1)),
                            kind="bare_except",
                            severity="MEDIUM",
                            message="Bare 'except:' catches SystemExit/KeyboardInterrupt.",
                            suggested_patch="구체적 예외 타입 또는 'except Exception as exc:' 로 제한하세요.",
                        )
                    )
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]:
                        if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                            findings.append(
                                BugFinding(
                                    file=rel,
                                    line=int(getattr(node, "lineno", 1)),
                                    kind="mutable_default_arg",
                                    severity="HIGH",
                                    message=f"Mutable default argument in function '{node.name}'.",
                                    suggested_patch="기본값을 None 으로 두고 함수 내부에서 새 컨테이너를 초기화하세요.",
                                )
                            )
        return findings

    def check_web_and_catalog_integrity(self) -> List[BugFinding]:
        findings: List[BugFinding] = []
        chat_path = self.repo_root / "jarvis-asi-chat.html"
        index_path = self.repo_root / "index.html"
        if chat_path.is_file() and index_path.is_file():
            chat_txt = chat_path.read_text(encoding="utf-8", errors="ignore")
            idx_txt = index_path.read_text(encoding="utf-8", errors="ignore")
            if chat_txt != idx_txt:
                findings.append(
                    BugFinding(
                        file="index.html",
                        line=1,
                        kind="html_sync_drift",
                        severity="HIGH",
                        message="index.html differs from jarvis-asi-chat.html.",
                        suggested_patch="cp jarvis-asi-chat.html index.html 로 두 파일을 바이트 단위로 동기화하세요.",
                    )
                )
            if chat_txt.count("<style") != chat_txt.count("</style>"):
                findings.append(
                    BugFinding(
                        file="jarvis-asi-chat.html",
                        line=1,
                        kind="unbalanced_style_tag",
                        severity="HIGH",
                        message="Unbalanced <style> tags detected.",
                        suggested_patch="열린 <style>과 닫힌 </style> 태그 짝을 맞추세요.",
                    )
                )

        cat_path = self.repo_root / "data" / "registered-tools.json"
        if cat_path.is_file():
            try:
                data = json.loads(cat_path.read_text(encoding="utf-8"))
                if not validate_catalog(data):
                    findings.append(
                        BugFinding(
                            file="data/registered-tools.json",
                            line=1,
                            kind="catalog_schema_invalid",
                            severity="HIGH",
                            message="registered-tools.json failed schema validation.",
                            suggested_patch="count·type·https url·KST registered_at 필드를 스키마에 맞게 수정하세요.",
                        )
                    )
            except (json.JSONDecodeError, OSError) as exc:
                findings.append(
                    BugFinding(
                        file="data/registered-tools.json",
                        line=1,
                        kind="catalog_json_error",
                        severity="CRITICAL",
                        message=f"JSON parse error: {exc}",
                        suggested_patch="JSON 문법 오류를 수정한 뒤 validate_catalog()로 검증하세요.",
                    )
                )
        return findings

    def run_loop(self) -> Dict[str, Any]:
        bug_findings = self.scan_active_python_bugs() + self.check_web_and_catalog_integrity()
        sec_report = SecurityVerificationHarness(self.repo_root).run_all()
        wsp = WeightSpaceCompiler()
        wsp_ok = wsp.forward("오픈스카이 워크플로우")["top_lane"] == "opensky-relay"

        high_or_crit_bugs = sum(1 for f in bug_findings if f.severity in ("CRITICAL", "HIGH"))
        independent_verify_pass = (
            high_or_crit_bugs == 0
            and sec_report["critical_or_high_failures"] == 0
            and wsp_ok
        )
        return {
            "schema": "jarvis-luna-patch-verify-v2.8",
            "mode": "defensive_detect_patch_verify",
            "reference_video": "https://www.youtube.com/watch?v=8DLqxh_l5Wc",
            "detect_findings_count": len(bug_findings),
            "high_or_critical_bugs": high_or_crit_bugs,
            "findings": [asdict(f) for f in bug_findings],
            "independent_gates": {
                "security_harness_grade": sec_report["grade"],
                "security_harness_score": sec_report["score"],
                "wsp_determinism_pass": wsp_ok,
                "catalog_and_html_sync_pass": not any(
                    f.kind in ("html_sync_drift", "catalog_schema_invalid", "catalog_json_error")
                    for f in bug_findings
                ),
            },
            "passed": independent_verify_pass,
        }


def format_patch_verify_text(res: Dict[str, Any]) -> str:
    gates = res["independent_gates"]
    lines = [
        f"[JARVIS LUNA 방어형 버그 탐지·패치 검증 루프 v2.8 · {'PASS ✅' if res['passed'] else 'ACTION NEEDED ⚠️'}]",
        f"• 탐지 버그/경고: {res['detect_findings_count']}건 (CRITICAL/HIGH: {res['high_or_critical_bugs']}건)",
        f"• 독립 검증 게이트: 보안 하네스 {gates['security_harness_grade']} ({gates['security_harness_score']}/100) · WSP 결정론 {'PASS' if gates['wsp_determinism_pass'] else 'FAIL'} · HTML/카탈로그 동기화 {'PASS' if gates['catalog_and_html_sync_pass'] else 'FAIL'}",
    ]
    for f in res["findings"][:5]:
        lines.append(f"  - [{f['severity']}] {f['file']}:{f['line']} {f['message']} → 제안: {f['suggested_patch']}")
    return "\n".join(lines)


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    res = PatchVerificationEngine(root).run_loop()
    print(format_patch_verify_text(res))
    if not res["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
