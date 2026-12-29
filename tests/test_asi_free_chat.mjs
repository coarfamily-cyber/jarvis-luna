#!/usr/bin/env node
/**
 * JARVIS LUNA · 고정 명령 미매칭 fallback 제거 · 자유 대화 자동 위임 회귀 테스트
 *
 * 검증 범위:
 *  1) asi-server/src/app.js · asi-server/public/index.html · index.html · jarvis-asi-chat.html 에
 *     "고정 명령을 찾지 못했습니다" / "상단 라우터에서 [멀티 에이전트] 선택 후 전송하세요" 같은
 *     버튼 전환 강요 fallback 문구가 남아 있지 않은지
 *  2) Cloud Hub handleRuleCommand/routeMessage (VM 추출 실행)
 *     - 규칙 즉시(rules) 모드에서 명시적 명령에 걸리지 않는 자유 자연어("아직버튼 눌러야되나?")는
 *       고정 명령 오류 대신 버튼 없이 runMultiAgentOrchestrator 로 위임되어 자유 대화로 처리되는지
 *     - 자동(auto) 모드에서도 같은 자연어가 classifyAutoMode → agents → 멀티 에이전트로 처리되는지
 *     - 슬래시 명령(/상태)과 기억 저장("기억해줘 ...")은 기존처럼 규칙 즉시로 동작하는지
 *     - 등록되지 않은 슬래시 명령은 /도움말 안내만 반환하고 "고정 명령" 문구를 쓰지 않는지
 *
 * 실행: node tests/test_asi_free_chat.mjs
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { resolveRouteMode, classifyAutoMode as classifyRouterAutoMode } from '../asi-server/src/auto-router.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const hubApp = fs.readFileSync(path.join(ROOT, 'asi-server', 'src', 'app.js'), 'utf8');
const hubHtml = fs.readFileSync(path.join(ROOT, 'asi-server', 'public', 'index.html'), 'utf8');
const staticIndex = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const staticChat = fs.readFileSync(path.join(ROOT, 'jarvis-asi-chat.html'), 'utf8');

/* ================= 1. 버튼 전환 강요 fallback 문구 제거 확인 ================= */
const FORBIDDEN = [
  '고정 명령을 찾지 못했습니다',
  '해당하는 고정 명령',
  '상단 라우터에서 [멀티 에이전트] 선택 후 전송하세요',
  '상단 라우터에서 [멀티 에이전트]를 선택하고',
];
for (const phrase of FORBIDDEN) {
  assert.equal(hubApp.includes(phrase), false, `asi-server/src/app.js must not contain: ${phrase}`);
  assert.equal(hubHtml.includes(phrase), false, `asi-server/public/index.html must not contain: ${phrase}`);
  assert.equal(staticIndex.includes(phrase), false, `index.html must not contain: ${phrase}`);
  assert.equal(staticChat.includes(phrase), false, `jarvis-asi-chat.html must not contain: ${phrase}`);
}
assert.equal(staticIndex, staticChat, 'index.html and jarvis-asi-chat.html must stay byte-identical');

/* ================= 2. Cloud Hub 추출 실행 준비 ================= */
const PARSER_START = hubApp.indexOf('// MEMORY_SAVE_PARSER_START');
const PARSER_END = hubApp.indexOf('// MEMORY_SAVE_PARSER_END');
assert.ok(PARSER_START >= 0 && PARSER_END > PARSER_START, 'MEMORY_SAVE parser block must exist');
const parserSrc = hubApp.slice(PARSER_START, PARSER_END);

const HANDLER_START = hubApp.indexOf('async function handleRuleCommand(cleanText, traceId) {');
const HANDLER_END = hubApp.indexOf('/* ================= Safe DOM Renderers (Zero innerHTML) ================= */');
assert.ok(HANDLER_START >= 0 && HANDLER_END > HANDLER_START, 'handleRuleCommand..routeMessage block must exist');
const handlerSrc = hubApp.slice(HANDLER_START, HANDLER_END);

const orchestrateCalls = [];
const savedMemoryCalls = [];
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
  window: { location: { href: 'https://jarvis-luna-asi.cloud.run/', protocol: 'https:' } },
  auth: { currentUser: null },
  countMemoryTiers: () => ({ episodic: 0, semantic: 0, procedural: 0 }),
  saveMemoryRecord: async (tier, body) => {
    savedMemoryCalls.push({ tier, body });
    return { text: body, hash: 'abcd1234', tier };
  },
  selfAudit: () => ({ passed: 0, failed: 0, total: 0, checks: [] }),
  renderAuditPane: () => {},
  openResetModal: () => {},
  switchTab: () => {},
  updateModeButtons: () => {},
  ensureSignedIn: async () => ({ getIdToken: async () => 'test-id-token' }),
  fetch: async (url, opts) => {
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
    if (String(url).includes('/api/asi/orchestrate')) {
      const body = JSON.parse((opts && opts.body) || '{}');
      orchestrateCalls.push(body);
      return {
        ok: true,
        status: 200,
        json: async () => ({
          finalAnswer: `자유 대화 응답: ${body.prompt}`,
          gate: 0,
        }),
      };
    }
    return { ok: false, status: 503, json: async () => ({ error: 'stub' }) };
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
let memories = [];
let ontologyItems = [];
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
  setMode(m) { currentMode = m; },
  getMode() { return currentMode; },
  getLastAutoRoute() { return lastAutoRoute; },
};
`;
vm.runInNewContext(script, sandbox);
const api = sandbox.__api;
assert.ok(api && typeof api.handleRuleCommand === 'function', 'extracted Cloud Hub handlers must load');
assert.ok(api && typeof api.routeMessage === 'function', 'extracted routeMessage must load');

/* ================= 3. 회귀 테스트 ================= */
const TID = 'JL-20261228-FREECHAT';

// 3-1. 규칙 즉시(rules) 모드 + 자유 자연어 → 멀티 에이전트 자유 대화 자동 위임
api.setMode('rules');
const manualRulesReply = await api.routeMessage('아직버튼 눌러야되나?', TID + '-1');
assert.equal(manualRulesReply.route, 'agents', 'manual rules mode natural language must delegate to agents');
assert.equal(manualRulesReply.text.includes('고정 명령'), false, 'must not return fixed-command fallback text');
assert.equal(manualRulesReply.text.includes('에 해당하는 고정 명령'), false, 'must not mention fixed commands');
assert.ok(manualRulesReply.text.includes('자유 대화 응답: 아직버튼 눌러야되나?'), 'must return multi-agent free chat answer');
assert.equal(orchestrateCalls.length, 1, 'runMultiAgentOrchestrator must call /api/asi/orchestrate once');
assert.equal(orchestrateCalls[0].prompt, '아직버튼 눌러야되나?', 'orchestrate prompt must be the natural language input');
assert.equal(orchestrateCalls[0].traceId, TID + '-1', 'orchestrate traceId must be forwarded');

// 3-2. handleRuleCommand 직접 호출도 동일하게 위임
const directReply = await api.handleRuleCommand('아직버튼 눌러야되나?', TID + '-2');
assert.equal(directReply.route, 'agents', 'handleRuleCommand(natural language) must delegate to agents');
assert.equal(orchestrateCalls.length, 2, 'direct handleRuleCommand must delegate to orchestrator');

// 3-3. 자동(auto) 모드 + 자유 자연어 → classifyAutoMode → agents
assert.equal(classifyRouterAutoMode('아직버튼 눌러야되나?', {}), 'agents', 'auto-router natural language must classify as agents');
api.setMode('auto');
const autoReply = await api.routeMessage('아직버튼 눌러야되나?', TID + '-3');
assert.equal(autoReply.route, 'agents', 'auto mode natural language must route to agents');
assert.equal(autoReply.autoFrom, 'auto', 'auto mode reply must carry auto provenance');
assert.equal(autoReply.text.includes('고정 명령'), false, 'auto mode must not return fixed-command fallback text');

// 3-4. 명시적 슬래시 명령·기억 저장은 기존처럼 규칙 즉시 유지
api.setMode('rules');
const statusReply = await api.routeMessage('/상태', TID + '-4');
assert.equal(statusReply.route, 'rules', '/상태 must stay rules');
assert.ok(statusReply.text.includes('[JARVIS LUNA Personal ASI 상태]'), '/상태 must return status summary');

const memReply = await api.routeMessage('기억해줘 아직버튼 눌러야되나?', TID + '-5');
assert.equal(memReply.route, 'rules', 'natural memory save must stay rules');
assert.equal(savedMemoryCalls.length, 1, 'memory save must call saveMemoryRecord once');
assert.equal(savedMemoryCalls[0].body, '아직버튼 눌러야되나?', 'memory save body must be the pure content');
assert.ok(memReply.text.includes('에피소드 기억에 영구 저장했습니다'), 'memory save must confirm storage');

// 3-5. 등록되지 않은 슬래시 명령 → /도움말 안내만 반환(고정 명령 문구 없음)
const unknownSlash = await api.routeMessage('/존재하지않는명령', TID + '-6');
assert.equal(unknownSlash.route, 'rules', 'unknown slash must stay rules');
assert.equal(unknownSlash.gate, 1, 'unknown slash must be gate 1');
assert.ok(unknownSlash.text.includes('/도움말'), 'unknown slash must guide to /도움말');
assert.equal(unknownSlash.text.includes('고정 명령'), false, 'unknown slash must not mention fixed commands');

// 3-6. 인사는 기존처럼 규칙 즉시 인사 응답(버튼 선택 강요 없음)
const helloReply = await api.routeMessage('안녕 반가워', TID + '-7');
assert.equal(helloReply.route, 'rules', 'greeting must stay rules');
assert.equal(helloReply.text.includes('[멀티 에이전트] 모드에서'), false, 'greeting must not force mode button selection');
assert.equal(helloReply.text.includes('고정 명령'), false, 'greeting must not mention fixed commands');

console.log(
  `ASI free-chat verification PASS: fixed-command fallback removed, rules-mode natural language delegated to multi-agent (${orchestrateCalls.length} orchestrate calls), slash commands & memory save preserved`
);
