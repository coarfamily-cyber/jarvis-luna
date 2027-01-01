#!/usr/bin/env python3
"""
JARVIS LUNA Home PC Outbound Relay Agent (Layers 3, 4, 5, 6 + OS/Path Sandbox).

Runs on the user's home PC / Mac behind any router/NAT with ZERO port forwarding:
  - Layer 6 (Outbound Relay): Initiates outbound HTTPS POST polls to JARVIS LUNA server.
  - Layer 5 (Execution Host): Runs locally in the specified --workspace directory.
  - Layer 4 (Actuator): list_dir, read_file, search_text, git_status, run_tests, write_note, local_llm.
  - Layer 3 (Runtime) + Security Pillar (Hard OS/Path Sandbox):
      * Canonical realpath containment: blocks '../' and symlinks escaping --workspace.
      * Secret file deny-list: blocks .env, *.pem, *.key, credentials, tokens.
      * Fixed argv allowlist with shell=False and hard timeout (no shell injection).

Usage:
  python3 asi_engine/jarvis_relay_agent.py \
    --server https://jarvis-luna-asi.cloud.run \
    --token jrl_... \
    --workspace .
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from asi_engine.hybrid_llm_router import HybridLLMRouter

SECRET_NAME_RE = re.compile(
    r"(^\.env($|\.)|secret|credential|token|id_rsa|id_ed25519|\.pem$|\.key$|\.p12$|"
    r"^\.ssh$|^\.aws$|^\.huggingface$|^\.kube$|kubeconfig|^\.netrc$|^\.npmrc$|^\.pypirc$|artifactory)",
    re.I,
)
SAFE_NOTE_RE = re.compile(r"^[a-zA-Z0-9._-]{1,80}\.md$")
UNSAFE_DESKTOP_RE = re.compile(r"[\x00-\x1f\x7f]|&&|\|\||;|\$\(|`")
MAX_OUTPUT_CHARS = 5000
DEFAULT_MAX_ACTIONS_PER_MIN = 12


class SandboxActuator:
    """Enforces hard path containment, action-budget ceiling, kill-switch, and fixed-argv execution."""

    CAPABILITIES = [
        "list_dir",
        "read_file",
        "search_text",
        "git_status",
        "run_tests",
        "write_note",
        "local_llm",
        "opensky_status",
        "opensky_run",
        "opensky_workflow",
        "security_audit",
        "patch_verify",
        "intrusion_audit",
        "qwen3_tts_status",
        "qwen3_tts_synthesize",
    ]

    def __init__(
        self,
        workspace_root: Path,
        local_router: Optional[HybridLLMRouter] = None,
        max_actions_per_min: int = DEFAULT_MAX_ACTIONS_PER_MIN,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        if not self.workspace_root.exists() or not self.workspace_root.is_dir():
            raise ValueError(f"Workspace directory does not exist: {self.workspace_root}")
        self.local_router = local_router or HybridLLMRouter()
        self.max_actions_per_min = max(1, int(max_actions_per_min))
        self._action_timestamps: List[float] = []
        self.kill_switch_active: bool = False

    def engage_kill_switch(self) -> None:
        self.kill_switch_active = True

    def release_kill_switch(self) -> None:
        self.kill_switch_active = False

    def _check_containment_budget(self) -> Optional[str]:
        if self.kill_switch_active:
            return "Containment kill-switch is active: all agent tool executions are frozen."
        now = time.monotonic()
        self._action_timestamps = [t for t in self._action_timestamps if now - t < 60.0]
        if len(self._action_timestamps) >= self.max_actions_per_min:
            return (
                f"Containment rate-limit exceeded ({self.max_actions_per_min} actions/min): "
                "runaway autonomous loop halted."
            )
        self._action_timestamps.append(now)
        return None

    def _safe_resolve(self, rel_path: str, allow_missing: bool = False) -> Path:
        raw = str(rel_path or ".").strip()
        if not raw or raw.startswith("/") or "\\" in raw:
            raise PermissionError("Sandbox blocked: absolute or backslash path is forbidden.")
        candidate = (self.workspace_root / raw).resolve()
        if candidate != self.workspace_root and self.workspace_root not in candidate.parents:
            raise PermissionError(f"Sandbox blocked: path escapes workspace ({raw}).")
        for part in candidate.relative_to(self.workspace_root).parts:
            if SECRET_NAME_RE.search(part):
                raise PermissionError(f"Sandbox blocked: access to secret/env file forbidden ({part}).")
        if not allow_missing and not candidate.exists():
            raise FileNotFoundError(f"File not found inside workspace: {raw}")
        return candidate

    def execute(self, tool: str, args: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
        containment_err = self._check_containment_budget()
        if containment_err:
            return False, f"[CONTAINMENT_BLOCK] {containment_err}"
        params = args or {}
        try:
            if tool == "list_dir":
                target = self._safe_resolve(str(params.get("path", ".")))
                if not target.is_dir():
                    return False, f"Not a directory: {params.get('path', '.')}"
                entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
                lines = []
                for entry in entries[:60]:
                    if entry.name in (".git", "node_modules", "__pycache__") or SECRET_NAME_RE.search(entry.name):
                        continue
                    suffix = "/" if entry.is_dir() else f" ({entry.stat().st_size} B)"
                    lines.append(f"{entry.name}{suffix}")
                return True, ("\n".join(lines) or "(빈 디렉토리)")[:MAX_OUTPUT_CHARS]

            if tool == "read_file":
                target = self._safe_resolve(str(params.get("path", "")))
                if not target.is_file():
                    return False, "Target is not a regular file."
                max_lines = min(150, max(1, int(params.get("maxLines", 80))))
                content = target.read_text(encoding="utf-8", errors="replace").splitlines()
                snippet = "\n".join(f"{i + 1}: {line}" for i, line in enumerate(content[:max_lines]))
                if len(content) > max_lines:
                    snippet += f"\n... (총 {len(content)}줄 중 {max_lines}줄 표시)"
                return True, snippet[:MAX_OUTPUT_CHARS]

            if tool == "search_text":
                q = str(params.get("query", "")).strip()
                if len(q) < 2:
                    return False, "검색어는 2자 이상이어야 합니다."
                q_lower = q.lower()
                hits: List[str] = []
                scanned = 0
                for root, dirs, files in os.walk(self.workspace_root):
                    dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv", "venv")]
                    for fname in files:
                        if SECRET_NAME_RE.search(fname):
                            continue
                        if not fname.endswith((".py", ".js", ".ts", ".json", ".md", ".html", ".css", ".yml", ".yaml", ".txt")):
                            continue
                        fpath = Path(root) / fname
                        scanned += 1
                        if scanned > 400:
                            break
                        try:
                            text = fpath.read_text(encoding="utf-8", errors="ignore")
                        except OSError:
                            continue
                        for lineno, line in enumerate(text.splitlines(), 1):
                            if q_lower in line.lower():
                                rel = fpath.relative_to(self.workspace_root)
                                hits.append(f"{rel}:{lineno}: {line.strip()[:140]}")
                                if len(hits) >= 25:
                                    break
                        if len(hits) >= 25:
                            break
                    if len(hits) >= 25 or scanned > 400:
                        break
                return True, ("\n".join(hits) if hits else f'"{q}" 일치 항목 없음 ({scanned}개 파일 검사)')[:MAX_OUTPUT_CHARS]

            if tool == "git_status":
                p1 = subprocess.run(
                    ["git", "status", "--short", "--branch"],
                    cwd=str(self.workspace_root),
                    capture_output=True,
                    text=True,
                    timeout=10,
                    shell=False,
                )
                p2 = subprocess.run(
                    ["git", "log", "-n", "5", "--oneline"],
                    cwd=str(self.workspace_root),
                    capture_output=True,
                    text=True,
                    timeout=10,
                    shell=False,
                )
                out = f"[git status]\n{p1.stdout.strip() or p1.stderr.strip()}\n\n[recent commits]\n{p2.stdout.strip()}"
                return p1.returncode == 0, out[:MAX_OUTPUT_CHARS]

            if tool == "run_tests":
                tests_dir = self.workspace_root / "tests"
                if not tests_dir.is_dir():
                    return False, "워크스페이스 안에 tests/ 디렉토리가 없습니다."
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
                    cwd=str(self.workspace_root),
                    capture_output=True,
                    text=True,
                    timeout=25,
                    shell=False,
                )
                combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                return proc.returncode == 0, combined[-MAX_OUTPUT_CHARS:]

            if tool == "write_note":
                fname = str(params.get("filename", "")).strip()
                if not SAFE_NOTE_RE.match(fname):
                    return False, "Sandbox blocked: filename must match ^[a-zA-Z0-9._-]{1,80}\\.md$."
                notes_dir = self._safe_resolve("asi_notes", allow_missing=True)
                notes_dir.mkdir(parents=True, exist_ok=True)
                target = self._safe_resolve(f"asi_notes/{fname}", allow_missing=True)
                content = str(params.get("content", ""))[:16000]
                target.write_text(content, encoding="utf-8")
                return True, f"노트 저장 완료: asi_notes/{fname} ({len(content)}자)"

            if tool == "local_llm":
                prompt = str(params.get("prompt", "")).strip()
                res = self.local_router.chat(prompt, mode="local")
                return bool(res.get("ok")), str(res.get("reply") or res.get("error") or "")[:MAX_OUTPUT_CHARS]

            if tool == "opensky_status":
                opensky_bin = shutil.which("opensky")
                ollama_bin = shutil.which("ollama")
                whisper_bin = shutil.which("whisper")
                lines = [
                    "[OpenSky Desktop Bridge 상태]",
                    f"• 플랫폼: {platform.system()} {platform.release()}",
                    f"• opensky CLI: {opensky_bin or '미설치 (https://github.com/saadkamal/opensky)'}",
                    f"• ollama 로컬 비전/LLM: {ollama_bin or '미설치 (https://ollama.com)'}",
                    f"• whisper 오프라인 음성: {whisper_bin or '브라우저 Web Speech API 폴백 가능'}",
                    "• 보안 정책: Ask always 승인 게이트 · shell=False 고정 argv · Esc×2 비상정지",
                ]
                return True, "\n".join(lines)[:MAX_OUTPUT_CHARS]

            if tool == "opensky_run":
                prompt = str(params.get("prompt", "")).strip()[:240]
                if not prompt:
                    return False, "OpenSky 실행 명령이 비어 있습니다."
                if UNSAFE_DESKTOP_RE.search(prompt):
                    return False, "Sandbox blocked: control characters or shell metacharacters are forbidden in opensky_run."
                opensky_bin = shutil.which("opensky")
                if not opensky_bin:
                    return True, (
                        "[OpenSky CLI 미설치 안내]\n"
                        f"• 승인된 데스크톱 작업: {prompt}\n"
                        "• 집 PC에 OpenSky를 설치하면 이 명령을 바로 실행할 수 있습니다:\n"
                        "  1) https://github.com/saadkamal/opensky 설치 (macOS/Windows/Linux 무료 오픈소스)\n"
                        "  2) 로컬 실행: opensky run \"" + prompt + "\""
                    )[:MAX_OUTPUT_CHARS]
                proc = subprocess.run(
                    [opensky_bin, "run", prompt],
                    cwd=str(self.workspace_root),
                    capture_output=True,
                    text=True,
                    timeout=30,
                    shell=False,
                )
                combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                return proc.returncode == 0, (combined or f"OpenSky 실행 완료: {prompt}")[-MAX_OUTPUT_CHARS:]

            if tool == "opensky_workflow":
                raw_steps = params.get("steps") or []
                if not isinstance(raw_steps, list) or not raw_steps:
                    return False, "실행할 워크플로우 단계가 비어 있습니다."
                clean_steps: List[str] = []
                for step in raw_steps[:6]:
                    s = str(step or "").strip()[:200]
                    if not s:
                        continue
                    if UNSAFE_DESKTOP_RE.search(s):
                        return False, "Sandbox blocked: unsafe characters in opensky_workflow step."
                    clean_steps.append(s)
                if not clean_steps:
                    return False, "유효한 워크플로우 단계가 없습니다."
                opensky_bin = shutil.which("opensky")
                if not opensky_bin:
                    preview = "\n".join(f"  {i + 1}. {st}" for i, st in enumerate(clean_steps))
                    return True, (
                        f"[OpenSky 워크플로우 계획 ({len(clean_steps)}단계 · CLI 설치 대기)]\n"
                        f"{preview}\n"
                        "• https://github.com/saadkamal/opensky 설치 후 재실행하면 순차 자동화됩니다."
                    )[:MAX_OUTPUT_CHARS]
                logs: List[str] = []
                for idx, st in enumerate(clean_steps, 1):
                    proc = subprocess.run(
                        [opensky_bin, "run", st],
                        cwd=str(self.workspace_root),
                        capture_output=True,
                        text=True,
                        timeout=25,
                        shell=False,
                    )
                    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[:400]
                    logs.append(f"[{idx}/{len(clean_steps)}] {'OK' if proc.returncode == 0 else 'FAIL'} {st} -> {out or 'done'}")
                    if proc.returncode != 0:
                        return False, "\n".join(logs)[:MAX_OUTPUT_CHARS]
                return True, "\n".join(logs)[:MAX_OUTPUT_CHARS]

            if tool == "security_audit":
                from asi_engine.security_verifier import SecurityVerificationHarness, format_report_text

                report = SecurityVerificationHarness(self.workspace_root).run_all()
                ok_sec = report["critical_or_high_failures"] == 0
                return ok_sec, format_report_text(report)[:MAX_OUTPUT_CHARS]

            if tool == "patch_verify":
                from asi_engine.patch_verifier import PatchVerificationEngine, format_patch_verify_text

                res = PatchVerificationEngine(self.workspace_root).run_loop()
                return bool(res["passed"]), format_patch_verify_text(res)[:MAX_OUTPUT_CHARS]

            if tool == "intrusion_audit":
                from asi_engine.agent_intrusion_detector import AgentIntrusionDetector, format_self_test_text

                res = AgentIntrusionDetector.run_self_test()
                return bool(res["passed"]), format_self_test_text(res)[:MAX_OUTPUT_CHARS]

            if tool == "qwen3_tts_status":
                from asi_engine.voice_tts_studio import Qwen3TTSStudio, format_status_text

                env = Qwen3TTSStudio(self.workspace_root).inspect_environment()
                return True, format_status_text(env)[:MAX_OUTPUT_CHARS]

            if tool == "qwen3_tts_synthesize":
                from asi_engine.voice_tts_studio import Qwen3TTSStudio

                studio = Qwen3TTSStudio(self.workspace_root)
                ok_tts, msg_tts = studio.synthesize_local(
                    script_text=str(params.get("script", "")),
                    model_key=str(params.get("model", "1.7b-base")),
                    ref_audio_rel=str(params.get("refAudio", "data/voice_profiles/my_voice_20s.wav")),
                    ref_text=str(params.get("refText", "")),
                    owner_consent_confirmed=bool(params.get("ownerConsent", False)),
                    language=str(params.get("language", "Korean")),
                    output_name=str(params.get("outputName", "")),
                )
                return ok_tts, msg_tts[:MAX_OUTPUT_CHARS]

            return False, f"Unsupported sandbox tool: {tool}"
        except (PermissionError, FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError) as exc:
            return False, f"[SANDBOX_ERROR] {exc}"


class OutboundRelayClient:
    """Layer 6 Outbound Relay client (Home PC -> Cloud Run HTTPS with strict egress allowlist)."""

    ALLOWED_HOST_SUFFIXES = (".cloud.run", ".run.app")
    ALLOWED_LOCAL_HOSTS = ("localhost", "127.0.0.1")

    @classmethod
    def validate_server_url(cls, server_url: str) -> str:
        from urllib.parse import urlparse

        cleaned = str(server_url or "").strip().rstrip("/")
        parsed = urlparse(cleaned)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "http" and host in cls.ALLOWED_LOCAL_HOSTS:
            return cleaned
        if parsed.scheme == "https" and (
            host in cls.ALLOWED_LOCAL_HOSTS
            or any(host.endswith(suffix) for suffix in cls.ALLOWED_HOST_SUFFIXES)
        ):
            return cleaned
        raise ValueError(
            f"Containment egress blocked: relay server '{cleaned}' is outside allowed HTTPS (.cloud.run/.run.app) or localhost hosts."
        )

    def __init__(self, server_url: str, token: str, actuator: SandboxActuator, timeout: int = 20) -> None:
        self.server_url = self.validate_server_url(server_url)
        self.token = token.strip()
        self.actuator = actuator
        self.timeout = timeout

    def _post_json(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        req = urllib.request.Request(
            f"{self.server_url}{path}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def poll_once(self) -> Optional[Dict[str, Any]]:
        data = self._post_json(
            "/api/relay/agent/poll",
            {
                "platform": f"{platform.system()} {platform.release()}",
                "workspaceRoot": str(self.actuator.workspace_root),
                "capabilities": self.actuator.CAPABILITIES,
            },
        )
        job = data.get("job")
        if not job:
            return None

        t0 = time.monotonic()
        ok, output = self.actuator.execute(str(job.get("tool", "")), job.get("args") or {})
        duration_ms = int((time.monotonic() - t0) * 1000)

        res = self._post_json(
            "/api/relay/agent/result",
            {
                "turnId": job["turnId"],
                "itemId": job["itemId"],
                "ok": ok,
                "output": output,
                "durationMs": duration_ms,
            },
        )
        return {"job": job, "ok": ok, "durationMs": duration_ms, "nextStatus": res.get("status")}

    def run_forever(self, interval: float = 3.0) -> None:
        print(f"[JARVIS RELAY] Connected outbound -> {self.server_url}")
        print(f"[JARVIS RELAY] Sandboxed workspace -> {self.actuator.workspace_root}")
        print("[JARVIS RELAY] Waiting for commands from phone/web (Ctrl+C to stop)...")
        while True:
            try:
                executed = self.poll_once()
                if executed:
                    j = executed["job"]
                    print(f"[JARVIS RELAY] Executed {j['tool']} (ok={executed['ok']}, {executed['durationMs']}ms) -> {executed['nextStatus']}")
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                print(f"[JARVIS RELAY] Poll warning: {exc}", file=sys.stderr)
            time.sleep(interval)


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS LUNA Home PC Outbound Relay Agent")
    parser.add_argument("--server", required=True, help="Cloud Run server URL (e.g. https://jarvis-luna-asi.cloud.run)")
    parser.add_argument("--token", required=True, help="Pairing token issued from Personal ASI web UI")
    parser.add_argument("--workspace", default=".", help="Sandboxed workspace directory")
    parser.add_argument("--interval", type=float, default=3.0, help="Outbound poll interval in seconds")
    parser.add_argument("--once", action="store_true", help="Poll once and exit")
    args = parser.parse_args()

    actuator = SandboxActuator(Path(args.workspace))
    client = OutboundRelayClient(args.server, args.token, actuator)
    if args.once:
        res = client.poll_once()
        print(json.dumps(res or {"job": None}, indent=2, ensure_ascii=False))
        return 0
    client.run_forever(interval=max(1.5, args.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
