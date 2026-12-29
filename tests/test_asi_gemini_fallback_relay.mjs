#!/usr/bin/env node
/**
 * JARVIS LUNA · Gemini 503 자동 재시도·보조 모델 폴백 + 무상태(stateless) 릴레이 안내 회귀 테스트 (ASI v2.9.6)
 *
 * 검증 범위:
 *  1) 정적 계약 — 기본 모델 gemini-3.5-flash-lite, 보조 모델 후보(gemini-flash-lite-latest, gemini-3.5-flash),
 *     재시도 백오프 600ms, 총 예산(19초), relay_unavailable_stateless 안내(서버 + app.js)
 *  2) /api/health — version 2.9.6 · llmModel(기본/override) · llmModels(중복 없는 체인) · gemini-retry-fallback
 *  3) 무상태(stateless) 릴레이 엔드포인트 — 인증 경계(401) 유지 + 503 relay_unavailable_stateless + 한국어 안내
 *     (POST /api/relay/turns, /api/relay/nodes, /turns/:id/approve, DELETE /nodes/:id, /agent/poll, /agent/result)
 *  4) Gemini 재시도·폴백 시나리오
 *     - 503 1회 → 600ms 백오프 후 같은 모델 재시도 성공(llmModel=기본 모델)
 *     - 503 2회 → 보조 모델 gemini-flash-lite-latest 폴백 성공(llmModel=실제 사용 모델)
 *     - 503 2회 + 보조 1 실패 → 두 번째 보조 모델 gemini-3.5-flash 폴백 성공
 *     - 404(모델 없음) → 재시도 없이 다음 보조 모델로 폴백
 *     - 400(요청 오류) → 재시도·폴백 없이 1회 호출 후 종료
 *     - 429 전체 실패 → 200 템플릿 폴백(무료 할당량 초과(429)) · 시도 순서 6회(모델당 2회)
 *     - 일시 타임아웃 → 재시도·폴백 + 총 예산(작은 예산으로 실측) 초과 시 조기 종료
 *     - GEMINI_MODEL 보조 모델과 겹칠 때 중복 없이 순서 유지
 *     - GEMINI_MODEL=gemini-2.5-flash 일 때만 thinkingConfig 전달
 *     - POST /api/asi/code-pr 도 같은 재시도·폴백 헬퍼 경유(503 → 보조 모델 성공)
 *  5) app.js VM 추출 실행 — 무상태 릴레이 503 응답이면 서버의 친절한 안내를 그대로 표시하고,
 *     일반 500 오류는 기존 "집 PC 릴레이 전송 실패: ..." 문구를 유지하는지 확인
 *
 * 실행: node tests/test_asi_gemini_fallback_relay.mjs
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
const serverPath = path.join(ROOT, 'asi-server', 'server.js');
const serverSrc = fs.readFileSync(serverPath, 'utf8');
const hubApp = fs.readFileSync(path.join(ROOT, 'asi-server', 'src', 'app.js'), 'utf8');

// 테스트 전용 합성 키(실제 키 아님) — 실제 환경변수 값은 절대 출력하지 않는다.
const DUMMY_GEMINI_KEY = 'test-dummy-gemini-fallback-key-0123456789abcdef';
const RELAY_MESSAGE =
  '현재 클라우드 무상태(stateless) 모드라 집 PC 릴레이 큐를 사용할 수 없습니다. 일반 자유 대화(자동 모드)나 GitHub PR 연동을 이용하세요.';

/* ================= 0. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes("const GEMINI_DEFAULT_MODEL = 'gemini-3.5-flash-lite';"), 'default Gemini model must be gemini-3.5-flash-lite');
assert.ok(
  serverSrc.includes("const GEMINI_FALLBACK_MODELS = ['gemini-flash-lite-latest', 'gemini-3.5-flash'];"),
  'server.js must define the free fallback model candidates in order'
);
assert.ok(serverSrc.includes('const GEMINI_RETRY_BACKOFF_MS = 600;'), 'server.js must define the 600ms retry backoff');
assert.ok(serverSrc.includes('const GEMINI_TOTAL_BUDGET_MS = 19000;'), 'server.js must bound the chat Gemini budget (19s)');
assert.ok(serverSrc.includes('async function callGeminiWithRetryFallback('), 'server.js must define the shared retry/fallback helper');
assert.ok(serverSrc.includes('function getGeminiModelChain('), 'server.js must define getGeminiModelChain');
assert.ok(serverSrc.includes("const GEMINI_STRONG_MODEL = 'gemini-3.5-flash';"), 'server.js must define the free strong model');
assert.ok(serverSrc.includes('function getGeminiStrongModel('), 'server.js must validate GEMINI_STRONG_MODEL override');
assert.ok(serverSrc.includes('function resolveModelTier('), 'server.js must classify light/strong request difficulty');
assert.ok(
  /callGeminiFreeChat[\s\S]*?callGeminiWithRetryFallback\(/.test(serverSrc),
  'callGeminiFreeChat must go through the shared retry/fallback helper'
);
assert.ok(
  /callGeminiCodeProposal[\s\S]*?callGeminiWithRetryFallback\(/.test(serverSrc),
  'callGeminiCodeProposal must go through the shared retry/fallback helper'
);
assert.ok(serverSrc.includes("const RELAY_STATELESS_CODE = 'relay_unavailable_stateless';"), 'server.js must define relay_unavailable_stateless');
assert.ok(serverSrc.includes('async function requireRelayStorage('), 'server.js must define the stateless relay guard');
for (const route of [
  "app.post('/api/relay/nodes', requireAuth, requireRelayStorage,",
  "app.delete('/api/relay/nodes/:nodeId', requireAuth, requireRelayStorage,",
  "app.post('/api/relay/turns', requireAuth, requireRelayStorage,",
  "app.post('/api/relay/turns/:turnId/approve', requireAuth, requireRelayStorage,",
]) {
  assert.ok(serverSrc.includes(route), `relay route must be guarded in stateless mode: ${route}`);
}
assert.ok(serverSrc.includes("version: '2.9.6'"), 'health version must be 2.9.6');
assert.ok(serverSrc.includes("'gemini-retry-fallback'"), 'health must advertise gemini-retry-fallback');
assert.ok(serverSrc.includes('llmModels: hasGeminiKey() ? getGeminiModelChain() : []'), 'health must expose the model chain');
assert.equal(serverSrc.includes('?key='), false, 'Gemini key must never be placed in a URL query string');
assert.equal(/AIza[0-9A-Za-z_-]{20,}/.test(serverSrc), false, 'server.js must not contain a hard-coded API key');
assert.ok(hubApp.includes("data.code === 'relay_unavailable_stateless'"), 'app.js must handle relay_unavailable_stateless responses');

/* ================= 1. 테스트 환경 준비(무자격증명 + mock fetch) ================= */
const savedEnv = {
  GEMINI_API_KEY: process.env.GEMINI_API_KEY,
  GEMINI_MODEL: process.env.GEMINI_MODEL,
  GITHUB_TOKEN: process.env.GITHUB_TOKEN,
};
delete process.env.GEMINI_API_KEY;
delete process.env.GEMINI_MODEL;
delete process.env.GITHUB_TOKEN;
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
    signal: options ? options.signal : undefined,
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
    if (idToken === 'fallback-test-valid-token') {
      return { uid: 'test-uid-fallback', email: 'test@example.com', name: '테스트 사용자' };
    }
    return originalVerify(idToken);
  };
  return realAuth;
};

const serverMod = requireFromServer('./server.js');
const { callGeminiWithRetryFallback, getGeminiModelChain } = serverMod;
assert.equal(typeof callGeminiWithRetryFallback, 'function', 'callGeminiWithRetryFallback must be exported for tests');
assert.equal(typeof getGeminiModelChain, 'function', 'getGeminiModelChain must be exported for tests');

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
}

const VALID_TOKEN = 'fallback-test-valid-token';
const CHAT_PROMPT = '오늘 할 일 우선순위 정리해줘';
const CODE_PROPOSAL = {
  summary: '폴백 모델 코드 제안 요약입니다.',
  designNotes: ['재시도·폴백 헬퍼 경유'],
  files: [{ path: 'asi-server/src/hello-fallback.mjs', content: 'export const ok = true;\n', action: 'create' }],
  prTitle: 'AI 코드 제안: 폴백 테스트',
  prBody: '## 변경 요약\n- 테스트',
  limitations: ['테스트 환경'],
};

try {
  /* ================= 2. /api/health ================= */
  const healthNoKey = await request('GET', '/api/health');
  assert.equal(healthNoKey.status, 200);
  assert.equal(healthNoKey.json.version, '2.9.6', 'health version must be 2.9.6');
  assert.equal(healthNoKey.json.storageMode, 'stateless', 'health storageMode must be stateless without credentials');
  assert.equal(healthNoKey.json.llmMode, 'template');
  assert.equal(healthNoKey.json.llmModel, null);
  assert.deepEqual(healthNoKey.json.llmModels, [], 'no key → empty model chain');
  assert.ok(healthNoKey.json.capabilities.includes('gemini-retry-fallback'), 'health must list gemini-retry-fallback');

  process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
  const healthKey = await request('GET', '/api/health');
  assert.equal(healthKey.json.llmMode, 'gemini');
  assert.equal(healthKey.json.llmModel, 'gemini-3.5-flash-lite', 'default model must be gemini-3.5-flash-lite');
  assert.deepEqual(
    healthKey.json.llmModels,
    ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest', 'gemini-3.5-flash'],
    'health must expose the default model + fallback candidates in order'
  );
  assertNoSecret(healthKey.raw, '/api/health response');

  process.env.GEMINI_MODEL = 'gemini-flash-lite-latest';
  const healthDupA = await request('GET', '/api/health');
  assert.deepEqual(
    healthDupA.json.llmModels,
    ['gemini-flash-lite-latest', 'gemini-3.5-flash'],
    'chain must drop duplicate fallback candidates'
  );
  process.env.GEMINI_MODEL = 'gemini-3.5-flash';
  const healthDupB = await request('GET', '/api/health');
  assert.deepEqual(
    healthDupB.json.llmModels,
    ['gemini-3.5-flash', 'gemini-flash-lite-latest'],
    'override model must stay first and duplicates must be removed'
  );
  delete process.env.GEMINI_MODEL;
  delete process.env.GEMINI_API_KEY;
  assert.equal(fetchCalls.length, 0, 'health endpoint must never call fetch');

  /* ================= 3. 무상태(stateless) 릴레이 안내 ================= */
  resetFetch(async () => {
    throw new Error('stateless relay guard must not call fetch');
  });

  const relayNoAuth = await request('POST', '/api/relay/turns', { body: { prompt: '집 PC 점검' } });
  assert.equal(relayNoAuth.status, 401, 'relay missing Bearer token must stay 401');
  const relayBadAuth = await request('POST', '/api/relay/turns', { token: 'abc.def.ghi', body: { prompt: '집 PC 점검' } });
  assert.equal(relayBadAuth.status, 401, 'relay invalid Bearer token must stay 401');

  const relayTurns = await request('POST', '/api/relay/turns', {
    token: VALID_TOKEN,
    body: { prompt: '집 PC 워크스페이스 보안 점검 돌려줘', traceId: 'JL-20261228-A907AB' },
  });
  assert.equal(relayTurns.status, 503, 'stateless relay turn must return 503 (not 500)');
  assert.equal(relayTurns.json.ok, false);
  assert.equal(relayTurns.json.code, 'relay_unavailable_stateless');
  assert.equal(relayTurns.json.storageMode, 'stateless');
  assert.equal(relayTurns.json.error, RELAY_MESSAGE, 'stateless relay must return the friendly Korean message');
  assert.equal(
    relayTurns.raw.includes('원격 릴레이 턴 생성 중 오류가 발생했습니다.'),
    false,
    'stateless relay must not return the old generic 500 message'
  );

  const relayNodeCreate = await request('POST', '/api/relay/nodes', { token: VALID_TOKEN, body: { name: 'My Home PC' } });
  assert.equal(relayNodeCreate.status, 503);
  assert.equal(relayNodeCreate.json.code, 'relay_unavailable_stateless');
  assert.equal(relayNodeCreate.json.error, RELAY_MESSAGE);

  const relayApprove = await request('POST', '/api/relay/turns/turn-123/approve', {
    token: VALID_TOKEN,
    body: { decision: 'approve' },
  });
  assert.equal(relayApprove.status, 503);
  assert.equal(relayApprove.json.code, 'relay_unavailable_stateless');
  assert.equal(relayApprove.json.error, RELAY_MESSAGE);

  const relayDelete = await request('DELETE', '/api/relay/nodes/node-123', { token: VALID_TOKEN });
  assert.equal(relayDelete.status, 503);
  assert.equal(relayDelete.json.code, 'relay_unavailable_stateless');
  assert.equal(relayDelete.json.error, RELAY_MESSAGE);

  // 홈 PC 에이전트 엔드포인트: Bearer 형식 검사(401) 유지 → 무상태에서는 Firestore 조회 전에 503 안내
  const pollNoAuth = await request('POST', '/api/relay/agent/poll', { body: {} });
  assert.equal(pollNoAuth.status, 401, 'relay agent without token must stay 401');
  const pollMalformed = await request('POST', '/api/relay/agent/poll', { token: 'short', body: {} });
  assert.equal(pollMalformed.status, 401, 'malformed relay agent token must stay 401');
  const pollStateless = await request('POST', '/api/relay/agent/poll', { token: 'r'.repeat(48), body: {} });
  assert.equal(pollStateless.status, 503, 'stateless relay agent poll must return 503 (not 500)');
  assert.equal(pollStateless.json.code, 'relay_unavailable_stateless');
  assert.equal(pollStateless.json.error, RELAY_MESSAGE);
  const resultStateless = await request('POST', '/api/relay/agent/result', { token: 'r'.repeat(48), body: {} });
  assert.equal(resultStateless.status, 503);
  assert.equal(resultStateless.json.code, 'relay_unavailable_stateless');
  assert.equal(fetchCalls.length, 0, 'stateless relay guard must not trigger any external fetch');

  /* ================= 4. Gemini 재시도·보조 모델 폴백 ================= */
  process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;

  // 4-1. 503 1회 → 600ms 백오프 후 같은 모델 재시도 성공
  {
    const models = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      models.push(model);
      assert.equal(rec.headers['x-goog-api-key'], DUMMY_GEMINI_KEY, 'Gemini key must be sent via x-goog-api-key header');
      assert.equal(rec.url.includes(DUMMY_GEMINI_KEY), false, 'Gemini key must not appear in URL');
      if (models.length === 1) return jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
      return geminiTextResponse('재시도 후 성공한 자유 대화 응답입니다. 충분히 긴 문장입니다.');
    });
    const t0 = Date.now();
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: CHAT_PROMPT, traceId: 'JL-20261228-RETRY1' },
    });
    const elapsed = Date.now() - t0;
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini', 'retry success must report llmMode gemini');
    assert.equal(res.json.llmModel, 'gemini-3.5-flash-lite', 'retry success must report the actually used model');
    assert.ok(res.json.finalAnswer.includes('재시도 후 성공한 자유 대화 응답입니다'), 'retried Gemini text must be reflected');
    assert.deepEqual(models, ['gemini-3.5-flash-lite', 'gemini-3.5-flash-lite'], 'primary model must be retried once before fallback');
    assert.ok(elapsed >= 500, `retry must wait for the ~600ms backoff before retrying (elapsed ${elapsed}ms)`);
    assertNoSecret(res.raw, 'retry success response');
  }

  // 4-2. 503 2회 → 보조 모델(gemini-flash-lite-latest) 폴백 성공
  {
    const models = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      models.push(model);
      if (model === 'gemini-3.5-flash-lite') return jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
      return geminiTextResponse('보조 모델 gemini-flash-lite-latest가 응답했습니다. 충분히 긴 문장입니다.');
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: CHAT_PROMPT, traceId: 'JL-20261228-FBACK1' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.llmModel, 'gemini-flash-lite-latest', 'llmModel must report the fallback model actually used');
    assert.ok(res.json.finalAnswer.includes('보조 모델 gemini-flash-lite-latest가 응답했습니다'), 'fallback model answer must be reflected');
    assert.deepEqual(
      models,
      ['gemini-3.5-flash-lite', 'gemini-3.5-flash-lite', 'gemini-flash-lite-latest'],
      'primary retry then first fallback candidate'
    );
    assertNoSecret(res.raw, 'fallback success response');
  }

  // 4-3. 기본 2회 + 보조1 2회 실패 → 두 번째 보조 모델(gemini-3.5-flash) 폴백 성공
  {
    const models = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      models.push(model);
      if (model !== 'gemini-3.5-flash') return jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
      return geminiTextResponse('두 번째 보조 모델 gemini-3.5-flash가 응답했습니다.');
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: CHAT_PROMPT, traceId: 'JL-20261228-FBACK2' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.llmModel, 'gemini-3.5-flash');
    assert.deepEqual(models, [
      'gemini-3.5-flash-lite',
      'gemini-3.5-flash-lite',
      'gemini-flash-lite-latest',
      'gemini-flash-lite-latest',
      'gemini-3.5-flash',
    ]);
  }

  // 4-4. 404(모델 없음) → 재시도 없이 다음 보조 모델로 폴백
  {
    const models = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      models.push(model);
      if (model === 'gemini-3.5-flash-lite') return jsonResponse({ error: { code: 404, message: 'model not found' } }, 404);
      return geminiTextResponse('404 폴백 성공 응답입니다. 충분히 긴 문장입니다.');
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: CHAT_PROMPT, traceId: 'JL-20261228-NOTFND' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.llmModel, 'gemini-flash-lite-latest');
    assert.deepEqual(models, ['gemini-3.5-flash-lite', 'gemini-flash-lite-latest'], '404 must not retry the missing model');
  }

  // 4-5. 400(요청 오류) → 재시도·폴백 없이 1회 호출 후 템플릿 폴백
  {
    const models = [];
    resetFetch(async (rec) => {
      models.push(modelFromUrl(rec.url));
      return jsonResponse({ error: { code: 400, message: 'bad request' } }, 400);
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: CHAT_PROMPT, traceId: 'JL-20261228-BADREQ' },
    });
    assert.equal(res.status, 200, 'Gemini 400 must never surface as 500');
    assert.equal(res.json.llmMode, 'gemini-error-fallback');
    assert.ok(res.json.finalAnswer.includes('요청 형식 오류(400)'), '400 reason must be reported');
    assert.deepEqual(models, ['gemini-3.5-flash-lite'], 'non-transient 400 must stop immediately without retry/fallback');
  }

  // 4-6. 429 전체 실패 → 200 템플릿 폴백(무료 할당량 초과(429)) · 모델당 2회씩 총 6회
  {
    const models = [];
    resetFetch(async (rec) => {
      models.push(modelFromUrl(rec.url));
      return jsonResponse({ error: { code: 429, message: 'quota exceeded for free tier' } }, 429);
    });
    const t0 = Date.now();
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: CHAT_PROMPT, traceId: 'JL-20261228-ALL429' },
    });
    const elapsed = Date.now() - t0;
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini-error-fallback');
    assert.ok(res.json.finalAnswer.includes('gemini-error-fallback'), '429 fallback must include the llmMode notice');
    assert.ok(res.json.finalAnswer.includes('무료 할당량 초과(429)'), '429 fallback must keep the short failure reason');
    assert.equal(res.json.finalAnswer.includes('quota exceeded'), false, 'raw upstream error body must not be echoed');
    assert.deepEqual(models, [
      'gemini-3.5-flash-lite',
      'gemini-3.5-flash-lite',
      'gemini-flash-lite-latest',
      'gemini-flash-lite-latest',
      'gemini-3.5-flash',
      'gemini-3.5-flash',
    ]);
    assert.ok(elapsed < 19000, `chat retry/fallback total time must stay within the 19s budget (elapsed ${elapsed}ms)`);
    assertNoSecret(res.raw, '429 fallback response');
  }

  // 4-7. GEMINI_MODEL 이 보조 후보와 겹칠 때 중복 없이 순서 유지
  {
    process.env.GEMINI_MODEL = 'gemini-flash-lite-latest';
    const models = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      models.push(model);
      if (model === 'gemini-flash-lite-latest') return jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
      return geminiTextResponse('중복 제거 후 gemini-3.5-flash 폴백 성공 응답입니다.');
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: CHAT_PROMPT, traceId: 'JL-20261228-DEDUPE' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.llmModel, 'gemini-3.5-flash');
    assert.deepEqual(models, ['gemini-flash-lite-latest', 'gemini-flash-lite-latest', 'gemini-3.5-flash']);
    delete process.env.GEMINI_MODEL;
  }

  // 4-8. GEMINI_MODEL=gemini-2.5-flash 일 때만 thinkingConfig(thinkingBudget:0) 전달
  {
    process.env.GEMINI_MODEL = 'gemini-2.5-flash';
    resetFetch(async () => geminiTextResponse('2.5-flash 모델 응답입니다. 충분히 긴 문장입니다.'));
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: CHAT_PROMPT, traceId: 'JL-20261228-THINK1' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmModel, 'gemini-2.5-flash');
    assert.equal(fetchCalls.length, 1);
    const body = JSON.parse(fetchCalls[0].body);
    assert.deepEqual(body.generationConfig.thinkingConfig, { thinkingBudget: 0 }, 'gemini-2.5-flash must disable thinking');
    delete process.env.GEMINI_MODEL;
  }

  // 4-9. 일시 타임아웃 → 재시도 후 보조 모델 폴백 성공 + 총 예산 초과 시 조기 종료(공유 헬퍼 직접 실측)
  {
    delete process.env.GEMINI_MODEL;
    const calls = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      calls.push(model);
      if (model === 'gemini-3.5-flash-lite') {
        return new Promise((_, reject) => {
          const onAbort = () => {
            const err = new Error('aborted');
            err.name = 'AbortError';
            reject(err);
          };
          if (rec.signal && rec.signal.aborted) return onAbort();
          if (rec.signal) rec.signal.addEventListener('abort', onAbort, { once: true });
        });
      }
      return geminiTextResponse('타임아웃 후 보조 모델 응답 성공입니다.');
    });
    const res = await callGeminiWithRetryFallback({
      buildRequestBody: () => ({ contents: [{ role: 'user', parts: [{ text: 'hi' }] }] }),
      perAttemptTimeoutMs: 120,
      totalBudgetMs: 4000,
    });
    assert.equal(res.ok, true, 'timeout on primary must fall back to the next model');
    assert.equal(res.model, 'gemini-flash-lite-latest');
    assert.deepEqual(calls, ['gemini-3.5-flash-lite', 'gemini-3.5-flash-lite', 'gemini-flash-lite-latest']);
    assert.equal(res.attempts[0].status, 0, 'timeout attempt must be recorded with status 0');
    assert.equal(res.attempts[1].status, 0, 'retry timeout attempt must be recorded with status 0');
    assert.equal(res.attempts[2].ok, true, 'fallback attempt must succeed');

    // 총 예산이 매우 작으면 첫 타임아웃 이후 재시도를 하지 않고 예산 안에서 조기 종료한다.
    let budgetCalls = 0;
    resetFetch(async (rec) => {
      budgetCalls += 1;
      return new Promise((_, reject) => {
        const onAbort = () => {
          const err = new Error('aborted');
          err.name = 'AbortError';
          reject(err);
        };
        if (rec.signal && rec.signal.aborted) return onAbort();
        if (rec.signal) rec.signal.addEventListener('abort', onAbort, { once: true });
      });
    });
    const t0 = Date.now();
    const bounded = await callGeminiWithRetryFallback({
      buildRequestBody: () => ({ contents: [{ role: 'user', parts: [{ text: 'hi' }] }] }),
      perAttemptTimeoutMs: 150,
      totalBudgetMs: 400,
    });
    const elapsed = Date.now() - t0;
    assert.equal(bounded.ok, false);
    assert.equal(bounded.llmMode, 'gemini-error-fallback');
    assert.ok(bounded.reason.includes('시간 초과'), 'timeout reason must be reported');
    assert.equal(budgetCalls, 1, 'tiny total budget must stop early instead of retrying/falling back');
    assert.ok(elapsed < 1500, `total budget must cap elapsed time (elapsed ${elapsed}ms)`);
  }

  // 4-10. POST /api/asi/code-pr 도 같은 재시도·폴백 헬퍼 경유 — strong tier(gemini-3.5-flash) 503 → 기본 모델(gemini-3.5-flash-lite) 폴백 성공
  {
    delete process.env.GITHUB_TOKEN;
    const models = [];
    resetFetch(async (rec) => {
      const model = modelFromUrl(rec.url);
      models.push(model);
      if (model === 'gemini-3.5-flash') return jsonResponse({ error: { code: 503, message: 'overloaded' } }, 503);
      return geminiTextResponse(JSON.stringify(CODE_PROPOSAL));
    });
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '이 기능 코드로 구현해줘', createPr: false },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.ok, true);
    assert.equal(res.json.llmMode, 'gemini');
    assert.equal(res.json.modelTier, 'strong', 'code-pr must route to strong tier');
    assert.equal(res.json.llmModel, 'gemini-3.5-flash-lite', 'strong 503 must drop down to the default lite model and report the model actually used');
    assert.ok(res.json.proposal, 'fallback code proposal must be parsed and returned');
    assert.equal(res.json.proposal.summary, CODE_PROPOSAL.summary);
    assert.equal(res.json.proposal.files[0].path, CODE_PROPOSAL.files[0].path);
    assert.equal(res.json.prCreated, false);
    assert.deepEqual(
      models,
      ['gemini-3.5-flash', 'gemini-3.5-flash', 'gemini-3.5-flash-lite'],
      'code-pr must retry the strong model once then fall back to the default lite model'
    );
    assertNoSecret(res.raw, 'code-pr fallback response');
  }

  delete process.env.GEMINI_API_KEY;

  /* ================= 5. app.js VM 추출 실행 — 무상태 릴레이 안내 표시 ================= */
  {
    const PARSER_START = hubApp.indexOf('// MEMORY_SAVE_PARSER_START');
    const PARSER_END = hubApp.indexOf('// MEMORY_SAVE_PARSER_END');
    assert.ok(PARSER_START >= 0 && PARSER_END > PARSER_START, 'MEMORY_SAVE parser block must exist');
    const parserSrc = hubApp.slice(PARSER_START, PARSER_END);
    const HANDLER_START = hubApp.indexOf('async function handleRuleCommand(cleanText, traceId) {');
    const HANDLER_END = hubApp.indexOf('/* ================= Safe DOM Renderers (Zero innerHTML) ================= */');
    assert.ok(HANDLER_START >= 0 && HANDLER_END > HANDLER_START, 'handleRuleCommand..routeMessage block must exist');
    const handlerSrc = hubApp.slice(HANDLER_START, HANDLER_END);
    assert.ok(handlerSrc.includes("data.code === 'relay_unavailable_stateless'"), 'relay stateless handling must live in the extracted handler block');

    let relayHttpResponse = null;
    const relayFetchCalls = [];
    const switchTabs = [];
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
      ensureSignedIn: async () => ({ getIdToken: async () => 'relay-test-id-token' }),
      fetch: async (url, opts) => {
        relayFetchCalls.push({ url: String(url), method: (opts && opts.method) || 'GET', headers: (opts && opts.headers) || {} });
        return relayHttpResponse();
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
  routeMessage,
  setMode(m) { currentMode = m; },
};
`;
    vm.runInNewContext(script, sandbox);
    const api = sandbox.__api;
    assert.ok(api && typeof api.routeMessage === 'function', 'extracted Cloud Hub routeMessage must load');

    // 5-1. 무상태 릴레이 503 응답 → 서버의 친절한 안내를 그대로 표시
    api.setMode('relay');
    relayHttpResponse = () => ({
      ok: false,
      status: 503,
      json: async () => ({
        ok: false,
        code: 'relay_unavailable_stateless',
        error: RELAY_MESSAGE,
        storageMode: 'stateless',
      }),
    });
    const statelessReply = await api.routeMessage('집 PC 워크스페이스 보안 점검 돌려줘', 'JL-20261228-A907AB');
    assert.equal(statelessReply.route, 'relay');
    assert.equal(statelessReply.text, RELAY_MESSAGE, 'app.js must show the server friendly message verbatim');
    assert.equal(statelessReply.text.includes('원격 릴레이 턴 생성 중 오류가 발생했습니다.'), false);
    assert.equal(statelessReply.gate, 1, 'stateless relay notice must use gate 1 (caution), not a dead-end error');
    assert.equal(relayFetchCalls.length, 1);
    assert.equal(relayFetchCalls[0].url, '/api/relay/turns');
    assert.equal(relayFetchCalls[0].method, 'POST');
    assert.equal(relayFetchCalls[0].headers.Authorization, 'Bearer relay-test-id-token');
    assert.equal(switchTabs.includes('relay'), true, 'relay tab should stay selectable for the notice');

    // 5-2. 일반 500 오류(Firestore 자격증명이 있는 환경의 실제 오류)는 기존 문구 유지
    relayHttpResponse = () => ({
      ok: false,
      status: 500,
      json: async () => ({ error: '원격 릴레이 턴 생성 중 오류가 발생했습니다.' }),
    });
    const genericReply = await api.routeMessage('집 PC 워크스페이스 보안 점검 돌려줘', 'JL-20261228-A907AC');
    assert.equal(genericReply.route, 'relay');
    assert.equal(genericReply.text, '집 PC 릴레이 전송 실패: 원격 릴레이 턴 생성 중 오류가 발생했습니다.');
    assert.equal(genericReply.gate, 2);
  }

  console.log(
    'ASI Gemini 503 retry/fallback + stateless relay verification PASS: health 2.9.6 (llmModel/llmModels chain) · relay 503 relay_unavailable_stateless (auth 401 kept) · 503 retry(600ms)→success · 503→gemini-flash-lite-latest→gemini-3.5-flash fallback · 404 fallback · 400 no-retry · 429 full fallback(6 tries) · timeout retry/fallback + budget cap · dedupe chain · 2.5-flash thinkingConfig · code-pr shared helper fallback · app.js verbatim stateless notice'
  );
} finally {
  if (savedEnv.GEMINI_API_KEY !== undefined) process.env.GEMINI_API_KEY = savedEnv.GEMINI_API_KEY;
  else delete process.env.GEMINI_API_KEY;
  if (savedEnv.GEMINI_MODEL !== undefined) process.env.GEMINI_MODEL = savedEnv.GEMINI_MODEL;
  else delete process.env.GEMINI_MODEL;
  if (savedEnv.GITHUB_TOKEN !== undefined) process.env.GITHUB_TOKEN = savedEnv.GITHUB_TOKEN;
  else delete process.env.GITHUB_TOKEN;
  await new Promise((resolve) => server.close(resolve));
}
process.exit(0);
