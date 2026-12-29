#!/usr/bin/env node
/**
 * JARVIS LUNA · 게스트 HMAC 토큰 보안 + renderLinksOnly lastIndex 버그 회귀 테스트
 *
 * 검증 범위:
 *  1) 정적 계약
 *     - server.js: HMAC-SHA256 서명 게스트 토큰(guest-token-<guestId>.<ts>.<sig>), timingSafeEqual 비교,
 *       GUEST_TOKEN_SECRET 환경변수 파생(하드코딩 금지), 프로세스별 랜덤 폴백,
 *       guest-token 발급(IP당 15분 20회)·orchestrate 게스트 레이트 리밋(IP/guestId당 1분 12회·1시간 60회) 존재
 *     - 기존 보호 유지: Firestore 읽기/쓰기 !isGuest, autoPrEligible !isGuest, /api/asi/code-pr 게스트 403
 *     - app.js: 클라이언트가 서명 없는 guest-token-... 를 직접 만들지 않고 GET /api/asi/guest-token 을 캐시·
 *       만료/401 시 1회 재발급, renderLinksOnly 가 전역 정규식 .test() 대신 비전역 검사 정규식을 사용
 *  2) 서버 인프로세스 실행 (GUEST_TOKEN_SECRET 고정, Firestore 자격증명 없음 — 무상태)
 *     - 위조/서명 없는 guest-token-123456 → 401
 *     - 발급 토큰 서명 위조 → 401
 *     - 만료(24h 초과) 서명 토큰 → 401, 미래 시각(5분 초과) 서명 토큰 → 401
 *     - GET /api/asi/guest-token: ok·token·guestId·expiresAt 서명 토큰 발급 → orchestrate 200 · isGuest:true
 *     - 게스트 orchestrate 레이트 리밋: 12회 허용 후 13번째 429(한국어 안내·Retry-After), 같은 guestId 는
 *       다른 IP 에서도 429, 다른 guestId 는 새 IP 에서 허용, 비게스트(Google 토큰)는 계속 허용
 *     - guest-token 발급 리밋: 같은 IP 에서 20회 허용 후 21번째 429
 *     - 게스트 /api/asi/code-pr → 403 차단 유지
 *  3) GUEST_TOKEN_SECRET 미설정 서브프로세스 — 프로세스 랜덤 키로도 발급 토큰은 통과, 위조 토큰은 401
 *  4) app.js VM 실행 — renderLinksOnly: 같은 문단의 URL 2개 이상이 모두 <a target="_blank"
 *     rel="noopener noreferrer"> 로 렌더링되고, 반복 호출에도 lastIndex 로 링크를 놓치지 않는다
 *
 * 실행: node tests/test_asi_guest_security_and_links.mjs
 */
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import vm from 'node:vm';
import { spawnSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const serverPath = path.join(ROOT, 'asi-server', 'server.js');
const serverSrc = fs.readFileSync(serverPath, 'utf8');
const hubApp = fs.readFileSync(path.join(ROOT, 'asi-server', 'src', 'app.js'), 'utf8');
const bundlePath = path.join(ROOT, 'asi-server', 'public', 'bundle.js');
const bundleSrc = fs.existsSync(bundlePath) ? fs.readFileSync(bundlePath, 'utf8') : '';

const TEST_GUEST_SECRET = 'test-guest-hmac-secret-0123456789abcdef-unit-test-only';
const HOUR_MS = 60 * 60 * 1000;
const DAY_MS = 24 * HOUR_MS;

/* ================= 0. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes('function verifyGuestToken(token)'), 'server.js must define verifyGuestToken');
assert.ok(serverSrc.includes('function parseGuestToken(token)'), 'server.js must define parseGuestToken');
assert.ok(serverSrc.includes('function issueGuestToken('), 'server.js must define issueGuestToken');
assert.ok(serverSrc.includes('crypto.timingSafeEqual('), 'guest HMAC comparison must use crypto.timingSafeEqual');
assert.ok(serverSrc.includes('createHmac(\'sha256\', GUEST_TOKEN_SECRET)'), 'guest token must be HMAC-SHA256 signed');
assert.ok(serverSrc.includes('process.env.GUEST_TOKEN_SECRET'), 'guest secret must come from GUEST_TOKEN_SECRET env');
assert.ok(serverSrc.includes('crypto.randomBytes(32).toString(\'hex\')'), 'guest secret must fall back to a per-process random key');
assert.equal(
  /GUEST_TOKEN_SECRET\s*=\s*['"][A-Za-z0-9_-]{16,}['"]/.test(serverSrc),
  false,
  'guest secret must never be hardcoded'
);
assert.equal(/console\.(log|error|warn)\([^)]*GUEST_TOKEN_SECRET/.test(serverSrc), false, 'guest secret must never be logged');
assert.ok(
  serverSrc.includes("app.post('/api/asi/orchestrate', requireAuth, enforceGuestOrchestrateRateLimit"),
  'orchestrate must apply guest rate limit middleware after auth'
);
assert.ok(serverSrc.includes('const GUEST_TOKEN_ISSUE_LIMITS = [{ windowMs: 15 * 60 * 1000, max: 20 }]'));
assert.ok(serverSrc.includes('windowMs: 60 * 1000, max: 12'));
assert.ok(serverSrc.includes('windowMs: 60 * 60 * 1000, max: 60'));
assert.ok(serverSrc.includes('guest_rate_limited'), 'orchestrate 429 code must exist');
assert.ok(serverSrc.includes('guest_token_rate_limited'), 'guest-token 429 code must exist');
assert.ok(serverSrc.includes('게스트 이용 한도를 초과했습니다'), '429 must return a clear Korean message');
assert.ok(serverSrc.includes('게스트 토큰 발급 요청이 너무 많습니다'), 'token issuance 429 must return a clear Korean message');
// 기존 보호 유지
assert.ok(serverSrc.includes('if (storageCredentialReady && !isGuest)'), 'guest Firestore reads must stay guarded');
assert.ok(serverSrc.includes('!isGuest &&\n      hasGitHubToken()'), 'guest autoPrEligible must stay false');
const codePrStart = serverSrc.indexOf("app.post('/api/asi/code-pr', requireAuth");
const codePrGuest = serverSrc.slice(codePrStart, codePrStart + 600);
assert.ok(codePrStart > 0 && codePrGuest.includes('req.user && req.user.isGuest'), 'code-pr must keep guest guard');
assert.ok(codePrGuest.includes('res.status(403)'), 'code-pr must keep 403 for guests');

// app.js: 서버 서명 토큰 사용 · 클라이언트 위조 토큰 생성 제거 · 링크 렌더러 비전역 검사
assert.equal(hubApp.includes("'guest-token-' +"), false, 'app.js must not mint an unsigned client-side guest-token');
assert.equal(hubApp.includes('getOrCreateGuestId'), false, 'app.js must not keep the old unsigned guest id token minter');
assert.ok(hubApp.includes("fetch('/api/asi/guest-token'"), 'app.js must fetch the server-signed guest token');
assert.ok(hubApp.includes('forceRefresh: true'), 'app.js must force-refresh the guest token once on 401');
assert.ok(hubApp.includes('resp.status === 401 && isGuestRequest'), 'app.js must retry once on guest 401');
assert.ok(hubApp.includes("if (guestTokenCache.expiresAtMs && guestTokenCache.expiresAtMs - 30000 <= Date.now()) return '';"), 'app.js must refresh on expiry');

const linksStart = hubApp.indexOf('function renderLinksOnly(container, text) {');
const linksEnd = hubApp.indexOf('\nfunction buildMessageEl(msg) {', linksStart);
assert.ok(linksStart >= 0 && linksEnd > linksStart, 'renderLinksOnly block must exist');
const linksSrc = hubApp.slice(linksStart, linksEnd);
assert.equal(linksSrc.includes('urlRegex.test(part)'), false, 'renderLinksOnly must not call .test() on a global regex');
assert.ok(linksSrc.includes('const isUrl = /^https?:\\/\\/[^\\s<>"\'`]+$/i;'), 'renderLinksOnly must use a non-global anchored URL matcher');
assert.equal(/const isUrl\s*=\s*\/[^/\n]+\/[a-z]*g/.test(linksSrc), false, 'isUrl must not carry the global /g flag');
if (bundleSrc) {
  assert.ok(bundleSrc.includes('/api/asi/guest-token'), 'esbuild bundle.js must include the guest-token endpoint call');
}

/* ================= 1. 테스트 환경 준비 ================= */
const savedEnv = {
  GUEST_TOKEN_SECRET: process.env.GUEST_TOKEN_SECRET,
  GEMINI_API_KEY: process.env.GEMINI_API_KEY,
  GEMINI_MODEL: process.env.GEMINI_MODEL,
  GITHUB_TOKEN: process.env.GITHUB_TOKEN,
  GITHUB_ALLOWED_REPOS: process.env.GITHUB_ALLOWED_REPOS,
  FIREBASE_SERVICE_ACCOUNT_JSON: process.env.FIREBASE_SERVICE_ACCOUNT_JSON,
  GOOGLE_APPLICATION_CREDENTIALS: process.env.GOOGLE_APPLICATION_CREDENTIALS,
  HOST: process.env.HOST,
};
process.env.GUEST_TOKEN_SECRET = TEST_GUEST_SECRET;
delete process.env.GEMINI_API_KEY;
delete process.env.GEMINI_MODEL;
delete process.env.GITHUB_TOKEN;
delete process.env.GITHUB_ALLOWED_REPOS;
delete process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
process.env.GOOGLE_APPLICATION_CREDENTIALS = path.join(ROOT, 'tests', 'fixtures', '__no_such_adc_credential__.json');
process.env.HOST = '127.0.0.1';

const requireFromServer = createRequire(serverPath);
const authMod = requireFromServer('firebase-admin/auth');
const realGetAuth = authMod.getAuth;
authMod.getAuth = (appInstance) => {
  const realAuth = realGetAuth(appInstance);
  const originalVerify = realAuth.verifyIdToken.bind(realAuth);
  realAuth.verifyIdToken = async (idToken) => {
    if (idToken === 'guest-security-test-google-token') {
      return { uid: 'test-uid-google-user', email: 'google-user@example.com', name: '구글 사용자' };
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

function request(method, urlPath, { token, body, ip } = {}) {
  return new Promise((resolve, reject) => {
    const payload = body === undefined ? null : Buffer.from(JSON.stringify(body), 'utf8');
    const headers = {};
    if (payload) {
      headers['Content-Type'] = 'application/json';
      headers['Content-Length'] = payload.length;
    }
    if (token) headers.Authorization = 'Bearer ' + token;
    if (ip) headers['X-Forwarded-For'] = ip;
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
        resolve({ status: res.statusCode, json, raw, headers: res.headers });
      });
    });
    req.on('error', reject);
    if (payload) req.write(payload);
    req.end();
  });
}

function signGuest(guestId, issuedAtMs) {
  const sig = crypto.createHmac('sha256', TEST_GUEST_SECRET).update(`${guestId}.${issuedAtMs}`).digest('base64url');
  return `guest-token-${guestId}.${issuedAtMs}.${sig}`;
}

try {
  /* ================= 2. 서버 인프로세스 검증 ================= */
  /* 2-1. guest-token 발급 형식 */
  const issueRes = await request('GET', '/api/asi/guest-token', { ip: '203.0.113.10' });
  assert.equal(issueRes.status, 200, 'guest-token must be 200');
  assert.equal(issueRes.json.ok, true);
  assert.match(issueRes.json.guestId, /^g_[a-f0-9]{16}$/, 'guestId must be random server id');
  assert.match(
    issueRes.json.token,
    /^guest-token-g_[a-f0-9]{16}\.\d{13}\.[A-Za-z0-9_-]{43}$/,
    'guest token must be guest-token-<guestId>.<ts>.<hmacSig>'
  );
  assert.equal(issueRes.json.token.split('.')[0], 'guest-token-' + issueRes.json.guestId, 'token must embed issued guestId');
  const expMs = Date.parse(issueRes.json.expiresAt);
  assert.ok(Number.isFinite(expMs), 'expiresAt must be ISO date');
  assert.ok(expMs > Date.now() + DAY_MS - 60000 && expMs <= Date.now() + DAY_MS + 60000, 'expiresAt must be ~24h ahead');
  assert.ok(issueRes.headers['cache-control'] && issueRes.headers['cache-control'].includes('no-store'), 'guest-token must not be cached by proxies');

  /* 2-2. 위조·서명 없는 guest-token → 401 */
  for (const forged of ['guest-token-123456', 'guest-token-abcdef', 'guest-token-g_abcdef.1700000000000.short', 'guest-token-g_abcdef.badts.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa']) {
    const forgedRes = await request('POST', '/api/asi/orchestrate', {
      token: forged,
      ip: '203.0.113.11',
      body: { prompt: '간단히 인사해줘' },
    });
    assert.equal(forgedRes.status, 401, `forged token must be rejected with 401: ${forged}`);
    assert.equal(forgedRes.json.ok, undefined, 'forged token must not reach orchestrate');
  }

  /* 2-3. 서명 위조 토큰 → 401 */
  const validToken = issueRes.json.token;
  const [prefixPart, tsPart, sigPart] = validToken.split('.');
  const tamperedSig = (sigPart[0] === 'A' ? 'B' : 'A') + sigPart.slice(1);
  const tamperedToken = `${prefixPart}.${tsPart}.${tamperedSig}`;
  const tamperedRes = await request('POST', '/api/asi/orchestrate', {
    token: tamperedToken,
    ip: '203.0.113.12',
    body: { prompt: '간단히 인사해줘' },
  });
  assert.equal(tamperedRes.status, 401, 'tampered HMAC signature must be rejected with 401');

  /* 2-4. 만료·미래 시각 서명 토큰 → 401 */
  const expiredToken = signGuest('g_expired000000001', Date.now() - DAY_MS - 60000);
  const expiredRes = await request('POST', '/api/asi/orchestrate', {
    token: expiredToken,
    ip: '203.0.113.13',
    body: { prompt: '간단히 인사해줘' },
  });
  assert.equal(expiredRes.status, 401, 'expired (>24h) signed token must be rejected with 401');
  const futureToken = signGuest('g_future0000000001', Date.now() + 30 * 60 * 1000);
  const futureRes = await request('POST', '/api/asi/orchestrate', {
    token: futureToken,
    ip: '203.0.113.13',
    body: { prompt: '간단히 인사해줘' },
  });
  assert.equal(futureRes.status, 401, 'far-future signed token must be rejected with 401');
  assert.equal(serverMod.verifyGuestToken(validToken), true, 'exported verifyGuestToken accepts a valid signed token');
  assert.equal(serverMod.verifyGuestToken('guest-token-123456'), false, 'exported verifyGuestToken rejects unsigned');

  /* 2-5. 발급된 서명 토큰 허용 → isGuest:true 무상태 응답 */
  const validRes = await request('POST', '/api/asi/orchestrate', {
    token: validToken,
    ip: '203.0.113.14',
    body: { prompt: '오늘 할 일 우선순위를 정리해줘', traceId: 'JL-20261229-GUEST1' },
  });
  assert.equal(validRes.status, 200, 'server-issued signed guest token must be accepted');
  assert.equal(validRes.json.ok, true);
  assert.equal(validRes.json.isGuest, true, 'guest response must flag isGuest=true');
  assert.equal(validRes.json.persisted, false, 'guest chat must never persist to Firestore');
  assert.equal(validRes.json.storageMode, 'stateless', 'guest test runs stateless without credentials');
  assert.equal(typeof validRes.json.finalAnswer, 'string');
  assert.ok(validRes.json.finalAnswer.length > 40, 'guest must receive a real answer');
  assert.equal(validRes.json.steps.length, 5, 'guest orchestrate still runs the 5-agent pipeline');

  /* 2-6. 게스트 orchestrate 레이트 리밋: 1분 12회 → 13번째 429 */
  const rlIp = '203.0.113.30';
  const rlIssue = await request('GET', '/api/asi/guest-token', { ip: rlIp });
  assert.equal(rlIssue.status, 200);
  const rlToken = rlIssue.json.token;
  for (let i = 1; i <= 12; i += 1) {
    const ok = await request('POST', '/api/asi/orchestrate', {
      token: rlToken,
      ip: rlIp,
      body: { prompt: `게스트 한도 테스트 ${i}`, traceId: `JL-20261229-RL00${String(i).padStart(2, '0')}` },
    });
    assert.equal(ok.status, 200, `guest request ${i}/12 must be allowed`);
  }
  const limited = await request('POST', '/api/asi/orchestrate', {
    token: rlToken,
    ip: rlIp,
    body: { prompt: '게스트 한도 테스트 13', traceId: 'JL-20261229-RL0013' },
  });
  assert.equal(limited.status, 429, '13th guest orchestrate within 1 minute must be 429');
  assert.equal(limited.json.ok, false);
  assert.equal(limited.json.code, 'guest_rate_limited');
  assert.ok(limited.json.error.includes('게스트 이용 한도를 초과했습니다'), '429 must carry clear Korean message');
  assert.ok(limited.json.error.includes('Google 로그인'), '429 should mention signing in with Google');
  assert.ok(Number(limited.headers['retry-after']) >= 1, '429 must include Retry-After header');

  // 같은 guestId 는 다른 IP 에서도 차단(guestId 버킷)
  const sameGuestOtherIp = await request('POST', '/api/asi/orchestrate', {
    token: rlToken,
    ip: '203.0.113.31',
    body: { prompt: '다른 IP 같은 게스트' },
  });
  assert.equal(sameGuestOtherIp.status, 429, 'same guestId from another IP must still be rate-limited');

  // 새 guestId + 새 IP 는 허용
  const otherIssue = await request('GET', '/api/asi/guest-token', { ip: '203.0.113.31' });
  assert.equal(otherIssue.status, 200);
  const otherGuest = await request('POST', '/api/asi/orchestrate', {
    token: otherIssue.json.token,
    ip: '203.0.113.31',
    body: { prompt: '새 게스트 인사' },
  });
  assert.equal(otherGuest.status, 200, 'a fresh guestId/IP must not be blocked by another guest limit');

  // 비게스트(Google 로그인 토큰)는 게스트 한도에 영향받지 않음
  const googleUser = await request('POST', '/api/asi/orchestrate', {
    token: 'guest-security-test-google-token',
    ip: rlIp,
    body: { prompt: '구글 사용자 인사' },
  });
  assert.equal(googleUser.status, 200, 'non-guest must bypass guest rate limits');
  assert.equal(googleUser.json.isGuest, false, 'non-guest response must keep isGuest=false');

  /* 2-7. guest-token 발급 리밋: IP당 15분 20회 → 21번째 429 */
  const issueIp = '203.0.113.40';
  const issuedTokens = new Set();
  for (let i = 1; i <= 20; i += 1) {
    const r = await request('GET', '/api/asi/guest-token', { ip: issueIp });
    assert.equal(r.status, 200, `guest-token issuance ${i}/20 must be allowed`);
    issuedTokens.add(r.json.guestId);
  }
  assert.equal(issuedTokens.size, 20, 'each issued guest must get a unique guestId');
  const issueLimited = await request('GET', '/api/asi/guest-token', { ip: issueIp });
  assert.equal(issueLimited.status, 429, '21st guest-token issuance per IP must be 429');
  assert.equal(issueLimited.json.ok, false);
  assert.equal(issueLimited.json.code, 'guest_token_rate_limited');
  assert.ok(issueLimited.json.error.includes('게스트 토큰 발급 요청이 너무 많습니다'), 'issuance 429 must carry clear Korean message');
  assert.ok(Number(issueLimited.headers['retry-after']) >= 1, 'issuance 429 must include Retry-After');

  /* 2-8. 게스트 /api/asi/code-pr → 403 유지 */
  const cpIssue = await request('GET', '/api/asi/guest-token', { ip: '203.0.113.50' });
  const cpRes = await request('POST', '/api/asi/code-pr', {
    token: cpIssue.json.token,
    ip: '203.0.113.50',
    body: { prompt: '간단한 계산기 모듈 코드 만들어줘' },
  });
  assert.equal(cpRes.status, 403, 'guest must still be blocked from /api/asi/code-pr');
  assert.equal(cpRes.json.ok, false);
  assert.ok(cpRes.json.error.includes('Google 로그인'), 'code-pr guest 403 must keep its Korean message');

  /* ================= 3. GUEST_TOKEN_SECRET 미설정(프로세스 랜덤 키) 서브프로세스 ================= */
  const childScript = `
    delete process.env.GUEST_TOKEN_SECRET;
    delete process.env.GEMINI_API_KEY;
    delete process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
    process.env.GOOGLE_APPLICATION_CREDENTIALS = ${JSON.stringify(path.join(ROOT, 'tests', 'fixtures', '__no_such_adc_credential__.json'))};
    process.env.HOST = '127.0.0.1';
    const http = require('http');
    const mod = require(${JSON.stringify(serverPath)});
    const srv = mod.app.listen(0, '127.0.0.1', async () => {
      const port = srv.address().port;
      const req = (method, p, token, body) => new Promise((resolve, reject) => {
        const payload = body ? Buffer.from(JSON.stringify(body)) : null;
        const headers = {};
        if (payload) { headers['Content-Type'] = 'application/json'; headers['Content-Length'] = payload.length; }
        if (token) headers.Authorization = 'Bearer ' + token;
        const r = http.request({ host: '127.0.0.1', port, path: p, method, headers }, (res) => {
          const chunks = [];
          res.on('data', (c) => chunks.push(c));
          res.on('end', () => resolve({ status: res.statusCode, json: JSON.parse(Buffer.concat(chunks).toString()) }));
        });
        r.on('error', reject);
        if (payload) r.write(payload);
        r.end();
      });
      try {
        const issued = await req('GET', '/api/asi/guest-token');
        const ok = await req('POST', '/api/asi/orchestrate', issued.json.token, { prompt: '랜덤 키 게스트 인사' });
        const forged = await req('POST', '/api/asi/orchestrate', 'guest-token-123456', { prompt: '위조' });
        console.log(JSON.stringify({ issueStatus: issued.status, tokenOk: /^guest-token-g_[a-f0-9]{16}\\.\\d{13}\\..+$/.test(issued.json.token), okStatus: ok.status, isGuest: ok.json.isGuest, forgedStatus: forged.status }));
      } catch (e) {
        console.log(JSON.stringify({ error: String(e && e.message || e) }));
        process.exitCode = 1;
      } finally {
        srv.close();
      }
    });
  `;
  const child = spawnSync(process.execPath, ['-e', childScript], { encoding: 'utf8', timeout: 60000 });
  assert.equal(child.status, 0, `random-secret child process must exit 0 (stderr: ${String(child.stderr).slice(0, 300)})`);
  const childLine = String(child.stdout).trim().split('\n').filter(Boolean).pop() || '{}';
  const childOut = JSON.parse(childLine);
  assert.equal(childOut.issueStatus, 200, 'random-secret server must issue tokens');
  assert.equal(childOut.tokenOk, true, 'random-secret server must issue the signed token format');
  assert.equal(childOut.okStatus, 200, 'random-secret server must accept its own issued token');
  assert.equal(childOut.isGuest, true, 'random-secret guest response must flag isGuest');
  assert.equal(childOut.forgedStatus, 401, 'random-secret server must reject forged token');

  /* ================= 4. renderLinksOnly VM 실행 ================= */
  const linkBoxUnused = { children: [], appendChild(node) { this.children.push(node); } };
  const linkSandbox = {
    document: {
      createElement(tag) {
        return { tagName: tag.toUpperCase(), style: {}, href: '', target: '', rel: '', textContent: '' };
      },
      createTextNode(text) {
        return { nodeType: 3, textContent: text };
      },
    },
  };
  vm.runInNewContext(`${linksSrc}\nglobalThis.__renderLinksOnly = renderLinksOnly;`, linkSandbox);
  const renderLinksOnly = linkSandbox.__renderLinksOnly;

  function renderNodes(text) {
    const box = { children: [], appendChild(node) { this.children.push(node); } };
    renderLinksOnly(box, text);
    return box.children;
  }

  // 4-1. 같은 줄에 URL 3개 → 모두 링크로 렌더링
  const nodes = renderNodes('참고 https://a.example/1 그리고 https://b.example/2 그리고 https://c.example/3 끝');
  const anchors = nodes.filter((n) => n.tagName === 'A');
  assert.equal(anchors.length, 3, 'all 3 URLs on the same line must render as links');
  assert.deepEqual(
    anchors.map((a) => a.href),
    ['https://a.example/1', 'https://b.example/2', 'https://c.example/3'],
    'link hrefs must match every URL in order'
  );
  for (const a of anchors) {
    assert.equal(a.target, '_blank', 'link must open in a new tab');
    assert.equal(a.rel, 'noopener noreferrer', 'link must set rel noopener noreferrer');
    assert.equal(a.textContent, a.href, 'link text must be the URL itself');
    assert.equal(a.style.color, '#7dd3fc');
  }
  assert.equal(
    nodes.filter((n) => n.nodeType === 3).map((n) => n.textContent).join('|'),
    '참고 | 그리고 | 그리고 | 끝',
    'non-URL text segments must be preserved around the links'
  );

  // 4-2. 공백으로 구분된 연속 URL 3개 → 모두 링크, 빈 텍스트 노드 없음
  const consecutive = renderNodes('https://one.example/a https://two.example/b https://three.example/c');
  const consecutiveAnchors = consecutive.filter((n) => n.tagName === 'A');
  assert.deepEqual(
    consecutiveAnchors.map((a) => a.href),
    ['https://one.example/a', 'https://two.example/b', 'https://three.example/c'],
    'consecutive same-line URLs must all render as links'
  );
  assert.equal(consecutive.filter((n) => n.nodeType === 3 && !n.textContent).length, 0, 'no empty text nodes should be emitted');

  // 4-3. 반복 호출(전역 lastIndex 잔존 회귀 방지) — 매번 동일하게 링크 렌더링
  for (let i = 0; i < 5; i += 1) {
    const repeat = renderNodes('반복 https://x.example/1 https://y.example/2');
    assert.deepEqual(
      repeat.filter((n) => n.tagName === 'A').map((a) => a.href),
      ['https://x.example/1', 'https://y.example/2'],
      `repeat call ${i + 1} must still render both URLs as links`
    );
  }

  // 4-4. URL 이 없는 일반 문장은 텍스트만, http/https 외 스킴은 링크 아님
  const plain = renderNodes('그냥 일반 문장입니다');
  assert.equal(plain.filter((n) => n.tagName === 'A').length, 0, 'plain text must not create links');
  assert.equal(plain.map((n) => n.textContent).join(''), '그냥 일반 문장입니다');
  const nonHttp = renderNodes('ftp://files.example/a javascript:alert(1)');
  assert.equal(nonHttp.filter((n) => n.tagName === 'A').length, 0, 'non-http(s) schemes must not become links');
  assert.equal(linkBoxUnused.children.length, 0, 'sanity: shared box untouched');

  console.log(
    'ASI guest HMAC security & renderLinksOnly verification PASS: signed token issue(24h)·forged 401·tampered 401·expired 401·future 401 · valid guest 200 isGuest:true stateless · guest orchestrate 12/min→429 (IP+guestId, non-guest bypass) · guest-token 20/15min→429 · code-pr guest 403 · random-secret subprocess OK · renderLinksOnly 3 same-line URLs + consecutive + repeated calls all links'
  );
} finally {
  for (const [k, v] of Object.entries(savedEnv)) {
    if (v !== undefined) process.env[k] = v;
    else delete process.env[k];
  }
  await new Promise((resolve) => server.close(resolve));
}
process.exit(0);
