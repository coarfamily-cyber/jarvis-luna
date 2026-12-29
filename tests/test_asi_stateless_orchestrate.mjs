#!/usr/bin/env node
/**
 * JARVIS LUNA · Firestore 자격증명 없는 호스팅(Render 무료 등) 오케스트레이션 회귀 테스트
 *
 * 검증 범위:
 *  1) asi-server/server.js · /api/asi/orchestrate
 *     - FIREBASE_SERVICE_ACCOUNT_JSON·ADC 자격증명이 없는 환경을 재현했을 때
 *       Firestore 읽기/쓰기를 시도하지 않고(무상태) 200 JSON + 실제 자유 대화 응답을 반환하는지
 *       (기존 "멀티 에이전트 오케스트레이션 처리 중 오류가 발생했습니다." 500 문구가 사라졌는지)
 *     - 저장 필드: persisted=false · storageMode='stateless' · id=null
 *     - 5단계 파이프라인(Shield → RAG → MoE → Synthesizer → Critic)이 모두 기록되는지
 *     - 인증 경계 유지: 토큰 없음/잘못된 토큰은 기존처럼 401 (Bearer 검증 무력화 금지)
 *  2) asi-server/src/app.js · runMultiAgentOrchestrator
 *     - 서버가 500 또는 네트워크 오류로 실패해도 막다른 오류 문구 대신
 *       route:'agents' 로컬 자유 대화 응답(개인 기억 RAG·온톨로지 포함)을 반환하는지
 *     - 서버 무상태 200 응답(finalAnswer)은 그대로 클라이언트 응답으로 전달되는지
 *
 * 실행: node tests/test_asi_stateless_orchestrate.mjs
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import vm from 'node:vm';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { resolveRouteMode } from '../asi-server/src/auto-router.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const serverSrc = fs.readFileSync(path.join(ROOT, 'asi-server', 'server.js'), 'utf8');
const hubApp = fs.readFileSync(path.join(ROOT, 'asi-server', 'src', 'app.js'), 'utf8');
const staticIndex = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const staticChat = fs.readFileSync(path.join(ROOT, 'jarvis-asi-chat.html'), 'utf8');

/* ================= 0. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes('function ensureFirestoreCredential()'), 'server.js must probe Firestore credential once');
assert.ok(serverSrc.includes('storageMode: storageCredentialReady ? \'firestore\' : \'stateless\''), 'orchestrate must report storage mode');
assert.ok(serverSrc.includes('stateless-orchestrate-fallback'), 'health must expose stateless-orchestrate-fallback capability');
assert.ok(serverSrc.includes('const decoded = await adminAuth.verifyIdToken(idToken);'), 'requireAuth must keep verifying Firebase ID tokens');
assert.ok(hubApp.includes('function buildLocalMultiAgentReply(cleanText, traceId, reason)'), 'app.js must define local multi-agent fallback');
assert.equal(staticIndex, staticChat, 'index.html and jarvis-asi-chat.html must stay byte-identical');

/* ================= 1. 무자격증명 환경 재현 후 서버 인프로세스 기동 ================= */
delete process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
// 이 회귀 테스트는 무키(템플릿) 환경을 재현한다 — Gemini 키가 셸에 있어도 외부 호출 없이 결정적으로 검증.
delete process.env.GEMINI_API_KEY;
process.env.GOOGLE_APPLICATION_CREDENTIALS = path.join(ROOT, 'tests', 'fixtures', '__no_such_adc_credential__.json');
process.env.HOST = '127.0.0.1';

const requireFromServer = createRequire(path.join(ROOT, 'asi-server', 'server.js'));
const authMod = requireFromServer('firebase-admin/auth');
const realGetAuth = authMod.getAuth;
authMod.getAuth = (appInstance) => {
  const realAuth = realGetAuth(appInstance);
  const originalVerify = realAuth.verifyIdToken.bind(realAuth);
  realAuth.verifyIdToken = async (idToken) => {
    if (idToken === 'stateless-test-valid-token') {
      return { uid: 'test-uid-stateless', email: 'test@example.com', name: '테스트 사용자' };
    }
    return originalVerify(idToken);
  };
  return realAuth;
};

const serverMod = requireFromServer('./server.js');
const server = await new Promise((resolve) => {
  const s = serverMod.app.listen(0, '127.0.0.1', () => resolve(s));
});
const port = server.address().port;

function request(method, urlPath, { token, body } = {}) {
  return new Promise((resolve, reject) => {
    const payload = body === undefined ? null : Buffer.from(JSON.stringify(body), 'utf8');
    const headers = {};
    if (payload) {
      headers['Content-Type'] = 'application/json';
      headers['Content-Length'] = payload.length;
    }
    if (token) headers.Authorization = 'Bearer ' + token;
    const req = http.request({ host: '127.0.0.1', port, path: urlPath, method, headers }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const raw = Buffer.concat(chunks).toString('utf8');
        let json = null;
        try {
          json = JSON.parse(raw);
        } catch (_) {
          json = null;
        }
        resolve({ status: res.statusCode, json, raw });
      });
    });
    req.on('error', reject);
    if (payload) req.write(payload);
    req.end();
  });
}

try {
  /* ---------- 1-1. /api/health ---------- */
  const health = await request('GET', '/api/health');
  assert.equal(health.status, 200, '/api/health must be 200');
  assert.equal(health.json.version, '2.9.6', 'health version must be 2.9.6');
  assert.equal(health.json.llmMode, 'template', 'health llmMode must be template without GEMINI_API_KEY');
  assert.ok(health.json.capabilities.includes('gemini-free-chat'), 'health must list gemini-free-chat');
  assert.ok(health.json.capabilities.includes('youtube-link-analysis'), 'health must list youtube-link-analysis');
  assert.ok(health.json.capabilities.includes('stateless-orchestrate-fallback'), 'health must list stateless-orchestrate-fallback');
  assert.equal(health.json.storageMode, 'stateless', 'health storageMode must be stateless without credentials');

  /* ---------- 1-2. 인증 경계 유지 ---------- */
  const noAuth = await request('POST', '/api/asi/orchestrate', { body: { prompt: '안녕' } });
  assert.equal(noAuth.status, 401, 'missing Bearer token must stay 401');
  const badAuth = await request('POST', '/api/asi/orchestrate', { token: 'abc.def.ghi', body: { prompt: '안녕' } });
  assert.equal(badAuth.status, 401, 'invalid Bearer token must stay 401');
  assert.ok(String(badAuth.json.error).includes('Invalid or expired'), 'invalid token must return the auth error');

  /* ---------- 1-3. 무자격증명 오케스트레이션 → 200 정상 자유 대화 응답 ---------- */
  const t0 = Date.now();
  const okRes = await request('POST', '/api/asi/orchestrate', {
    token: 'stateless-test-valid-token',
    body: { prompt: '오늘 할 일 우선순위를 정리해줘', traceId: 'JL-20261228-ABC123' },
  });
  const elapsedMs = Date.now() - t0;
  assert.equal(okRes.status, 200, 'orchestrate without Firestore credentials must return 200 (not 500)');
  const body = okRes.json;
  assert.equal(body.ok, true, 'orchestrate body.ok must be true');
  assert.equal(body.traceId, 'JL-20261228-ABC123', 'traceId must be echoed');
  assert.equal(body.storageMode, 'stateless', 'orchestrate must report stateless storage mode');
  assert.equal(body.persisted, false, 'orchestrate must report persisted=false when Firestore is skipped');
  assert.equal(body.id, null, 'orchestrate id must be null when server persistence is skipped');
  assert.equal(typeof body.finalAnswer, 'string', 'finalAnswer must be a string');
  assert.ok(body.finalAnswer.length > 40, 'finalAnswer must contain a real free-chat answer');
  assert.equal(
    body.finalAnswer.includes('오케스트레이션 처리 중 오류'),
    false,
    'finalAnswer must not contain the old dead-end error message'
  );
  assert.ok(body.finalAnswer.includes('[JARVIS LUNA 멀티 에이전트 자율 추론 브리핑'), 'finalAnswer must keep the multi-agent briefing format');
  assert.equal(body.llmMode, 'template-fallback', 'orchestrate must report template-fallback without GEMINI_API_KEY');
  assert.ok(body.finalAnswer.includes('GEMINI_API_KEY'), 'template answer must explain that GEMINI_API_KEY is not configured');
  assert.ok(body.finalAnswer.includes('무상태(stateless)'), 'finalAnswer must disclose stateless mode');
  assert.ok(body.finalAnswer.includes('오늘 할 일 우선순위를 정리해줘'), 'finalAnswer must reference the user prompt');
  assert.deepEqual(
    body.steps.map((s) => s.agent),
    ['Shield Agent', 'RAG Memory Agent', 'MoE Router Agent', 'Synthesizer Agent', 'Critic & Gate Agent'],
    'all five orchestration agents must run without Firestore credentials'
  );
  assert.ok(body.steps[1].summary.includes('무상태 모드'), 'RAG step must state it was skipped in stateless mode');
  assert.ok(body.steps[1].summary.includes('개인 기억/온톨로지 회수 생략'), 'RAG step must not claim memories were retrieved');
  assert.equal(typeof body.confidence, 'number', 'confidence must be numeric');
  assert.ok([0, 1, 2].includes(body.gate), 'gate must be 0/1/2');

  // 기억·온톨로지 도메인 라우팅에서도 0건 교차점검 같은 허위 문구 없이 안내
  const memRes = await request('POST', '/api/asi/orchestrate', {
    token: 'stateless-test-valid-token',
    body: { prompt: '개인 기억과 프로젝트 현황을 정리해줘', traceId: 'JL-20261228-MEMORY' },
  });
  assert.equal(memRes.status, 200, 'memory-domain orchestrate must return 200');
  assert.ok(memRes.json.finalAnswer.includes('건너뛰었습니다'), 'memory-domain stateless answer must say memory lookup was skipped');
  assert.equal(memRes.json.finalAnswer.includes('교차 점검했습니다'), false, 'must not claim memories were checked when skipped');

  // 빈 프롬프트는 기존처럼 400
  const emptyRes = await request('POST', '/api/asi/orchestrate', {
    token: 'stateless-test-valid-token',
    body: { prompt: '   ' },
  });
  assert.equal(emptyRes.status, 400, 'empty prompt must stay 400');

  /* ================= 2. 클라이언트 fallback (app.js VM 추출 실행) ================= */
  const PARSER_START = hubApp.indexOf('// MEMORY_SAVE_PARSER_START');
  const PARSER_END = hubApp.indexOf('// MEMORY_SAVE_PARSER_END');
  assert.ok(PARSER_START >= 0 && PARSER_END > PARSER_START, 'MEMORY_SAVE parser block must exist');
  const parserSrc = hubApp.slice(PARSER_START, PARSER_END);

  const HANDLER_START = hubApp.indexOf('async function handleRuleCommand(cleanText, traceId) {');
  const HANDLER_END = hubApp.indexOf('/* ================= Safe DOM Renderers (Zero innerHTML) ================= */');
  assert.ok(HANDLER_START >= 0 && HANDLER_END > HANDLER_START, 'handleRuleCommand..routeMessage block must exist');
  const handlerSrc = hubApp.slice(HANDLER_START, HANDLER_END);
  assert.ok(handlerSrc.includes('function buildLocalMultiAgentReply('), 'fallback builder must live in the extracted handler block');

  const switchTabs = [];
  let fetchBehavior = null;
  const seedMemories = [
    { tier: 'semantic', text: 'POSCO-M 대시보드 배포 규칙은 야간 배포 금지' },
    { tier: 'episodic', text: '오늘 점심 메뉴는 김치찌개' },
  ];
  const seedOntology = [{ status: '확인필요', title: '대시보드 배포 점검', owner: '수뽕' }];

  const sandbox = {
    console,
    setTimeout,
    clearTimeout,
    URL,
    resolveRouteMode,
    ROUTE_TEXT: {
      auto: '자동',
      rules: '규칙즉시',
      agents: '멀티에이전트',
      relay: '집PC릴레이',
      local: '로컬LLM',
      api: '외부API',
    },
    window: { location: { href: 'https://jarvis-luna.onrender.com/', protocol: 'https:' } },
    auth: { currentUser: null },
    countMemoryTiers: () => ({ episodic: 0, semantic: 0, procedural: 0 }),
    saveMemoryRecord: async () => null,
    selfAudit: () => ({ passed: 0, failed: 0, total: 0, checks: [] }),
    renderAuditPane: () => {},
    openResetModal: () => {},
    switchTab: (tab) => {
      switchTabs.push(tab);
    },
    updateModeButtons: () => {},
    ensureSignedIn: async () => ({ getIdToken: async () => 'stateless-test-valid-token' }),
    fetch: async (url) => {
      if (String(url).includes('/api/asi/guest-token')) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            token: 'guest-token-g_clientstub.1700000000000.stub-signature',
            guestId: 'g_clientstub',
            expiresAt: new Date(Date.now() + 86400000).toISOString(),
          }),
        };
      }
      return fetchBehavior();
    },
  };

  const script = `
let currentMode = 'auto';
let lastAutoRoute = '';
const autoRoutedTraces = new Set();
const sessionConfig = { localUrl: '', localModel: 'qwen2.5:7b', apiUrl: '', apiModel: 'gemini-2.5-flash', apiKey: '' };
let localLlmActivated = false;
let relayNodes = [];
let selectedRelayNodeId = '';
let memories = ${JSON.stringify(seedMemories)};
let ontologyItems = ${JSON.stringify(seedOntology)};
let agentRuns = [];
let trainingRuns = [];
let shieldLogs = [];
let moeSnapshot = null;
let currentUser = null;
${parserSrc}
${handlerSrc}
globalThis.__api = {
  handleRuleCommand,
  routeMessage,
  classifyAutoMode,
  runMultiAgentOrchestrator,
  setMode(m) { currentMode = m; },
  setMemories(list) { memories = list; },
  setOntology(list) { ontologyItems = list; },
};
`;
  vm.runInNewContext(script, sandbox);
  const api = sandbox.__api;

  const FORBIDDEN_DEAD_END = ['멀티 에이전트 오케스트레이션 오류', '오케스트레이션 처리 중 오류', '자유 대화 추론 오류'];

  // 2-1. 서버 500(기존 Render 실패 문구) → 로컬 fallback 응답
  fetchBehavior = () => ({
    ok: false,
    status: 500,
    json: async () => ({ error: '멀티 에이전트 오케스트레이션 처리 중 오류가 발생했습니다.' }),
  });
  api.setMode('agents');
  const fallback500 = await api.routeMessage('POSCO-M 대시보드 배포 규칙 알려줘', 'JL-20261228-FALL01');
  assert.equal(fallback500.route, 'agents', 'fallback must keep route agents');
  assert.ok(fallback500.text.includes('[JARVIS LUNA 멀티 에이전트 로컬 추론'), 'fallback must identify itself as local inference');
  assert.ok(fallback500.text.includes('POSCO-M 대시보드 배포 규칙 알려줘'), 'fallback must reference the prompt');
  assert.ok(fallback500.text.includes('연관 개인 기억'), 'fallback must attach local memory RAG hits');
  assert.ok(fallback500.text.includes('[semantic]'), 'fallback RAG hit must carry the memory tier');
  assert.ok(fallback500.text.includes('확인필요'), 'fallback must attach active ontology items');
  assert.ok(fallback500.text.includes('확인 포인트'), 'fallback must give actionable guidance');
  assert.equal(fallback500.gate, 0, 'fallback with RAG hits must use gate 0');
  for (const phrase of FORBIDDEN_DEAD_END) {
    assert.equal(fallback500.text.includes(phrase), false, `fallback text must not contain dead-end phrase: ${phrase}`);
  }
  assert.ok(switchTabs.includes('agents'), 'fallback must keep the agents tab active');

  // 2-2. 네트워크 오류 + 저장된 기억/온톨로지 없음 → 인사에도 정상 응답
  fetchBehavior = () => Promise.reject(new Error('Failed to fetch'));
  api.setMemories([]);
  api.setOntology([]);
  const fallbackNet = await api.routeMessage('안녕 반가워', 'JL-20261228-FALL02');
  assert.equal(fallbackNet.route, 'agents', 'network fallback must keep route agents');
  assert.ok(fallbackNet.text.includes('안녕하세요!'), 'greeting fallback must greet back');
  assert.ok(fallbackNet.text.includes('로컬 추론'), 'greeting fallback must be a local inference reply');
  assert.equal(fallbackNet.gate, 1, 'fallback without RAG hits must use gate 1');
  for (const phrase of FORBIDDEN_DEAD_END) {
    assert.equal(fallbackNet.text.includes(phrase), false, `network fallback must not contain dead-end phrase: ${phrase}`);
  }

  // 2-3. 서버 무상태 200 응답 → 클라이언트가 finalAnswer 를 그대로 표시
  fetchBehavior = () => ({ ok: true, status: 200, json: async () => body });
  const serverOkReply = await api.routeMessage('오늘 할 일 우선순위를 정리해줘', 'JL-20261228-ABC123');
  assert.equal(serverOkReply.route, 'agents', 'stateless server reply must keep route agents');
  assert.equal(serverOkReply.text, body.finalAnswer, 'client must show the stateless server finalAnswer as-is');
  assert.equal(serverOkReply.gate, body.gate, 'client must forward the server gate');

  console.log(
    `ASI stateless orchestrate verification PASS: no-credential 200 free chat (${elapsedMs}ms, 5 agents, persisted=false) · auth 401 boundary kept · client fallback on 500/network OK · stateless 200 passthrough OK`
  );
} finally {
  await new Promise((resolve) => server.close(resolve));
}
process.exit(0);
