/* JARVIS LUNA · Auto Intent Router (pure helpers · no DOM / no network)
 *
 * ✨ 자동 모드에서 채팅 입력의 의도를 판별해 실제 라우트(rules/relay/api/local/agents)를 고릅니다.
 * 수동 모드(rules/agents/relay/local/api)를 명시적으로 고른 경우에는 이 판별을 사용하지 않습니다.
 */

export const AUTO_ROUTE_MODES = ['rules', 'relay', 'api', 'local', 'agents'];

// 즉시 실행 규칙 명령(시스템 명령) 패턴: 슬래시 명령, 자연어 기억 저장
//  - 구분자로 공백 외 `:`/`：` 허용, 존댓말 `-요` 허용 (JL-AUTO-006·007)
const SYSTEM_MEMORY_SAVE_RE = /^(?:기억해줘요?|기억해요?|메모해줘요?|메모해요?|규칙\s*기억(?:해요?)?|절차\s*기억(?:해요?)?)(?:[\s:：]|$)/;

// 로컬 LLM 연결 상태 점검 질의 (정적 페이지 isLocalConnectQuery와 동등 · JL-AUTO-028)
//  - 꺼졌/꺼진 상태 질의 포함, 실행 요청("로컬 모델로 요약해줘")은 제외 (JL-HOLD2-010)
const LOCAL_CONNECT_QUERY_RE = /^(?:로컬|127\.0\.0\.1|localhost)\s*(?:서버|llm|모델)?\s*(?:연결|연동|상태|준비|됐|되었|켜|꺼졌|꺼진|확인)/i;

export function isLocalConnectQuery(cleanText) {
  const text = String(cleanText == null ? '' : cleanText).trim();
  if (!text || text.length > 40) return false;
  if (text === '/연결' || text === '/로컬') return true;
  return LOCAL_CONNECT_QUERY_RE.test(text);
}

export function isSystemRuleCommand(cleanText) {
  const text = String(cleanText == null ? '' : cleanText).trim();
  if (!text) return false;
  if (text.startsWith('/')) return true;
  if (SYSTEM_MEMORY_SAVE_RE.test(text)) return true;
  return false;
}

export function hasExternalUrl(cleanText) {
  const text = String(cleanText == null ? '' : cleanText);
  return /https?:\/\/[^\s]+/i.test(text) || /\b(?:youtu\.be|youtube\.com|github\.com)\/[\w.#?=&%-]+/i.test(text);
}

// 집 PC 릴레이 작업 의도 (코드·파일·수정·적용·실행·git·경로·읽어·로컬 등)
const RELAY_CLI_RE = /^(?:git|ls|cat|cd|pwd|npm|npx|yarn|pnpm|python3?|node|bash|sh|zsh|docker|kubectl|curl|wget|grep|rg|find|sed|awk|make|pytest|pip3?)\b/i;
const RELAY_ACTION_RE = /(수정|고쳐|고치|적용|실행|돌려|읽어|읽어줘|읽어봐|열어|열어줘|만들어|삭제|지워|추가해|설치|배포|커밋|푸시|패치|빌드|테스트|리팩터|저장해|옮겨|복사|검사|디버그|보여줘|봐줘|봐봐|살펴봐|fix|apply|run|edit|modify|patch|build|test|read|open|install|deploy|commit|push|exec)/i;
const RELAY_TARGET_RE = /(코드|파일|폴더|디렉터리|경로|스크립트|\.(?:js|mjs|cjs|ts|tsx|jsx|py|json|html|css|md|yml|yaml|sh|txt|log)\b|git\b|레포|repository|\brepo\b|저장소|브랜치|커밋|터미널|명령어|프로젝트|워크스페이스|workspace|로컬|집\s*pc|홈\s*pc|home\s*pc|서버|테스트|빌드|npm\b|python\b|node\b|bash\b|shell\b|diff\b|로그\b)/i;
const RELAY_IMPERATIVE_RE = /(실행해|수정해|고쳐줘|적용해|읽어줘|열어줘|패치해|배포해|커밋해|푸시해|테스트해|빌드해|설치해)/;
// 질문·설명 요청(예: "코드 적용 방법 알려줘", "어떻게 적용해?")은 집 PC 릴레이 작업이 아니다 (JL-AUTO-014)
// 한국어 개념 질문형 종결(뭔가요/뭐예요/무엇인가요/무엇인지 …)도 포함한다 — "git commit이 뭔가요?", "docker compose가 뭐예요?" (JL-HOLD-002·JL-HOLD2-006)
const RELAY_QUESTION_RE = /(방법|어떻게|어찌|알려줘|알려주세요|가르쳐|설명해|설명을|설명이|뜻|의미|차이|이유|궁금|뭔가요|뭐예요|뭐인가요|뭐죠|무엇인가요|무엇인지|무엇인가|뭔지|뭐인지)/;
// 우선순위·순서·방향을 묻는 복합 조언 질문형(예: "코드 리팩토링이랑 테스트 뭐부터 해야 해?")은 릴레이 작업이 아니다 (JL-HOLD-010)
//  - 실행 지시("리팩토링 실행해줘", "git push 해줘")는 이 가드에 걸리지 않는다.
const RELAY_ADVICE_QUESTION_RE = /(뭐부터|무엇부터|어디부터|뭘\s*먼저|뭐를\s*먼저|무엇을\s*먼저|뭐가\s*먼저|어떤\s*순서|순서가?\s*어떻게|어떻게\s*해야|어떻게\s*하면)/;
// 작업 맥락이 동반된 "찾아줘"만 릴레이 작업으로 본다 (JL-HOLD-011·JL-HOLD2-016)
//  - "좋은 자료 찾아줘", "최근 AI 뉴스 찾아줘" 같은 일반 탐색은 작업 맥락 토큰이 없어 제외(과교정 방지).
const RELAY_SEARCH_ACTION_RE = /(찾아\s*(?:줘|봐|주세요))/;
const RELAY_WORK_CONTEXT_RE = /(코드|버그|에러|오류|로그|파일|함수|메서드|모듈|변수|원인|커밋|테스트|스크립트|빌드|리팩토|리팩터|디버그|예외|스택\s*트레이스|traceback|exception|\.(?:js|mjs|cjs|ts|tsx|jsx|py|json|html|css|md|yml|yaml|sh|txt)\b|git\b|레포|저장소|브랜치|터미널|명령어|diff\b|소스|클래스|쿼리|sql)/i;
// 현황·상태 등 정보 조회를 단순히 "보여줘"로 요청하는 문장은 릴레이 작업이 아니다 (JL-AUTO-013)
const RELAY_INFO_QUERY_RE = /(현황|상태|개요|요약|목록|진행\s*(?:상황|상태|률|현황)|리포트|보고서)/;
const RELAY_SHOW_RE = /(보여줘|보여\s*줘|보여주세요|보여줘요)/;

export function isRelayWorkIntent(cleanText) {
  const text = String(cleanText == null ? '' : cleanText).trim();
  if (!text) return false;
  if (RELAY_QUESTION_RE.test(text) || RELAY_ADVICE_QUESTION_RE.test(text)) return false;
  if (RELAY_INFO_QUERY_RE.test(text) && RELAY_SHOW_RE.test(text) && !RELAY_IMPERATIVE_RE.test(text)) return false;
  if (RELAY_CLI_RE.test(text)) return true;
  if (RELAY_TARGET_RE.test(text) && RELAY_ACTION_RE.test(text)) return true;
  // "찾아줘"는 작업 맥락 토큰이 함께 있을 때만 릴레이 작업(조건부) — 일반 탐색 질의 오탐 방지
  if (RELAY_SEARCH_ACTION_RE.test(text) && RELAY_WORK_CONTEXT_RE.test(text)) return true;
  if (RELAY_IMPERATIVE_RE.test(text)) return true;
  return false;
}

/**
 * 자동 의도 판별.
 * ctx: {
 *   relayOnline: boolean,        // 집 PC 릴레이 노드 중 실제 온라인(lastSeenAt < 35s) 존재
 *   apiConfigured: boolean,      // 외부 API URL + 키 설정됨
 *   localActivated: boolean,     // 사용자가 로컬 LLM을 명시적으로 활성화/성공한 적 있음
 *   localUrl: string,            // 로컬 LLM URL
 *   hasRulesUrlLookup: boolean,  // 규칙 즉시 모드가 YouTube/GitHub URL 실시간 조회를 직접 처리하는지
 * }
 */
export function classifyAutoMode(cleanText, ctx = {}) {
  const text = String(cleanText == null ? '' : cleanText).trim();
  if (!text) return 'rules';

  // 1) 슬래시 명령·기억 저장 같은 시스템 명령은 항상 규칙 즉시
  if (isSystemRuleCommand(text)) return 'rules';

  // 1-b) 로컬 연결 상태 점검 질의는 규칙 즉시(연결 점검 응답) — 정적 페이지와 동일 계약 (JL-AUTO-028)
  if (isLocalConnectQuery(text)) return 'rules';

  // 2) 집 PC 릴레이가 실제 온라인일 때만 작업 의도를 릴레이로 보냄
  if (ctx.relayOnline && isRelayWorkIntent(text)) return 'relay';

  // 3) URL 포함 입력: 규칙 즉시 URL 조회가 있으면 규칙으로, 없으면 외부 API(설정 시) 또는 다음 라우트로
  const hasUrl = hasExternalUrl(text);
  if (hasUrl && ctx.hasRulesUrlLookup) return 'rules';
  if (ctx.apiConfigured) return 'api';

  // 4) 로컬 LLM: 사용자가 명시적으로 활성화한 경우에만 자동 선택(미연결 에러 방지)
  if (ctx.localActivated && String(ctx.localUrl || '').trim()) return 'local';

  // 5) 그 외 자연어 질문·분석·대화·설계·요청 → 멀티 에이전트(없으면 호출부 기본값)
  if (ctx.defaultMode) return ctx.defaultMode;
  return 'agents';
}

/**
 * 현재 선택한 라우터 모드가 자동일 때만 의도 판별을 적용하고,
 * 수동 모드(rules/agents/relay/local/api)는 그대로 유지합니다.
 */
export function resolveRouteMode(currentMode, cleanText, ctx = {}) {
  if (currentMode === 'auto') {
    return { mode: classifyAutoMode(cleanText, ctx), autoRouted: true };
  }
  return { mode: currentMode, autoRouted: false };
}
