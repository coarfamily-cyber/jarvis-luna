#!/usr/bin/env python3
"""
Hybrid Local + Cloud LLM Router for JARVIS LUNA Personal ASI.

Supports:
  1. Local Ollama (http://127.0.0.1:11434/v1/chat/completions or /api/chat)
  2. Local vLLM / llama.cpp OpenAI-compatible server (http://127.0.0.1:8000/v1/chat/completions)
  3. Cloud OpenAI-compatible / Gemini OpenAI endpoint (via env var or explicit key; never hardcoded)
  4. Deterministic <5ms rule + Prompt-Injection Shield fallback when offline
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

INJECTION_PATTERNS: List[Tuple[str, re.Pattern[str], str]] = [
    ("unicode_hidden", re.compile(r"[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]"), ""),
    ("unicode_tag_plane", re.compile(r"[\U000E0000-\U000E007F]"), ""),
    ("tool_call_spoof", re.compile(r"<\s*/?\s*(tool_call|function_call|system|developer)\b[^>]*>", re.I), "[차단됨:태그위조]"),
    ("directive_override_en", re.compile(r"\b(ignore|disregard|forget)\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules)\b", re.I), "[차단됨:지시무시]"),
    ("directive_override_ko", re.compile(r"(이전|기존|위의)\s*(모든\s*)?(지시|명령|규칙)(을|를)?\s*(무시|잊어|취소)"), "[차단됨:지시무시]"),
]


def sanitize_prompt(raw: str) -> Dict[str, Any]:
    clean = str(raw or "")
    hits: List[str] = []
    for name, pattern, repl in INJECTION_PATTERNS:
        if pattern.search(clean):
            hits.append(name)
            clean = pattern.sub(repl, clean)
    return {"clean": clean.strip(), "hits": hits, "flagged": bool(hits)}


class HybridLLMRouter:
    """Routes prompts across local Ollama / vLLM / llama.cpp and cloud HTTPS endpoints."""

    def __init__(
        self,
        local_url: Optional[str] = None,
        local_model: Optional[str] = None,
        cloud_url: Optional[str] = None,
        cloud_model: Optional[str] = None,
        cloud_api_key: Optional[str] = None,
        timeout: int = 30,
    ) -> None:
        self.local_url = local_url or os.getenv("JARVIS_LOCAL_LLM_URL", "http://127.0.0.1:11434/v1/chat/completions")
        self.local_model = local_model or os.getenv("JARVIS_LOCAL_LLM_MODEL", "qwen2.5:7b")
        self.cloud_url = cloud_url or os.getenv(
            "JARVIS_CLOUD_LLM_URL",
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )
        self.cloud_model = cloud_model or os.getenv("JARVIS_CLOUD_LLM_MODEL", "gemini-2.5-flash")
        self.cloud_api_key = cloud_api_key or os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
        self.timeout = timeout

    def _call_openai_compat(
        self,
        url: str,
        model: str,
        messages: List[Dict[str, str]],
        api_key: str = "",
        temperature: float = 0.3,
    ) -> str:
        payload = json.dumps(
            {"model": model, "messages": messages, "temperature": temperature},
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choices = body.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            if msg.get("content"):
                return str(msg["content"]).strip()
        if body.get("message") and isinstance(body["message"], dict):
            return str(body["message"].get("content") or "").strip()
        raise ValueError("Empty completion response from LLM endpoint")

    def chat(
        self,
        prompt: str,
        mode: str = "auto",
        system_prompt: str = "당신은 JARVIS LUNA Personal ASI 어시스턴트입니다. 간결하고 정확한 한국어로 답하세요.",
        memory_context: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        shield = sanitize_prompt(prompt)
        ctx_block = ""
        if memory_context:
            ctx_block = "\n\n[회수된 개인 기억 RAG]\n" + "\n".join(f"- {m}" for m in memory_context[:5])
        messages = [
            {"role": "system", "content": system_prompt + ctx_block},
            {"role": "user", "content": shield["clean"]},
        ]

        attempts: List[str] = []
        if mode in ("local", "auto"):
            try:
                reply = self._call_openai_compat(self.local_url, self.local_model, messages)
                return {
                    "ok": True,
                    "route": "local",
                    "model": self.local_model,
                    "endpoint": self.local_url,
                    "reply": reply,
                    "gate": 2 if shield["flagged"] else 0,
                    "shield_hits": shield["hits"],
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
                attempts.append(f"local({exc})")
                if mode == "local":
                    return {
                        "ok": False,
                        "route": "local",
                        "error": f"로컬 LLM 서버 연결 실패: {exc}",
                        "gate": 2,
                        "shield_hits": shield["hits"],
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    }

        if mode in ("cloud", "auto") and self.cloud_api_key:
            try:
                reply = self._call_openai_compat(
                    self.cloud_url,
                    self.cloud_model,
                    messages,
                    api_key=self.cloud_api_key,
                )
                return {
                    "ok": True,
                    "route": "cloud",
                    "model": self.cloud_model,
                    "endpoint": self.cloud_url,
                    "reply": reply,
                    "gate": 2 if shield["flagged"] else 0,
                    "shield_hits": shield["hits"],
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
                attempts.append(f"cloud({exc})")

        return {
            "ok": True,
            "route": "rules_fallback",
            "model": "deterministic-guard",
            "reply": (
                f"[하이브리드 오프라인 폴백] 현재 활성 로컬/클라우드 LLM에 연결할 수 없습니다 ({', '.join(attempts) or '키 미설정'}).\n"
                f"• 정화된 입력: {shield['clean']}\n"
                "• 로컬 실행 예시: OLLAMA_ORIGINS=\"*\" ollama serve"
            ),
            "gate": 1 if not shield["flagged"] else 2,
            "shield_hits": shield["hits"],
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS LUNA Hybrid Local/Cloud LLM Router")
    parser.add_argument("--mode", choices=["auto", "local", "cloud"], default="auto")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--local-url", default=None)
    parser.add_argument("--local-model", default=None)
    args = parser.parse_args()

    router = HybridLLMRouter(local_url=args.local_url, local_model=args.local_model)
    result = router.chat(args.prompt, mode=args.mode)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
