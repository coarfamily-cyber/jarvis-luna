# JARVIS LUNA · Cloud Run `/api/chat` 프록시 배포 가이드 (B안)

브라우저가 `http://127.0.0.1:11434`를 직접 부르지 않고, `jarvis-luna-asi.cloud.run` 서버의 같은 오리진 **`POST /api/chat`**이 집 PC 자체 LLM(Ollama / OpenAI 호환)을 대신 호출해 응답을 내려주는 구조입니다. 모바일·외부망에서도 HTTPS Mixed Content 차단 없이 바로 동작합니다.

---

## 1단계: 집 PC Ollama + Cloudflare Tunnel 연결 (HTTPS 주소 발급)

1. 집 PC에서 Ollama 실행 및 모델 확인:
   ```bash
   ollama serve
   ollama pull qwen2.5:7b
   ```
2. Cloudflare Tunnel(`cloudflared`)로 로컬 Ollama(`127.0.0.1:11434`)를 HTTPS 터널로 공개합니다:
   ```bash
   cloudflared tunnel --url http://127.0.0.1:11434
   ```
3. 출력된 `https://<랜덤>.trycloudflare.com` (또는 고정 커스텀 도메인)을 아래 `LLM_BASE_URL` 값으로 사용합니다.  
   *(주의: 무인증 터널 대신 가능하면 고정 도메인 + Cloudflare Access/API 키 헤더를 권장합니다.)*

---

## 2단계: Cloud Run 배포 (`server.js` + `Dockerfile` + `jarvis-asi-chat.html`)

세 파일(`server.js`, `Dockerfile`, `jarvis-asi-chat.html`)을 한 폴더에 두고 실행합니다:

```bash
gcloud run deploy jarvis-luna-asi \
  --source . \
  --region asia-northeast3 \
  --allow-unauthenticated \
  --set-env-vars "LLM_BASE_URL=https://<터널주소>,LLM_MODEL=qwen2.5:7b" \
  --set-env-vars "LLM_API_KEY=<선택_비워도됨>"
```

---

## 3단계: 동작 확인 및 롤백

1. 헬스 체크 확인:
   ```bash
   curl https://jarvis-luna-asi.cloud.run/healthz
   # 기대 응답: {"ok":true,"llm_configured":true,"model":"qwen2.5:7b","uptime_s":...}
   ```
2. 채팅 테스트: `https://jarvis-luna-asi.cloud.run/` 접속 후 버튼 없이 바로 메시지 입력 → Enter.
   - 터널이나 집 PC가 꺼져 있어도 팝업 없이 **한 줄 안내 + 내장 추론 폴백**으로 대화가 끊기지 않습니다.
3. 롤백:
   ```bash
   gcloud run services update-traffic jarvis-luna-asi --region asia-northeast3 --to-revisions=PREVIOUS_REVISION=100
   ```
