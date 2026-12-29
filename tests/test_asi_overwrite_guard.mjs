#!/usr/bin/env node
/**
 * JARVIS LUNA · 위험한 축소 덮어쓰기 자동 차단 + 실제 상태 프롬프트 주입 회귀 테스트 (2026-12-29)
 *
 * 배경(2026-12-29 12:47 라이브 사고 JL-20261229-83A7C7):
 *  - GEMINI_API_KEY·GITHUB_TOKEN이 이미 연결돼 있는데도 LLM이 자기 현재 상태를 몰라
 *    "실제 Gemini API 연동 대신 기본 에코 응답 모의 로직" 스텁을 만들고, 수천 줄짜리
 *    asi-server/server.js·asi-server/src/app.js를 1,507B / 846B짜리 스텁으로 통째 update 하려 했다.
 *
 * 검증 범위:
 *  1) 정적 계약 — assessOverwriteShrink · OVERWRITE_GUARD_MIN_EXISTING_BYTES(2000) · OVERWRITE_GUARD_MIN_RATIO(0.5) ·
 *     buildRuntimeRepoStateLines · health capability(overwrite-shrink-guard, repo-state-prompt) · version 2.9.6 유지
 *  2) assessOverwriteShrink 단위 검증
 *     - 기존 10,000B 파일을 1,000B 스텁으로 update → 차단(사유에 기존/제안 bytes·%·안내 문구 포함)
 *     - 기존 10,000B 파일을 5,000B(정확히 50%)로 update → 통과, 4,999B(50% 미만) → 차단
 *     - 작은 기존 파일(800B)을 100B로 수정 → 통과(2000B 미만 오탐 방지)
 *     - 신규 파일(create, 기존 없음) → 통과
 *     - create로 GitHub에 이미 존재하는 큰 파일(10,000B)을 1,000B로 덮어쓰기 → 차단
 *  3) createGitHubCodingPR 직접 호출
 *     - 큰 기존 파일 축소 update → 브랜치 생성·커밋·PR 호출 0으로 차단 + overwriteGuard 결과 반환
 *     - 작은 기존 파일 수정(800B→400B) → 기존 SHA 유지하며 PR 생성
 *     - 신규 파일 create → 404 정상 통과 후 PR 생성
 *     - 기존 파일 조회 실패(HTTP 500) → blocked 아님, 실패 사유 명시
 *  4) POST /api/asi/code-pr — 사고 재현(server.js 1,507B 스텁, app.js 846B 스텁)
 *     → 200 안전 응답 · prBlocked · quality.blocked · overwriteGuard.passed:false · GitHub 커밋/PR 호출 0 · 시크릿 미노출
 *  5) 프롬프트 주입
 *     - 코드 제안 시스템 프롬프트: "이미 연결됨", "이미 활성화됨", "통째 update 덮어쓰기 절대 금지", "에코 응답 모의 로직",
 *       실제 파일 바이트 크기, 모델명(gemini-3.5-flash-lite) 포함 + 시크릿 미포함
 *     - 자유대화 시스템 프롬프트: 같은 실제 상태 안내 포함, GITHUB_TOKEN 미설정 시 "미설정"으로 정확히 표기
 *
 * 실행: node tests/test_asi_overwrite_guard.mjs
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
const SERVER_BYTES = fs.statSync(serverPath).size;
const APP_JS_PATH = path.join(ROOT, 'asi-server', 'src', 'app.js');
const APP_JS_BYTES = fs.existsSync(APP_JS_PATH) ? fs.statSync(APP_JS_PATH).size : null;

// 테스트 전용 합성 키(실제 키 아님) — 실제 환경변수 값은 절대 출력하지 않는다.
const DUMMY_GEMINI_KEY = 'test-dummy-gemini-overwrite-guard-key-0123456789abcdef';
const DUMMY_GITHUB_TOKEN = ['ghp', 'DummyGitHubTokenOverwriteGuard', '0123456789abcdefghij'].join('_');

/* ================= 0. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes('function assessOverwriteShrink('), 'server.js must define assessOverwriteShrink');
assert.ok(serverSrc.includes('function buildRuntimeRepoStateLines('), 'server.js must define buildRuntimeRepoStateLines');
assert.ok(
  serverSrc.includes('const OVERWRITE_GUARD_MIN_EXISTING_BYTES = 2000;'),
  'overwrite guard existing-bytes threshold must be 2000'
);
assert.ok(serverSrc.includes('const OVERWRITE_GUARD_MIN_RATIO = 0.5;'), 'overwrite guard ratio threshold must be 0.5');
assert.ok(serverSrc.includes("'overwrite-shrink-guard'"), 'health must advertise overwrite-shrink-guard capability');
assert.ok(serverSrc.includes("'repo-state-prompt'"), 'health must advertise repo-state-prompt capability');
assert.ok(serverSrc.includes("version: '2.9.6'"), 'health version stays 2.9.6 (no unrelated version bump)');
const qualityStart = serverSrc.indexOf('/* ================= ASI v2.9.6: PR 코드 품질 게이트');
const qualityEnd = serverSrc.indexOf('function buildGeminiCodeSystemPrompt(', qualityStart);
assert.ok(qualityStart >= 0 && qualityEnd > qualityStart, 'quality gate block must exist');
const qualitySrc = serverSrc.slice(qualityStart, qualityEnd);
assert.equal(/new Function\s*\(/.test(qualitySrc), false, 'quality gate must not use new Function');
assert.equal(/child_process|execSync|spawnSync/.test(qualitySrc), false, 'quality gate must not use child_process');

/* ================= 1. 테스트 환경 준비(무자격증명 + mock fetch) ================= */
const savedEnv = {
  GEMINI_API_KEY: process.env.GEMINI_API_KEY,
  GEMINI_MODEL: process.env.GEMINI_MODEL,
  GITHUB_TOKEN: process.env.GITHUB_TOKEN,
  GITHUB_ALLOWED_REPOS: process.env.GITHUB_ALLOWED_REPOS,
};
delete process.env.GEMINI_API_KEY;
delete process.env.GEMINI_MODEL;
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

const requireFromServer = createRequire(serverPath);
const authMod = requireFromServer('firebase-admin/auth');
const realGetAuth = authMod.getAuth;
authMod.getAuth = (appInstance) => {
  const realAuth = realGetAuth(appInstance);
  const originalVerify = realAuth.verifyIdToken.bind(realAuth);
  realAuth.verifyIdToken = async (idToken) => {
    if (idToken === 'overwrite-guard-test-valid-token') {
      return { uid: 'test-uid-overwrite-guard', email: 'test@example.com', name: '테스트 사용자' };
    }
    return originalVerify(idToken);
  };
  return realAuth;
};

const serverMod = requireFromServer('./server.js');
const { assessOverwriteShrink, buildRuntimeRepoStateLines, createGitHubCodingPR } = serverMod;
for (const [name, fn] of Object.entries({ assessOverwriteShrink, buildRuntimeRepoStateLines, createGitHubCodingPR })) {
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

const VALID_TOKEN = 'overwrite-guard-test-valid-token';
const REPO = 'coarfamily-cyber/jarvis-luna';

function makeGitHubHandler({ calls, prNumber = 150, existingFiles = {}, failLookup = false }) {
  return async (rec) => {
    const u = new URL(rec.url);
    if (u.hostname !== 'api.github.com') throw new Error('unexpected GitHub mock host: ' + rec.url);
    calls.push(rec);
    const p = u.pathname;
    if (rec.method === 'GET' && p === `/repos/${REPO}`) {
      return jsonResponse({ default_branch: 'main', full_name: REPO }, 200);
    }
    if (rec.method === 'GET' && p === `/repos/${REPO}/git/ref/heads/main`) {
      return jsonResponse({ ref: 'refs/heads/main', object: { sha: 'base-sha-overwrite' } }, 200);
    }
    if (rec.method === 'POST' && p === `/repos/${REPO}/git/refs`) {
      const body = JSON.parse(rec.body);
      assert.equal(/^refs\/heads\/(?:main|master)$/i.test(body.ref), false, 'must never create main/master ref');
      return jsonResponse({ ref: body.ref, object: { sha: body.sha } }, 201);
    }
    const contentsPrefix = `/repos/${REPO}/contents/`;
    if (p.startsWith(contentsPrefix)) {
      const filePath = decodeURIComponent(p.slice(contentsPrefix.length));
      if (rec.method === 'GET') {
        const ref = u.searchParams.get('ref');
        if (!ref || ref === 'main') throw new Error('contents lookup must target base SHA ref, got ref=' + ref);
        if (failLookup) return jsonResponse({ message: 'lookup exploded' }, 500);
        if (Object.prototype.hasOwnProperty.call(existingFiles, filePath)) {
          const content = existingFiles[filePath];
          return jsonResponse(
            {
              path: filePath,
              sha: 'existing-sha-' + filePath,
              size: Buffer.byteLength(content, 'utf8'),
              encoding: 'base64',
              content: Buffer.from(content, 'utf8').toString('base64'),
            },
            200
          );
        }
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
    if (rec.method === 'POST' && p === `/repos/${REPO}/pulls`) {
      return jsonResponse({ number: prNumber, html_url: `https://github.com/${REPO}/pull/${prNumber}` }, 201);
    }
    throw new Error('unexpected GitHub mock request: ' + rec.method + ' ' + rec.url);
  };
}

function assertNoSecretInText(needle, text, label) {
  if (needle && String(needle).length >= 8) {
    assert.equal(String(text).includes(needle), false, `${label} must never contain the configured secret`);
  }
}

// 정확히 targetBytes 크기의 유효한 JS(주석 패딩) 생성 — 구문 검증(괄호·문자열)을 그대로 통과한다.
function makeJsOfExactBytes(targetBytes, label = 'overwrite guard test content') {
  const head = `// jarvis-luna ${label}\n`;
  const tail = 'module.exports = { ok: true };\n';
  const overhead = Buffer.byteLength(head, 'utf8') + Buffer.byteLength(tail, 'utf8');
  assert.ok(targetBytes >= overhead + 3, `makeJsOfExactBytes target too small: ${targetBytes}`);
  const padCount = targetBytes - overhead - 3; // '//' + '\n'
  const content = head + '//' + 'x'.repeat(padCount) + '\n' + tail;
  assert.equal(Buffer.byteLength(content, 'utf8'), targetBytes, 'generated JS must match the exact byte target');
  return content;
}

// 2026-12-29 사고 재현 스텁: "실제 API 연동 대신 기본 에코 응답 모의 로직"
function makeEchoStubOfExactBytes(targetBytes) {
  const head = [
    '// 모의 스텁 — 실제 API 연동 대신 기본 에코 응답 모의 로직',
    'module.exports = {',
    '  handle(req, res) {',
    "    return res.json({ ok: true, message: '기본 에코 응답' });",
    '  },',
    '};',
    '// padding ',
  ].join('\n');
  const padCount = targetBytes - Buffer.byteLength(head, 'utf8') - 1;
  const content = head + 'x'.repeat(Math.max(0, padCount)) + '\n';
  assert.equal(Buffer.byteLength(content, 'utf8'), targetBytes, 'echo stub must match the exact byte target');
  return content;
}

try {
  /* ================= 2. assessOverwriteShrink 단위 검증 ================= */
  {
    const bigExisting = 10000;
    const stub1000 = makeJsOfExactBytes(1000, 'stub');
    const stub1507 = makeEchoStubOfExactBytes(1507);

    const blocked = assessOverwriteShrink({
      path: 'asi-server/server.js',
      action: 'update',
      content: stub1000,
      existingBytes: bigExisting,
    });
    assert.equal(blocked.blocked, true, '10,000B existing → 1,000B stub update must be blocked');
    assert.equal(blocked.checked, true);
    assert.equal(blocked.existingBytes, bigExisting);
    assert.equal(blocked.proposedBytes, 1000);
    assert.equal(blocked.ratioPercent, 10, '1,000 / 10,000 = 10%');
    assert.ok(blocked.reason.includes('기존 파일(10000 bytes)'), 'reason must state existing bytes');
    assert.ok(blocked.reason.includes('제안(1000 bytes, 10.00%)'), 'reason must state proposed bytes and ratio');
    assert.ok(blocked.reason.includes('전체 덮어쓰기 위험으로 차단됨'), 'reason must state the overwrite risk');
    assert.ok(blocked.reason.includes('새 모듈 create 또는 패치 단위 변경을 사용하세요'), 'reason must suggest create/patch');
    assert.ok(blocked.reason.includes('asi-server/server.js'), 'reason must name the path');

    const incidentRepro = assessOverwriteShrink({
      path: 'asi-server/server.js',
      action: 'update',
      content: stub1507,
      existingBytes: 164634,
    });
    assert.equal(incidentRepro.blocked, true, 'incident 1,507B stub vs 164,634B server.js must be blocked');
    assert.equal(incidentRepro.proposedBytes, 1507);
    assert.equal(incidentRepro.ratioPercent, 0.92);
    assert.ok(incidentRepro.reason.includes('0.92%'));

    // 정확히 50%는 통과(조건: 50% 미만), 50% 미만은 차단
    const half = assessOverwriteShrink({
      path: 'asi-server/server.js',
      action: 'update',
      content: makeJsOfExactBytes(5000, 'half'),
      existingBytes: bigExisting,
    });
    assert.equal(half.blocked, false, 'exactly 50% must pass (only below 50% blocks)');
    assert.equal(half.ratioPercent, 50);
    const justUnder = assessOverwriteShrink({
      path: 'asi-server/server.js',
      action: 'update',
      content: makeJsOfExactBytes(4999, 'just-under'),
      existingBytes: bigExisting,
    });
    assert.equal(justUnder.blocked, true, '49.99% must be blocked');

    // 작은 기존 파일(2000B 미만)은 50% 미만이어도 차단하지 않는다(오탐 방지)
    const smallExisting = assessOverwriteShrink({
      path: 'config/small.json',
      action: 'update',
      content: makeJsOfExactBytes(100, 'small'),
      existingBytes: 800,
    });
    assert.equal(smallExisting.blocked, false, 'existing < 2000 bytes must not be blocked');
    assert.equal(smallExisting.checked, false);
    const thresholdBoundary = assessOverwriteShrink({
      path: 'config/threshold.mjs',
      action: 'update',
      content: makeJsOfExactBytes(100, 'threshold'),
      existingBytes: 1999,
    });
    assert.equal(thresholdBoundary.blocked, false, '1,999B existing is below the 2,000B guard threshold');
    const threshold2000 = assessOverwriteShrink({
      path: 'config/threshold.mjs',
      action: 'update',
      content: makeJsOfExactBytes(100, 'threshold'),
      existingBytes: 2000,
    });
    assert.equal(threshold2000.blocked, true, '2,000B existing is inside the guard threshold');

    // 신규 파일(create, 기존 없음) → 통과
    const newFile = assessOverwriteShrink({
      path: 'asi-server/src/new-module.mjs',
      action: 'create',
      content: makeJsOfExactBytes(120, 'new'),
      existingBytes: null,
    });
    assert.equal(newFile.blocked, false, 'brand-new file must pass');
    assert.equal(newFile.checked, false);

    // action이 create여도 GitHub에 이미 존재하는 큰 파일을 덮어쓰면 차단
    const createOverExisting = assessOverwriteShrink({
      path: 'asi-server/server.js',
      action: 'create',
      content: stub1000,
      existingBytes: bigExisting,
    });
    assert.equal(createOverExisting.blocked, true, 'create action over an existing large file must be blocked');
  }

  /* ================= 3. createGitHubCodingPR 직접 호출 ================= */
  process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;

  // 3-1. 큰 기존 파일 축소 update → 브랜치·커밋·PR 호출 0으로 차단
  {
    const calls = [];
    const existingServer = makeJsOfExactBytes(10000, 'server existing');
    resetFetch(async (rec) => makeGitHubHandler({ calls, existingFiles: { 'asi-server/server.js': existingServer } })(rec));
    const res = await createGitHubCodingPR({
      repo: REPO,
      title: '서버를 에코 스텁으로 교체',
      body: '## 변경 요약\n- 서버 단순화',
      files: [{ path: 'asi-server/server.js', action: 'update', content: makeJsOfExactBytes(1000, 'stub') }],
    });
    assert.equal(res.created, false, 'shrunk overwrite must not create a PR');
    assert.equal(res.blocked, true, 'shrunk overwrite must be flagged as blocked');
    assert.ok(res.reason.includes('기존 파일 축소 덮어쓰기 자동 차단'), 'block reason must state the overwrite guard');
    assert.ok(res.reason.includes('기존 파일(10000 bytes)'), 'block reason must include existing bytes');
    assert.ok(res.reason.includes('제안(1000 bytes, 10.00%)'), 'block reason must include proposed bytes and ratio');
    assert.ok(res.reason.includes('새 모듈 create 또는 패치 단위 변경'), 'block reason must explain the alternative');
    assert.ok(res.overwriteGuard, 'blocked result must carry overwriteGuard');
    assert.equal(res.overwriteGuard.passed, false);
    assert.equal(res.overwriteGuard.results[0].blocked, true);
    assert.equal(res.overwriteGuard.results[0].existingBytes, 10000);
    assert.equal(res.overwriteGuard.results[0].proposedBytes, 1000);
    assert.equal(calls.some((c) => c.method === 'POST' && c.url.endsWith('/git/refs')), false, 'must not create branch when blocked');
    assert.equal(calls.some((c) => c.method === 'PUT'), false, 'must not commit any file when blocked');
    assert.equal(calls.some((c) => c.method === 'POST' && c.url.endsWith('/pulls')), false, 'must not create PR when blocked');
    // repo + ref + contents GET 1회 = 3회, 그 이상 GitHub 호출 없음
    assert.equal(calls.length, 3, 'blocked overwrite must stop right after the base contents lookup');
  }

  // 3-2. 작은 기존 파일 수정(800B→400B) → 기존 SHA 유지, PR 생성
  {
    const calls = [];
    const existingSmall = makeJsOfExactBytes(800, 'small existing');
    resetFetch(async (rec) => makeGitHubHandler({ calls, prNumber: 151, existingFiles: { 'asi-server/server.js': existingSmall } })(rec));
    const res = await createGitHubCodingPR({
      repo: REPO,
      title: '작은 기존 파일 정상 수정',
      body: '## 변경 요약\n- 작은 파일 수정',
      files: [{ path: 'asi-server/server.js', action: 'update', content: makeJsOfExactBytes(400, 'small update') }],
    });
    assert.equal(res.created, true, 'small existing file update must still create a PR');
    assert.equal(res.blocked, undefined);
    assert.equal(res.overwriteGuard.passed, true);
    assert.equal(res.overwriteGuard.results[0].blocked, false);
    const put = calls.find((c) => c.method === 'PUT');
    assert.ok(put, 'small file update must commit');
    assert.equal(JSON.parse(put.body).sha, 'existing-sha-asi-server/server.js', 'existing sha must be reused for update');
    assert.ok(calls.some((c) => c.method === 'POST' && c.url.endsWith('/pulls')));
  }

  // 3-3. 신규 파일 create(404) → 정상 통과 후 PR 생성
  {
    const calls = [];
    resetFetch(async (rec) => makeGitHubHandler({ calls, prNumber: 152, existingFiles: {} })(rec));
    const res = await createGitHubCodingPR({
      repo: REPO,
      title: '신규 모듈 추가',
      body: '## 변경 요약\n- 새 모듈',
      files: [
        {
          path: 'asi-server/src/overwrite-guard-helper.mjs',
          action: 'create',
          content: 'export function helper() {\n  return 42;\n}\n',
        },
      ],
    });
    assert.equal(res.created, true, 'new file create must pass the overwrite guard');
    assert.equal(res.overwriteGuard.passed, true);
    assert.equal(res.overwriteGuard.results[0].checked, false);
    const put = calls.find((c) => c.method === 'PUT');
    assert.ok(put);
    assert.equal(JSON.parse(put.body).sha, undefined, 'new file commit must not include a sha');
  }

  // 3-4. 기존 파일 조회 실패(HTTP 500) → blocked 아님, 실패 사유 명시
  {
    const calls = [];
    resetFetch(async (rec) => makeGitHubHandler({ calls, failLookup: true })(rec));
    const res = await createGitHubCodingPR({
      repo: REPO,
      title: '조회 실패 처리',
      body: '## 변경 요약',
      files: [{ path: 'asi-server/server.js', action: 'update', content: makeJsOfExactBytes(400, 'lookup fail') }],
    });
    assert.equal(res.created, false, 'lookup failure must not create a PR');
    assert.equal(Boolean(res.blocked), false, 'lookup failure is not an overwrite block');
    assert.ok(res.reason.includes('기존 파일 크기 조회 실패'), 'failure reason must name the lookup step');
    assert.ok(res.reason.includes('HTTP 500'), 'failure reason must include the HTTP status');
    assert.equal(calls.some((c) => c.method === 'POST' && c.url.endsWith('/git/refs')), false);
  }

  /* ================= 4. POST /api/asi/code-pr — 사고 재현 ================= */
  process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
  process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;

  function geminiProposalHandler(proposalObj) {
    return async (rec) => {
      if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
        return geminiTextResponse(JSON.stringify(proposalObj));
      }
      throw new Error('unexpected fetch host: ' + rec.url);
    };
  }

  // 4-1. 사고 재현: server.js 1,507B 스텁 + app.js 846B 스텁 update → 차단, GitHub 커밋/PR 호출 0
  {
    const calls = [];
    const existingServer = makeJsOfExactBytes(164634, 'server existing content');
    const existingApp = makeJsOfExactBytes(100408, 'app existing content');
    const INCIDENT_PROPOSAL = {
      summary: '자비스루나 프론트·서버를 에코 응답 모의 스텁으로 단순화합니다.',
      designNotes: ['실제 Gemini API 연동 대신 기본 에코 응답 모의 로직을 포함합니다.'],
      files: [
        { path: 'asi-server/server.js', action: 'update', content: makeEchoStubOfExactBytes(1507) },
        { path: 'asi-server/src/app.js', action: 'update', content: makeEchoStubOfExactBytes(846) },
      ],
      prTitle: 'feat: 에코 응답 스텁 프론트·서버',
      prBody: '## 변경 요약\n- 서버·프론트를 모의 스텁으로 교체',
      limitations: [],
    };
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) {
        return makeGitHubHandler({
          calls,
          prNumber: 153,
          existingFiles: { 'asi-server/server.js': existingServer, 'asi-server/src/app.js': existingApp },
        })(rec);
      }
      return geminiProposalHandler(INCIDENT_PROPOSAL)(rec);
    });
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: 'Pr올려서 내가 채팅창에 요청하면 수행할수있데해줘', targetRepo: REPO, createPr: true },
    });
    assert.equal(res.status, 200, 'blocked overwrite must still return 200 safely');
    assert.equal(res.json.ok, true);
    assert.equal(res.json.prCreated, false, 'incident stub overwrite must not create a PR');
    assert.equal(res.json.prBlocked, true, 'incident stub overwrite must be prBlocked');
    assert.ok(res.json.prBlockReason.includes('기존 파일 축소 덮어쓰기 자동 차단'), 'prBlockReason must state the overwrite guard');
    assert.ok(res.json.prBlockReason.includes('164634 bytes'), 'prBlockReason must include server.js existing bytes');
    assert.ok(res.json.prBlockReason.includes('1507 bytes'), 'prBlockReason must include the proposed stub bytes');
    assert.ok(res.json.prBlockReason.includes('새 모듈 create 또는 패치 단위 변경'), 'prBlockReason must explain the alternative');
    assert.equal(res.json.pr, null, 'no branch/PR info must be returned when blocked before branch creation');
    assert.equal(res.json.quality.blocked, true, 'quality.blocked must surface the overwrite block');
    assert.ok(
      Array.isArray(res.json.quality.checks) &&
        res.json.quality.checks.some((c) => c.id === 'overwrite_shrink_guard' && c.passed === false),
      'quality checks must include the failed overwrite_shrink_guard check'
    );
    assert.ok(res.json.overwriteGuard, 'response must include overwriteGuard');
    assert.equal(res.json.overwriteGuard.passed, false);
    assert.equal(res.json.overwriteGuard.results.length, 2);
    assert.equal(res.json.overwriteGuard.results[0].existingBytes, 164634);
    assert.equal(res.json.overwriteGuard.results[0].proposedBytes, 1507);
    assert.equal(res.json.overwriteGuard.results[1].existingBytes, 100408);
    assert.equal(res.json.overwriteGuard.results[1].proposedBytes, 846);
    assert.equal(calls.some((c) => c.method === 'POST' && c.url.endsWith('/git/refs')), false, 'no branch may be created');
    assert.equal(calls.some((c) => c.method === 'PUT'), false, 'no file may be committed');
    assert.equal(calls.some((c) => c.method === 'POST' && c.url.endsWith('/pulls')), false, 'no PR may be created');
    // 품질 게이트 1회 자가수정 재시도: 1차 제안이 축소 덮어쓰기 가드에서 차단되면 피드백을 받아
    // 같은 제안을 한 번 더 생성해 재검증한다(모의 Gemini는 같은 제안을 반환하므로 2차도 차단·브랜치 0건).
    assert.equal(res.json.qualityRetry.attempted, true, 'overwrite guard block must trigger the 1-shot self-repair retry');
    assert.equal(res.json.qualityRetry.attempts, 2, 'at most one self-repair retry is allowed');
    assert.ok(
      res.json.qualityRetry.firstFailureReasons.some((r) => r.includes('축소 덮어쓰기')),
      'self-repair feedback must include the overwrite guard reason'
    );
    assert.equal(calls.length, 8, 'two blocked attempts × (repo + ref + 2 base contents lookups) only — no branch/commit/PR calls');
    assertNoSecretInText(DUMMY_GITHUB_TOKEN, res.raw, 'overwrite-blocked response');
    assertNoSecretInText(DUMMY_GEMINI_KEY, res.raw, 'overwrite-blocked response');
  }

  // 4-2. createPr:false 미리보기 → GitHub 호출 0 (기존 동작 유지)
  {
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) throw new Error('preview must never reach GitHub');
      return geminiProposalHandler({
        summary: '헬퍼 모듈 추가',
        designNotes: [],
        files: [{ path: 'asi-server/src/helper.mjs', action: 'create', content: 'export const x = 1;\n' }],
        prTitle: 'feat: 헬퍼',
        prBody: '## 변경 요약',
        limitations: [],
      })(rec);
    });
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '헬퍼 모듈 만들어줘', targetRepo: REPO, createPr: false },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.prBlocked, false);
    assert.equal(res.json.overwriteGuard, null);
    assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);
  }

  /* ================= 5. 프롬프트 주입 검증 ================= */
  // 5-1. 코드 제안 시스템 프롬프트 — 실제 연결 상태 + 대형 파일 덮어쓰기·가짜 스텁 금지
  {
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) throw new Error('preview must never reach GitHub');
      return geminiProposalHandler({
        summary: '헬퍼 모듈 추가',
        designNotes: [],
        files: [{ path: 'asi-server/src/helper.mjs', action: 'create', content: 'export const x = 1;\n' }],
        prTitle: 'feat: 헬퍼',
        prBody: '## 변경 요약',
        limitations: [],
      })(rec);
    });
    const res = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '헬퍼 모듈 만들어줘', targetRepo: REPO, createPr: false },
    });
    assert.equal(res.status, 200);
    const gemCall = fetchCalls.find((c) => c.url.startsWith('https://generativelanguage.googleapis.com/'));
    assert.ok(gemCall, 'Gemini code proposal must be called');
    const sysPrompt = JSON.parse(gemCall.body).systemInstruction.parts[0].text;
    for (const needle of [
      '[현재 서버·레포 실제 상태 — 반드시 전제로 삼으세요]',
      'GEMINI_API_KEY: 이미 연결됨',
      'gemini-3.5-flash-lite',
      'GITHUB_TOKEN(자동 PR): 이미 활성화됨',
      '통째 update 덮어쓰기 절대 금지',
      '에코 응답 모의 로직',
      '가짜 스텁·데모·mock 응답 금지',
      '50% 미만',
      '독립 모듈(create',
      `asi-server/server.js(Express API 서버·실제 진입점, ${SERVER_BYTES} bytes)`,
      'index.html(정적 대시보드',
    ]) {
      assert.ok(sysPrompt.includes(needle), `code proposal prompt must include: ${needle}`);
    }
    if (APP_JS_BYTES !== null) {
      assert.ok(
        sysPrompt.includes(`asi-server/src/app.js(프론트엔드 UI 원본, ${APP_JS_BYTES} bytes)`),
        'code proposal prompt must carry the measured app.js byte size'
      );
    }
    assertNoSecretInText(DUMMY_GEMINI_KEY, sysPrompt, 'code proposal system prompt');
    assertNoSecretInText(DUMMY_GITHUB_TOKEN, sysPrompt, 'code proposal system prompt');
  }

  // 5-2. 자유대화 시스템 프롬프트 — GITHUB_TOKEN 있음
  {
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) throw new Error('free chat must not call GitHub');
      return geminiTextResponse('지금 Gemini API와 GitHub PR 자동화가 이미 연결되어 있습니다.');
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '오늘 간단히 인사해줘', traceId: 'JL-20261229-OVG001' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    const gemCall = fetchCalls.find((c) => c.url.startsWith('https://generativelanguage.googleapis.com/'));
    assert.ok(gemCall, 'free chat Gemini must be called');
    const sysPrompt = JSON.parse(gemCall.body).systemInstruction.parts[0].text;
    for (const needle of [
      '[현재 서버·레포 실제 상태 — 반드시 전제로 삼으세요]',
      'GEMINI_API_KEY: 이미 연결됨',
      'GITHUB_TOKEN(자동 PR): 이미 활성화됨',
      '통째 update 덮어쓰기 절대 금지',
      '에코 응답 모의 로직',
    ]) {
      assert.ok(sysPrompt.includes(needle), `free chat prompt must include: ${needle}`);
    }
    assertNoSecretInText(DUMMY_GEMINI_KEY, sysPrompt, 'free chat system prompt');
    assertNoSecretInText(DUMMY_GITHUB_TOKEN, sysPrompt, 'free chat system prompt');
  }

  // 5-3. 자유대화 시스템 프롬프트 — GITHUB_TOKEN 없음이면 정직하게 "미설정"으로 표기
  {
    delete process.env.GITHUB_TOKEN;
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) throw new Error('free chat must not call GitHub');
      return geminiTextResponse('현재 GitHub 토큰은 설정되지 않았습니다.');
    });
    const res = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '오늘 간단히 인사해줘', traceId: 'JL-20261229-OVG002' },
    });
    assert.equal(res.status, 200);
    assert.equal(res.json.llmMode, 'gemini');
    const gemCall = fetchCalls.find((c) => c.url.startsWith('https://generativelanguage.googleapis.com/'));
    const sysPrompt = JSON.parse(gemCall.body).systemInstruction.parts[0].text;
    assert.ok(sysPrompt.includes('GITHUB_TOKEN(자동 PR): 미설정'), 'without token the prompt must state it is unset');
    assert.equal(sysPrompt.includes('GITHUB_TOKEN(자동 PR): 이미 활성화됨'), false, 'must not claim PR is active without token');
    assert.ok(sysPrompt.includes('GEMINI_API_KEY: 이미 연결됨'), 'Gemini is still connected');
  }

  /* ================= 6. /api/health ================= */
  resetFetch(async () => {
    throw new Error('health must not call fetch');
  });
  const health = await request('GET', '/api/health');
  assert.equal(health.status, 200);
  assert.equal(health.json.version, '2.9.6');
  assert.ok(health.json.capabilities.includes('overwrite-shrink-guard'), 'health must advertise overwrite-shrink-guard');
  assert.ok(health.json.capabilities.includes('repo-state-prompt'), 'health must advertise repo-state-prompt');
  assertNoSecretInText(DUMMY_GEMINI_KEY, health.raw, '/api/health response');

  console.log(
    'ASI overwrite guard & repo-state prompt verification PASS: assessOverwriteShrink (10000→1000 blocked 10%, 164634→1507 blocked 0.92%, exactly 50% passes, <2000B small-file exemption, create-over-existing blocked) · createGitHubCodingPR (blocked with 0 branch/PUT/PR calls, small update keeps sha, new create 404 passes, lookup HTTP 500 clear failure) · code-pr incident repro (1507B/846B echo stub blocked, overwriteGuard+quality check surfaced, no secrets) · prompts (code proposal + free chat inject real GEMINI_API_KEY/GITHUB_TOKEN state, no-stub/no-wholesale-overwrite rules, measured sizes) · health capabilities'
  );
} finally {
  for (const [k, v] of Object.entries(savedEnv)) {
    if (v !== undefined) process.env[k] = v;
    else delete process.env[k];
  }
  await new Promise((resolve) => server.close(resolve));
}
process.exit(0);
