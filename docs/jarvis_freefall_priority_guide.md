# JARVIS LUNA × Freefall 우선 적용 가이드

> **기준일:** 2026-12-18  
> **대상 시스템:** JARVIS LUNA 11개 팀 관제 파이프라인 (`coarfamily-cyber/jarvis-luna`, Herder · Claude Code · Codex)  
> **도입 대상:** [Freefall (`walidboulanouar/freefall`)](https://github.com/walidboulanouar/freefall) — MIT 라이선스 오픈소스 macOS 화면·음성 에이전트 (OpenAI Skydive 대안)

## 1. 우선 적용 배경 및 기대 효과
- `freefall mcp`로 비서실장(`jarvis-luna-chief`, Claude Code)과 실행 팀(Codex)이 안전 게이트를 거쳐 화면을 관찰·조작 가능
- MIT 라이선스 무료 + 별도 API 키 없이 기존 Codex CLI(ChatGPT 플랜) 또는 로컬 모델(Ollama, LM Studio, vLLM), Anthropic/Gemini/OpenRouter 연동 가능
- macOS Accessibility 기반 Background 모드로 사용자 마우스 포인터를 빼앗지 않고 대상 앱 내부에서만 병렬 실행

## 2. JARVIS LUNA 11개 팀별 우선 적용 매트릭스
- **P0 (즉시):** `team-01-sourcing` (다이소몰 기본 HTML 반환 실패 5건 브라우저 우회 수집), `team-03-marketing` (다이소 상세페이지 고시표 캡처 3건 입력 대기 → `team-06-listing` 0/7 병목 연쇄 해소)
- **P1 (차순위):** `team-07-design` (Shopify 스토어 개설 2/12→3/12단계 UI 보조), `team-08-channel` (수동 입력 32건·노후 4건 토큰 갱신 보조)
- **P2 (선택):** `jarvis-luna-chief` (`freefall serve` + 로컬 한국어 음성 `whisper-local`로 허더 관제실 제어)
- **적용 제외:** `team-02-institution`, `team-04-pricing`, `team-05-legal` (차단 7건 OTC/Lab 잠금 유지), `team-09-robotics`, `team-10-knowledge`, `team-11-obsidian`

## 3. 설치 및 연동 (Apple Silicon Mac, macOS 14+)
- 원라인 설치: `curl -fsSL https://walidboulanouar.github.io/freefall/install.sh | sh` (또는 소스 빌드 `make app-stable`)
- 진단 및 데모: `freefall doctor`, `freefall run --provider fake:demo --decider local --text hi`
- 한국어 설정: `~/.config/freefall/config.toml`에 `stt_language = "ko"` 추가
- 연동: `freefall serve` (`ws://127.0.0.1:8765/v1/session`) + `freefall mcp`

## 4. 필수 보안 가드레일
- Private 모드 강제(작업 브라우저 외 영역 마스킹) + `--exclude-app`으로 비밀번호 관리자·메신저·금융/기밀 앱 제외
- 다이소·Shopify 전용 Chrome 프로필 분리
- 신규 작업은 반드시 `--dry-run` 검증 후 `Background` 모드 전환
- Shopify Publish, 결제, 삭제, 비밀번호 입력, 법률팀 차단 품목(OTC/Lab 7건) 등록은 자동 승인 금지(Herder Blocked 최상단 승인)
- 비상 정지: `ESC` 2회 연속 입력(완전 중단), 마우스/키보드 터치(일시 정지)
