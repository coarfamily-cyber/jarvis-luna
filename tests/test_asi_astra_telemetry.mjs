#!/usr/bin/env node
/**
 * JARVIS LUNA · Astra 6.3 관제 HUD — Branch Memory + Telemetry 실데이터 회귀 테스트
 *
 * 검증 범위(모든 수치는 실제 서버 런타임에서만 나와야 하며 가짜 값은 0건이어야 한다):
 *  1) 정적 계약 — health capability 'astra-telemetry-branch-memory' · GET /api/asi/telemetry ·
 *     링 버퍼 상한(80 traces / 50 branch-memory) · HUD 프론트엔드(index.html/styles.css/app.js) 연결
 *  2) 콜드 스타트 정직한 0 — /api/asi/telemetry가 total 0·byModel {}·빈 recentTraces/branchMemory·
 *     빈 상태 문구를 반환하고 더미 GEMINI/GitHub 비밀값을 절대 노출하지 않는다.
 *  3) 실제 /api/asi/orchestrate 호출(light/strong tier)이 totals · byModel · byTier · recentTraces를
 *     실제 latency/model/tier/skills로 갱신하며 프롬프트 원문은 텔레메트리에 남기지 않는다.
 *  4) 코드 게이트 실패 → 1회 자가수정 재시도 성공:
 *     - attempt 1 실패(status:'failed', stage:'always-true', attempt:1) + 재시도 해소(status:'resolved',
 *       resolvedByRetry:true, attempt:2) 두 기록이 newest-first로 branchMemory에 남는다.
 *     - JS 구문 오류 1차 실패는 stage:'syntax'로 분류된다.
 *  5) 계속 실패 → attempt 1 'failed' + attempt 2 'blocked'(resolvedByRetry:false) 기록, 0 GitHub 변경.
 *  6) 링 버퍼 상한(80/50)·응답 슬라이스(12/15)·이유 문자열 정제(비밀값/URL 제거)·에이전트 배열 고정.
 *
 * 실행: node tests/test_asi_astra_telemetry.mjs
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const serverPath = path.join(ROOT, 'asi-server', 'server.js');
const serverSrc = fs.readFileSync(serverPath, 'utf8');
const hubAppSrc = fs.readFileSync(path.join(ROOT, 'asi-server', 'src', 'app.js'), 'utf8');
const hubHtmlSrc = fs.readFileSync(path.join(ROOT, 'asi-server', 'public', 'index.html'), 'utf8');
const hubCssSrc = fs.readFileSync(path.join(ROOT, 'asi-server', 'public', 'styles.css'), 'utf8');

// 테스트 전용 합성 키(실제 키 아님) — 실제 환경변수 값은 절대 출력하지 않는다.
const DUMMY_GEMINI_KEY = 'test-dummy-gemini-astra-telemetry-key-0123456789abcdef';
const DUMMY_GITHUB_TOKEN = ['ghp', 'DummyGitHubTokenAstraTelemetry', '0123456789abcdefghij'].join('_');
const PROMPT_SECRET_MARKER = 'ASTRA_PROMPT_PRIVATE_MARKER_9137';

/* ================= 1. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes("'astra-telemetry-branch-memory'"), 'health capabilities must include astra-telemetry-branch-memory');
assert.ok(serverSrc.includes('function recordBranchMemoryEntry('), 'server.js must define recordBranchMemoryEntry');
assert.ok(serverSrc.includes('function recordAstraTelemetryTrace('), 'server.js must define recordAstraTelemetryTrace');
assert.ok(serverSrc.includes('function buildAstraTelemetrySnapshot('), 'server.js must define buildAstraTelemetrySnapshot');
assert.ok(serverSrc.includes("app.get('/api/asi/telemetry'"), 'server.js must expose GET /api/asi/telemetry');
assert.ok(serverSrc.includes('const ASTRA_TRACE_RING_MAX = 80;'), 'trace ring buffer must be bounded to 80');
assert.ok(serverSrc.includes('const ASTRA_BRANCH_MEMORY_RING_MAX = 50;'), 'branch memory ring buffer must be bounded to 50');
assert.ok(serverSrc.includes('const ASTRA_RECENT_TRACES_RETURN = 12;'), 'telemetry must return last 12 traces');
assert.ok(serverSrc.includes('const ASTRA_BRANCH_MEMORY_RETURN = 15;'), 'telemetry must return last 15 branch memory entries');
assert.ok(serverSrc.includes("attemptStage = alwaysTrueCheckFailed ? 'always-true' : syntaxCheckFailed ? 'syntax' : 'quality-gate'"));
assert.ok(serverSrc.includes("'overwrite-shrink'"));
assert.equal(serverSrc.includes('?key='), false, 'API keys must never be placed in a URL query string');

// 프론트엔드 HUD 계약(가짜 수치 없이 /api/asi/telemetry 실데이터만 사용)
assert.ok(hubAppSrc.includes("fetch('/api/asi/telemetry'"), 'app.js must fetch /api/asi/telemetry');
assert.ok(hubAppSrc.includes('BRANCH MEMORY (Keep the failed path)'), 'app.js must render the Branch Memory section');
assert.ok(hubAppSrc.includes('MODEL & TIER SCOREBOARD'), 'app.js must render the model/tier scoreboard');
assert.ok(hubAppSrc.includes('SKILL → DATA FLOW → AGENT'), 'app.js must render the skill data flow traces');
assert.ok(hubAppSrc.includes("canvas.getContext('2d')"), 'HUD orb must use pure HTML5 canvas 2D (0 KRW, no libraries)');
assert.ok(hubAppSrc.includes('requestAnimationFrame'), 'HUD orb must use requestAnimationFrame');
assert.ok(hubAppSrc.includes('prefers-reduced-motion'), 'HUD orb must respect prefers-reduced-motion');
assert.equal(/\.innerHTML\s*=/.test(hubAppSrc), false, 'asi-server/src/app.js must never assign raw innerHTML');

for (const needle of [
  'id="astra-hud-strip"',
  'id="astra-orb"',
  'id="astra-orb-lg"',
  'id="astra-hud-panel"',
  'id="astra-branch-memory-list"',
  'id="astra-score-list"',
  'id="astra-flow-list"',
  'data-agent="router"',
  'data-agent="reason"',
  'data-agent="coder"',
  'data-agent="gate"',
  'BRANCH MEMORY',
  'Keep the failed path',
  'MODEL &amp; TIER SCOREBOARD',
  'SKILL → DATA FLOW → AGENT',
]) {
  assert.ok(hubHtmlSrc.includes(needle), `public/index.html must include ${needle}`);
}
// 기존 채팅 입력/전송/라우터/인증 계약은 그대로 유지
for (const needle of [
  'id="asi-form"',
  'id="asi-input"',
  'id="asi-send"',
  'id="asi-messages"',
  'id="btn-google-auth"',
  'data-mode="auto" aria-pressed="true"',
]) {
  assert.ok(hubHtmlSrc.includes(needle), `existing chat contract must remain in index.html: ${needle}`);
}
for (const color of ['#f0c05a', '#3ef0b4', '#8b7cf6', '.astra-hud-panel', '.astra-strip']) {
  assert.ok(hubCssSrc.includes(color), `styles.css must include Astra HUD token ${color}`);
}
const bundlePath = path.join(ROOT, 'asi-server', 'public', 'bundle.js');
if (fs.existsSync(bundlePath)) {
  const bundleSrc = fs.readFileSync(bundlePath, 'utf8');
  assert.ok(bundleSrc.includes('/api/asi/telemetry'), 'esbuild bundle.js must include /api/asi/telemetry');
  assert.ok(bundleSrc.includes('astra-hud-panel'), 'esbuild bundle.js must include the HUD panel wiring');
}

/* ================= 2. 테스트 환경 준비(무자격증명 + mock fetch) ================= */
const savedEnv = {};
for (const k of [
  'GEMINI_API_KEY',
  'GEMINI_MODEL',
  'GEMINI_STRONG_MODEL',
  'GITHUB_TOKEN',
  'GITHUB_ALLOWED_REPOS',
  'LLM_PROVIDER',
  'LLM_BASE_URL',
  'LLM_MODEL',
  'LLM_STRONG_MODEL',
  'LLM_API_KEY',
]) {
  savedEnv[k] = process.env[k];
  delete process.env[k];
}
delete process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
process.env.GOOGLE_APPLICATION_CREDENTIALS = path.join(ROOT, 'tests', 'fixtures', '__no_such_adc_credential__.json');
process.env.HOST = '127.0.0.1';

const fetchCalls = [];
let fetchHandler = async () => {
  throw new Error('unexpected fetch in test');
};
globalThis.fetch = async (url, options = {}) => {
  const record = {
    url: String(url),
    method: (options && options.method) || 'GET',
    headers: { ...((options && options.headers) || {}) },
    body: typeof (options && options.body) === 'string' ? options.body : '',
  };
  fetchCalls.push(record);
  return fetchHandler(record);
};
function resetFetch(handler) {
  fetchCalls.length = 0;
  fetchHandler = handler;
}
function modelFromUrl(url) {
  const m = String(url).match(/\/models\/([^:]+):generateContent/);
  return m ? decodeURIComponent(m[1]) : '';
}

const requireFromServer = createRequire(serverPath);
const authMod = requireFromServer('firebase-admin/auth');
const realGetAuth = authMod.getAuth;
authMod.getAuth = (appInstance) => {
  const realAuth = realGetAuth(appInstance);
  const originalVerify = realAuth.verifyIdToken.bind(realAuth);
  realAuth.verifyIdToken = async (idToken) => {
    if (idToken === 'astra-test-valid-token') {
      return { uid: 'test-uid-astra-hud', email: 'test@example.com', name: '테스트 사용자' };
    }
    return originalVerify(idToken);
  };
  return realAuth;
};

const serverMod = requireFromServer('./server.js');
const { app, recordBranchMemoryEntry, recordAstraTelemetryTrace, buildAstraTelemetrySnapshot, astraTelemetry } = serverMod;
for (const [name, fn] of Object.entries({ recordBranchMemoryEntry, recordAstraTelemetryTrace, buildAstraTelemetrySnapshot })) {
  assert.equal(typeof fn, 'function', `${name} must be exported for tests`);
}
assert.ok(astraTelemetry && typeof astraTelemetry === 'object', 'astraTelemetry state must be exported for ring-buffer tests');

const server = await new Promise((resolve) => {
  const s = app.listen(0, '127.0.0.1', () => resolve(s));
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
        resolve({ status: res.statusCode, headers: res.headers, json, raw });
      });
    });
    req.on('error', reject);
    if (payload) req.write(payload);
    req.end();
  });
}

function jsonResponse(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { 'content-type': 'application/json' } });
}
function geminiTextResponse(text) {
  return jsonResponse({
    candidates: [{ content: { role: 'model', parts: [{ text }] }, finishReason: 'STOP' }],
  });
}
function assertNoSecret(text, label) {
  assert.equal(String(text).includes(DUMMY_GEMINI_KEY), false, `secret Gemini key must never appear in ${label}`);
  assert.equal(String(text).includes(DUMMY_GITHUB_TOKEN), false, `GitHub token must never appear in ${label}`);
}

const VALID_TOKEN = 'astra-test-valid-token';

function makeGitHubHandler({ calls, prNumber = 231 }) {
  return async (rec) => {
    const u = new URL(rec.url);
    if (u.hostname !== 'api.github.com') throw new Error('unexpected GitHub mock host: ' + rec.url);
    calls.push(rec);
    const p = u.pathname;
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna') {
      return jsonResponse({ default_branch: 'main', full_name: 'coarfamily-cyber/jarvis-luna' }, 200);
    }
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna/git/ref/heads/main') {
      return jsonResponse({ ref: 'refs/heads/main', object: { sha: 'base-sha-astra' } }, 200);
    }
    if (rec.method === 'POST' && p === '/repos/coarfamily-cyber/jarvis-luna/git/refs') {
      const body = JSON.parse(rec.body);
      return jsonResponse({ ref: body.ref, object: { sha: body.sha } }, 201);
    }
    const contentsMatch = p.match(/^\/repos\/coarfamily-cyber\/jarvis-luna\/contents\/(.+)$/);
    if (contentsMatch) {
      const filePath = decodeURIComponent(contentsMatch[1]);
      if (rec.method === 'GET') return jsonResponse({ message: 'Not Found' }, 404);
      if (rec.method === 'PUT') {
        const body = JSON.parse(rec.body);
        if (!body.branch || body.branch === 'main' || body.branch === 'master') {
          throw new Error('PUT contents must never target main/master, got branch=' + body.branch);
        }
        return jsonResponse({ content: { path: filePath, sha: 'new-sha-' + filePath.length }, commit: { sha: 'c1' } }, 201);
      }
    }
    if (rec.method === 'POST' && p === '/repos/coarfamily-cyber/jarvis-luna/pulls') {
      return jsonResponse(
        { number: prNumber, html_url: `https://github.com/coarfamily-cyber/jarvis-luna/pull/${prNumber}` },
        201
      );
    }
    throw new Error('unexpected GitHub mock request: ' + rec.method + ' ' + rec.url);
  };
}

const VALID_MODULE = 'export function add(a, b) {\n  return a + b;\n}\n';
const VALID_TEST = [
  "import assert from 'node:assert/strict';",
  "import { add } from '../asi-server/src/astra-helper.mjs';",
  'assert.equal(add(1, 2), 3);',
  "console.log('astra helper PASS');",
  '',
].join('\n');

function makeProposal(summary, files) {
  return {
    summary,
    designNotes: ['Astra 텔레메트리 회귀 테스트 제안'],
    files,
    prTitle: `feat: ${summary}`,
    prBody: `## 변경 요약\n- ${summary}`,
    limitations: ['테스트 환경'],
  };
}

const GOOD_PROPOSAL = makeProposal('아스트라 헬퍼 모듈과 테스트 추가', [
  { path: 'asi-server/src/astra-helper.mjs', content: VALID_MODULE, action: 'create' },
  { path: 'tests/test_astra_helper.mjs', content: VALID_TEST, action: 'create' },
]);
const ALWAYS_TRUE_PROPOSAL = makeProposal('always-true 버그 제안', [
  {
    path: 'asi-server/src/bad-astra.mjs',
    content: "export const ok = process.env.FLAG === 'true' || true;\n",
    action: 'create',
  },
]);
const SYNTAX_ERROR_PROPOSAL = makeProposal('구문 오류 제안', [
  {
    path: 'asi-server/src/broken-astra.mjs',
    content: 'export function broken( {\n  return 1;\n}\n',
    action: 'create',
  },
]);

function bucketIsZero(b) {
  return (
    b.total === 0 &&
    b.ok === 0 &&
    b.failed === 0 &&
    b.prSuccess === 0 &&
    b.prBlocked === 0 &&
    b.avgLatencyMs === 0
  );
}

try {
  /* ================= 3. 콜드 스타트 — 정직한 0 (가짜 수치 0건) ================= */
  process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
  process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;

  const health0 = await request('GET', '/api/health');
  assert.equal(health0.status, 200);
  assert.ok(
    health0.json.capabilities.includes('astra-telemetry-branch-memory'),
    'health must advertise astra-telemetry-branch-memory'
  );
  assertNoSecret(health0.raw, 'health');

  const fresh = await request('GET', '/api/asi/telemetry');
  assert.equal(fresh.status, 200);
  assert.equal(fresh.headers['cache-control'], 'no-store', 'telemetry must not be cached');
  assert.equal(fresh.json.ok, true);
  assert.ok(/^\d{4}-\d{2}-\d{2}T/.test(fresh.json.serverStartedAt), 'serverStartedAt must be a real ISO timestamp');
  assert.equal(typeof fresh.json.uptimeSec, 'number');
  assert.ok(fresh.json.uptimeSec >= 0);
  assert.equal(typeof fresh.json.llmProvider, 'string');
  assert.equal(typeof fresh.json.llmMode, 'string');
  assert.equal(typeof fresh.json.geminiDisabled, 'boolean');
  assert.equal(fresh.json.capabilitiesCount, health0.json.capabilities.length, 'capabilitiesCount must match /api/health');
  assert.ok(bucketIsZero(fresh.json.totals), 'fresh totals must be honest zeros: ' + JSON.stringify(fresh.json.totals));
  assert.deepEqual(fresh.json.byModel, {}, 'fresh byModel must be empty (no fake models)');
  assert.ok(bucketIsZero(fresh.json.byTier.light), 'fresh light tier must be zero');
  assert.ok(bucketIsZero(fresh.json.byTier.strong), 'fresh strong tier must be zero');
  assert.ok(bucketIsZero(fresh.json.byTier.none), 'fresh none tier must be zero');
  assert.deepEqual(fresh.json.recentTraces, [], 'fresh recentTraces must be empty');
  assert.deepEqual(fresh.json.branchMemory, [], 'fresh branchMemory must be empty');
  assert.equal(fresh.json.branchMemoryRecorded, 0);
  assertNoSecret(fresh.raw, 'fresh telemetry');

  /* ================= 4. 실제 orchestrate 호출 → totals/byModel/byTier/recentTraces ================= */
  // 4-1. light tier 일상 인사
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
      return geminiTextResponse('안녕하세요, 수뽕 님. 오늘도 준비됐습니다.');
    }
    throw new Error('unexpected fetch host: ' + rec.url);
  });
  const orchLight = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: `안녕 반가워 ${PROMPT_SECRET_MARKER}`, traceId: 'JL-20261229-0A57A1' },
  });
  assert.equal(orchLight.status, 200);
  assert.equal(orchLight.json.llmMode, 'gemini');
  assert.equal(orchLight.json.modelTier, 'light');

  const afterLight = await request('GET', '/api/asi/telemetry');
  assert.equal(afterLight.status, 200);
  assert.equal(afterLight.json.totals.total, 1, 'one real orchestrate call must increment totals.total to 1');
  assert.equal(afterLight.json.totals.ok, 1);
  assert.equal(afterLight.json.totals.failed, 0);
  assert.equal(afterLight.json.totals.prSuccess, 0);
  assert.equal(afterLight.json.totals.prBlocked, 0);
  assert.ok(afterLight.json.totals.avgLatencyMs >= 0);
  assert.equal(afterLight.json.byTier.light.total, 1, 'light tier greeting must be counted under byTier.light');
  assert.equal(afterLight.json.byTier.light.ok, 1);
  assert.equal(afterLight.json.byTier.strong.total, 0);
  const lightModel = afterLight.json.byModel['gemini-3.5-flash-lite'];
  assert.ok(lightModel, 'byModel must contain the actual model that answered: gemini-3.5-flash-lite');
  assert.equal(lightModel.total, 1);
  assert.equal(lightModel.ok, 1);
  assert.equal(lightModel.failed, 0);
  assert.equal(lightModel.avgLatencyMs, afterLight.json.totals.avgLatencyMs);

  assert.equal(afterLight.json.recentTraces.length, 1);
  const traceLight = afterLight.json.recentTraces[0];
  assert.equal(traceLight.traceId, 'JL-20261229-0A57A1');
  assert.equal(traceLight.path, '/api/asi/orchestrate');
  assert.equal(traceLight.llmMode, 'gemini');
  assert.equal(traceLight.llmModel, 'gemini-3.5-flash-lite');
  assert.equal(traceLight.modelTier, 'light');
  assert.equal(traceLight.ok, true);
  assert.equal(typeof traceLight.latencyMs, 'number');
  assert.deepEqual(traceLight.agents, ['router', 'analyst', 'coder', 'gate'], 'trace agents must be the fixed 4-agent strip');
  assert.equal(traceLight.branchMemoryCount, 0);
  assert.equal(traceLight.prCreated, false);
  assert.equal(traceLight.prBlocked, false);
  for (const skill of ['prompt-injection-shield', 'moe-router', 'gemini-free-chat', 'critic-gate']) {
    assert.ok(traceLight.skillsUsed.includes(skill), `trace skillsUsed must include ${skill}`);
  }
  assert.equal(traceLight.skillsUsed.includes('youtube-context'), false, 'no youtube link → no youtube-context skill');
  assert.equal(afterLight.raw.includes(PROMPT_SECRET_MARKER), false, 'raw user prompt must never leak into telemetry');
  assertNoSecret(afterLight.raw, 'telemetry after orchestrate');

  // 4-2. strong tier 코드 질문(PR 비요청 → 자유대화 strong 모델)
  delete process.env.GITHUB_TOKEN;
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
      return geminiTextResponse('구현 방향을 정리했습니다. 아래 코드를 참고하세요.');
    }
    throw new Error('unexpected fetch host: ' + rec.url);
  });
  const orchStrong = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: '코드 모듈 구현 방법 설계해줘', traceId: 'JL-20261229-0A57A2' },
  });
  assert.equal(orchStrong.status, 200);
  assert.equal(orchStrong.json.modelTier, 'strong');
  assert.equal(orchStrong.json.llmModel, 'gemini-3.5-flash');

  const afterStrong = await request('GET', '/api/asi/telemetry');
  assert.equal(afterStrong.json.totals.total, 2);
  assert.equal(afterStrong.json.totals.ok, 2);
  assert.equal(afterStrong.json.byTier.strong.total, 1, 'strong tier coding request must be counted under byTier.strong');
  assert.equal(afterStrong.json.byTier.light.total, 1);
  assert.equal(afterStrong.json.byModel['gemini-3.5-flash'].total, 1);
  assert.equal(afterStrong.json.byModel['gemini-3.5-flash-lite'].total, 1);
  assert.equal(afterStrong.json.recentTraces.length, 2);
  assert.equal(afterStrong.json.recentTraces[0].traceId, 'JL-20261229-0A57A2', 'recentTraces must be newest first');
  assert.equal(afterStrong.json.recentTraces[0].modelTier, 'strong');
  assert.equal(afterStrong.json.recentTraces[0].llmModel, 'gemini-3.5-flash');
  assert.equal(
    afterStrong.json.totals.total,
    afterStrong.json.byTier.light.total + afterStrong.json.byTier.strong.total + afterStrong.json.byTier.none.total,
    'byTier totals must sum to totals.total'
  );

  /* ================= 5. 코드 게이트 1차 실패 → 1회 자가수정 재시도 성공 ================= */
  process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;
  // 5-1. `|| true`(always-true) 1차 실패 → 2차 정상 제안 → PR 생성 · Branch Memory에 failed + resolved
  {
    const ghCalls = [];
    const geminiBodies = [];
    const proposalQueue = [ALWAYS_TRUE_PROPOSAL, GOOD_PROPOSAL];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        geminiBodies.push({ model: modelFromUrl(rec.url), body: JSON.parse(rec.body) });
        const next = proposalQueue[Math.min(geminiBodies.length - 1, proposalQueue.length - 1)];
        return geminiTextResponse(JSON.stringify(next));
      }
      if (rec.url.startsWith('https://api.github.com/')) return makeGitHubHandler({ calls: ghCalls, prNumber: 231 })(rec);
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const before = (await request('GET', '/api/asi/telemetry')).json;
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: {
        prompt: '아스트라 헬퍼 모듈과 테스트 구현해서 PR 올려줘',
        targetRepo: 'coarfamily-cyber/jarvis-luna',
        createPr: true,
      },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.prCreated, true, 'retry after gate failure must create the PR: ' + res.json.prBlockReason);
    assert.equal(res.json.pr.number, 231);
    assert.equal(res.json.branchMemoryCount, 2, 'gate failure + resolved retry must record 2 branch memory entries');
    assert.equal(geminiBodies.length, 2, 'one generation + exactly one self-repair retry');

    const after = (await request('GET', '/api/asi/telemetry')).json;
    assert.equal(after.branchMemoryRecorded, before.branchMemoryRecorded + 2);
    assert.equal(after.branchMemory.length, 2);
    const [resolvedEntry, failedEntry] = after.branchMemory;

    assert.match(resolvedEntry.id, /^BM-\d+$/);
    assert.ok(/^\d{4}-\d{2}-\d{2}T/.test(resolvedEntry.ts));
    assert.equal(resolvedEntry.status, 'resolved', 'newest entry must be the resolved retry outcome');
    assert.equal(resolvedEntry.stage, 'quality-gate-retry');
    assert.equal(resolvedEntry.attempt, 2);
    assert.equal(resolvedEntry.resolvedByRetry, true);
    assert.equal(resolvedEntry.model, 'gemini-3.5-flash');
    assert.equal(resolvedEntry.modelTier, 'strong');
    assert.equal(resolvedEntry.repo, 'coarfamily-cyber/jarvis-luna');
    assert.ok(Array.isArray(resolvedEntry.reasons) && resolvedEntry.reasons.length >= 1 && resolvedEntry.reasons.length <= 3);
    assert.ok(resolvedEntry.reasons.some((r) => r.includes('항상 참')), 'resolved entry must keep the first real failure reason');

    assert.equal(failedEntry.status, 'failed', 'attempt 1 failure must stay in branch memory with status failed');
    assert.equal(failedEntry.stage, 'always-true');
    assert.equal(failedEntry.attempt, 1);
    assert.equal(failedEntry.resolvedByRetry, false);
    assert.equal(failedEntry.model, 'gemini-3.5-flash');
    assert.ok(failedEntry.reasons.some((r) => r.includes('항상 참')));
    assert.ok(failedEntry.reasons.length <= 3, 'branch memory reasons must be capped at 3');

    // telemetry trace / counters
    assert.equal(after.recentTraces[0].path, '/api/asi/code-pr');
    assert.equal(after.recentTraces[0].llmMode, 'gemini');
    assert.equal(after.recentTraces[0].llmModel, 'gemini-3.5-flash');
    assert.equal(after.recentTraces[0].modelTier, 'strong');
    assert.equal(after.recentTraces[0].ok, true);
    assert.equal(after.recentTraces[0].prCreated, true);
    assert.equal(after.recentTraces[0].prBlocked, false);
    assert.equal(after.recentTraces[0].branchMemoryCount, 2);
    for (const skill of ['code-proposal', 'pr-quality-gate', 'github-pr', 'quality-gate-retry']) {
      assert.ok(after.recentTraces[0].skillsUsed.includes(skill), `code-pr trace must include skill ${skill}`);
    }
    assert.equal(after.totals.prSuccess, 1);
    assert.equal(after.totals.total, before.totals.total + 1);
    assert.equal(after.byModel['gemini-3.5-flash'].prSuccess, 1);
    assert.equal(after.byTier.strong.prSuccess, 1);
    assertNoSecret(res.raw, 'self-repair success response');
    assertNoSecret(JSON.stringify(after), 'telemetry after resolved retry');
  }

  // 5-2. JS 구문 오류 1차 실패 → stage 'syntax'로 분류 + 재시도 해소
  {
    const ghCalls = [];
    let geminiCount = 0;
    const proposalQueue = [SYNTAX_ERROR_PROPOSAL, GOOD_PROPOSAL];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        geminiCount += 1;
        return geminiTextResponse(JSON.stringify(proposalQueue[Math.min(geminiCount - 1, proposalQueue.length - 1)]));
      }
      if (rec.url.startsWith('https://api.github.com/')) return makeGitHubHandler({ calls: ghCalls, prNumber: 232 })(rec);
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const before = (await request('GET', '/api/asi/telemetry')).json;
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '구문 오류 고쳐서 아스트라 헬퍼 모듈 PR 올려줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.prCreated, true, 'retry after syntax failure must create the PR: ' + res.json.prBlockReason);
    assert.equal(res.json.pr.number, 232);
    const after = (await request('GET', '/api/asi/telemetry')).json;
    assert.equal(after.branchMemory.length, before.branchMemory.length + 2);
    assert.equal(after.branchMemory[0].status, 'resolved');
    assert.equal(after.branchMemory[1].status, 'failed');
    assert.equal(after.branchMemory[1].stage, 'syntax', 'JS syntax failure must be classified as syntax stage');
    assert.ok(after.branchMemory[1].reasons.some((r) => r.includes('구문') || r.includes('괄호')));
  }

  /* ================= 6. 계속 실패 → attempt 1 'failed' + attempt 2 'blocked', GitHub 변경 0건 ================= */
  {
    const ghCalls = [];
    let geminiCount = 0;
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        geminiCount += 1;
        return geminiTextResponse(JSON.stringify(ALWAYS_TRUE_PROPOSAL));
      }
      if (rec.url.startsWith('https://api.github.com/')) {
        ghCalls.push(rec);
        return makeGitHubHandler({ calls: [], prNumber: 233 })(rec);
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const before = (await request('GET', '/api/asi/telemetry')).json;
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '계속 실패하는 버그 모듈 PR 올려줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.prCreated, false);
    assert.equal(res.json.prBlocked, true);
    assert.equal(geminiCount, 2, 'exactly one self-repair retry → 2 Gemini calls total');
    assert.equal(ghCalls.length, 0, 'quality-blocked proposal must never reach GitHub (0 mutations)');
    assert.equal(res.json.branchMemoryCount, 2);

    const after = (await request('GET', '/api/asi/telemetry')).json;
    assert.equal(after.branchMemory.length, before.branchMemory.length + 2);
    const [blockedEntry, failedEntry] = after.branchMemory;
    assert.equal(blockedEntry.status, 'blocked', 'final failure after retry must be recorded as blocked');
    assert.equal(blockedEntry.attempt, 2);
    assert.equal(blockedEntry.stage, 'always-true');
    assert.equal(blockedEntry.resolvedByRetry, false);
    assert.ok(blockedEntry.reasons.some((r) => r.includes('항상 참')));
    assert.equal(failedEntry.status, 'failed');
    assert.equal(failedEntry.attempt, 1);

    assert.equal(after.recentTraces[0].path, '/api/asi/code-pr');
    assert.equal(after.recentTraces[0].prCreated, false);
    assert.equal(after.recentTraces[0].prBlocked, true);
    assert.equal(after.recentTraces[0].branchMemoryCount, 2);
    assert.equal(after.totals.prBlocked, before.totals.prBlocked + 1);
    assert.equal(after.totals.prSuccess, before.totals.prSuccess);
    assert.equal(after.byModel['gemini-3.5-flash'].prBlocked, before.byModel['gemini-3.5-flash'].prBlocked + 1);
    assertNoSecret(res.raw, 'persistent gate-blocked response');
    assertNoSecret(JSON.stringify(after), 'telemetry after blocked retry');
  }

  /* ================= 7. 링 버퍼 상한 · 응답 슬라이스 · 사유 정제 ================= */
  {
    // 비밀값·URL이 섞인 사유가 들어와도 정제되어 저장돼야 한다.
    const dirty = recordBranchMemoryEntry({
      status: 'blocked',
      stage: 'quality-gate',
      model: 'gemini-3.5-flash',
      modelTier: 'strong',
      reasons: [
        `시크릿 노출 ${DUMMY_GEMINI_KEY}`,
        `참고 https://example.com/private?token=${DUMMY_GITHUB_TOKEN} 링크`,
        '세 번째 사유',
        '네 번째 사유는 잘려야 한다',
        '다섯 번째 사유도 잘려야 한다',
      ],
      attempt: 2,
      repo: 'coarfamily-cyber/jarvis-luna',
      resolvedByRetry: false,
    });
    assert.ok(dirty.reasons.length <= 3, 'branch memory reasons must be capped at 3');
    assert.equal(dirty.reasons.some((r) => r.includes(DUMMY_GEMINI_KEY)), false);
    assert.equal(dirty.reasons.some((r) => r.includes(DUMMY_GITHUB_TOKEN)), false);
    assert.equal(dirty.reasons.some((r) => r.includes('example.com')), false, 'raw URLs must be stripped from reasons');
    assert.equal(dirty.reasons.length, 3);

    // 55개 추가 기록 → 링 버퍼 상한 50, 응답 슬라이스 15(최신순)
    for (let i = 0; i < 55; i += 1) {
      recordBranchMemoryEntry({
        status: 'failed',
        stage: 'quality-gate',
        model: 'gemini-3.5-flash',
        modelTier: 'strong',
        reasons: [`합성 실패 ${i}`],
        attempt: 1,
        repo: 'coarfamily-cyber/jarvis-luna',
      });
    }
    assert.equal(astraTelemetry.branchMemory.length, 50, 'branch memory ring buffer must be capped at 50');
    const snapBm = buildAstraTelemetrySnapshot();
    assert.equal(snapBm.branchMemory.length, 15, 'telemetry must return only the last 15 branch memory entries');
    assert.ok(snapBm.branchMemory[0].reasons[0].includes('합성 실패 54'), 'branch memory must be newest first');
    assert.ok(snapBm.branchMemory[14].reasons[0].includes('합성 실패 40'));

    // 90개 트레이스 추가 → 링 버퍼 상한 80, 응답 슬라이스 12(최신순)
    for (let i = 0; i < 90; i += 1) {
      const tr = recordAstraTelemetryTrace({
        traceId: `JL-20261229-B000${String(i).padStart(2, '0')}`,
        path: '/api/asi/orchestrate',
        llmMode: 'gemini',
        llmModel: 'gemini-3.5-flash',
        modelTier: 'strong',
        ok: true,
        latencyMs: 10 + i,
        skillsUsed: ['moe-router'],
        agents: ['hacked?', 'arbitrary'],
        branchMemoryCount: 0,
      });
      assert.deepEqual(tr.agents, ['router', 'analyst', 'coder', 'gate'], 'agents array must stay fixed to the 4-agent strip');
    }
    assert.equal(astraTelemetry.traces.length, 80, 'trace ring buffer must be capped at 80');
    const snapTr = buildAstraTelemetrySnapshot();
    assert.equal(snapTr.recentTraces.length, 12, 'telemetry must return only the last 12 traces');
    assert.equal(snapTr.recentTraces[0].traceId, 'JL-20261229-B00089', 'recentTraces must be newest first');
    assert.equal(snapTr.totals.total, snapTr.byTier.light.total + snapTr.byTier.strong.total + snapTr.byTier.none.total);
    assert.equal(snapTr.branchMemory[0].reasons.join(' ').includes('example.com'), false);
  }

  console.log(
    'ASI Astra HUD telemetry & branch memory PASS: honest cold-start zeros (0 fake numbers) · capability astra-telemetry-branch-memory · real orchestrate → totals/byModel/byTier/recentTraces (light gemini-3.5-flash-lite + strong gemini-3.5-flash, no prompt/secret leak) · gate retry resolved (failed+resolved newest-first, stage always-true/syntax) · persistent block (failed+blocked, 0 GitHub) · ring caps 80/50 · return slices 12/15 · reason sanitize (secret/URL stripped)'
  );
} finally {
  server.close();
  for (const [k, v] of Object.entries(savedEnv)) {
    if (v === undefined) delete process.env[k];
    else process.env[k] = v;
  }
}
