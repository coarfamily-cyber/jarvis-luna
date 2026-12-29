#!/usr/bin/env node
/**
 * JARVIS LUNA · 실전형 PR 품질 게이트·링크 UI 회귀 테스트 (ASI v2.9.6)
 *
 * 검증 범위:
 *  1) 정적 계약 — server.js: validateCodeProposalQuality/checkJsSyntaxSanity/buildQualityReportSection · version 2.9.6 ·
 *     capabilities 'pr-quality-gate' · 코드 제안 시스템 프롬프트의 레포 구조 맵·고립 파일 금지·안티버그 체크리스트
 *     app.js: buildPrCardEl PR 링크 밝은 하늘색(#7dd3fc)·밑줄·굵게 스타일, 번들에도 반영
 *  2) validateCodeProposalQuality 단위 검증
 *     - `=== 'true' || true` 항상 참 버그 → prBlocked 차단 + 사유 반환
 *     - 가짜 모델명(ada-high-performance)·`parseFloat(...) || 0.2` 숫자 파싱 0 손실 → qualityWarnings 경고
 *     - 진입점·테스트 연결이 전혀 없는 고립 신규 파일만 제안 → 고립 경고(차단 아님)
 *     - 정상 연결 파일 + 테스트 파일 제안 → 차단·경고 0, 모든 체크 통과, 권장 테스트 명령어 포함
 *     - 괄호·문자열 불균형 JS 구문 오류 → 차단 (정규식·템플릿·주석은 오탐 없음)
 *     - 2026-12-29 PR #26: 빈 문자열('' · "" · ``)과 여는 직후 이스케이프(\' 등) → 구문 검증 PASS,
 *       실제 미종료 문자열·괄호 불일치 → 여전히 차단, 저장소 자체 진입점 파일도 PASS
 *  3) createGitHubCodingPR 직접 호출 — 품질 게이트 차단 시 GitHub 호출 0, 통과 시 PR 본문에 자동 품질 리포트 부착
 *  4) POST /api/asi/code-pr — PR #20 재현(|| true + 고립 파일) → 200 안전 응답·prBlocked·GitHub 호출 0·
 *     품질 경고 메타(qualityWarnings) 반환 / 고립 파일만(깨끗한 코드) → 경고 리포트와 함께 PR 생성 /
 *     정상 연결 파일+테스트 → 경고 0·체크리스트 전부 통과 리포트 / createPr:false 미리보기 → GitHub 호출 0
 *  5) POST /api/asi/orchestrate — 자동 PR 경로에서 qualityWarnings·prBlocked·차단 사유 표시
 *  6) app.js VM 실행 — buildPrCardEl PR 링크 style.color #7dd3fc · textDecoration underline · fontWeight 600
 *
 * 실행: node tests/test_asi_pr_quality_gate.mjs
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import vm from 'node:vm';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const serverPath = path.join(ROOT, 'asi-server', 'server.js');
const serverSrc = fs.readFileSync(serverPath, 'utf8');
const hubApp = fs.readFileSync(path.join(ROOT, 'asi-server', 'src', 'app.js'), 'utf8');
const bundlePath = path.join(ROOT, 'asi-server', 'public', 'bundle.js');
const bundleSrc = fs.existsSync(bundlePath) ? fs.readFileSync(bundlePath, 'utf8') : '';

// 테스트 전용 합성 키(실제 키 아님) — 실제 환경변수 값은 절대 출력하지 않는다.
const DUMMY_GEMINI_KEY = 'test-dummy-gemini-quality-gate-key-0123456789abcdef';
const DUMMY_GITHUB_TOKEN = ['ghp', 'DummyGitHubTokenQualityGate', '0123456789abcdefghij'].join('_');

/* ================= 0. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes('function validateCodeProposalQuality(files)'), 'server.js must define validateCodeProposalQuality');
assert.ok(serverSrc.includes('function checkJsSyntaxSanity(content)'), 'server.js must define checkJsSyntaxSanity');
assert.ok(serverSrc.includes('function buildQualityReportSection(quality)'), 'server.js must define buildQualityReportSection');
assert.ok(serverSrc.includes("version: '2.9.6'"), 'health version must be 2.9.6');
assert.ok(serverSrc.includes("'pr-quality-gate'"), 'health must advertise pr-quality-gate capability');
const qualityStart = serverSrc.indexOf('/* ================= ASI v2.9.6: PR 코드 품질 게이트');
const qualityEnd = serverSrc.indexOf('function buildGeminiCodeSystemPrompt(', qualityStart);
assert.ok(qualityStart >= 0 && qualityEnd > qualityStart, 'quality gate block must exist');
const qualitySrc = serverSrc.slice(qualityStart, qualityEnd);
assert.equal(/new Function\s*\(/.test(qualitySrc), false, 'quality gate must not use new Function');
assert.equal(/child_process|execSync|spawnSync/.test(qualitySrc), false, 'quality gate must not spawn node --check via child_process');

// 코드 제안(PR) 시스템 프롬프트에 실제 레포 구조 맵·고립 파일 금지·안티버그 체크리스트가 주입되는지
const promptStart = serverSrc.indexOf('function buildGeminiCodeSystemPrompt(');
const promptEnd = serverSrc.indexOf('function buildGeminiCodeUserText(', promptStart);
assert.ok(promptStart >= 0 && promptEnd > promptStart, 'buildGeminiCodeSystemPrompt block must exist');
const codePromptSrc = serverSrc.slice(promptStart, promptEnd);
for (const needle of [
  '[레포 구조 맵 — 반드시 참고]',
  'asi-server/server.js',
  'asi-server/src/app.js',
  'asi-server/src/auto-router.mjs',
  'tests/',
  'auto_router_ratchet.mjs',
  '고립된 껍데기 파일 금지',
  'require/import',
  'tests/test_*.mjs',
  '[안티버그 체크리스트 — 위반 금지]',
  "process.env.X === 'true' || true",
  'always-true',
  'Number.isFinite',
  'ada-high-performance',
  '하드코딩된 시크릿',
]) {
  assert.ok(codePromptSrc.includes(needle), `code proposal system prompt must include: ${needle}`);
}

// PR 카드 링크 스타일 (app.js → esbuild bundle)
const prCardStart = hubApp.indexOf('function buildPrCardEl(card) {');
const prCardEnd = hubApp.indexOf('\nfunction renderMessages() {', prCardStart);
assert.ok(prCardStart >= 0 && prCardEnd > prCardStart, 'buildPrCardEl block must exist');
const prCardSrc = hubApp.slice(prCardStart, prCardEnd);
assert.ok(prCardSrc.includes("link.style.color = '#7dd3fc'"), 'PR card link must use bright sky-blue #7dd3fc');
assert.ok(prCardSrc.includes("link.style.textDecoration = 'underline'"), 'PR card link must be underlined');
assert.ok(prCardSrc.includes("link.style.fontWeight = '600'"), 'PR card link must be semibold');
assert.ok(bundleSrc.includes('#7dd3fc'), 'esbuild bundle.js must contain the #7dd3fc link color');
assert.equal(/\.innerHTML\s*=/.test(hubApp), false, 'asi-server/src/app.js must never assign raw innerHTML');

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
    if (idToken === 'quality-gate-test-valid-token') {
      return { uid: 'test-uid-quality-gate', email: 'test@example.com', name: '테스트 사용자' };
    }
    return originalVerify(idToken);
  };
  return realAuth;
};

const serverMod = requireFromServer('./server.js');
const { validateCodeProposalQuality, checkJsSyntaxSanity, buildQualityReportSection, createGitHubCodingPR } = serverMod;
for (const [name, fn] of Object.entries({ validateCodeProposalQuality, checkJsSyntaxSanity, buildQualityReportSection, createGitHubCodingPR })) {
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

const VALID_TOKEN = 'quality-gate-test-valid-token';

function makeGitHubHandler({ calls, prNumber = 96, existing = {} }) {
  return async (rec) => {
    const u = new URL(rec.url);
    if (u.hostname !== 'api.github.com') throw new Error('unexpected GitHub mock host: ' + rec.url);
    calls.push(rec);
    const p = u.pathname;
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna') {
      return jsonResponse({ default_branch: 'main', full_name: 'coarfamily-cyber/jarvis-luna' }, 200);
    }
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna/git/ref/heads/main') {
      return jsonResponse({ ref: 'refs/heads/main', object: { sha: 'base-sha-quality' } }, 200);
    }
    if (rec.method === 'POST' && p === '/repos/coarfamily-cyber/jarvis-luna/git/refs') {
      const body = JSON.parse(rec.body);
      return jsonResponse({ ref: body.ref, object: { sha: body.sha } }, 201);
    }
    const contentsMatch = p.match(/^\/repos\/coarfamily-cyber\/jarvis-luna\/contents\/(.+)$/);
    if (contentsMatch) {
      const filePath = decodeURIComponent(contentsMatch[1]);
      if (rec.method === 'GET') {
        const ref = u.searchParams.get('ref');
        if (!ref || ref === 'main') throw new Error('contents lookup must target the new branch, got ref=' + ref);
        if (existing[filePath]) return jsonResponse({ path: filePath, sha: existing[filePath] }, 200);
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

function assertNoSecretInText(needle, text, label) {
  if (needle && String(needle).length >= 8) {
    assert.equal(String(text).includes(needle), false, `${label} must never contain the configured secret`);
  }
}

/* ---------- 테스트용 제안 세트 ---------- */

// PR #20 재현: 고립된 껍데기 파일 2개 + `=== 'true' || true` / `|| 0.2` / 가짜 모델명
const PR20_BUG_PROPOSAL = {
  summary: 'ASI 컨셉을 반영한 고성능 설정 파일과 스트리밍 최적화 유틸리티를 추가합니다.',
  designNotes: ['환경 변수로 설정을 로드합니다.'],
  files: [
    {
      path: 'src/config/asiPerformance.js',
      action: 'create',
      content:
        "/**\n * ASI 모드 및 고성능 추론 설정\n */\nmodule.exports = {\n" +
        "  asiModeEnabled: process.env.ASI_MODE_ENABLED === 'true' || true,\n" +
        '  maxParallelWorkers: parseInt(process.env.MAX_PARALLEL_WORKERS, 10) || 8,\n' +
        '  defaultTemperature: parseFloat(process.env.DEFAULT_TEMPERATURE) || 0.2,\n' +
        "  modelTier: process.env.MODEL_TIER || 'ada-high-performance',\n" +
        '};\n',
    },
    {
      path: 'src/utils/streamOptimizer.js',
      action: 'create',
      content:
        '/**\n * 고성능 스트리밍 및 비동기 처리 최적화 유틸리티\n */\n' +
        'async function optimizeStreamResponse(stream, onChunk) {\n' +
        '  if (!stream) {\n' +
        "    throw new Error('스트림 객체가 유효하지 않습니다.');\n" +
        '  }\n' +
        '  for await (const chunk of stream) {\n' +
        "    if (onChunk && typeof onChunk === 'function') {\n" +
        '      onChunk(chunk);\n' +
        '    }\n' +
        '  }\n' +
        '}\n\nmodule.exports = {\n  optimizeStreamResponse,\n};\n',
    },
  ],
  prTitle: 'feat: JARVIS LUNA ASI 급 고성능 추론 및 스트리밍 최적화 모듈 도입',
  prBody: '## 변경 요약\n- 설정 파일과 스트리밍 유틸리티 추가\n\n## 테스트 포인트\n- 환경 변수 로드 확인',
  limitations: ['제공된 자막 데이터가 없어 일반 구조로 구현했습니다.'],
};

// 고립된 껍데기 파일만 있지만 깨끗한 코드 → 경고(차단 아님)
const ISOLATED_CLEAN_PROPOSAL = {
  summary: '설정/유틸 파일만 추가합니다(진입점 연결 없음).',
  designNotes: [],
  files: [
    {
      path: 'src/config/asiPerformance.js',
      action: 'create',
      content: "module.exports = {\n  maxParallelWorkers: 8,\n  defaultTemperature: 0.2,\n};\n",
    },
    {
      path: 'src/utils/streamOptimizer.js',
      action: 'create',
      content: 'module.exports = {\n  optimizeStreamResponse() {},\n};\n',
    },
  ],
  prTitle: 'feat: 설정/유틸 껍데기 파일 추가',
  prBody: '## 변경 요약\n- 설정/유틸 파일만 추가',
  limitations: [],
};

// 정상 연결 제안: 새 모듈 + 진입점(server.js) require + 실행 가능한 단위 테스트
const CONNECTED_PROPOSAL = {
  summary: '품질 점수 헬퍼 모듈을 추가하고 서버 진입점과 테스트에 연결합니다.',
  designNotes: ['기존 서버 구조를 유지하고 새 모듈을 server.js에서 require 합니다.'],
  files: [
    {
      path: 'asi-server/src/pr-quality-helper.mjs',
      action: 'create',
      content: 'export function scoreQuality(items) {\n  return Array.isArray(items) ? items.length : 0;\n}\n',
    },
    {
      path: 'asi-server/server.js',
      action: 'update',
      content:
        "const { scoreQuality } = require('./src/pr-quality-helper.mjs');\nmodule.exports = { scoreQuality };\n",
    },
    {
      path: 'tests/test_pr_quality_helper.mjs',
      action: 'create',
      content:
        "import assert from 'node:assert/strict';\n" +
        "import { scoreQuality } from '../asi-server/src/pr-quality-helper.mjs';\n" +
        "assert.equal(scoreQuality([1, 2]), 2);\n" +
        "console.log('quality helper PASS');\n",
    },
  ],
  prTitle: 'feat(asi): 품질 점수 헬퍼 모듈 추가 및 테스트 연결',
  prBody: '## 변경 요약\n- pr-quality-helper.mjs 추가\n- server.js require 연결\n- 단위 테스트 추가',
  limitations: [],
};

try {
  /* ================= 2. validateCodeProposalQuality 단위 검증 ================= */

  // 2-1. PR #20 패턴 → 항상 참 버그 차단 + 가짜 모델명·숫자 파싱·고립 파일 경고
  const q20 = validateCodeProposalQuality(PR20_BUG_PROPOSAL.files);
  assert.equal(q20.ok, false);
  assert.equal(q20.blocked, true, 'always-true `=== \'true\' || true` must block the proposal');
  assert.ok(q20.blockReasons.some((r) => r.includes('항상 참') && r.includes('always-true')), 'block reason must explain the always-true bug');
  assert.ok(q20.blockReasons[0].includes('src/config/asiPerformance.js'), 'block reason must name the offending file');
  assert.ok(q20.warnings.some((w) => w.includes('모델명') && w.includes('ada-high-performance')), 'fake model name must produce a warning');
  assert.ok(q20.warnings.some((w) => w.includes('Number.isFinite') && w.includes('0 보존')), 'parseFloat(...) || 0.2 must produce a numeric fallback warning');
  assert.ok(q20.warnings.some((w) => w.includes('고립')), 'isolated-only files must produce an isolation warning');
  assert.deepEqual(q20.isolatedFiles, ['src/config/asiPerformance.js', 'src/utils/streamOptimizer.js']);
  assert.equal(q20.connectedFiles.length, 0);
  const checkOf = (q, id) => q.checks.find((c) => c.id === id);
  assert.equal(checkOf(q20, 'always_true_bug').passed, false);
  assert.equal(checkOf(q20, 'syntax_sanity').passed, true, 'PR #20 code itself is syntactically balanced');
  assert.equal(checkOf(q20, 'fake_model_name').passed, false);
  assert.equal(checkOf(q20, 'numeric_finite_parse').passed, false);
  assert.equal(checkOf(q20, 'file_connection').passed, false);
  assert.equal(checkOf(q20, 'no_hardcoded_secret').passed, true);
  assert.ok(q20.recommendedCommands.includes('node --check asi-server/server.js'), 'recommended commands must include server syntax check');

  // 큰따옴표 변형·`!== 'false' || true` 변형도 차단
  for (const variant of [
    'const on = process.env.MODE === "true" || true;\n',
    "const off = process.env.MODE !== 'false' || true;\n",
  ]) {
    const qv = validateCodeProposalQuality([{ path: 'asi-server/src/variant.mjs', content: variant, action: 'create' }]);
    assert.equal(qv.blocked, true, `always-true variant must be blocked: ${variant.trim()}`);
  }

  // 2-2. 고립 파일만(깨끗한 코드) → 차단 아님, 고립 경고
  const qIso = validateCodeProposalQuality(ISOLATED_CLEAN_PROPOSAL.files);
  assert.equal(qIso.blocked, false, 'isolated clean files must warn, not block');
  assert.equal(qIso.ok, true);
  assert.equal(qIso.warnings.length, 1);
  assert.ok(qIso.warnings[0].includes('고립된 미연결 파일만 2개'), 'isolation-only warning must report the count');
  assert.deepEqual(qIso.isolatedFiles, ['src/config/asiPerformance.js', 'src/utils/streamOptimizer.js']);
  assert.equal(checkOf(qIso, 'file_connection').passed, false);

  // 2-3. 진입점 업데이트가 있어도 새 파일을 require하지 않으면 그 파일은 미연결 경고
  const qPartial = validateCodeProposalQuality([
    { path: 'asi-server/src/orphan-helper.mjs', action: 'create', content: 'export const value = 1;\n' },
    { path: 'asi-server/server.js', action: 'update', content: 'module.exports = {};\n' },
  ]);
  assert.equal(qPartial.blocked, false);
  assert.deepEqual(qPartial.isolatedFiles, ['asi-server/src/orphan-helper.mjs']);
  assert.ok(qPartial.warnings.some((w) => w.includes('참조되지 않는 신규 파일')));
  assert.deepEqual(qPartial.connectedFiles, ['asi-server/server.js']);

  // 2-4. 정상 연결 파일 + 테스트 파일 제안 → 차단·경고 0, 전 체크 통과
  const qGood = validateCodeProposalQuality(CONNECTED_PROPOSAL.files);
  assert.equal(qGood.blocked, false);
  assert.equal(qGood.ok, true);
  assert.equal(qGood.warnings.length, 0, 'connected proposal + test must have zero warnings: ' + JSON.stringify(qGood.warnings));
  assert.equal(qGood.isolatedFiles.length, 0);
  assert.deepEqual(qGood.connectedFiles.sort(), [
    'asi-server/server.js',
    'asi-server/src/pr-quality-helper.mjs',
    'tests/test_pr_quality_helper.mjs',
  ].sort());
  assert.ok(qGood.checks.every((c) => c.passed === true), 'all quality checks must pass for connected + test proposal');
  assert.ok(qGood.recommendedCommands.includes('node tests/test_pr_quality_helper.mjs'), 'recommended commands must include the new test');
  assert.ok(qGood.recommendedCommands.includes('node --check asi-server/src/pr-quality-helper.mjs'));
  assert.ok(buildQualityReportSection(qGood).includes('자동 품질 검증 리포트'));
  assert.ok(buildQualityReportSection(qGood).includes('- [x] 항상 참(|| true) 버그 없음'));

  // 테스트만으로 연결(새 모듈 + tests/test_*.mjs import)도 통과해야 한다
  const qTestLinked = validateCodeProposalQuality([CONNECTED_PROPOSAL.files[0], CONNECTED_PROPOSAL.files[2]]);
  assert.equal(qTestLinked.warnings.length, 0, 'module imported by a new unit test counts as connected');
  assert.equal(checkOf(qTestLinked, 'file_connection').passed, true);

  // 2-5. JS 구문 최소 검증 — 깨진 코드는 차단, 정규식/템플릿/주석/문자열은 오탐 없음
  const qBroken = validateCodeProposalQuality([
    {
      path: 'asi-server/src/broken-quality.mjs',
      action: 'create',
      content: 'export function broken() {\n  const s = "unterminated;\n',
    },
    { path: 'asi-server/server.js', action: 'update', content: "require('./src/broken-quality.mjs');\n" },
  ]);
  assert.equal(qBroken.blocked, true, 'unterminated string / unbalanced brace must be blocked');
  assert.ok(qBroken.blockReasons.some((r) => r.includes('구문')));
  assert.equal(checkOf(qBroken, 'syntax_sanity').passed, false);

  const trickyJs = [
    '// don\'t break on apostrophes in comments',
    '/* block comment with " quotes and { brace */',
    "const re = /[(\\]]/g;",
    'const tpl = `hello ${name} — 닫히는 괄호 } 도 문자열 안`;',
    'export function ok(v) {',
    "  return re.test(v) ? `x-${v}` : \"y\";",
    '}',
    '',
  ].join('\n');
  const trickySyn = checkJsSyntaxSanity(trickyJs);
  assert.equal(trickySyn.ok, true, 'regex/template/comment syntax sanity must not false-positive: ' + JSON.stringify(trickySyn.issues));

  // 2-5-1. 2026-12-29 PR #26 — 빈 문자열('' · "" · ``)과 여는 직후 이스케이프 오판 수정
  // 이전: 문자열 상태 진입 시 i++로 닫는 따옴표를 건너뛰어 정상 빈 문자열을 '문자열이 닫히지 않음'으로 차단.
  const emptyStringPassCases = [
    ["const s = '';", '빈 작은따옴표 문자열'],
    ["String(prefix || '')", '|| 기본값 빈 문자열'],
    ['const a = "";', '빈 큰따옴표 문자열'],
    ['const t = ``;', '빈 템플릿 문자열'],
    ["const e = 'it\\'s ok'; const z = '';", '이스케이프 + 빈 문자열'],
    ["const esc = '\\''; const bs = '\\\\'; const dq = \"\\\"a\";", '여는 직후 이스케이프'],
    ["const multi = `line1\nline2`; const z = '';", '여러 줄 템플릿 + 빈 문자열'],
    ["const arr = [ '', \"\", `` ];", '빈 문자열 배열'],
  ];
  for (const [code, label] of emptyStringPassCases) {
    const r = checkJsSyntaxSanity(code);
    assert.equal(r.ok, true, `${label} must PASS syntax sanity: ${JSON.stringify(r.issues)} :: ${JSON.stringify(code)}`);
  }
  const trulyBrokenCases = [
    ["const bad = 'unterminated;", '문자열이 닫히지 않음'],
    ['const bad = "unterminated;', '문자열이 닫히지 않음'],
    ['const bad = `unterminated;', '템플릿 문자열이 닫히지 않음'],
    ['function f() { return { a: 1 ); }', '괄호 불일치'],
  ];
  for (const [code, expectedIssue] of trulyBrokenCases) {
    const r = checkJsSyntaxSanity(code);
    assert.equal(r.ok, false, `broken code must still FAIL syntax sanity: ${JSON.stringify(code)}`);
    assert.ok(r.issues.some((issue) => issue.includes(expectedIssue)), `issue must mention ${expectedIssue}: ${JSON.stringify(r.issues)}`);
  }
  const qEmptyString = validateCodeProposalQuality([
    {
      path: 'asi-server/src/empty-string-ok.mjs',
      action: 'create',
      content: "export function normalize(prefix) {\n  return String(prefix || '') + '';\n}\n",
    },
    { path: 'asi-server/server.js', action: 'update', content: "require('./src/empty-string-ok.mjs');\n" },
  ]);
  assert.equal(qEmptyString.blocked, false, 'empty-string literal module must not be blocked: ' + JSON.stringify(qEmptyString.blockReasons));
  assert.equal(checkOf(qEmptyString, 'syntax_sanity').passed, true);
  // 저장소 자체 진입점 파일도 오탐 없이 통과해야 한다(수정 전에는 세 파일 모두 오판으로 차단됐다).
  for (const rel of ['asi-server/server.js', 'asi-server/src/app.js', 'asi-server/src/auto-router.mjs']) {
    const r = checkJsSyntaxSanity(fs.readFileSync(path.join(ROOT, rel), 'utf8'));
    assert.equal(r.ok, true, `${rel} must pass syntax sanity: ${JSON.stringify(r.issues)}`);
  }

  // JSON 파일 구문 검증
  const qBadJson = validateCodeProposalQuality([
    { path: 'asi-server/data/bad.json', action: 'create', content: '{ "a": 1, }' },
    { path: 'asi-server/server.js', action: 'update', content: 'module.exports = require("./data/bad.json");\n' },
  ]);
  assert.equal(qBadJson.blocked, true, 'invalid JSON must be blocked');

  // 생략 표시는 경고
  const qOmit = validateCodeProposalQuality([
    { path: 'asi-server/src/omit.mjs', action: 'create', content: 'export function f() {\n  // ... 이하 생략\n}\n' },
    { path: 'asi-server/server.js', action: 'update', content: "require('./src/omit.mjs');\n" },
  ]);
  assert.equal(qOmit.blocked, false);
  assert.ok(qOmit.warnings.some((w) => w.includes('생략')));

  // 2-6. GitHub 연동 전에도 품질 게이트가 허문다 — always-true 버그는 GitHub 호출 0으로 차단
  process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;
  resetFetch(async (rec) => {
    throw new Error('quality-blocked proposal must not call fetch: ' + rec.url);
  });
  const directBlocked = await createGitHubCodingPR({
    repo: 'coarfamily-cyber/jarvis-luna',
    title: PR20_BUG_PROPOSAL.prTitle,
    body: PR20_BUG_PROPOSAL.prBody,
    files: PR20_BUG_PROPOSAL.files,
  });
  assert.equal(directBlocked.created, false);
  assert.equal(directBlocked.blocked, true, 'createGitHubCodingPR must block always-true bug files');
  assert.ok(directBlocked.reason.includes('자동 품질 게이트 차단'));
  assert.ok(directBlocked.reason.includes('항상 참'));
  assert.equal(fetchCalls.length, 0, 'quality-blocked proposal must never reach GitHub');

  // 2-7. 직접 호출 통과 시 PR 본문에 자동 품질 리포트 부착
  {
    const calls = [];
    resetFetch(async (rec) => makeGitHubHandler({ calls, prNumber: 120 })(rec));
    const directOk = await createGitHubCodingPR({
      repo: 'coarfamily-cyber/jarvis-luna',
      title: CONNECTED_PROPOSAL.prTitle,
      body: CONNECTED_PROPOSAL.prBody,
      files: CONNECTED_PROPOSAL.files,
    });
    assert.equal(directOk.created, true);
    assert.equal(directOk.blocked, undefined);
    assert.equal(directOk.qualityWarnings.length, 0);
    const pullCall = calls.find((c) => c.method === 'POST' && c.url.endsWith('/pulls'));
    const pullBody = JSON.parse(pullCall.body).body;
    assert.ok(pullBody.includes('## 🛡️ 자동 품질 검증 리포트 (JARVIS LUNA v2.9.6)'), 'PR body must carry the quality report section');
    assert.ok(pullBody.includes('- [x] 항상 참(|| true) 버그 없음'));
    assert.ok(pullBody.includes('- [x] 진입점(server.js/app.js) 또는 tests/ 연결 확인'));
    assert.ok(pullBody.includes('### ⚠️ 품질 경고\n- 없음'));
    assert.ok(pullBody.includes('### 권장 테스트 명령어'));
    assert.ok(pullBody.includes('- `node tests/test_pr_quality_helper.mjs`'));
    assert.ok(pullBody.includes('JARVIS LUNA v2.9.6 자동 코드 제안'));

    // 고립 파일만 있는 제안은 경고 리포트가 붙은 채로 PR이 생성된다
    const isoCalls = [];
    resetFetch(async (rec) => makeGitHubHandler({ calls: isoCalls, prNumber: 121 })(rec));
    const directIso = await createGitHubCodingPR({
      repo: 'coarfamily-cyber/jarvis-luna',
      title: ISOLATED_CLEAN_PROPOSAL.prTitle,
      body: ISOLATED_CLEAN_PROPOSAL.prBody,
      files: ISOLATED_CLEAN_PROPOSAL.files,
    });
    assert.equal(directIso.created, true, 'isolated-only clean files warn but still create PR');
    assert.ok(directIso.qualityWarnings.some((w) => w.includes('고립')));
    const isoPull = JSON.parse(isoCalls.find((c) => c.method === 'POST' && c.url.endsWith('/pulls')).body).body;
    assert.ok(isoPull.includes('### ⚠️ 품질 경고'));
    assert.ok(isoPull.includes('고립된 미연결 파일만'));
    assert.ok(isoPull.includes('- [ ] 진입점(server.js/app.js) 또는 tests/ 연결 확인'));
  }

  /* ================= 3. POST /api/asi/code-pr 품질 게이트 ================= */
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

  // 3-1. PR #20 재현 — createPr:true → 200 안전 응답, prBlocked, GitHub 호출 0
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) throw new Error('blocked quality proposal must never reach GitHub');
    return geminiProposalHandler(PR20_BUG_PROPOSAL)(rec);
  });
  const gateRes = await request('POST', '/api/asi/code-pr', {
    token: VALID_TOKEN,
    body: { prompt: 'ASI 고성능 추론 설정 모듈 구현해줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
  });
  assert.equal(gateRes.status, 200, 'quality-blocked proposal must still return 200 safely');
  assert.equal(gateRes.json.ok, true);
  assert.equal(gateRes.json.prCreated, false);
  assert.equal(gateRes.json.prBlocked, true, 'always-true bug must block PR creation');
  assert.ok(gateRes.json.prBlockReason.includes('자동 품질 게이트 차단'), 'prBlockReason must mention the quality gate');
  assert.ok(gateRes.json.prBlockReason.includes('항상 참'));
  assert.equal(gateRes.json.pr, null);
  assert.ok(gateRes.json.quality && gateRes.json.quality.blocked === true, 'response must include quality detail');
  assert.equal(checkOf(gateRes.json.quality, 'always_true_bug').passed, false);
  assert.ok(Array.isArray(gateRes.json.qualityWarnings) && gateRes.json.qualityWarnings.length >= 3);
  assert.ok(gateRes.json.qualityWarnings.some((w) => w.includes('ada-high-performance')));
  assert.ok(gateRes.json.qualityWarnings.some((w) => w.includes('고립')));
  assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false, 'blocked quality proposal must never call GitHub');
  assertNoSecretInText(DUMMY_GITHUB_TOKEN, gateRes.raw, 'quality-blocked response');
  assertNoSecretInText(DUMMY_GEMINI_KEY, gateRes.raw, 'quality-blocked response');

  // 3-2. createPr:false 미리보기 — GitHub 호출 0, quality.blocked는 표시되지만 preview는 prBlocked 아님
  resetFetch(geminiProposalHandler(PR20_BUG_PROPOSAL));
  const previewRes = await request('POST', '/api/asi/code-pr', {
    token: VALID_TOKEN,
    body: { prompt: 'ASI 설정 모듈 구현해줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: false },
  });
  assert.equal(previewRes.status, 200);
  assert.equal(previewRes.json.prCreated, false);
  assert.equal(previewRes.json.prBlocked, false, 'preview only must not claim PR was blocked after GitHub step');
  assert.equal(previewRes.json.quality.blocked, true, 'preview must still surface the quality block');
  assert.equal(previewRes.json.prBlockReason, 'createPr=false — 미리보기만 반환(GitHub 호출 없음)');
  assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);

  // 3-3. 고립 파일만(깨끗한 코드) → 경고 품질 리포트와 함께 PR 생성 (차단 아님)
  {
    const calls = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) return makeGitHubHandler({ calls, prNumber: 131 })(rec);
      return geminiProposalHandler(ISOLATED_CLEAN_PROPOSAL)(rec);
    });
    const isoRes = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: 'ASI 설정 유틸 파일 만들어줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(isoRes.status, 200);
    assert.equal(isoRes.json.prCreated, true, 'isolated-only clean files must still create PR with a warning');
    assert.equal(isoRes.json.prBlocked, false);
    assert.equal(isoRes.json.pr.number, 131);
    assert.ok(isoRes.json.qualityWarnings.some((w) => w.includes('고립된 미연결 파일만')));
    const pullBody = JSON.parse(calls.find((c) => c.method === 'POST' && c.url.endsWith('/pulls')).body).body;
    assert.ok(pullBody.includes('고립된 미연결 파일만'));
    assert.ok(pullBody.includes('품질 게이트 판정: 통과(passed)'));
    assert.ok(pullBody.includes('- [ ] 진입점(server.js/app.js) 또는 tests/ 연결 확인'));
  }

  // 3-4. 정상 연결 파일 + 테스트 파일 → 경고 0, 체크리스트 전부 통과 리포트
  {
    const calls = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) return makeGitHubHandler({ calls, prNumber: 132 })(rec);
      return geminiProposalHandler(CONNECTED_PROPOSAL)(rec);
    });
    const okRes = await request('POST', '/api/asi/code-pr', {
      token: VALID_TOKEN,
      body: { prompt: '품질 점수 헬퍼 모듈 만들어서 저장해줘', targetRepo: 'coarfamily-cyber/jarvis-luna', createPr: true },
    });
    assert.equal(okRes.status, 200);
    assert.equal(okRes.json.prCreated, true);
    assert.equal(okRes.json.prBlocked, false);
    assert.equal(okRes.json.pr.number, 132);
    assert.equal(okRes.json.qualityWarnings.length, 0, 'connected + test proposal must have zero quality warnings');
    assert.ok(okRes.json.quality.checks.every((c) => c.passed === true));
    const pullBody = JSON.parse(calls.find((c) => c.method === 'POST' && c.url.endsWith('/pulls')).body).body;
    assert.ok(pullBody.includes('## 🛡️ 자동 품질 검증 리포트 (JARVIS LUNA v2.9.6)'));
    assert.equal(/- \[ \]/.test(pullBody), false, 'all quality checks must be ticked [x] for a clean proposal');
    assert.ok(pullBody.includes('### ⚠️ 품질 경고\n- 없음'));
    assert.ok(pullBody.includes('- `node tests/test_pr_quality_helper.mjs`'));
    assert.ok(pullBody.includes('### 품질 게이트 판정: 통과(passed)'));
    // 실제 Gemini 코드 제안 요청의 systemInstruction에도 레포 구조 맵·안티버그 체크리스트가 주입된다
    const gemCall = fetchCalls.find((c) => c.url.startsWith('https://generativelanguage.googleapis.com/'));
    assert.ok(gemCall, 'Gemini code proposal must be called');
    const sysPrompt = JSON.parse(gemCall.body).systemInstruction.parts[0].text;
    assert.ok(sysPrompt.includes('[레포 구조 맵 — 반드시 참고]'), 'sent prompt must include the repo structure map');
    assert.ok(sysPrompt.includes('asi-server/src/auto-router.mjs'), 'sent prompt must name the intent router');
    assert.ok(sysPrompt.includes('고립된 껍데기 파일 금지'), 'sent prompt must forbid isolated shell files');
    assert.ok(sysPrompt.includes('[안티버그 체크리스트 — 위반 금지]'), 'sent prompt must include the anti-bug checklist');
    assert.ok(sysPrompt.includes('Number.isFinite'), 'sent prompt must require Number.isFinite numeric parsing');
    assert.ok(sysPrompt.includes('ada-high-performance'), 'sent prompt must forbid fake model names');
    assert.ok(sysPrompt.includes('JSON 스키마'), 'existing JSON schema contract must remain in the prompt');
    assertNoSecretInText(DUMMY_GITHUB_TOKEN, okRes.raw, 'connected quality response');
    assertNoSecretInText(DUMMY_GEMINI_KEY, okRes.raw, 'connected quality response');
  }

  /* ================= 4. /api/asi/orchestrate 자동 PR 경로 ================= */
  // 4-1. 자동 PR 경로에서 always-true 버그 → GitHub 호출 0·prBlocked·사유 표시
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) throw new Error('orchestrate quality-blocked proposal must never reach GitHub');
    return geminiProposalHandler(PR20_BUG_PROPOSAL)(rec);
  });
  const orchBlocked = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: 'jarvis-luna에 ASI 고성능 설정 모듈 만들어서 저장해줘', traceId: 'JL-20261228-QG0001' },
  });
  assert.equal(orchBlocked.status, 200);
  assert.equal(orchBlocked.json.llmMode, 'gemini-code-pr');
  assert.equal(orchBlocked.json.prUrl, null);
  assert.equal(orchBlocked.json.prBranch, null);
  assert.equal(orchBlocked.json.codeSaveAvailable, false, 'quality-blocked PR must not offer a retry button for the same bad code');
  assert.ok(orchBlocked.json.codePr, 'orchestrate must report codePr meta');
  assert.equal(orchBlocked.json.codePr.prCreated, false);
  assert.equal(orchBlocked.json.codePr.prBlocked, true);
  assert.ok(orchBlocked.json.codePr.prBlockReason.includes('자동 품질 게이트 차단'));
  assert.ok(Array.isArray(orchBlocked.json.codePr.qualityWarnings) && orchBlocked.json.codePr.qualityWarnings.length >= 3);
  assert.ok(orchBlocked.json.finalAnswer.includes('PR 생성 차단'));
  assert.ok(orchBlocked.json.finalAnswer.includes('항상 참'));
  assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);

  // 4-2. 자동 PR 경로에서 정상 연결 제안 → PR 생성 + qualityWarnings [] 메타
  {
    const calls = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) return makeGitHubHandler({ calls, prNumber: 140 })(rec);
      return geminiProposalHandler(CONNECTED_PROPOSAL)(rec);
    });
    const orchOk = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: 'jarvis-luna에 품질 점수 헬퍼 모듈 만들어서 저장해줘', traceId: 'JL-20261228-QG0002' },
    });
    assert.equal(orchOk.status, 200);
    assert.equal(orchOk.json.llmMode, 'gemini-code-pr');
    assert.equal(orchOk.json.codePr.prCreated, true);
    assert.equal(orchOk.json.codePr.prNumber, 140);
    assert.deepEqual(orchOk.json.codePr.qualityWarnings, []);
    assert.ok(orchOk.json.prUrl.includes('/pull/140'));
    assert.equal(orchOk.json.codeSaveAvailable, false);
    const pullBody = JSON.parse(calls.find((c) => c.method === 'POST' && c.url.endsWith('/pulls')).body).body;
    assert.ok(pullBody.includes('자동 품질 검증 리포트'));
    assert.ok(orchOk.json.finalAnswer.includes('자동 품질 게이트: 통과 (7/7 체크)'), 'finalAnswer must show the quality gate summary');
    assert.equal(orchOk.json.finalAnswer.includes('5) 자동 품질 경고'), false, 'no warning section when there are no warnings');
  }

  // 4-3. 자동 PR 경로에서 고립 파일만(깨끗한 코드) → PR 생성 + qualityWarnings 메타 + finalAnswer 경고 섹션
  {
    const calls = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) return makeGitHubHandler({ calls, prNumber: 141 })(rec);
      return geminiProposalHandler(ISOLATED_CLEAN_PROPOSAL)(rec);
    });
    const orchIso = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: 'jarvis-luna에 ASI 설정 유틸 모듈 만들어서 저장해줘', traceId: 'JL-20261228-QG0003' },
    });
    assert.equal(orchIso.status, 200);
    assert.equal(orchIso.json.llmMode, 'gemini-code-pr');
    assert.equal(orchIso.json.codePr.prCreated, true);
    assert.equal(orchIso.json.codePr.prNumber, 141);
    assert.ok(orchIso.json.codePr.qualityWarnings.some((w) => w.includes('고립된 미연결 파일만')));
    assert.ok(orchIso.json.finalAnswer.includes('5) 자동 품질 경고'), 'finalAnswer must surface quality warnings');
    assert.ok(orchIso.json.finalAnswer.includes('고립된 미연결 파일만'));
  }

  /* ================= 5. /api/health ================= */
  resetFetch(async () => {
    throw new Error('health must not call fetch');
  });
  const health = await request('GET', '/api/health');
  assert.equal(health.status, 200);
  assert.equal(health.json.version, '2.9.6', 'health version must be 2.9.6');
  assert.equal(health.json.githubPrReady, true);
  assert.ok(health.json.capabilities.includes('pr-quality-gate'), 'health must advertise pr-quality-gate');
  assert.ok(health.json.capabilities.includes('video-to-code-proposal'));
  assert.ok(health.json.capabilities.includes('github-auto-pr'));
  assertNoSecretInText(DUMMY_GITHUB_TOKEN, health.raw, '/api/health response');
  assertNoSecretInText(DUMMY_GEMINI_KEY, health.raw, '/api/health response');

  /* ================= 6. app.js buildPrCardEl VM 실행 — 링크 가독성 스타일 ================= */
  {
    function makeNode(tag) {
      return {
        tagName: String(tag || 'div').toUpperCase(),
        className: '',
        textContent: '',
        href: '',
        target: '',
        rel: '',
        type: '',
        disabled: false,
        style: {},
        children: [],
        childNodes: [],
        appendChild(c) {
          this.children.push(c);
          this.childNodes.push(c);
          return c;
        },
        replaceChildren() {
          this.children = [];
          this.childNodes = [];
        },
        addEventListener() {},
      };
    }
    const sandbox = {
      console,
      el: (tag, cls, text) => {
        const n = makeNode(tag);
        if (cls) n.className = cls;
        if (text !== undefined) n.textContent = text;
        return n;
      },
      document: { createElement: (tag) => makeNode(tag) },
      toast: () => {},
      ensureSignedIn: async () => null,
      fetch: async () => {
        throw new Error('unexpected fetch in PR card render');
      },
    };
    vm.createContext(sandbox);
    vm.runInContext(prCardSrc + '\n;globalThis.__buildPrCardEl = buildPrCardEl;', sandbox);
    assert.equal(typeof sandbox.__buildPrCardEl, 'function');

    const card = sandbox.__buildPrCardEl({
      prUrl: 'https://github.com/coarfamily-cyber/jarvis-luna/pull/20',
      branch: 'ai/video-code-20261228-125552-a901fa',
      files: ['src/config/asiPerformance.js', 'src/utils/streamOptimizer.js'],
      codeSaveAvailable: false,
      prBlocked: false,
      reason: '',
      targetRepo: 'coarfamily-cyber/jarvis-luna',
    });
    const link = card.children.find((c) => c.tagName === 'A');
    assert.ok(link, 'PR card must render an anchor for the PR url');
    assert.equal(link.href, 'https://github.com/coarfamily-cyber/jarvis-luna/pull/20');
    assert.equal(link.style.color, '#7dd3fc', 'PR link must be bright sky-blue (#7dd3fc) on the dark card');
    assert.equal(link.style.textDecoration, 'underline', 'PR link must be underlined');
    assert.equal(link.style.fontWeight, '600', 'PR link must be semibold');
    assert.equal(link.style.wordBreak, 'break-all');
    assert.equal(link.target, '_blank');
    assert.equal(link.rel, 'noopener noreferrer');

    // 원클릭 저장 버튼 카드도 정상 렌더(회귀 방지)
    const saveCard = sandbox.__buildPrCardEl({
      prUrl: '',
      branch: '',
      files: [],
      codeSaveAvailable: true,
      prBlocked: false,
      reason: '',
      targetRepo: 'coarfamily-cyber/jarvis-luna',
    });
    const btn = saveCard.children.find((c) => c.tagName === 'BUTTON');
    assert.ok(btn && btn.textContent === 'GitHub PR로 저장', 'one-click save button must still render');
  }

  console.log(
    'ASI PR quality gate & link UI verification PASS: prompt repo map/anti-bug checklist · validateCodeProposalQuality (always-true blocked, fake model/numeric/isolated warnings, connected+test clean, syntax sanity no false-positive) · createGitHubCodingPR gate (0 fetch on block, PR body report) · code-pr HTTP (PR#20 repro blocked, isolated warning PR, connected clean PR, preview) · orchestrate qualityWarnings · health 2.9.6 pr-quality-gate · app.js VM link #7dd3fc underline 600'
  );
} finally {
  for (const [k, v] of Object.entries(savedEnv)) {
    if (v !== undefined) process.env[k] = v;
    else delete process.env[k];
  }
  await new Promise((resolve) => server.close(resolve));
}
process.exit(0);
