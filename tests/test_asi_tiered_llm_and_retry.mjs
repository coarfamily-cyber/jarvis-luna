#!/usr/bin/env node
/**
 * JARVIS LUNA · 무료 LLM 난이도 기반 모델 라우팅 + 코드 PR 품질 게이트 1회 자가수정 재시도 회귀 테스트
 *
 * 검증 범위:
 *  1) 정적 계약 — GEMINI_DEFAULT_MODEL(gemini-3.5-flash-lite) · GEMINI_STRONG_MODEL(gemini-3.5-flash) ·
 *     getGeminiModelChain({ tier }) · resolveModelTier · health capabilities 'tiered-model-routing' · 'code-pr-quality-retry'
 *  2) 모델 체인 단위 검증
 *     - light: [기본 모델, gemini-flash-lite-latest, 강한 모델] (중복 제거)
 *     - strong: [강한 모델, 기본 모델, gemini-flash-lite-latest] (중복 제거)
 *     - GEMINI_STRONG_MODEL 정상 override / 잘못된 값 무시 / 기본 모델과 겹칠 때 dedupe
 *  3) 난이도 판정(resolveModelTier)
 *     - 일상·인사("안녕 반가워") → light / 코딩·PR·복합 다단계 기술 요청 → strong
 *  4) /api/health — llmStrongModel · llmTierChains · capabilities 2종
 *  5) 자동 폴백 — strong(gemini-3.5-flash) 503/429 → 기본 모델(gemini-3.5-flash-lite) 폴백
 *     (callGeminiWithRetryFallback 직접 호출 + /api/asi/orchestrate HTTP 경로)
 *  6) HTTP 라우팅 — 코딩/PR 요청은 strong tier(gemini-3.5-flash), 일상 인사는 light tier(gemini-3.5-flash-lite)
 *     + 응답 modelTier · Synthesizer step 메타데이터(modelTier/llmModelUsed) · trace
 *  7) 1회 자가수정 재시도 — POST /api/asi/code-pr(createPr:true)
 *     - 1차 제안 `|| true` 실패 → 2차 요청에 정확한 반려 사유 피드백 → 2차 정상 제안 → 품질 게이트 통과 후 PR 생성
 *     - 1차 제안 JS 구문 오류 실패 → 2차 피드백에 구문 오류 사유 포함 → 정상 제안으로 PR 생성
 *     - 계속 실패 시 정확히 1회만 재시도(총 2회 호출)하고 차단 · GitHub 브랜치/커밋/PR 변경 0건 · 1차/2차 사유 모두 보고
 *
 * 실행: node tests/test_asi_tiered_llm_and_retry.mjs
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

// 테스트 전용 합성 키(실제 키 아님) — 실제 환경변수 값은 절대 출력하지 않는다.
const DUMMY_GEMINI_KEY = 'test-dummy-gemini-tiered-routing-key-0123456789abcdef';
const DUMMY_GITHUB_TOKEN = ['ghp', 'DummyGitHubTokenTieredRouting', '0123456789abcdefghij'].join('_');

/* ================= 0. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes("const GEMINI_DEFAULT_MODEL = 'gemini-3.5-flash-lite';"), 'default model must stay gemini-3.5-flash-lite');
assert.ok(serverSrc.includes("const GEMINI_STRONG_MODEL = 'gemini-3.5-flash';"), 'strong free model must be gemini-3.5-flash');
assert.ok(serverSrc.includes('function getGeminiStrongModel('), 'server.js must define getGeminiStrongModel');
assert.ok(serverSrc.includes("process.env.GEMINI_STRONG_MODEL"), 'strong model must be overridable via GEMINI_STRONG_MODEL');
assert.ok(serverSrc.includes('function getGeminiModelChain({ tier = \'light\' } = {})'), 'getGeminiModelChain must accept { tier }');
assert.ok(serverSrc.includes('function resolveModelTier('), 'server.js must define resolveModelTier');
assert.ok(serverSrc.includes('async function callGeminiWithRetryFallback('), 'server.js must define the shared retry/fallback helper');
assert.ok(serverSrc.includes("'tiered-model-routing'"), 'health must advertise tiered-model-routing');
assert.ok(serverSrc.includes("'code-pr-quality-retry'"), 'health must advertise code-pr-quality-retry');
assert.ok(serverSrc.includes('CODE_PROPOSAL_SELF_REPAIR_MAX_RETRIES = 1'), 'self-repair retry must be capped at 1');
assert.equal(serverSrc.includes('?key='), false, 'Gemini key must never be placed in a URL query string');

/* ================= 1. 테스트 환경 준비(무자격증명 + mock fetch) ================= */
const savedEnv = {
  GEMINI_API_KEY: process.env.GEMINI_API_KEY,
  GEMINI_MODEL: process.env.GEMINI_MODEL,
  GEMINI_STRONG_MODEL: process.env.GEMINI_STRONG_MODEL,
  GITHUB_TOKEN: process.env.GITHUB_TOKEN,
  GITHUB_ALLOWED_REPOS: process.env.GITHUB_ALLOWED_REPOS,
};
delete process.env.GEMINI_API_KEY;
delete process.env.GEMINI_MODEL;
delete process.env.GEMINI_STRONG_MODEL;
delete process.env.GITHUB_TOKEN;
delete process.env.GITHUB_ALLOWED_REPOS;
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
    if (idToken === 'tiered-retry-test-valid-token') {
      return { uid: 'test-uid-tiered-retry', email: 'test@example.com', name: '테스트 사용자' };
    }
    return originalVerify(idToken);
  };
  return realAuth;
};

const serverMod = requireFromServer('./server.js');
const { getGeminiModelChain, getGeminiStrongModel, resolveModelTier, callGeminiWithRetryFallback } = serverMod;
for (const [name, fn] of Object.entries({ getGeminiModelChain, getGeminiStrongModel, resolveModelTier, callGeminiWithRetryFallback })) {
  assert.equal(typeof fn, 'function', `${name} must be exported for tests`);
}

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

function jsonResponse(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { 'content-type': 'application/json' } });
}
function geminiTextResponse(text) {
  return jsonResponse({
    candidates: [{ content: { role: 'model', parts: [{ text }] }, finishReason: 'STOP' }],
  });
}
function assertNoSecret(text, label) {
  assert.equal(String(text).includes(DUMMY_GEMINI_KEY), false, `secret key must never appear in ${label}`);
  assert.equal(String(text).includes(DUMMY_GITHUB_TOKEN), false, `GitHub token must never appear in ${label}`);
}

const VALID_TOKEN = 'tiered-retry-test-valid-token';

function makeGitHubHandler({ calls, prNumber = 201 }) {
  return async (rec) => {
    const u = new URL(rec.url);
    if (u.hostname !== 'api.github.com') throw new Error('unexpected GitHub mock host: ' + rec.url);
    calls.push(rec);
    const p = u.pathname;
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna') {
      return jsonResponse({ default_branch: 'main', full_name: 'coarfamily-cyber/jarvis-luna' }, 200);
    }
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna/git/ref/heads/main') {
      return jsonResponse({ ref: 'refs/heads/main', object: { sha: 'base-sha-tiered' } }, 200);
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

const VALID_MODULE = 'export function add(a, b) {\n  return a + b;\n}\n';
const VALID_TEST = [
  "import assert from 'node:assert/strict';",
  "import { add } from '../asi-server/src/tier-helper.mjs';",
  'assert.equal(add(1, 2), 3);',
  "console.log('tier helper PASS');",
  '',
].join('\n');

function makeProposal(summary, files) {
  return {
    summary,
    designNotes: ['난이도 라우팅·재시도 테스트 제안'],
    files,
    prTitle: `feat: ${summary}`,
    prBody: `## 변경 요약\n- ${summary}`,
    limitations: ['테스트 환경'],
  };
}

const GOOD_PROPOSAL = makeProposal('티어 헬퍼 모듈과 테스트 추가', [
  { path: 'asi-server/src/tier-helper.mjs', content: VALID_MODULE, action: 'create' },
  { path: 'tests/test_tier_helper.mjs', content: VALID_TEST, action: 'create' },
]);

const ALWAYS_TRUE_PROPOSAL = makeProposal('always-true 버그 제안', [
  {
    path: 'asi-server/src/bad-tier.mjs',
    content: "export const ok = process.env.FLAG === 'true' || true;\n",
    action: 'create',
  },
]);

const SYNTAX_ERROR_PROPOSAL = makeProposal('구문 오류 제안', [
  {
    path: 'asi-server/src/broken-tier.mjs',
    content: 'export function broken( {\n  return 1;\n}\n',
    action: 'create',
  },
]);

try {
  /* ================= 2. 모델 체인 / 난이도 판정 단위 검증 ================= */
  delete process.env.GEMINI_MODEL;
  delete process.env.GEMINI_STRONG_MODEL;
  assert.equal(getGeminiStrongModel(), 'gemini-3.5-flash', 'default strong model must be gemini-3.5-flash');
  assert.deepEqual(
    getGeminiModelChain({ tier: 'light' }),
    ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest', 'gemini-3.5-flash'],
    'light tier chain must keep the default model first to conserve free quota'
  );
  assert.deepEqual(
    getGeminiModelChain(),
    ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest', 'gemini-3.5-flash'],
    'no-arg chain must default to light tier'
  );
  assert.deepEqual(
    getGeminiModelChain({ tier: 'strong' }),
    ['gemini-3.5-flash', 'gemini-3.5-flash-lite', 'gemini-flash-lite-latest'],
    'strong tier chain must put gemini-3.5-flash first and fall back to the lite default'
  );

  process.env.GEMINI_STRONG_MODEL = 'gemini-custom-strong';
  assert.equal(getGeminiStrongModel(), 'gemini-custom-strong', 'GEMINI_STRONG_MODEL override must be honored');
  assert.deepEqual(getGeminiModelChain({ tier: 'strong' }), [
    'gemini-custom-strong',
    'gemini-3.5-flash-lite',
    'gemini-flash-lite-latest',
  ]);
  assert.deepEqual(getGeminiModelChain({ tier: 'light' }), [
    'gemini-3.5-flash-lite',
    'gemini-flash-lite-latest',
    'gemini-custom-strong',
  ]);
  process.env.GEMINI_STRONG_MODEL = 'bad model?x';
  assert.equal(getGeminiStrongModel(), 'gemini-3.5-flash', 'invalid GEMINI_STRONG_MODEL must fall back to default');
  process.env.GEMINI_STRONG_MODEL = 'gemini-3.5-flash-lite';
  assert.deepEqual(
    getGeminiModelChain({ tier: 'strong' }),
    ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest'],
    'strong chain must deduplicate when strong model equals the default model'
  );
  assert.deepEqual(
    getGeminiModelChain({ tier: 'light' }),
    ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest'],
    'light chain must deduplicate when strong model equals the default model'
  );
  delete process.env.GEMINI_STRONG_MODEL;

  // 난이도 판정
  assert.equal(resolveModelTier({ prompt: '안녕 반가워' }), 'light', 'casual greeting must route to light tier');
  assert.equal(resolveModelTier({ prompt: '오늘 할 일 우선순위 정리해줘' }), 'light', 'daily planning chat must stay light');
  assert.equal(resolveModelTier({ prompt: '주말 날씨 알려줘' }), 'light', 'simple weather question must stay light');
  assert.equal(resolveModelTier({ prompt: '간단히 인사해줘' }), 'light');
  assert.equal(resolveModelTier({ prompt: '아무 내용', codingIntent: true }), 'strong', 'codingIntent must force strong tier');
  assert.equal(resolveModelTier({ prompt: '아무 내용', prRequested: true }), 'strong', 'prRequested must force strong tier');
  assert.equal(resolveModelTier({ prompt: '코드 모듈 구현해줘' }), 'strong', 'coding prompt must route to strong tier');
  assert.equal(
    resolveModelTier({ prompt: 'API 서버의 캐시 성능을 최적화하고 테스트 코드를 작성해줘' }),
    'strong',
    'complex multi-step technical prompt must route to strong tier'
  );
  assert.equal(resolveModelTier({ prompt: '', forceTier: 'strong' }), 'strong');
  assert.equal(resolveModelTier({ prompt: '코드 구현', forceTier: 'light' }), 'light');

  /* ================= 3. /api/health ================= */
  process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
  resetFetch(async (rec) => {
    throw new Error('health must not call fetch: ' + rec.url);
  });
  const health = await request('GET', '/api/health');
  assert.equal(health.status, 200);
  assert.equal(health.json.ok, true);
  assert.equal(health.json.llmMode, 'gemini');
  assert.equal(health.json.llmModel, 'gemini-3.5-flash-lite', 'default llmModel must stay gemini-3.5-flash-lite');
  assert.equal(health.json.llmStrongModel, 'gemini-3.5-flash', 'health must expose the strong free model');
  assert.deepEqual(health.json.llmModels, ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest', 'gemini-3.5-flash']);
  assert.deepEqual(health.json.llmTierChains, {
    light: ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest', 'gemini-3.5-flash'],
    strong: ['gemini-3.5-flash', 'gemini-3.5-flash-lite', 'gemini-flash-lite-latest'],
  });
  assert.ok(health.json.capabilities.includes('tiered-model-routing'), 'health must list tiered-model-routing');
  assert.ok(health.json.capabilities.includes('code-pr-quality-retry'), 'health must list code-pr-quality-retry');
  assertNoSecret(health.raw, '/api/health response');
  assert.equal(fetchCalls.length, 0, 'health must not call fetch');

  process.env.GEMINI_STRONG_MODEL = 'gemini-custom-strong';
  const healthOverride = await request('GET', '/api/health');
  assert.equal(healthOverride.json.llmStrongModel, 'gemini-custom-strong');
  assert.equal(healthOverride.json.llmTierChains.strong[0], 'gemini-custom-strong');
  delete process.env.GEMINI_STRONG_MODEL;

  /* ================= 4. 자동 폴백: strong(gemini-3.5-flash) 503/429 → gemini-3.5-flash-lite ================= */
  // 4-1. 직접 호출 — 503 2회 → 기본 모델 폴백 성공
  {
    const calls = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      calls.push(model);
      if (model === 'gemini-3.5-flash') return jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
      return geminiTextResponse('기본 모델 폴백 성공 응답입니다.');
    });
    const res = await callGeminiWithRetryFallback({
      tier: 'strong',
      buildRequestBody: () => ({ contents: [{ role: 'user', parts: [{ text: 'hi' }] }] }),
      perAttemptTimeoutMs: 1000,
      totalBudgetMs: 6000,
    });
    assert.equal(res.ok, true, 'strong 503 must fall back to the default lite model');
    assert.equal(res.model, 'gemini-3.5-flash-lite');
    assert.equal(res.modelTier, 'strong', 'fallback must still report the requested strong tier');
    assert.deepEqual(calls, ['gemini-3.5-flash', 'gemini-3.5-flash', 'gemini-3.5-flash-lite']);
  }

  // 4-2. 직접 호출 — 429 2회 → 기본 모델 폴백 성공
  {
    const calls = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      calls.push(model);
      if (model === 'gemini-3.5-flash') return jsonResponse({ error: { code: 429, message: 'quota exceeded' } }, 429);
      return geminiTextResponse('429 후 기본 모델 폴백 성공 응답입니다.');
    });
    const res = await callGeminiWithRetryFallback({
      tier: 'strong',
      buildRequestBody: () => ({ contents: [{ role: 'user', parts: [{ text: 'hi' }] }] }),
      perAttemptTimeoutMs: 1000,
      totalBudgetMs: 6000,
    });
    assert.equal(res.ok, true, 'strong 429 must fall back to the default lite model');
    assert.equal(res.model, 'gemini-3.5-flash-lite');
    assert.deepEqual(calls, ['gemini-3.5-flash', 'gemini-3.5-flash', 'gemini-3.5-flash-lite']);
  }

  // 4-3. HTTP orchestrate 코딩 요청 — strong 503 2회 → gemini-3.5-flash-lite 폴백 + modelTier:strong 유지
  {
    delete process.env.GITHUB_TOKEN;
    const models = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        const model = modelFromUrl(rec.url);
        models.push(model);
        if (model === 'gemini-3.5-flash') return jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
        return geminiTextResponse('코딩 강등 폴백 응답 본문입니다. 충분히 긴 답변입니다.');
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '이 기능 코드로 구현해줘', traceId: 'JL-20261229-TIERFB1' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.modelTier, 'strong', 'coding request must remain tagged strong tier after fallback');
    assert.equal(res.json.llmModel, 'gemini-3.5-flash-lite', 'fallback report must show the model actually used');
    assert.deepEqual(models, ['gemini-3.5-flash', 'gemini-3.5-flash', 'gemini-3.5-flash-lite']);
    assert.equal(res.json.steps[3].modelTier, 'strong', 'Synthesizer step must carry modelTier metadata');
    assert.equal(res.json.steps[3].llmModelUsed, 'gemini-3.5-flash-lite');
  }

  /* ================= 5. HTTP 라우팅: 코딩/PR → strong, 일상 인사 → light ================= */
  // 5-1. 일상 인사 → light tier(gemini-3.5-flash-lite)
  {
    delete process.env.GITHUB_TOKEN;
    const models = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        models.push(modelFromUrl(rec.url));
        return geminiTextResponse('안녕하세요, 수뽕 님. 오늘도 준비됐습니다.');
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '안녕 반가워', traceId: 'JL-20261229-TIERLG1' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.modelTier, 'light', 'casual greeting must route to light tier');
    assert.equal(res.json.llmModel, 'gemini-3.5-flash-lite');
    assert.deepEqual(models, ['gemini-3.5-flash-lite'], 'light tier must call the lite default model first');
    assert.equal(res.json.steps[3].modelTier, 'light');
    assert.equal(res.json.steps[3].llmModelUsed, 'gemini-3.5-flash-lite');
    assert.ok(res.json.steps[3].summary.includes('light tier'), 'Synthesizer summary must disclose the tier');
  }

  // 5-2. 코딩 요청(codingIntent) → strong tier(gemini-3.5-flash)
  {
    delete process.env.GITHUB_TOKEN;
    const models = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        models.push(modelFromUrl(rec.url));
        return geminiTextResponse('구현 방향을 정리했습니다. 아래 코드를 참고하세요.');
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '코드 모듈 구현 방법 설계해줘', traceId: 'JL-20261229-TIERST1' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.codingIntent, true);
    assert.equal(res.json.modelTier, 'strong', 'coding/technical request must route to strong tier');
    assert.equal(res.json.llmModel, 'gemini-3.5-flash');
    assert.deepEqual(models, ['gemini-3.5-flash'], 'strong tier must call gemini-3.5-flash first');
    assert.equal(res.json.steps[3].modelTier, 'strong');
    assert.equal(res.json.steps[3].llmModelUsed, 'gemini-3.5-flash');
    assert.ok(res.json.steps[3].summary.includes('strong tier'));
  }

  /* ================= 6. 1회 자가수정 재시도 — POST /api/asi/code-pr (createPr:true) ================= */
  process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
  process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;

  // 6-1. 1차 제안 `|| true` 실패 → 2차 요청에 반려 사유 피드백 → 2차 정상 제안 통과 → PR 생성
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
      if (rec.url.startsWith('https://api.github.com/')) {
        return makeGitHubHandler({ calls: ghCalls, prNumber: 211 })(rec);
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '티어 헬퍼 모듈과 테스트 구현해서 PR 올려줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.ok, true);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.modelTier, 'strong', 'code-pr code proposal must route to strong tier');
    assert.equal(res.json.llmModel, 'gemini-3.5-flash');
    assert.equal(res.json.prCreated, true, 'second valid proposal must pass the gate and create the PR: ' + res.json.prBlockReason);
    assert.equal(res.json.prBlocked, false);
    assert.equal(res.json.pr.number, 211);
    assert.equal(res.json.quality.blocked, false, 'final proposal must pass the exact same quality gate');

    assert.equal(geminiBodies.length, 2, 'must call Gemini once for generation plus exactly one self-repair retry');
    assert.equal(geminiBodies[0].model, 'gemini-3.5-flash');
    assert.equal(geminiBodies[1].model, 'gemini-3.5-flash');
    const firstUserText = geminiBodies[0].body.contents[0].parts[0].text;
    const retryUserText = geminiBodies[1].body.contents[0].parts[0].text;
    assert.equal(firstUserText.includes('[자동 품질 게이트 반려'), false, 'first attempt must not carry retry feedback');
    assert.ok(retryUserText.includes('[자동 품질 게이트 반려 — 1회 자가 수정 재시도]'), 'retry must carry the self-repair feedback block');
    assert.ok(retryUserText.includes('항상 참'), 'retry feedback must include the exact always-true failure reason');

    assert.equal(res.json.qualityRetry.attempted, true, 'response must report the attempted self-repair');
    assert.equal(res.json.qualityRetry.attempts, 2);
    assert.equal(res.json.qualityRetry.resolved, true, 'resolved must be true when the retry passes');
    assert.ok(
      res.json.qualityRetry.firstFailureReasons.some((r) => r.includes('항상 참')),
      'firstFailureReasons must keep the first attempt failure reason'
    );

    const refCreates = ghCalls.filter((c) => c.method === 'POST' && new URL(c.url).pathname.endsWith('/git/refs'));
    const pullCreates = ghCalls.filter((c) => c.method === 'POST' && new URL(c.url).pathname.endsWith('/pulls'));
    assert.equal(refCreates.length, 1, 'only the valid second proposal may create a branch');
    assert.equal(pullCreates.length, 1, 'only one PR may be created');
    assert.equal(ghCalls.some((c) => c.method === 'PUT' && JSON.parse(c.body).content.includes('|| true')), false, 'blocked first proposal must never be committed');
    const pullBody = JSON.parse(pullCreates[0].body).body;
    assert.ok(pullBody.includes('품질 게이트 판정: 통과(passed)'), 'PR body must carry the passing quality report');
    assertNoSecret(res.raw, 'self-repair success response');
  }

  // 6-2. 1차 제안 JS 구문 오류 실패 → 2차 피드백에 구문 오류 사유 포함 → 정상 제안 통과 → PR 생성
  {
    const ghCalls = [];
    const geminiBodies = [];
    const proposalQueue = [SYNTAX_ERROR_PROPOSAL, GOOD_PROPOSAL];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        geminiBodies.push(JSON.parse(rec.body));
        const next = proposalQueue[Math.min(geminiBodies.length - 1, proposalQueue.length - 1)];
        return geminiTextResponse(JSON.stringify(next));
      }
      if (rec.url.startsWith('https://api.github.com/')) {
        return makeGitHubHandler({ calls: ghCalls, prNumber: 212 })(rec);
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '구문 오류 고쳐서 헬퍼 모듈 PR 올려줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.prCreated, true, 'retry after syntax failure must create the PR: ' + res.json.prBlockReason);
    assert.equal(res.json.pr.number, 212);
    assert.equal(geminiBodies.length, 2);
    const retryUserText = geminiBodies[1].contents[0].parts[0].text;
    assert.ok(retryUserText.includes('[자동 품질 게이트 반려 — 1회 자가 수정 재시도]'));
    assert.ok(retryUserText.includes('JS 구문 기본 검증 실패'), 'retry feedback must include the syntax gate reason');
    assert.equal(res.json.qualityRetry.attempted, true);
    assert.equal(res.json.qualityRetry.resolved, true);
    assert.ok(res.json.qualityRetry.firstFailureReasons.some((r) => r.includes('구문') || r.includes('괄호')));
    assert.equal(ghCalls.filter((c) => c.method === 'POST' && new URL(c.url).pathname.endsWith('/git/refs')).length, 1);
    assert.equal(ghCalls.filter((c) => c.method === 'POST' && new URL(c.url).pathname.endsWith('/pulls')).length, 1);
  }

  // 6-3. 계속 실패 → 정확히 1회만 재시도(총 2회 호출) 후 차단, 브랜치/커밋/PR 변경 0건, 1·2차 사유 보고
  {
    const ghCalls = [];
    const geminiModels = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        geminiModels.push(modelFromUrl(rec.url));
        return geminiTextResponse(JSON.stringify(ALWAYS_TRUE_PROPOSAL));
      }
      if (rec.url.startsWith('https://api.github.com/')) {
        ghCalls.push(rec);
        return makeGitHubHandler({ calls: [], prNumber: 213 })(rec);
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: 'jarvis-luna에 버그 있는 모듈 구현해서 저장해줘', traceId: 'JL-20261229-RETRY03' },
    });
    assert.equal(res.status, 200, 'persistent gate failure must still return 200 safely');
    assert.equal(res.json.llmMode, 'gemini-code-pr');
    assert.equal(res.json.modelTier, 'strong');
    assert.equal(res.json.prUrl, null);
    assert.equal(res.json.prBranch, null);
    assert.equal(res.json.codePr.prCreated, false);
    assert.equal(res.json.codePr.prBlocked, true, 'persistent failure after 1 retry must stay blocked');
    assert.ok(res.json.codePr.prBlockReason.includes('자동 품질 게이트 차단'));
    assert.ok(res.json.codePr.prBlockReason.includes('항상 참'));
    assert.equal(geminiModels.length, 2, 'at most 1 self-repair retry → exactly 2 Gemini calls total');
    assert.equal(ghCalls.length, 0, 'quality-blocked proposal must never reach GitHub (0 branch/commit/PR mutations)');
    assert.equal(res.json.codePr.qualityRetry.attempted, true);
    assert.equal(res.json.codePr.qualityRetry.attempts, 2);
    assert.equal(res.json.codePr.qualityRetry.resolved, false);
    assert.ok(res.json.codePr.qualityRetry.firstFailureReasons.some((r) => r.includes('항상 참')), 'first attempt reason must be reported');
    assert.ok(res.json.codePr.qualityRetry.finalFailureReasons.some((r) => r.includes('항상 참')), 'second attempt reason must be reported');
    assert.ok(res.json.finalAnswer.includes('자가 수정 재시도 1회 수행 후에도 차단'), 'finalAnswer must disclose both attempts stayed blocked');
    assert.ok(res.json.finalAnswer.includes('1차 사유'), 'finalAnswer must report the first attempt reason');
    assert.ok(res.json.finalAnswer.includes('2차 사유'), 'finalAnswer must report the second attempt reason');
    assert.ok(res.json.finalAnswer.includes('PR 생성 차단'));
    assertNoSecret(res.raw, 'persistent gate-blocked response');
  }

  // 6-3b. code-pr 직접 호출(createPr:true)도 계속 실패 시 같은 차단 계약을 유지한다.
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
        return makeGitHubHandler({ calls: [], prNumber: 214 })(rec);
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '버그 있는 모듈 PR 올려줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.prCreated, false);
    assert.equal(res.json.prBlocked, true);
    assert.equal(res.json.pr, null);
    assert.equal(geminiCount, 2, 'exactly one self-repair retry → 2 Gemini calls total');
    assert.equal(ghCalls.length, 0, 'still 0 GitHub/branch/PR mutations');
    assert.equal(res.json.qualityRetry.attempts, 2);
    assert.equal(res.json.qualityRetry.resolved, false);
  }

  // 6-4. createPr:false 미리보기는 재시도 없이 1회 생성만 수행(자가수정은 PR 생성 파이프라인에서만)
  {
    let geminiCount = 0;
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        geminiCount += 1;
        return geminiTextResponse(JSON.stringify(ALWAYS_TRUE_PROPOSAL));
      }
      if (rec.url.startsWith('https://api.github.com/')) {
        throw new Error('preview must never reach GitHub');
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    });
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '버그 있는 모듈 미리보기', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: false },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.prCreated, false);
    assert.equal(res.json.prBlocked, false, 'preview only must not claim PR was blocked');
    assert.equal(res.json.quality.blocked, true, 'preview must still surface the quality block');
    assert.equal(geminiCount, 1, 'preview must not spend an extra self-repair retry');
    assert.equal(res.json.qualityRetry.attempted, false);
  }

  console.log(
    'ASI tiered free-LLM routing + 1-shot quality-gate self-repair PASS: light/strong model chains (dedupe, GEMINI_STRONG_MODEL override/invalid) · resolveModelTier (casual→light, coding/PR→strong) · health llmStrongModel/llmTierChains/capabilities · strong 503/429→gemini-3.5-flash-lite fallback · orchestrate routing + modelTier step metadata · 1-shot self-repair (|| true→feedback→valid PR, syntax→feedback→valid PR, persistent→blocked after exactly 2 calls·0 GitHub mutations, preview no retry)'
  );
} finally {
  server.close();
  for (const [k, v] of Object.entries(savedEnv)) {
    if (v === undefined) delete process.env[k];
    else process.env[k] = v;
  }
}
