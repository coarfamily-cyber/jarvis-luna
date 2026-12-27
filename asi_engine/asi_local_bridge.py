#!/usr/bin/env python3
"""
Local CORS Bridge for JARVIS LUNA Personal ASI.

Runs on the user's workstation (127.0.0.1:8787) to bridge browser requests
from jarvis-asi-chat.html or Cloud Run to local Ollama / vLLM / llama.cpp
and local PyTorch LoRA+MoE status without exposing credentials.
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict

from asi_engine.hybrid_llm_router import HybridLLMRouter

ROOT = Path(__file__).resolve().parent.parent
TRAINING_STATUS = ROOT / "data" / "knowledge" / "training_status.json"


class ASILocalBridgeHandler(BaseHTTPRequestHandler):
    router = HybridLLMRouter()

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self._send_json(200, {"ok": True})

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": "jarvis-luna-asi-local-bridge",
                    "local_llm_url": self.router.local_url,
                    "local_model": self.router.local_model,
                },
            )
            return
        if self.path == "/moe-status":
            data = json.loads(TRAINING_STATUS.read_text(encoding="utf-8")) if TRAINING_STATUS.exists() else {}
            self._send_json(200, {"ok": True, "snapshot": data})
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path not in ("/v1/chat/completions", "/api/chat"):
            self._send_json(404, {"error": "Not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        messages = body.get("messages") or []
        prompt = body.get("prompt") or (messages[-1].get("content") if messages else "")
        result = self.router.chat(str(prompt), mode=str(body.get("mode", "auto")))
        if self.path == "/v1/chat/completions":
            self._send_json(
                200,
                {
                    "id": "jarvis-local-bridge",
                    "object": "chat.completion",
                    "model": result.get("model", self.router.local_model),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": result.get("reply") or result.get("error", "")},
                            "finish_reason": "stop",
                        }
                    ],
                    "jarvis_meta": result,
                },
            )
            return
        self._send_json(200, result)


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS LUNA ASI Local LLM Bridge")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    server = HTTPServer((args.host, args.port), ASILocalBridgeHandler)
    print(f"JARVIS LUNA ASI Local Bridge listening on http://{args.host}:{args.port}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
