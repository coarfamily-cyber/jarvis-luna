#!/usr/bin/env node
/**
 * JARVIS LUNA · 범용 OpenAI 호환 /chat/completions LLM 어댑터(LLM_PROVIDER=openai-compat) 회귀 테스트
 *
 * 검증 범위:
 *  1) LLM_PROVIDER=openai-compat + GEMINI_API_KEY 설정 → Gemini 호출 0회
 *     - 자유대화 /api/asi/orchestrate → 로컬 http.createServer 스텁 /chat/completions 호출
 *       llmMode 'openai-compat' · llmModel · modelTier · llmAnswered true
 *     - 키리스(Ollama 스타일, Authorization 헤더 없음) + LLM_API_KEY(Bearer 헤더) 모두 동작, 키 비노출
 *     - 코딩 난이도(strong tier)는 LLM_STRONG_MODEL 사용
 *     - getOpenAiCompatConfig: 슬래시 정규화 · /chat/completions 중복 방지 · 키 없는 메타데이터
 *  2) 코드 PR 파이프라인(LLM_PROVIDER=openai-compat) → Gemini 0회 + strong 모델 + 마크다운 펜스 JSON 파싱
 *     - 1차 `|| true` 품질 게이트 차단 → 1회 자가수정 재시도 → 2차 정상 제안 PR 생성 (llmMode 'openai-compat-code-pr')
 *     - 계속 차단 시 정확히 2회 호출 후 브랜치/커밋/PR 0건 (llmMode 'openai-compat-code-pr-blocked')
 *     - strong 503 → light 1회 폴백 / strong 타임아웃 → light 1회 폴백
 *  3) openai-compat 설정 누락(LLM_BASE_URL/LLM_MODEL) · 잘못된 프로토콜(file://, ftp://) → Gemini 0회 안전 실패
 *     - 한국어 안내(template-fallback) · 원시 URL·키 비노출 · fetch 0회
 *  4) auto 모드: GEMINI_API_KEY 없음 + openai-compat ready → 호환 어댑터로 자연 폴백,
 *     Gemini 성공 시 Gemini 우선 유지, Gemini 전부 실패 시 호환 어댑터로 폴백
 *  5) /api/health — llmProvider · openaiCompatReady · llmBaseUrlConfigured(불리언) · llmOpenAiModel ·
 *     llmOpenAiStrongModel · geminiDisabled · capabilities 2종 · 원시 URL/키 비노출
 *
 * 실행: node tests/test_asi_openai_compat_provider.mjs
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

// 테스트 전용 합성 키(실제 키 아님) — 조각을 이어 붙여 정적 시크릿 스캐너에 걸리지 않게 한다.
const DUMMY_GEMINI_KEY = 'test-dummy-gemini-openai-compat-key-0123456789abcdef';
const DUMMY_LLM_API_KEY = ['sk', 'testOpenAiCompatProviderKey', '0123456789abcdefghij'].join('-');
const DUMMY_GITHUB_TOKEN = ['ghp', 'DummyGitHubTokenOpenAiCompat', '0123456789abcdefghij'].join('_');

/* ================= 0. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes('function getOpenAiCompatConfig('), 'server.js must define getOpenAiCompatConfig');
assert.ok(serverSrc.includes('async function callOpenAiCompatChat('), 'server.js must define callOpenAiCompatChat');
assert.ok(serverSrc.includes('async function callOpenAiCompatCodeProposal('), 'server.js must define callOpenAiCompatCodeProposal');
assert.ok(serverSrc.includes('async function callCodeProposalWithLlm('), 'server.js must define callCodeProposalWithLlm');
assert.ok(serverSrc.includes('async function callFreeChatWithLlm('), 'server.js must define callFreeChatWithLlm');
assert.ok(serverSrc.includes('process.env.LLM_PROVIDER'), 'server.js must read LLM_PROVIDER');
assert.ok(serverSrc.includes('process.env.LLM_BASE_URL'), 'server.js must read LLM_BASE_URL');
assert.ok(serverSrc.includes('process.env.LLM_API_KEY'), 'server.js must read LLM_API_KEY');
assert.ok(serverSrc.includes('process.env.LLM_MODEL'), 'server.js must read LLM_MODEL');
assert.ok(serverSrc.includes('process.env.LLM_STRONG_MODEL'), 'server.js must read LLM_STRONG_MODEL');
assert.ok(serverSrc.includes("'openai-compat-llm-adapter'"), 'health must advertise openai-compat-llm-adapter');
assert.ok(serverSrc.includes("'gemini-independent-mode'"), 'health must advertise gemini-independent-mode');
assert.ok(serverSrc.includes('geminiDisabled:'), 'health must expose geminiDisabled');
assert.ok(serverSrc.includes('openaiCompatReady:'), 'health must expose openaiCompatReady');
assert.ok(serverSrc.includes('llmBaseUrlConfigured:'), 'health must expose llmBaseUrlConfigured boolean');
assert.ok(serverSrc.includes('llmOpenAiModel:'), 'health must expose llmOpenAiModel');
assert.ok(serverSrc.includes('llmOpenAiStrongModel:'), 'health must expose llmOpenAiStrongModel');
assert.equal(serverSrc.includes('?key='), false, 'API keys must never be placed in a URL query string');

/* ================= 1. 테스트 환경 준비(자격증명 없음 + 로컬 스텁 HTTP 서버) ================= */
const ENV_KEYS = [
  'LLM_PROVIDER',
  'LLM_BASE_URL',
  'LLM_API_KEY',
  'LLM_MODEL',
  'LLM_STRONG_MODEL',
  'GEMINI_API_KEY',
  'GEMINI_MODEL',
  'GEMINI_STRONG_MODEL',
  'GITHUB_TOKEN',
  'GITHUB_ALLOWED_REPOS',
];
const savedEnv = {};
for (const k of ENV_KEYS) savedEnv[k] = process.env[k];
for (const k of ENV_KEYS) delete process.env[k];
delete process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
process.env.GOOGLE_APPLICATION_CREDENTIALS = path.join(ROOT, 'tests', 'fixtures', '__no_such_adc_credential__.json');
process.env.HOST = '127.0.0.1';

function clearLlmEnv() {
  for (const k of ENV_KEYS) delete process.env[k];
}

function jsonResponse(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { 'content-type': 'application/json' } });
}
function openAiStubReply(content) {
  return {
    status: 200,
    body: {
      id: 'chatcmpl-stub',
      object: 'chat.completion',
      created: Math.floor(Date.now() / 1000),
      model: 'stub-model',
      choices: [
        {
          index: 0,
          message: { role: 'assistant', content },
          finish_reason: 'stop',
        },
      ],
    },
  };
}
function stubError(status, message = 'stub error') {
  return { status, body: { error: { message } } };
}

// 로컬 스텁 HTTP 서버 — 모든 /chat/completions 호출을 기록한다.
const stub = { requests: [], handler: null };
let llmQueue = [];
const stubServer = http.createServer((req, res) => {
  const chunks = [];
  req.on('data', (c) => chunks.push(c));
  req.on('end', async () => {
    const body = Buffer.concat(chunks).toString('utf8');
    const rec = { method: req.method, url: req.url, headers: req.headers, body };
    stub.requests.push(rec);
    let reply;
    try {
      if (typeof stub.handler === 'function') {
        reply = await stub.handler(rec);
      } else if (llmQueue.length) {
        const next = llmQueue.shift();
        reply = typeof next === 'function' ? await next(rec) : next;
      } else {
        reply = stubError(500, 'stub queue empty');
      }
    } catch (err) {
      reply = stubError(500, String((err && err.message) || err));
    }
    if (res.writableEnded || res.destroyed) return;
    try {
      res.writeHead((reply && reply.status) || 200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(reply ? reply.body : {}));
    } catch (_) {}
  });
});
await new Promise((resolve) => stubServer.listen(0, '127.0.0.1', resolve));
const stubPort = stubServer.address().port;
const stubOrigin = `http://127.0.0.1:${stubPort}`;
const stubBase = `${stubOrigin}/v1`;

// global fetch 래퍼: 로컬 스텁은 실제 HTTP로 전달하고, Gemini/GitHub URL은 기록 후 테스트 응답자를 쓴다.
const realFetch = globalThis.fetch.bind(globalThis);
const fetchLog = [];
const geminiCalls = [];
const githubCalls = [];
let geminiResponder = null;
let githubResponder = null;
globalThis.fetch = async (url, options = {}) => {
  const u = String(url);
  const rec = {
    url: u,
    method: (options && options.method) || 'GET',
    headers: { ...((options && options.headers) || {}) },
    body: typeof (options && options.body) === 'string' ? options.body : '',
  };
  fetchLog.push(rec);
  if (u.startsWith(stubOrigin)) return realFetch(url, options);
  if (u.startsWith('https://generativelanguage.googleapis.com/')) {
    geminiCalls.push(rec);
    if (geminiResponder) return geminiResponder(rec);
    throw new Error('unexpected Gemini call: ' + u);
  }
  if (u.startsWith('https://api.github.com/')) {
    githubCalls.push(rec);
    if (githubResponder) return githubResponder(rec);
    throw new Error('unexpected GitHub call: ' + u);
  }
  throw new Error('unexpected external fetch: ' + u);
};

function resetRequests() {
  stub.requests.length = 0;
  fetchLog.length = 0;
  geminiCalls.length = 0;
  githubCalls.length = 0;
  llmQueue = [];
  stub.handler = null;
  geminiResponder = null;
  githubResponder = null;
}

const requireFromServer = createRequire(serverPath);
const authMod = requireFromServer('firebase-admin/auth');
const realGetAuth = authMod.getAuth;
authMod.getAuth = (appInstance) => {
  const realAuth = realGetAuth(appInstance);
  const originalVerify = realAuth.verifyIdToken.bind(realAuth);
  realAuth.verifyIdToken = async (idToken) => {
    if (idToken === 'openai-compat-test-valid-token') {
      return { uid: 'test-uid-openai-compat', email: 'test@example.com', name: '테스트 사용자' };
    }
    return originalVerify(idToken);
  };
  return realAuth;
};

const serverMod = requireFromServer('./server.js');
const { getOpenAiCompatConfig, getLlmProvider, callOpenAiCompatChat } = serverMod;
for (const [name, fn] of Object.entries({ getOpenAiCompatConfig, getLlmProvider, callOpenAiCompatChat })) {
  assert.equal(typeof fn, 'function', `${name} must be exported for tests`);
}

const server = await new Promise((resolve) => {
  const s = serverMod.app.listen(0, '127.0.0.1', () => resolve(s));
});
const port = server.address().port;
const VALID_TOKEN = 'openai-compat-test-valid-token';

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

function makeGitHubHandler({ prNumber = 301 } = {}) {
  return async (rec) => {
    const u = new URL(rec.url);
    if (u.hostname !== 'api.github.com') throw new Error('unexpected GitHub mock host: ' + rec.url);
    const p = u.pathname;
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna') {
      return jsonResponse({ default_branch: 'main', full_name: 'coarfamily-cyber/jarvis-luna' }, 200);
    }
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna/git/ref/heads/main') {
      return jsonResponse({ ref: 'refs/heads/main', object: { sha: 'base-sha-openai-compat' } }, 200);
    }
    if (rec.method === 'POST' && p === '/repos/coarfamily-cyber/jarvis-luna/git/refs') {
      const body = JSON.parse(rec.body);
      return jsonResponse({ ref: body.ref, object: { sha: body.sha } }, 201);
    }
    const contentsMatch = p.match(/^\/repos\/coarfamily-cyber\/jarvis-luna\/contents\/(.+)$/);
    if (contentsMatch) {
      const filePath = decodeURIComponent(contentsMatch[1]);
      if (rec.method === 'GET') {
        return jsonResponse({ message: 'Not Found' }, 404);
      }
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

const GOOD_MODULE = 'export function greet(name) {\n  return `Hello, ${name}!`;\n}\n';
const GOOD_TEST = [
  "import assert from 'node:assert/strict';",
  "import { greet } from '../asi-server/src/openai-compat-helper.mjs';",
  "assert.equal(greet('LUNA'), 'Hello, LUNA!');",
  "console.log('openai-compat helper PASS');",
  '',
].join('\n');

function makeProposal(summary, files) {
  return {
    summary,
    designNotes: ['OpenAI 호환 LLM 어댑터 테스트 제안'],
    files,
    prTitle: `feat: ${summary}`,
    prBody: `## 변경 요약\n- ${summary}`,
    limitations: ['테스트 환경'],
  };
}

const GOOD_PROPOSAL = makeProposal('OpenAI 호환 헬퍼 모듈과 테스트 추가', [
  { path: 'asi-server/src/openai-compat-helper.mjs', content: GOOD_MODULE, action: 'create' },
  { path: 'tests/test_openai_compat_helper.mjs', content: GOOD_TEST, action: 'create' },
]);

const ALWAYS_TRUE_PROPOSAL = makeProposal('always-true 버그 제안', [
  {
    path: 'asi-server/src/bad-openai-compat.mjs',
    content: "export const ok = process.env.FLAG === 'true' || true;\n",
    action: 'create',
  },
]);

function fenceJson(obj) {
  return '```json\n' + JSON.stringify(obj) + '\n```';
}

try {
  /* ================= 1. openai-compat + GEMINI_API_KEY 설정 → Gemini 0회 자유대화 ================= */
  resetRequests();
  clearLlmEnv();
  process.env.LLM_PROVIDER = 'openai-compat';
  process.env.LLM_BASE_URL = `${stubBase}/`; // 끝 슬래시 정규화 확인
  process.env.LLM_MODEL = 'qwen2.5:7b';
  process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
  delete process.env.LLM_API_KEY;
  delete process.env.LLM_STRONG_MODEL;

  // 1-0. getOpenAiCompatConfig 메타데이터 계약
  {
    const cfg = getOpenAiCompatConfig();
    assert.equal(cfg.ready, true);
    assert.equal(cfg.baseUrl, stubBase, 'trailing slash must be normalized away');
    assert.equal(cfg.endpointUrl, `${stubBase}/chat/completions`, 'endpoint must append /chat/completions');
    assert.equal(cfg.hasApiKey, false, 'keyless local server must report hasApiKey:false');
    assert.equal(cfg.lightModel, 'qwen2.5:7b');
    assert.equal(cfg.strongModel, 'qwen2.5:7b', 'LLM_STRONG_MODEL unset must default to LLM_MODEL');
    assert.equal(cfg.reason, '');
    assert.deepEqual(
      Object.keys(cfg).sort(),
      ['baseUrl', 'endpointUrl', 'hasApiKey', 'lightModel', 'ready', 'reason', 'strongModel'],
      'getOpenAiCompatConfig must return exactly the documented safe metadata keys'
    );
    process.env.LLM_BASE_URL = `${stubBase}/chat/completions`;
    const cfg2 = getOpenAiCompatConfig();
    assert.equal(cfg2.ready, true);
    assert.equal(cfg2.endpointUrl, `${stubBase}/chat/completions`, 'must not double-append /chat/completions');
    process.env.LLM_BASE_URL = `${stubBase}/`;
  }

  // 1-1. 키리스(Ollama 스타일) 자유대화
  stub.handler = async () => openAiStubReply('안녕하세요, 수뽕 님. OpenAI 호환 로컬 LLM 응답입니다.');
  const greetRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: '안녕 반가워', traceId: 'JL-20261229-COMPAT01' },
  });
  assert.equal(greetRes.status, 200);
  assert.equal(greetRes.json.llmMode, 'openai-compat', 'free chat must report llmMode openai-compat');
  assert.equal(greetRes.json.llmModel, 'qwen2.5:7b');
  assert.equal(greetRes.json.modelTier, 'light');
  assert.equal(greetRes.json.llmAnswered, true, 'free chat must report llmAnswered:true');
  assert.ok(greetRes.json.finalAnswer.includes('OpenAI 호환 로컬 LLM 응답입니다'));
  assert.equal(stub.requests.length, 1, 'free chat must hit the local /chat/completions stub once');
  assert.equal(stub.requests[0].method, 'POST');
  assert.equal(stub.requests[0].url, '/v1/chat/completions');
  assert.equal(
    stub.requests[0].headers.authorization,
    undefined,
    'keyless local server (LLM_API_KEY empty) must not receive an Authorization header'
  );
  const greetBody = JSON.parse(stub.requests[0].body);
  assert.equal(greetBody.model, 'qwen2.5:7b');
  assert.equal(greetBody.stream, false);
  assert.ok(Array.isArray(greetBody.messages) && greetBody.messages.length === 2, 'system + user messages');
  assert.equal(greetBody.messages[0].role, 'system');
  assert.equal(greetBody.messages[1].role, 'user');
  assert.ok(greetBody.messages[1].content.includes('안녕 반가워'));
  assert.equal(geminiCalls.length, 0, 'GEMINI_API_KEY is set but openai-compat mode must make 0 Gemini calls');
  assert.equal(greetRes.raw.includes(DUMMY_GEMINI_KEY), false, 'Gemini key must never leak');

  // 1-2. LLM_API_KEY 설정 → Bearer 헤더 전송 + 키 비노출
  process.env.LLM_API_KEY = DUMMY_LLM_API_KEY;
  stub.requests.length = 0;
  fetchLog.length = 0;
  geminiCalls.length = 0;
  const keyedRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: '안녕 반가워', traceId: 'JL-20261229-COMPAT02' },
  });
  assert.equal(keyedRes.status, 200);
  assert.equal(keyedRes.json.llmMode, 'openai-compat');
  assert.equal(stub.requests.length, 1);
  assert.equal(
    stub.requests[0].headers.authorization,
    `Bearer ${DUMMY_LLM_API_KEY}`,
    'LLM_API_KEY must be sent as an Authorization: Bearer header'
  );
  assert.equal(geminiCalls.length, 0, '0 Gemini calls with LLM_API_KEY set too');
  assert.equal(keyedRes.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must never leak in the response');
  assert.equal(keyedRes.raw.includes(DUMMY_GEMINI_KEY), false, 'Gemini key must never leak in the response');

  // 1-3. 코딩 난이도(strong tier) → LLM_STRONG_MODEL 사용
  process.env.LLM_STRONG_MODEL = 'llama-3.3-70b-versatile';
  stub.requests.length = 0;
  fetchLog.length = 0;
  geminiCalls.length = 0;
  delete process.env.GITHUB_TOKEN;
  stub.handler = async () => openAiStubReply('코드 모듈 구현 방향을 정리한 강한 모델 응답입니다.');
  const strongRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: '코드 모듈 구현 방법 설계해줘', traceId: 'JL-20261229-COMPAT03' },
  });
  assert.equal(strongRes.status, 200);
  assert.equal(strongRes.json.llmMode, 'openai-compat');
  assert.equal(strongRes.json.modelTier, 'strong', 'coding request must route to strong tier');
  assert.equal(strongRes.json.llmModel, 'llama-3.3-70b-versatile');
  assert.equal(strongRes.json.llmAnswered, true);
  assert.equal(stub.requests.length, 1);
  assert.equal(JSON.parse(stub.requests[0].body).model, 'llama-3.3-70b-versatile');
  assert.equal(geminiCalls.length, 0);

  /* ================= 2. 코드 PR 파이프라인 — Gemini 0회 + strong 모델 + 펜스 JSON + 1회 자가수정 ================= */
  // 2-1. 1차 `|| true`(마크다운 펜스 JSON) → 품질 게이트 차단 → 2차 정상(펜스 JSON) → PR 생성
  {
    resetRequests();
    clearLlmEnv();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_BASE_URL = stubBase;
    process.env.LLM_MODEL = 'qwen2.5:7b';
    process.env.LLM_STRONG_MODEL = 'llama-3.3-70b-versatile';
    process.env.LLM_API_KEY = DUMMY_LLM_API_KEY;
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
    process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;
    process.env.GITHUB_ALLOWED_REPOS = 'coarfamily-cyber/jarvis-luna';

    llmQueue = [openAiStubReply(fenceJson(ALWAYS_TRUE_PROPOSAL)), openAiStubReply(fenceJson(GOOD_PROPOSAL))];
    githubResponder = makeGitHubHandler({ prNumber: 301 });

    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: {
        prompt: 'openai-compat 헬퍼 모듈과 테스트 구현해서 PR 올려줘',
        targetRepo: 'coarfamily-cyber/jarvis-luna',
        createPr: true,
      },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.ok, true);
    assert.equal(res.json.llmMode, 'openai-compat-code-pr', 'compat code-pr success must report openai-compat-code-pr');
    assert.equal(res.json.modelTier, 'strong', 'code proposal must route to strong tier');
    assert.equal(res.json.llmModel, 'llama-3.3-70b-versatile', 'code proposal must use LLM_STRONG_MODEL');
    assert.equal(res.json.prCreated, true, 'retry after quality gate must pass and create PR: ' + res.json.prBlockReason);
    assert.equal(res.json.prBlocked, false);
    assert.equal(res.json.pr.number, 301);
    assert.equal(res.json.quality.blocked, false, 'final proposal must pass the exact same quality gate');
    assert.equal(res.json.qualityRetry.attempted, true, 'self-repair retry must run');
    assert.equal(res.json.qualityRetry.attempts, 2);
    assert.equal(res.json.qualityRetry.resolved, true);
    assert.ok(
      res.json.qualityRetry.firstFailureReasons.some((r) => r.includes('항상 참')),
      'first failure reason must keep the always-true gate reason'
    );

    assert.equal(stub.requests.length, 2, 'exactly 1 generation + 1 self-repair retry (markdown-fenced JSON parsed)');
    const bodies = stub.requests.map((r) => JSON.parse(r.body));
    assert.equal(bodies[0].model, 'llama-3.3-70b-versatile', 'first call must use the strong model');
    assert.equal(bodies[1].model, 'llama-3.3-70b-versatile', 'retry must use the strong model');
    assert.deepEqual(bodies[0].response_format, { type: 'json_object' }, 'code proposal must request JSON response_format');
    assert.equal(bodies[0].messages[0].role, 'system');
    assert.equal(bodies[0].messages[1].role, 'user');
    const firstUser = bodies[0].messages[1].content;
    const retryUser = bodies[1].messages[1].content;
    assert.equal(firstUser.includes('[자동 품질 게이트 반려'), false, 'first attempt must not carry retry feedback');
    assert.ok(retryUser.includes('[자동 품질 게이트 반려 — 1회 자가 수정 재시도]'), 'retry must carry self-repair feedback');
    assert.ok(retryUser.includes('항상 참'), 'retry feedback must include the exact always-true reason');
    assert.equal(stub.requests[0].headers.authorization, `Bearer ${DUMMY_LLM_API_KEY}`);

    assert.equal(geminiCalls.length, 0, '0 Gemini calls in openai-compat code-pr pipeline');
    const refCreates = githubCalls.filter((c) => c.method === 'POST' && new URL(c.url).pathname.endsWith('/git/refs'));
    const pullCreates = githubCalls.filter((c) => c.method === 'POST' && new URL(c.url).pathname.endsWith('/pulls'));
    assert.equal(refCreates.length, 1, 'only the valid second proposal may create a branch');
    assert.equal(pullCreates.length, 1, 'exactly one PR may be created');
    assert.equal(
      githubCalls.some((c) => c.method === 'PUT' && JSON.parse(c.body).branch === 'main'),
      false,
      'must never push directly to main'
    );
    assert.equal(
      githubCalls.some((c) => c.method === 'PUT' && JSON.parse(c.body).content.includes('|| true')),
      false,
      'blocked first proposal must never be committed'
    );
    assert.equal(res.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must not leak');
    assert.equal(res.raw.includes(DUMMY_GEMINI_KEY), false, 'Gemini key must not leak');
    assert.equal(res.raw.includes(DUMMY_GITHUB_TOKEN), false, 'GitHub token must not leak');
  }

  // 2-2. 계속 `|| true` → 정확히 1회 재시도(총 2회) 후 차단 · GitHub 변경 0건 · llmMode openai-compat-code-pr-blocked
  {
    resetRequests();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_BASE_URL = stubBase;
    process.env.LLM_MODEL = 'qwen2.5:7b';
    process.env.LLM_STRONG_MODEL = 'llama-3.3-70b-versatile';
    process.env.LLM_API_KEY = DUMMY_LLM_API_KEY;
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
    process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;
    process.env.GITHUB_ALLOWED_REPOS = 'coarfamily-cyber/jarvis-luna';

    llmQueue = [openAiStubReply(fenceJson(ALWAYS_TRUE_PROPOSAL)), openAiStubReply(fenceJson(ALWAYS_TRUE_PROPOSAL))];
    githubResponder = () => {
      throw new Error('quality-blocked proposal must never reach GitHub');
    };

    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: {
        prompt: '버그 있는 모듈 구현해서 PR 올려줘',
        targetRepo: 'coarfamily-cyber/jarvis-luna',
        createPr: true,
      },
    });
    assert.equal(res.status, 200, 'persistent gate failure must still return 200 safely');
    assert.equal(res.json.ok, true);
    assert.equal(
      res.json.llmMode,
      'openai-compat-code-pr-blocked',
      'blocked compat code-pr must report llmMode openai-compat-code-pr-blocked'
    );
    assert.equal(res.json.prCreated, false);
    assert.equal(res.json.prBlocked, true);
    assert.equal(res.json.qualityRetry.attempts, 2, 'exactly one self-repair retry → 2 LLM calls total');
    assert.equal(res.json.qualityRetry.resolved, false);
    assert.equal(stub.requests.length, 2, 'at most 1 self-repair retry → exactly 2 model calls');
    assert.equal(githubCalls.length, 0, 'quality-blocked proposal must make 0 GitHub calls');
    assert.equal(geminiCalls.length, 0, '0 Gemini calls');
    assert.equal(res.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must not leak');
    assert.equal(res.raw.includes(DUMMY_GEMINI_KEY), false, 'Gemini key must not leak');
  }

  // 2-2b. 구조화 JSON 파싱 회귀: (a) prBody 내부 ``` 코드블록, (b) <think>+외곽 펜스+내부 펜스, (c) 미이스케이프 개행/정규식/후행쉼표, (d) 잘린 JSON 1회 자가수정 재시도→PR 성공
  {
    resetRequests();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_BASE_URL = stubBase;
    process.env.LLM_MODEL = 'openai/gpt-oss-20b';
    process.env.LLM_STRONG_MODEL = 'openai/gpt-oss-120b';
    process.env.LLM_API_KEY = DUMMY_LLM_API_KEY;
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
    process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;
    process.env.GITHUB_ALLOWED_REPOS = 'coarfamily-cyber/jarvis-luna';

    const embeddedFenceProposal = {
      ...GOOD_PROPOSAL,
      prBody: '## 테스트 실행\n```bash\nnode tests/test_openai_compat_helper.mjs\n```\n완료',
    };

    // (a) 순수 유효 JSON 안에 ```bash 코드블록이 있어도 stripJsonCodeFence가 망가뜨리지 않고 즉시 PR 생성
    llmQueue = [openAiStubReply(JSON.stringify(embeddedFenceProposal))];
    githubResponder = makeGitHubHandler({ prNumber: 302 });
    const resEmbedded = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '헬퍼 모듈 PR 생성해줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(resEmbedded.status, 200);
    assert.equal(resEmbedded.json.prCreated, true, 'valid JSON containing inner ``` fence in prBody must not fail JSON parsing: ' + resEmbedded.json.reason);
    assert.equal(resEmbedded.json.pr.number, 302);
    assert.equal(stub.requests.length, 1);

    // (b) <think>...</think> + 외곽 ```json 펜스 + 내부 ```bash 펜스 + 앞뒤 설명 문장 모두 복구
    resetRequests();
    const wrappedWithThink =
      '<think>Let me craft the JSON carefully.</think>\n여기 제안입니다:\n```json\n' +
      JSON.stringify(embeddedFenceProposal) +
      '\n```\n감사합니다.';
    llmQueue = [openAiStubReply(wrappedWithThink)];
    githubResponder = makeGitHubHandler({ prNumber: 303 });
    const resThink = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '헬퍼 모듈 PR 생성해줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(resThink.status, 200);
    assert.equal(resThink.json.prCreated, true, 'think-tagged fenced JSON with inner fence must parse cleanly: ' + resThink.json.reason);
    assert.equal(resThink.json.pr.number, 303);
    assert.equal(stub.requests.length, 1);

    // (c) 문자열 내부 날 개행 + 정규식 백슬래시(\d+) + 후행 쉼표 자동 복구
    resetRequests();
    const dirtyJson =
      '{\n' +
      '  "summary": "정규식 헬퍼\n개행 포함",\n' +
      '  "designNotes": ["테스트",],\n' +
      '  "files": [\n' +
      '    {"path": "asi-server/src/regex-helper.mjs", "content": "export function isDigits(s) { return /^\\d+$/.test(String(s)); }\n", "action": "create"},\n' +
      '    {"path": "tests/test_regex_helper.mjs", "content": "import assert from \'node:assert/strict\';\nimport { isDigits } from \'../asi-server/src/regex-helper.mjs\';\nassert.equal(isDigits(\'42\'), true);\n", "action": "create"},\n' +
      '  ],\n' +
      '  "prTitle": "feat: 정규식 헬퍼 추가",\n' +
      '  "prBody": "테스트 완료",\n' +
      '  "limitations": [],\n' +
      '}';
    llmQueue = [openAiStubReply(dirtyJson)];
    githubResponder = makeGitHubHandler({ prNumber: 304 });
    const resDirty = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '정규식 헬퍼 PR 올려줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(resDirty.status, 200);
    assert.equal(resDirty.json.prCreated, true, 'dirty JSON (raw newline + \\d + trailing comma) must be repaired and create PR: ' + resDirty.json.reason);
    assert.equal(resDirty.json.pr.number, 304);

    // (d) 1차 응답이 max_tokens로 중간에 잘림(finish_reason: length) → 1회 자가수정 재시도 → 2차 정상 JSON으로 PR 생성
    resetRequests();
    llmQueue = [
      {
        status: 200,
        body: {
          id: 'chatcmpl-trunc',
          object: 'chat.completion',
          choices: [
            {
              index: 0,
              message: { role: 'assistant', content: '{"summary": "잘린 응답", "files": [{"path": "asi-server/src/x.mjs", "content": "export const x = ' },
              finish_reason: 'length',
            },
          ],
        },
      },
      openAiStubReply(JSON.stringify(GOOD_PROPOSAL)),
    ];
    githubResponder = makeGitHubHandler({ prNumber: 305 });
    const resRetry = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '헬퍼 모듈 PR 생성해줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(resRetry.status, 200);
    assert.equal(resRetry.json.prCreated, true, 'truncated JSON on attempt 1 must self-repair on attempt 2: ' + resRetry.json.reason);
    assert.equal(resRetry.json.pr.number, 305);
    assert.equal(resRetry.json.qualityRetry.attempted, true);
    assert.equal(resRetry.json.qualityRetry.attempts, 2);
    assert.equal(resRetry.json.qualityRetry.resolved, true);
    assert.equal(stub.requests.length, 2, 'must perform 1 self-repair retry after truncated JSON');
    const retryMsg = JSON.parse(stub.requests[1].body).messages[1].content;
    assert.ok(retryMsg.includes('구조화 JSON 파싱에 실패'), 'retry prompt must explain JSON parse/truncation failure');
  }

  // 2-3. 어댑터 직접 호출: strong 503 → light 모델 1회 폴백
  {
    resetRequests();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_BASE_URL = stubBase;
    process.env.LLM_MODEL = 'qwen2.5:7b';
    process.env.LLM_STRONG_MODEL = 'llama-3.3-70b-versatile';
    delete process.env.LLM_API_KEY;

    let n = 0;
    stub.handler = async (rec) => {
      n += 1;
      const body = JSON.parse(rec.body);
      if (n === 1) {
        assert.equal(body.model, 'llama-3.3-70b-versatile');
        return stubError(503, 'overloaded');
      }
      assert.equal(body.model, 'qwen2.5:7b');
      return openAiStubReply('경량 모델 폴백 응답입니다.');
    };
    const res = await callOpenAiCompatChat({
      messages: [{ role: 'user', content: 'hi' }],
      tier: 'strong',
      temperature: 0.2,
      maxTokens: 64,
      timeoutMs: 2000,
      totalBudgetMs: 5000,
    });
    assert.equal(res.ok, true, 'strong 503 must fall back once to the light model');
    assert.equal(res.model, 'qwen2.5:7b');
    assert.equal(res.modelTier, 'strong', 'tier must remain strong after model fallback');
    assert.equal(res.fallbackFrom, 'llama-3.3-70b-versatile');
    assert.equal(stub.requests.length, 2, 'exactly one fallback call');
    assert.equal(res.attempts.length, 2);
    assert.equal(res.attempts[0].status, 503);
    assert.equal(res.attempts[1].ok, true);
    assert.equal(res.text, '경량 모델 폴백 응답입니다.');
  }

  // 2-4. 어댑터 직접 호출: strong 타임아웃 → light 모델 1회 폴백
  {
    resetRequests();
    let n = 0;
    stub.handler = async (rec) => {
      n += 1;
      const body = JSON.parse(rec.body);
      if (n === 1) {
        assert.equal(body.model, 'llama-3.3-70b-versatile');
        return new Promise((resolve) => setTimeout(() => resolve(openAiStubReply('너무 늦은 응답')), 1200));
      }
      assert.equal(body.model, 'qwen2.5:7b');
      return openAiStubReply('타임아웃 후 경량 모델 폴백 성공입니다.');
    };
    const startedAt = Date.now();
    const res = await callOpenAiCompatChat({
      messages: [{ role: 'user', content: 'hi' }],
      tier: 'strong',
      timeoutMs: 400,
      totalBudgetMs: 3000,
    });
    assert.equal(res.ok, true, 'strong timeout must fall back once to the light model');
    assert.equal(res.model, 'qwen2.5:7b');
    assert.equal(res.fallbackFrom, 'llama-3.3-70b-versatile');
    assert.ok(Date.now() - startedAt < 2500, 'fallback must happen promptly after the timeout');
    assert.equal(stub.requests.length, 2);
    assert.equal(res.attempts[0].status, 0, 'timeout attempt must be recorded with status 0');
  }

  // 2-5. orchestrate 자동 PR 경로도 openai-compat 코드 PR 파이프라인을 그대로 탄다(llmMode openai-compat-code-pr, Gemini 0회)
  {
    resetRequests();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_BASE_URL = stubBase;
    process.env.LLM_MODEL = 'qwen2.5:7b';
    process.env.LLM_STRONG_MODEL = 'llama-3.3-70b-versatile';
    process.env.LLM_API_KEY = DUMMY_LLM_API_KEY;
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
    process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;
    process.env.GITHUB_ALLOWED_REPOS = 'coarfamily-cyber/jarvis-luna';

    llmQueue = [openAiStubReply(fenceJson(GOOD_PROPOSAL))];
    githubResponder = makeGitHubHandler({ prNumber: 302 });

    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: 'openai-compat 헬퍼 모듈 구현해서 저장해줘', traceId: 'JL-20261229-COMPAT07' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'openai-compat-code-pr', 'orchestrate auto-PR must report openai-compat-code-pr');
    assert.equal(res.json.llmModel, 'llama-3.3-70b-versatile');
    assert.equal(res.json.modelTier, 'strong');
    assert.equal(res.json.llmAnswered, true, 'LLM produced the code proposal → llmAnswered true');
    assert.ok(res.json.codePr, 'orchestrate must expose codePr meta');
    assert.equal(res.json.codePr.prCreated, true);
    assert.equal(res.json.codePr.prNumber, 302);
    assert.equal(res.json.prUrl, 'https://github.com/coarfamily-cyber/jarvis-luna/pull/302');
    assert.equal(stub.requests.length, 1);
    assert.equal(JSON.parse(stub.requests[0].body).model, 'llama-3.3-70b-versatile');
    assert.equal(geminiCalls.length, 0, '0 Gemini calls from orchestrate auto-PR in openai-compat mode');
    assert.equal(res.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must not leak');
    assert.equal(res.raw.includes(DUMMY_GEMINI_KEY), false, 'Gemini key must not leak');
  }

  /* ================= 3. openai-compat 설정 누락·잘못된 프로토콜 → Gemini 0회 + 안전 실패 ================= */
  // 3-1. LLM_BASE_URL 누락
  {
    resetRequests();
    clearLlmEnv();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_MODEL = 'qwen2.5:7b';
    process.env.LLM_API_KEY = DUMMY_LLM_API_KEY;
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;

    const cfg = getOpenAiCompatConfig();
    assert.equal(cfg.ready, false);
    assert.ok(cfg.reason.includes('LLM_BASE_URL'), 'missing LLM_BASE_URL must be explained in Korean');
    assert.equal(cfg.hasApiKey, true);

    const health = await request('GET', '/api/health');
    assert.equal(health.json.openaiCompatReady, false);
    assert.equal(health.json.llmBaseUrlConfigured, false, 'missing base URL → llmBaseUrlConfigured false');
    assert.equal(health.json.geminiDisabled, true, 'geminiDisabled must stay true in openai-compat mode');
    assert.equal(health.json.llmMode, 'openai-compat');
    assert.equal(health.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must never leak in health');
    assert.equal(health.raw.includes(DUMMY_GEMINI_KEY), false, 'GEMINI_API_KEY must never leak in health');

    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '안녕 반가워', traceId: 'JL-20261229-COMPAT04' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'template-fallback', 'missing config must fall back to template-fallback');
    assert.ok(res.json.finalAnswer.includes('template-fallback'));
    assert.ok(res.json.finalAnswer.includes('LLM_BASE_URL'), 'fallback briefing must include Korean guidance');
    assert.equal(geminiCalls.length, 0, '0 Gemini calls when compat config is missing');
    assert.equal(fetchLog.length, 0, 'no fetch at all when LLM_BASE_URL is missing');
    assert.equal(res.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must never leak');
    assert.equal(res.raw.includes(DUMMY_GEMINI_KEY), false, 'GEMINI_API_KEY must never leak');

    const cpr = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: {
        prompt: '모듈 구현해서 PR 올려줘',
        targetRepo: 'coarfamily-cyber/jarvis-luna',
        createPr: true,
      },
    });
    assert.equal(cpr.status, 200);
    assert.equal(cpr.json.ok, true);
    assert.equal(cpr.json.prCreated, false);
    assert.equal(cpr.json.llmMode, 'template-fallback');
    assert.ok(cpr.json.message.includes('LLM_BASE_URL'), 'code-pr missing-config message must guide LLM_BASE_URL');
    assert.ok(cpr.json.reason.includes('LLM_BASE_URL'), 'code-pr missing-config reason must mention LLM_BASE_URL');
    assert.equal(geminiCalls.length, 0, '0 Gemini calls from code-pr with missing compat config');
    assert.equal(fetchLog.length, 0, '0 external fetch from code-pr with missing compat config');
    assert.equal(cpr.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must never leak');
  }

  // 3-2. 잘못된 프로토콜(file://, ftp://) 거부 + 원시 값 비노출
  for (const badUrl of ['file:///etc/passwd', 'ftp://example.com/v1']) {
    resetRequests();
    clearLlmEnv();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_BASE_URL = badUrl;
    process.env.LLM_MODEL = 'qwen2.5:7b';
    process.env.LLM_API_KEY = DUMMY_LLM_API_KEY;
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;

    const cfg = getOpenAiCompatConfig();
    assert.equal(cfg.ready, false, `protocol of ${badUrl} must be rejected`);
    assert.equal(cfg.baseUrl, null);
    assert.equal(cfg.endpointUrl, null);
    assert.ok(cfg.reason.includes('http'), 'reason must state that only http/https is allowed');
    assert.equal(cfg.reason.includes(badUrl), false, 'reason must not echo the raw base URL');

    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '안녕 반가워', traceId: 'JL-20261229-COMPAT05' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'template-fallback');
    assert.equal(fetchLog.length, 0, 'invalid protocol must never trigger fetch');
    assert.equal(geminiCalls.length, 0, 'invalid protocol must still make 0 Gemini calls');
    assert.equal(res.raw.includes(badUrl), false, 'raw LLM_BASE_URL must never leak in the response');
    assert.equal(res.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must never leak in the response');

    const health = await request('GET', '/api/health');
    assert.equal(health.json.openaiCompatReady, false);
    assert.equal(health.json.llmBaseUrlConfigured, false, 'invalid protocol is not a configured base URL');
    assert.equal(health.raw.includes(badUrl), false, 'health must not expose raw LLM_BASE_URL');
    assert.equal(health.raw.includes(DUMMY_LLM_API_KEY), false, 'health must not expose LLM_API_KEY');
  }

  // 3-3. LLM_MODEL 누락 → ready false + 한국어 안내
  {
    resetRequests();
    clearLlmEnv();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_BASE_URL = stubBase;
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
    const cfg = getOpenAiCompatConfig();
    assert.equal(cfg.ready, false);
    assert.ok(cfg.reason.includes('LLM_MODEL'), 'missing LLM_MODEL must be explained in Korean');
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '안녕 반가워', traceId: 'JL-20261229-COMPAT06' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'template-fallback');
    assert.ok(res.json.finalAnswer.includes('LLM_MODEL'));
    assert.equal(fetchLog.length, 0, 'missing LLM_MODEL must make 0 fetch calls');
    assert.equal(geminiCalls.length, 0, 'missing LLM_MODEL must make 0 Gemini calls');
  }

  /* ================= 4. auto 모드 — Gemini 없음/실패 시 openai-compat로 자연 폴백 ================= */
  // 4-1. LLM_PROVIDER 미설정(기본 auto) + GEMINI_API_KEY 없음 + openai-compat 설정 → 호환 어댑터 사용
  {
    resetRequests();
    clearLlmEnv();
    delete process.env.LLM_PROVIDER;
    delete process.env.GEMINI_API_KEY;
    process.env.LLM_BASE_URL = stubBase;
    process.env.LLM_MODEL = 'qwen2.5:7b';
    stub.handler = async () => openAiStubReply('auto 모드에서 OpenAI 호환 LLM으로 응답했습니다.');

    assert.equal(getLlmProvider(), 'auto', 'unset LLM_PROVIDER must default to auto');
    const health = await request('GET', '/api/health');
    assert.equal(health.json.llmProvider, 'auto');
    assert.equal(health.json.openaiCompatReady, true);
    assert.equal(health.json.geminiDisabled, false, 'auto mode must not disable Gemini');
    assert.equal(health.json.llmMode, 'openai-compat', 'auto + compat ready + no Gemini key must report openai-compat');
    assert.equal(health.json.llmModel, 'qwen2.5:7b');

    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '안녕 반가워', traceId: 'JL-20261229-AUTO0001' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'openai-compat', 'auto mode with no Gemini key must use openai-compat seamlessly');
    assert.equal(res.json.llmAnswered, true);
    assert.equal(stub.requests.length, 1);
    assert.equal(geminiCalls.length, 0, 'no GEMINI_API_KEY → 0 Gemini calls');
  }

  // 4-2. auto + GEMINI_API_KEY 있음 + Gemini 성공 → 기존 Gemini 우선 유지(호환 어댑터 0회)
  {
    resetRequests();
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
    geminiResponder = () =>
      jsonResponse({
        candidates: [{ content: { role: 'model', parts: [{ text: 'Gemini 우선 응답입니다.' }] }, finishReason: 'STOP' }],
      });
    stub.handler = async () => {
      throw new Error('compat adapter must not be called when Gemini succeeds');
    };
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '안녕 반가워', traceId: 'JL-20261229-AUTO0002' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini', 'auto mode must keep Gemini primary when it succeeds');
    assert.equal(res.json.llmAnswered, true);
    assert.ok(geminiCalls.length >= 1, 'Gemini must be called first in auto mode');
    assert.equal(stub.requests.length, 0, 'compat adapter must not be called when Gemini succeeds');
  }

  // 4-3. auto + GEMINI_API_KEY 있음 + Gemini 전부 실패(503) → openai-compat로 자연 폴백
  {
    resetRequests();
    geminiResponder = () => jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
    stub.handler = async () => openAiStubReply('Gemini 실패 후 OpenAI 호환 LLM 폴백 응답입니다.');
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '안녕 반가워', traceId: 'JL-20261229-AUTO0003' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'openai-compat', 'auto mode must fall back to openai-compat when Gemini fails');
    assert.equal(res.json.llmAnswered, true);
    assert.ok(geminiCalls.length >= 1, 'Gemini must have been attempted first');
    assert.equal(stub.requests.length, 1, 'then the compatible adapter answers once');
    assert.ok(res.json.finalAnswer.includes('OpenAI 호환 LLM 폴백 응답'));
  }

  /* ================= 5. /api/health — openai-compat 안전 메타데이터 ================= */
  {
    resetRequests();
    clearLlmEnv();
    process.env.LLM_PROVIDER = 'openai-compat';
    process.env.LLM_BASE_URL = stubBase;
    process.env.LLM_API_KEY = DUMMY_LLM_API_KEY;
    process.env.LLM_MODEL = 'qwen2.5:7b';
    process.env.LLM_STRONG_MODEL = 'llama-3.3-70b-versatile';
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;

    const health = await request('GET', '/api/health');
    assert.equal(health.status, 200);
    assert.equal(health.json.ok, true);
    assert.equal(health.json.llmProvider, 'openai-compat');
    assert.equal(health.json.geminiDisabled, true, 'geminiDisabled must be true when LLM_PROVIDER=openai-compat');
    assert.equal(health.json.openaiCompatReady, true);
    assert.equal(health.json.llmBaseUrlConfigured, true);
    assert.equal(health.json.llmOpenAiModel, 'qwen2.5:7b');
    assert.equal(health.json.llmOpenAiStrongModel, 'llama-3.3-70b-versatile');
    assert.equal(health.json.llmMode, 'openai-compat');
    assert.equal(health.json.llmModel, 'qwen2.5:7b');
    assert.equal(health.json.llmStrongModel, 'llama-3.3-70b-versatile');
    assert.deepEqual(health.json.llmModels, ['qwen2.5:7b', 'llama-3.3-70b-versatile']);
    assert.ok(health.json.capabilities.includes('openai-compat-llm-adapter'), 'capability openai-compat-llm-adapter');
    assert.ok(health.json.capabilities.includes('gemini-independent-mode'), 'capability gemini-independent-mode');
    assert.equal(health.raw.includes(stubOrigin), false, 'raw LLM_BASE_URL must never be exposed in /api/health');
    assert.equal(health.raw.includes('/v1'), false, 'endpoint path must not leak in /api/health');
    assert.equal(health.raw.includes(DUMMY_LLM_API_KEY), false, 'LLM_API_KEY must never be exposed in /api/health');
    assert.equal(health.raw.includes(DUMMY_GEMINI_KEY), false, 'GEMINI_API_KEY must never be exposed in /api/health');
    assert.equal(geminiCalls.length, 0);

    delete process.env.GEMINI_API_KEY;
    const health2 = await request('GET', '/api/health');
    assert.equal(health2.json.openaiCompatReady, true, 'compat stays ready without GEMINI_API_KEY');
    assert.equal(health2.json.geminiDisabled, true);
    assert.equal(health2.json.llmMode, 'openai-compat');

    // gemini 전용 모드: openai-compat 설정이 있어도 Gemini만 사용(폴백 없음)
    clearLlmEnv();
    process.env.LLM_PROVIDER = 'gemini';
    process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
    process.env.LLM_BASE_URL = stubBase;
    process.env.LLM_MODEL = 'qwen2.5:7b';
    const health3 = await request('GET', '/api/health');
    assert.equal(health3.json.llmProvider, 'gemini');
    assert.equal(health3.json.geminiDisabled, false, 'gemini mode must not set geminiDisabled');
    assert.equal(health3.json.llmMode, 'gemini');
    geminiResponder = () => jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
    stub.handler = async () => {
      throw new Error('gemini-only mode must never call openai-compat');
    };
    const gemOnly = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '안녕 반가워', traceId: 'JL-20261229-GEM00001' },
    });
    assert.equal(gemOnly.status, 200);
    assert.equal(gemOnly.json.llmMode, 'gemini-error-fallback', 'gemini-only mode must not fall back to openai-compat');
    assert.equal(stub.requests.length, 0, 'gemini-only mode must never hit the compat adapter');
  }

  console.log(
    'ASI OpenAI-compat LLM provider verification PASS: openai-compat + GEMINI_API_KEY set → 0 Gemini calls · free chat via local /chat/completions stub (keyless no-auth + LLM_API_KEY Bearer, llmMode openai-compat/llmAnswered) · strong tier LLM_STRONG_MODEL · config normalization (slash, /chat/completions dedupe, exact metadata keys) · code PR pipeline 0 Gemini calls, markdown-fenced JSON, strong model, 1-shot quality-gate self-repair (|| true → feedback → PR, persistent → openai-compat-code-pr-blocked with 0 GitHub calls) · strong 503/timeout → light 1-shot fallback · missing/invalid config (file://, ftp://) → template-fallback Korean guidance, 0 fetch, no raw URL/key leak · auto mode: no Gemini key → compat, Gemini primary kept, Gemini 503 → compat fallback · health openaiCompatReady/llmBaseUrlConfigured/llmOpenAiModel/llmOpenAiStrongModel/geminiDisabled + 2 capabilities, no raw URL/key leak'
  );
} finally {
  for (const [k, v] of Object.entries(savedEnv)) {
    if (v !== undefined) process.env[k] = v;
    else delete process.env[k];
  }
  stubServer.close();
  if (typeof stubServer.closeAllConnections === 'function') stubServer.closeAllConnections();
  server.close();
}
process.exit(0);
