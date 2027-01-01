#!/usr/bin/env python3
"""
JARVIS LUNA Personal ASI — Local Qwen3-TTS Voice Studio (Apache 2.0, Monetization OK)

Reference video:
  AI 파베르 — "내 목소리 AI, 클로드가 제 컴퓨터에 만들어 줬습니다 (무료 TTS, 수익 영상 OK)"
  https://www.youtube.com/watch?v=qlZlwQTPODk
Reference repository:
  https://github.com/QwenLM/Qwen3-TTS (Apache 2.0)

Core capabilities:
  1. Environment probe (Python, PyTorch, CUDA/MPS, qwen_tts, soundfile, voice_profiles)
  2. Korean-aware natural script chunking (breathing pauses, ~110 chars/chunk for crisp prosody)
  3. Strict owner/consented-voice safety guard (owner_consent_confirmed=True + workspace sandbox)
  4. Real local synthesis via Qwen3TTSModel when installed, or deterministic install/run plan
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


QWEN3_TTS_MODELS: Dict[str, Dict[str, Any]] = {
    "1.7b-base": {
        "repo_id": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        "mode": "voice_clone",
        "vram_gb": 6,
        "license": "Apache-2.0",
        "summary": "고품질 3~20초 본인 목소리 복제(한국어 억양 최적, 권장)",
    },
    "0.6b-base": {
        "repo_id": "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
        "mode": "voice_clone",
        "vram_gb": 3,
        "license": "Apache-2.0",
        "summary": "경량 보이스 클로닝(저사양 PC·노트북·CPU 겸용)",
    },
    "1.7b-custom": {
        "repo_id": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        "mode": "custom_voice",
        "vram_gb": 6,
        "license": "Apache-2.0",
        "summary": "녹음 없이 9종 기본 음색 + 자연어 감정·속도 스타일 제어",
    },
    "1.7b-design": {
        "repo_id": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        "mode": "voice_design",
        "vram_gb": 6,
        "license": "Apache-2.0",
        "summary": "원하는 목소리 특징을 글로 설명해 새 음색 생성",
    },
}

ALLOWED_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".ogg"}
SECRET_PATH_RE = re.compile(r"(?:^\.env(?:\.|$)|\.pem$|\.key$|\.ssh|\.aws|secret|credential|token)", re.IGNORECASE)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+|\n+")


@dataclass
class ScriptChunk:
    index: int
    text: str
    char_count: int
    est_seconds: float
    pause_ms: int


def chunk_korean_script(script_text: str, max_chars: int = 110, pause_ms: int = 320) -> List[ScriptChunk]:
    """Split a long Korean/mixed script into natural breath-sized segments for stable Qwen3-TTS prosody."""
    cleaned = re.sub(r"\r\n?", "\n", str(script_text or "")).strip()
    if not cleaned:
        return []
    limit = max(30, min(300, int(max_chars)))
    pause = max(0, min(2000, int(pause_ms)))

    raw_sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(cleaned) if s and s.strip()]
    merged: List[str] = []

    def _split_long(sentence: str) -> List[str]:
        if len(sentence) <= limit:
            return [sentence]
        clauses = re.split(r"(?<=[,;·:])\s+", sentence)
        out: List[str] = []
        buf = ""
        for clause in clauses:
            if not clause:
                continue
            if len(clause) > limit:
                if buf:
                    out.append(buf)
                    buf = ""
                words = clause.split()
                wbuf = ""
                for w in words:
                    if not wbuf:
                        wbuf = w
                    elif len(wbuf) + 1 + len(w) <= limit:
                        wbuf = f"{wbuf} {w}"
                    else:
                        out.append(wbuf)
                        wbuf = w
                if wbuf:
                    out.append(wbuf)
                continue
            if not buf:
                buf = clause
            elif len(buf) + 1 + len(clause) <= limit:
                buf = f"{buf} {clause}"
            else:
                out.append(buf)
                buf = clause
        if buf:
            out.append(buf)
        return out

    for sent in raw_sentences:
        for piece in _split_long(sent):
            if merged and len(merged[-1]) + 1 + len(piece) <= limit:
                merged[-1] = f"{merged[-1]} {piece}"
            else:
                merged.append(piece)

    chunks: List[ScriptChunk] = []
    for idx, text in enumerate(merged, 1):
        # Korean narration averages ~5.2 readable chars/sec
        est_sec = round(max(1.0, len(text) / 5.2), 2)
        chunks.append(ScriptChunk(index=idx, text=text, char_count=len(text), est_seconds=est_sec, pause_ms=pause))
    return chunks


class Qwen3TTSStudio:
    """Sandboxed, consent-gated local Qwen3-TTS orchestrator for the owner's PC."""

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.profiles_dir = self.workspace_root / "data" / "voice_profiles"
        self.outputs_dir = self.workspace_root / "asi_voice_outputs"

    def _safe_workspace_path(self, rel_path: str, *, allow_missing: bool = False) -> Path:
        raw = str(rel_path or "").strip()
        if not raw or raw.startswith("/") or "\\" in raw or ".." in Path(raw).parts:
            raise PermissionError("Sandbox blocked: absolute or traversal path is forbidden.")
        candidate = (self.workspace_root / raw).resolve()
        if candidate != self.workspace_root and self.workspace_root not in candidate.parents:
            raise PermissionError("Sandbox blocked: path escapes workspace.")
        for part in candidate.relative_to(self.workspace_root).parts:
            if SECRET_PATH_RE.search(part):
                raise PermissionError(f"Sandbox blocked: secret-like path forbidden ({part}).")
        if not allow_missing and not candidate.exists():
            raise FileNotFoundError(f"Audio file not found in workspace: {raw}")
        return candidate

    def validate_voice_clone_request(
        self,
        *,
        ref_audio_rel: str,
        ref_text: str,
        owner_consent_confirmed: bool,
        allow_missing_audio: bool = False,
    ) -> Tuple[bool, str]:
        if owner_consent_confirmed is not True:
            return (
                False,
                "본인 목소리 또는 사전 동의 확인(owner_consent_confirmed=True)이 없으면 보이스 클로닝을 실행할 수 없습니다.",
            )
        try:
            audio_path = self._safe_workspace_path(ref_audio_rel, allow_missing=allow_missing_audio)
        except (PermissionError, FileNotFoundError) as exc:
            return False, str(exc)
        if audio_path.suffix.lower() not in ALLOWED_AUDIO_EXTS:
            return False, f"지원하지 않는 오디오 확장자입니다({audio_path.suffix}). 허용: {', '.join(sorted(ALLOWED_AUDIO_EXTS))}"
        clean_ref = str(ref_text or "").strip()
        if len(clean_ref) < 6:
            return False, "참조 오디오의 실제 대사(ref_text, 최소 6자 이상)를 함께 입력해야 억양이 자연스럽습니다."
        return True, str(audio_path)

    def inspect_environment(self) -> Dict[str, Any]:
        has_qwen_tts = importlib.util.find_spec("qwen_tts") is not None
        has_torch = importlib.util.find_spec("torch") is not None
        has_soundfile = importlib.util.find_spec("soundfile") is not None
        device = "cpu"
        if has_torch:
            try:
                import torch  # type: ignore

                if torch.cuda.is_available():
                    device = f"cuda ({torch.cuda.get_device_name(0)})"
                elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                    device = "mps (Apple Silicon)"
            except Exception:
                device = "cpu"

        profiles: List[str] = []
        if self.profiles_dir.exists() and self.profiles_dir.is_dir():
            for p in sorted(self.profiles_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in ALLOWED_AUDIO_EXTS:
                    profiles.append(str(p.relative_to(self.workspace_root)))

        return {
            "schema": "jarvis-luna-qwen3-tts-v1",
            "reference_video": "https://www.youtube.com/watch?v=qlZlwQTPODk",
            "reference_repo": "https://github.com/QwenLM/Qwen3-TTS",
            "license": "Apache-2.0 (무료 · 상업적 수익 영상 사용 가능)",
            "consent_policy": "본인 목소리 또는 명시적 사전 동의를 받은 목소리 전용",
            "python": sys.version.split()[0],
            "packages": {
                "qwen_tts": has_qwen_tts,
                "torch": has_torch,
                "soundfile": has_soundfile,
            },
            "ready_for_local_synthesis": bool(has_qwen_tts and has_torch and has_soundfile),
            "device": device,
            "voice_profiles": profiles[:20],
            "models": QWEN3_TTS_MODELS,
            "install_commands": [
                "pip install -U qwen-tts soundfile",
                "python3 asi_engine/voice_tts_studio.py --status",
            ],
        }

    def build_synthesis_plan(
        self,
        *,
        script_text: str,
        model_key: str = "1.7b-base",
        ref_audio_rel: str = "data/voice_profiles/my_voice_20s.wav",
        ref_text: str = "",
        owner_consent_confirmed: bool = False,
        language: str = "Korean",
        max_chars: int = 110,
        pause_ms: int = 320,
    ) -> Dict[str, Any]:
        model_spec = QWEN3_TTS_MODELS.get(model_key, QWEN3_TTS_MODELS["1.7b-base"])
        chunks = chunk_korean_script(script_text, max_chars=max_chars, pause_ms=pause_ms)
        total_est_sec = round(sum(c.est_seconds for c in chunks) + max(0, len(chunks) - 1) * (pause_ms / 1000.0), 2)
        env = self.inspect_environment()

        consent_ok = True
        consent_msg = "기본 음색/음성 디자인 모드 (참조 녹음 불필요)"
        if model_spec["mode"] == "voice_clone":
            consent_ok, consent_msg = self.validate_voice_clone_request(
                ref_audio_rel=ref_audio_rel,
                ref_text=ref_text,
                owner_consent_confirmed=owner_consent_confirmed,
                allow_missing_audio=True,
            )

        safe_model_key = model_key if model_key in QWEN3_TTS_MODELS else "1.7b-base"
        cli_cmd = (
            f'python3 asi_engine/voice_tts_studio.py --synthesize --model {safe_model_key} '
            f'--language {language} --consent-owner'
        )
        if model_spec["mode"] == "voice_clone":
            cli_cmd += f' --ref-audio "{ref_audio_rel}"'

        return {
            "ok": bool(chunks) and consent_ok,
            "model_key": safe_model_key,
            "model_repo_id": model_spec["repo_id"],
            "mode": model_spec["mode"],
            "language": language,
            "consent_ok": consent_ok,
            "consent_detail": consent_msg,
            "chunk_count": len(chunks),
            "estimated_total_seconds": total_est_sec,
            "chunks": [asdict(c) for c in chunks],
            "local_engine_ready": env["ready_for_local_synthesis"],
            "device": env["device"],
            "cli_command": cli_cmd,
            "tips_from_video": [
                "조용한 방에서 15~20초간 평소 말투로 또렷하게 녹음 (WAV 24kHz 권장)",
                "참조 오디오의 실제 대사(ref_text)를 오타 없이 그대로 입력해야 발음 뭉개짐 방지",
                "긴 대본은 80~110자 문장 단위로 나누어 합성 후 0.3초 호흡 간격으로 이어 붙이기",
                "어색한 문장만 개별 청크 재합성 (본인 목소리 또는 사전 동의받은 목소리만 사용)",
            ],
        }

    def synthesize_local(
        self,
        *,
        script_text: str,
        model_key: str = "1.7b-base",
        ref_audio_rel: str = "data/voice_profiles/my_voice_20s.wav",
        ref_text: str = "",
        owner_consent_confirmed: bool = False,
        language: str = "Korean",
        output_name: str = "",
    ) -> Tuple[bool, str]:
        plan = self.build_synthesis_plan(
            script_text=script_text,
            model_key=model_key,
            ref_audio_rel=ref_audio_rel,
            ref_text=ref_text,
            owner_consent_confirmed=owner_consent_confirmed,
            language=language,
        )
        if not plan["chunks"]:
            return False, "합성할 대본(script_text)이 비어 있습니다."
        if not plan["consent_ok"]:
            return False, f"[CONSENT_OR_SANDBOX_BLOCK] {plan['consent_detail']}"

        if not plan["local_engine_ready"]:
            preview = "\n".join(
                f"  {c['index']}. ({c['est_seconds']}s) {c['text']}" for c in plan["chunks"][:6]
            )
            return True, (
                "[Qwen3-TTS 로컬 미설치 — 합성 계획 및 설치 안내]\n"
                f"• 모델: {plan['model_repo_id']} (Apache 2.0 · 무료 수익 영상 OK)\n"
                f"• 분할 청크: {plan['chunk_count']}개 (예상 길이 약 {plan['estimated_total_seconds']}초)\n"
                f"{preview}\n"
                "• 집 PC 설치 명령: pip install -U qwen-tts soundfile\n"
                f"• 실행 명령: {plan['cli_command']}"
            )

        # Real local execution when qwen_tts + torch + soundfile are installed on Home PC
        import numpy as np  # type: ignore
        import soundfile as sf  # type: ignore
        import torch  # type: ignore
        from qwen_tts import Qwen3TTSModel  # type: ignore

        model_spec = QWEN3_TTS_MODELS[plan["model_key"]]
        ref_path_str = ""
        if model_spec["mode"] == "voice_clone":
            ok_v, detail = self.validate_voice_clone_request(
                ref_audio_rel=ref_audio_rel,
                ref_text=ref_text,
                owner_consent_confirmed=owner_consent_confirmed,
                allow_missing_audio=False,
            )
            if not ok_v:
                return False, f"[CONSENT_OR_SANDBOX_BLOCK] {detail}"
            ref_path_str = detail

        device_map = "cuda:0" if torch.cuda.is_available() else "cpu"
        dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
        model = Qwen3TTSModel.from_pretrained(model_spec["repo_id"], device_map=device_map, dtype=dtype)

        wav_segments: List[Any] = []
        sample_rate = 24000
        for idx, chunk in enumerate(plan["chunks"]):
            if model_spec["mode"] == "voice_clone":
                wavs, sr = model.generate_voice_clone(
                    text=chunk["text"],
                    language=language,
                    ref_audio=ref_path_str,
                    ref_text=ref_text,
                )
            else:
                wavs, sr = model.generate_custom_voice(text=chunk["text"], language=language)
            sample_rate = int(sr)
            wav_segments.append(wavs[0])
            if idx < len(plan["chunks"]) - 1 and chunk["pause_ms"] > 0:
                silence = np.zeros(int(sample_rate * (chunk["pause_ms"] / 1000.0)), dtype=np.float32)
                wav_segments.append(silence)

        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", output_name or f"jarvis_voice_{int(time.time())}.wav")
        if not safe_name.lower().endswith(".wav"):
            safe_name += ".wav"
        out_path = (self.outputs_dir / safe_name).resolve()
        if self.outputs_dir.resolve() not in out_path.parents:
            return False, "Sandbox blocked: invalid output filename."

        merged_wav = np.concatenate(wav_segments) if len(wav_segments) > 1 else wav_segments[0]
        sf.write(str(out_path), merged_wav, sample_rate)
        rel_out = str(out_path.relative_to(self.workspace_root))
        return True, f"✅ Qwen3-TTS 합성 완료: {rel_out} ({plan['chunk_count']}청크 · 약 {plan['estimated_total_seconds']}초 · {sample_rate}Hz)"


def format_status_text(env: Dict[str, Any]) -> str:
    pkgs = env.get("packages", {})
    return "\n".join(
        [
            "[JARVIS LUNA Qwen3-TTS 로컬 내 목소리 스튜디오]",
            f"• 기준 영상: AI 파베르 '내 목소리 AI, 클로드가 제 컴퓨터에 만들어 줬습니다' ({env.get('reference_video')})",
            f"• 오픈소스: {env.get('reference_repo')} · {env.get('license')}",
            f"• 안전 원칙: {env.get('consent_policy')}",
            f"• 로컬 실행 준비: {'READY ✅' if env.get('ready_for_local_synthesis') else '설치 대기 (브라우저 즉시 TTS 사용 가능)'}",
            f"• 패키지: qwen_tts={pkgs.get('qwen_tts')} · torch={pkgs.get('torch')} · soundfile={pkgs.get('soundfile')} · 장치={env.get('device')}",
            f"• 등록된 보이스 프로필: {len(env.get('voice_profiles', []))}개 (data/voice_profiles/)",
            "• 권장 설치: pip install -U qwen-tts soundfile",
        ]
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS LUNA Local Qwen3-TTS Voice Studio")
    parser.add_argument("--status", action="store_true", help="Inspect local Qwen3-TTS environment")
    parser.add_argument("--chunk", default="", help="Preview Korean script chunking for Qwen3-TTS")
    parser.add_argument("--synthesize", action="store_true", help="Run local Qwen3-TTS synthesis (or print plan)")
    parser.add_argument("--script", default="", help="Script text to synthesize")
    parser.add_argument("--model", default="1.7b-base", choices=sorted(QWEN3_TTS_MODELS.keys()))
    parser.add_argument("--ref-audio", default="data/voice_profiles/my_voice_20s.wav")
    parser.add_argument("--ref-text", default="")
    parser.add_argument("--language", default="Korean")
    parser.add_argument("--consent-owner", action="store_true", help="Confirm voice belongs to owner or consented speaker")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    studio = Qwen3TTSStudio(_REPO_ROOT)
    if args.chunk:
        chunks = [asdict(c) for c in chunk_korean_script(args.chunk)]
        print(json.dumps({"ok": True, "count": len(chunks), "chunks": chunks}, ensure_ascii=False, indent=2))
        return 0
    if args.synthesize:
        ok, msg = studio.synthesize_local(
            script_text=args.script,
            model_key=args.model,
            ref_audio_rel=args.ref_audio,
            ref_text=args.ref_text,
            owner_consent_confirmed=args.consent_owner,
            language=args.language,
        )
        print(msg)
        return 0 if ok else 1

    env = studio.inspect_environment()
    if args.json:
        print(json.dumps(env, ensure_ascii=False, indent=2))
    else:
        print(format_status_text(env))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
