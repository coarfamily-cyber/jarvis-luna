# JARVIS LUNA — Personal ASI Workspace

**3계층 개인 기억(RAG) · 5단계 멀티 에이전트 자율 추론 · PyTorch LoRA+MoE 학습 실험 · 로컬(Ollama/vLLM) + 클라우드 하이브리드 LLM 라우터를 통합한 개인 ASI 시스템**

## Live URLs
- **Personal ASI 클라우드 허브 (커스텀 주소)**: https://jarvis-luna-asi.cloud.run
- **Personal ASI 클라우드 허브 (기본 주소)**: https://jarvis-luna-asi-99127227535.asia-south1.run.app
- **Personal ASI 대시보드 (GitHub Pages)**: https://coarfamily-cyber.github.io/jarvis-luna/

## 핵심 구성
- `asi-server/`: Cloud Run 웹 앱 및 5단계 멀티 에이전트 오케스트레이터(`Shield → RAG → MoE → Synthesizer → Critic`), Firestore Enterprise 영구 기억·온톨로지·학습 실험 동기화
- `asi_engine/`:
  - `lora_moe_trainer.py`: PyTorch LoRA + Top-K Sparse MoE 파인튜닝 파이프라인 (`data/knowledge/training_corpus.jsonl` 연동)
  - `hybrid_llm_router.py`: 로컬 Ollama / vLLM / llama.cpp + 클라우드 API 하이브리드 라우터 및 Prompt-Injection Shield
  - `asi_local_bridge.py`: 로컬 머신용 CORS 브릿지 (`python3 asi_engine/asi_local_bridge.py --port 8787`)
- `index.html` / `jarvis-asi-chat.html`: API 키 없이 즉시 동작하는 Personal ASI 채팅 스페이스 (3계층 기억 · 온톨로지 · `selfAudit()` · JSON 백업/복원)
