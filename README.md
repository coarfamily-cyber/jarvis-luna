# JARVIS LUNA — Personal ASI & 7-Layer Home PC Relay Workspace

**3계층 개인 기억(RAG) · 5단계 멀티 에이전트 자율 추론 · 7층 아웃바운드 릴레이 & 모바일 원격 승인 게이트("나만의 피클" 구조) · PyTorch LoRA+MoE 학습 실험 · 로컬(Ollama/vLLM)+클라우드 하이브리드 LLM 라우터**

## Live URLs
- **Personal ASI 클라우드 허브 (커스텀 주소)**: https://jarvis-luna-asi.cloud.run
- **Personal ASI 클라우드 허브 (기본 주소)**: https://jarvis-luna-asi-99127227535.asia-south1.run.app
- **Personal ASI 오프라인/로컬 허브 (GitHub Pages)**: https://coarfamily-cyber.github.io/jarvis-luna/

## 집 PC 아웃바운드 릴레이 연결 (포트포워딩 불필요)
1. https://jarvis-luna-asi.cloud.run 에서 Google 로그인 후 오른쪽 **[집 PC]** 탭에서 **새 페어링 토큰 발급** 클릭
2. 집 PC/맥 터미널에서 발급된 명령 실행 (지정한 `--workspace` 밖 경로 및 `.env`/키 파일은 OS/경로 샌드박스로 물리 차단):
```bash
python3 asi_engine/jarvis_relay_agent.py \
  --server "https://jarvis-luna-asi.cloud.run" \
  --token "<발급된_토큰>" \
  --workspace "."
```
3. 밖에서 폰/웹으로 **[집 PC 릴레이]** 모드를 선택해 명령 전송 → 읽기 전용 도구는 즉시 실행, 테스트 실행·파일 쓰기 등 위험 도구는 폰 화면에 승인 카드가 떠서 **`✅ 승인 후 집 PC 실행`**을 눌러야만 실행됩니다.

## 핵심 구성
- `asi-server/`: Cloud Run 웹 앱, 5단계 멀티 에이전트 오케스트레이터, 6층 아웃바운드 릴레이(`Thread · Turn · Item`), 2층 하네스 반복문 및 모바일 원격 승인 게이트
- `asi_engine/`:
  - `jarvis_relay_agent.py`: 집 PC/맥용 아웃바운드 릴레이 에이전트 & OS/경로 샌드박스 액추에이터 (순수 Python 표준 라이브러리)
  - `lora_moe_trainer.py`: PyTorch LoRA + Top-K Sparse MoE 파인튜닝 파이프라인 (`data/knowledge/training_corpus.jsonl` 연동)
  - `hybrid_llm_router.py`: 로컬 Ollama / vLLM / llama.cpp + 클라우드 API 하이브리드 라우터 및 Prompt-Injection Shield
  - `asi_local_bridge.py`: 로컬 머신용 CORS 브릿지 (`python3 asi_engine/asi_local_bridge.py --port 8787`)
- `index.html` / `jarvis-asi-chat.html`: API 키 없이 즉시 동작하는 Personal ASI 채팅 스페이스
