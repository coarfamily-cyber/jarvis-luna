#!/usr/bin/env node
/**
 * JARVIS LUNA · 코드 생성 요청 → GitHub 자동 PR 저장 연결 회귀 테스트 (ASI v2.9.6)
 *
 * 검증 범위:
 *  1) 정적 계약 — version 2.9.6 · detectCodeIntent/isQuestionOrExplainRequest · app.js PR 카드([GitHub PR로 저장] → /api/asi/code-pr)
 *  2) githubPrReady:true 시스템 프롬프트 — "집 PC에 직접 복사해 저장하세요" 안내 금지 + 새 브랜치 PR 자동 저장 안내 포함
 *  3) 질문형("~가능한가?", "~어때?", "?") → 자동 PR 미생성(설명만 · GitHub 호출 0) + codeSaveAvailable:true
 *  4) 실행·생성·저장 지시(유튜브 없이) → mock GitHub 새 브랜치(ai/code-*) → 파일 커밋 → PR 자동 생성 + 응답 prUrl/prBranch/prFiles/본문에 PR 링크·브랜치·저장 파일 표시
 *  5) githubPrReady:false → 자동 PR 미생성(안전 차단 · GitHub 호출 0) + 기존 집 PC 릴레이/GitHub 토큰 안내 유지
 *  6) 시크릿 포함 코드 제안 → PR 커밋 거부(prBlocked:true, GitHub 호출 0, 시크릿 값 비노출)
 *  7) 경로 이탈(.github/workflows) · 빈 제안 → PR 커밋 거부(GitHub 호출 0)
 *  8) app.js VM 추출 실행 — orchestrate 응답의 prUrl/prBranch/prFiles/codeSaveAvailable 이 reply.prCard 로 전달되는지 확인
 *
 * 실행: node tests/test_asi_auto_save_pr.mjs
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
const staticIndex = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const staticChat = fs.readFileSync(path.join(ROOT, 'jarvis-asi-chat.html'), 'utf8');

// 테스트 전용 합성 키(실제 키 아님) — 실제 환경변수 값은 절대 출력하지 않는다.
const DUMMY_GEMINI_KEY = 'test-dummy-gemini-autosave-key-0123456789abcdef';
const DUMMY_GITHUB_TOKEN = ['ghp', 'DummyGitHubTokenAutoSave', '0123456789abcdefghij'].join('_');
const DUMMY_LEAK_SECRET = ['sk', 'testAutoSaveLeakPattern', '0123456789abcdefghij'].join('-');

/* ================= 0. 정적 계약 확인 ================= */
assert.ok(serverSrc.includes('function detectCodeIntent(text)'), 'server.js must define detectCodeIntent');
assert.ok(serverSrc.includes('function isQuestionOrExplainRequest(text)'), 'server.js must define isQuestionOrExplainRequest');
assert.ok(serverSrc.includes("version: '2.9.6'"), 'health version must be 2.9.6');
assert.ok(serverSrc.includes('집 PC에 직접 복사해 저장하세요'), 'system prompt must contain the no-home-PC-save guidance');
assert.ok(hubApp.includes('GitHub PR로 저장'), 'app.js must render the one-click GitHub PR save button');
assert.ok(hubApp.includes("'/api/asi/code-pr'"), 'app.js must call POST /api/asi/code-pr');
assert.ok(hubApp.includes('prCardsByTrace'), 'app.js must keep PR card metadata per trace');
assert.ok(hubApp.includes('buildPrCardEl'), 'app.js must define buildPrCardEl');
assert.equal(/\.innerHTML\s*=/.test(hubApp), false, 'asi-server/src/app.js must never assign raw innerHTML');
assert.equal(staticIndex, staticChat, 'index.html and jarvis-asi-chat.html must stay byte-identical');

/* ================= 1. 테스트 환경 준비 ================= */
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
    if (idToken === 'auto-save-test-valid-token') {
      return { uid: 'test-uid-auto-save', email: 'test@example.com', name: '테스트 사용자' };
    }
    return originalVerify(idToken);
  };
  return realAuth;
};

const serverMod = requireFromServer('./server.js');
const { detectCodeIntent, isQuestionOrExplainRequest } = serverMod;
assert.equal(typeof detectCodeIntent, 'function', 'detectCodeIntent must be exported for tests');
assert.equal(typeof isQuestionOrExplainRequest, 'function', 'isQuestionOrExplainRequest must be exported for tests');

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
function assertNoSecretInText(needle, text, label) {
  if (needle && String(needle).length >= 8) {
    assert.equal(String(text).includes(needle), false, `${label} must never contain the configured secret`);
  }
}

const VALID_TOKEN = 'auto-save-test-valid-token';

function makeGitHubHandler({ calls, prNumber = 88, existing = { 'asi-server/server.js': 'old-sha-server' } }) {
  return async (rec) => {
    const u = new URL(rec.url);
    if (u.hostname !== 'api.github.com') throw new Error('unexpected GitHub mock host: ' + rec.url);
    calls.push(rec);
    const p = u.pathname;
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna') {
      return jsonResponse({ default_branch: 'main', full_name: 'coarfamily-cyber/jarvis-luna' }, 200);
    }
    if (rec.method === 'GET' && p === '/repos/coarfamily-cyber/jarvis-luna/git/ref/heads/main') {
      return jsonResponse({ ref: 'refs/heads/main', object: { sha: 'base-sha-auto' } }, 200);
    }
    if (rec.method === 'POST' && p === '/repos/coarfamily-cyber/jarvis-luna/git/refs') {
      const body = JSON.parse(rec.body);
      assert.equal(/^refs\/heads\/(?:main|master)$/i.test(body.ref), false, 'must never create main/master ref');
      return jsonResponse({ ref: body.ref, object: { sha: body.sha } }, 201);
    }
    const contentsMatch = p.match(/^\/repos\/coarfamily-cyber\/jarvis-luna\/contents\/(.+)$/);
    if (contentsMatch) {
      const filePath = decodeURIComponent(contentsMatch[1]);
      if (rec.method === 'GET') {
        const ref = u.searchParams.get('ref');
        if (!ref || ref === 'main') throw new Error('contents lookup must target the base SHA or new branch, got ref=' + ref);
        if (existing[filePath]) {
          // 기존 파일은 overwrite guard(2000 bytes 이상만 대상)에 걸리지 않는 작은 파일로 응답한다.
          const existingContent = '// existing jarvis-luna file placeholder\n'.repeat(10);
          return jsonResponse(
            {
              path: filePath,
              sha: existing[filePath],
              size: Buffer.byteLength(existingContent, 'utf8'),
              encoding: 'base64',
              content: Buffer.from(existingContent, 'utf8').toString('base64'),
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
    if (rec.method === 'POST' && p === '/repos/coarfamily-cyber/jarvis-luna/pulls') {
      const body = JSON.parse(rec.body);
      assert.notEqual(body.head, 'main');
      assert.notEqual(body.base, body.head);
      return jsonResponse(
        { number: prNumber, html_url: `https://github.com/coarfamily-cyber/jarvis-luna/pull/${prNumber}` },
        201
      );
    }
    throw new Error('unexpected GitHub mock request: ' + rec.method + ' ' + rec.url);
  };
}

const GOOD_PROPOSAL = {
  summary: 'AGI 최신 동향 리서치 에이전트 모듈을 새 파일로 추가합니다.',
  designNotes: ['기존 서버 구조를 유지하고 새 모듈을 추가합니다.'],
  files: [
    {
      path: 'asi-server/src/research-agent.mjs',
      content: 'export function createResearchAgent() {\n  return { name: "JarvisResearchAgent" };\n}\n',
      action: 'create',
    },
    {
      path: 'asi-server/server.js',
      content: '// auto-save-pr test update\nmodule.exports = { updated: true };\n',
      action: 'update',
    },
  ],
  prTitle: 'feat(asi): 리서치 에이전트 모듈 추가',
  prBody: '## 변경 요약\n- JarvisResearchAgent 모듈 추가\n\n## 테스트 포인트\n- createResearchAgent() 반환값 확인',
  limitations: ['실제 AGI 동향 수집 소스는 아직 연결하지 않았습니다.'],
};

function geminiJsonHandler(proposalObj) {
  return async (rec) => {
    if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
      const text = typeof proposalObj === 'string' ? proposalObj : JSON.stringify(proposalObj);
      return geminiTextResponse(text);
    }
    throw new Error('unexpected fetch host: ' + rec.url);
  };
}

try {
  /* ================= 2. 의도 판별 유닛 검증 ================= */
  assert.equal(detectCodeIntent('jarvis-luna에 JarvisResearchAgent 리서치 에이전트 모듈 만들어서 저장해줘'), true);
  assert.equal(detectCodeIntent('리서치 에이전트 코드 만들어줘'), true);
  assert.equal(detectCodeIntent('이 기능 업그레이드해줘'), true);
  assert.equal(detectCodeIntent('새 모듈 파일 추가해줘'), true);
  assert.equal(detectCodeIntent('오늘 할 일 우선순위 정리해줘'), false, 'non-code chat must not be code intent');
  assert.equal(detectCodeIntent('안녕 반가워'), false);
  assert.equal(detectCodeIntent('개인 기억과 프로젝트 현황을 정리해줘'), false);

  assert.equal(isQuestionOrExplainRequest('리서치 에이전트 모듈 추가 가능한가?'), true);
  assert.equal(isQuestionOrExplainRequest('리서치 에이전트 코드 뭐야?'), true);
  assert.equal(isQuestionOrExplainRequest('리서치 에이전트 코드 이렇게 만들어 어때?'), true);
  assert.equal(isQuestionOrExplainRequest('이 영상 코드 예제로 구현 방법 알려줘'), true);
  assert.equal(isQuestionOrExplainRequest('리서치 에이전트 모듈 만들어서 저장해줘'), false);
  assert.equal(isQuestionOrExplainRequest('이 기능 업그레이드해줘'), false);

  /* ================= 3. githubPrReady:true — 질문형은 설명만(PR 0) + 시스템 프롬프트 지침 ================= */
  process.env.GEMINI_API_KEY = DUMMY_GEMINI_KEY;
  process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;
  const noGhCalls = [];
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) {
      noGhCalls.push(rec);
      throw new Error('question-type request must never reach GitHub');
    }
    if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) {
      return geminiTextResponse('네, 가능합니다. 리서치 에이전트 모듈은 새 파일로 추가하면 됩니다. 아래 화면의 [GitHub PR로 저장] 버튼으로 바로 PR을 만들 수 있습니다.');
    }
    throw new Error('unexpected fetch host: ' + rec.url);
  });
  const qRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: 'jarvis-luna에 리서치 에이전트 모듈 추가 가능한가?', traceId: 'JL-20261228-QA0001' },
  });
  assert.equal(qRes.status, 200, 'question-type coding request must return 200');
  assert.equal(qRes.json.llmMode, 'gemini', 'question-type must use free chat, not code proposal');
  assert.equal(qRes.json.codingIntent, true, 'question-type coding prompt still has codingIntent');
  assert.equal(qRes.json.prRequested, false);
  assert.equal(qRes.json.codePr, null, 'question-type must not run PR flow');
  assert.equal(qRes.json.prUrl, null, 'question-type must not return a PR url');
  assert.equal(qRes.json.prBranch, null);
  assert.equal(qRes.json.codeSaveAvailable, true, 'question-type coding answer must offer one-click PR save');
  assert.equal(noGhCalls.length, 0, 'question-type must never call GitHub');
  assert.equal(fetchCalls.length, 1, 'only one Gemini free-chat call expected');
  const qGemBody = JSON.parse(fetchCalls[0].body);
  assert.equal(qGemBody.generationConfig.responseMimeType, undefined, 'question-type must use free chat, not JSON mode');
  const qSys = qGemBody.systemInstruction.parts[0].text;
  assert.ok(qSys.includes('집 PC에 직접 복사해 저장하세요'), 'prompt must explicitly forbid the home-PC save wording');
  assert.ok(qSys.includes('안내하지 마세요'), 'prompt must forbid telling the user to save on the home PC');
  assert.ok(qSys.includes('coarfamily-cyber/jarvis-luna'), 'prompt must state the connected GitHub repo');
  assert.ok(qSys.includes('새 브랜치 PR'), 'prompt must state new-branch PR only');
  assert.ok(qSys.includes('자동 PR이 생성'), 'prompt must explain auto PR creation on explicit requests');
  assert.ok(qSys.includes('[코딩 산출물 출력 형식 — 필수]'), 'codingIntent still requests copyable code blocks');
  assertNoSecretInText(DUMMY_GITHUB_TOKEN, qRes.raw, 'question-type response');
  assertNoSecretInText(DUMMY_GEMINI_KEY, qRes.raw, 'question-type response');

  // 질문형 변형("~어때?") — PR 미생성 확인
  for (const qPrompt of ['리서치 에이전트 코드 이렇게 만들어 어때?', 'jarvis-luna 리서치 에이전트 모듈 추가할 수 있어?']) {
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) throw new Error('question-type variant must not reach GitHub');
      return geminiTextResponse('설명형 답변입니다. 코드는 위와 같이 구성하면 됩니다.');
    });
    const qv = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: qPrompt, traceId: 'JL-20261228-QA0002' },
    });
    assert.equal(qv.status, 200);
    assert.equal(qv.json.prUrl, null, `question variant must not create a PR: ${qPrompt}`);
    assert.equal(qv.json.codePr, null);
    assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);
  }

  // 다른 프로젝트(POSCO-M 등) 범위 언급은 jarvis-luna 자동 PR을 열지 않는다
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) throw new Error('other-project prompt must not reach GitHub');
    return geminiTextResponse('POSCO-M 대시보드 관련 설명형 답변입니다.');
  });
  const otherScope = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: 'POSCO-M 지수 대시보드 기능 수정해줘', traceId: 'JL-20261228-OTHR01' },
  });
  assert.equal(otherScope.status, 200);
  assert.equal(otherScope.json.prUrl, null, 'POSCO-M scope prompt must not auto-create a jarvis-luna PR');
  assert.equal(otherScope.json.codePr, null);
  assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);

  /* ================= 4. 실행·생성·저장 지시(유튜브 없이) → 자동 GitHub PR 생성 ================= */
  const ghCalls = [];
  const ghHandler = makeGitHubHandler({ calls: ghCalls, prNumber: 88 });
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) return ghHandler(rec);
    if (rec.url.startsWith('https://generativelanguage.googleapis.com/')) return geminiTextResponse(JSON.stringify(GOOD_PROPOSAL));
    throw new Error('unexpected fetch host: ' + rec.url);
  });
  const autoRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: {
      prompt: 'jarvis-luna에 JarvisResearchAgent 리서치 에이전트 모듈 만들어서 저장해줘',
      traceId: 'JL-20261228-AUTO01',
    },
  });
  assert.equal(autoRes.status, 200, 'auto-save code request must return 200');
  assert.equal(autoRes.json.llmMode, 'gemini-code-pr');
  assert.equal(autoRes.json.codingIntent, true);
  assert.equal(autoRes.json.prRequested, false, 'execution instruction without explicit PR wording still auto-saves');
  assert.equal(autoRes.json.codePr.prCreated, true, 'auto PR must be created with mock GitHub API');
  assert.equal(autoRes.json.codePr.prNumber, 88);
  assert.equal(autoRes.json.codePr.prUrl, 'https://github.com/coarfamily-cyber/jarvis-luna/pull/88');
  assert.equal(autoRes.json.codePr.autoSaved, true, 'codePr meta must flag auto-saved turn');
  assert.equal(autoRes.json.codePr.repo, 'coarfamily-cyber/jarvis-luna');
  assert.equal(autoRes.json.prUrl, 'https://github.com/coarfamily-cyber/jarvis-luna/pull/88', 'top-level prUrl must be returned');
  const autoBranch = autoRes.json.prBranch;
  assert.match(autoBranch, /^ai\/code-\d{8}-\d{6}-[0-9a-f]{6}$/, 'non-video auto PR branch must use ai/code prefix');
  assert.notEqual(autoBranch, 'main');
  assert.deepEqual(autoRes.json.prFiles, ['asi-server/src/research-agent.mjs', 'asi-server/server.js']);
  assert.equal(autoRes.json.codeSaveAvailable, false, 'no save button needed when PR already exists');
  assert.equal(autoRes.json.codePr.prBlocked, false);

  // 본문에 실제 PR 링크·브랜치·저장된 파일 목록 표시
  assert.ok(autoRes.json.finalAnswer.includes('PR 생성 완료'), 'finalAnswer must state PR creation');
  assert.ok(autoRes.json.finalAnswer.includes('https://github.com/coarfamily-cyber/jarvis-luna/pull/88'), 'finalAnswer must include PR link');
  assert.ok(autoRes.json.finalAnswer.includes(`브랜치 ${autoBranch}`), 'finalAnswer must include branch name');
  assert.ok(autoRes.json.finalAnswer.includes('asi-server/src/research-agent.mjs'), 'finalAnswer must list saved file 1');
  assert.ok(autoRes.json.finalAnswer.includes('asi-server/server.js'), 'finalAnswer must list saved file 2');
  assert.ok(autoRes.json.finalAnswer.includes('기본 브랜치(main)에는 직접 커밋하지 않았'), 'finalAnswer must note no direct main push');

  // GitHub 호출 순서·대상 검증 (새 브랜치에만 커밋, PR 1개)
  const ghKinds = ghCalls.map((c) => `${c.method} ${new URL(c.url).pathname}`);
  assert.ok(ghKinds.includes('POST /repos/coarfamily-cyber/jarvis-luna/git/refs'));
  assert.ok(ghKinds.includes('PUT /repos/coarfamily-cyber/jarvis-luna/contents/asi-server/src/research-agent.mjs'));
  assert.ok(ghKinds.includes('PUT /repos/coarfamily-cyber/jarvis-luna/contents/asi-server/server.js'));
  const pullsCalls = ghCalls.filter((c) => c.method === 'POST' && c.url.endsWith('/pulls'));
  assert.equal(pullsCalls.length, 1, 'at most one PR per turn');
  for (const c of ghCalls) {
    assert.equal(c.headers.Authorization, `Bearer ${DUMMY_GITHUB_TOKEN}`);
    assert.equal(c.headers['X-GitHub-Api-Version'], '2022-11-28');
  }
  const refCreate = ghCalls.find((c) => c.method === 'POST' && c.url.endsWith('/git/refs'));
  assert.equal(JSON.parse(refCreate.body).ref, `refs/heads/${autoBranch}`);
  for (const put of ghCalls.filter((c) => c.method === 'PUT')) {
    assert.equal(JSON.parse(put.body).branch, autoBranch, 'every commit must target the new branch only');
  }
  const pullBody = JSON.parse(pullsCalls[0].body);
  assert.equal(pullBody.head, autoBranch);
  assert.equal(pullBody.base, 'main');
  assert.equal(pullBody.title, GOOD_PROPOSAL.prTitle);

  // Gemini 코드 제안 호출은 구조화 JSON 모드 1회
  const autoGeminiCalls = fetchCalls.filter((c) => c.url.startsWith('https://generativelanguage.googleapis.com/'));
  assert.equal(autoGeminiCalls.length, 1, 'auto PR flow must call Gemini code proposal once');
  const autoGemBody = JSON.parse(autoGeminiCalls[0].body);
  assert.equal(autoGemBody.generationConfig.responseMimeType, 'application/json');
  assert.ok(autoGemBody.systemInstruction.parts[0].text.includes('JSON 스키마'));
  assertNoSecretInText(DUMMY_GITHUB_TOKEN, autoRes.raw, 'auto PR response');
  assertNoSecretInText(DUMMY_GEMINI_KEY, autoRes.raw, 'auto PR response');
  assertNoSecretInText(DUMMY_GITHUB_TOKEN, pullsCalls[0].body, 'auto PR payload');
  assertNoSecretInText(DUMMY_GEMINI_KEY, pullsCalls[0].body, 'auto PR payload');

  /* ================= 4-1. GitHub PR 생성 실패(HTTP 500) → 친절한 사유 표시 + 재시도 버튼 유지 ================= */
  {
    const failGhCalls = [];
    resetFetch(async (rec) => {
      if (rec.url.startsWith('https://api.github.com/')) {
        failGhCalls.push(rec);
        const u = new URL(rec.url);
        if (rec.method === 'GET' && u.pathname === '/repos/coarfamily-cyber/jarvis-luna') {
          return jsonResponse({ default_branch: 'main' }, 200);
        }
        if (rec.method === 'GET' && u.pathname.endsWith('/git/ref/heads/main')) {
          return jsonResponse({ object: { sha: 'base-sha-fail' } }, 200);
        }
        if (rec.method === 'POST' && u.pathname.endsWith('/git/refs')) {
          return jsonResponse({ message: 'boom' }, 500);
        }
        return jsonResponse({ message: 'boom' }, 500);
      }
      return geminiTextResponse(JSON.stringify(GOOD_PROPOSAL));
    });
    const failRes = await request('POST', '/api/asi/orchestrate', {
      token: VALID_TOKEN,
      body: { prompt: '새 리서치 에이전트 모듈 만들어서 저장해줘', traceId: 'JL-20261228-FAIL01' },
    });
    assert.equal(failRes.status, 200, 'GitHub failure must still return 200');
    assert.equal(failRes.json.codePr.prCreated, false);
    assert.equal(failRes.json.prUrl, null);
    assert.ok(failRes.json.codeSaveReason.includes('실패'), 'failure reason must be surfaced to the card');
    assert.ok(failRes.json.finalAnswer.includes('PR 미생성'), 'finalAnswer must show the failure reason');
    assert.ok(failRes.json.finalAnswer.includes(failRes.json.codeSaveReason.slice(0, 12)), 'finalAnswer must carry the same failure detail');
    assert.equal(failRes.json.codeSaveAvailable, true, 'failed (not blocked) PR keeps the one-click retry button');
    assert.ok(failGhCalls.length >= 1);
    assertNoSecretInText(DUMMY_GITHUB_TOKEN, failRes.raw, 'GitHub failure response');
  }

  /* ================= 5. githubPrReady:false → 자동 PR 미생성(안전 차단) ================= */
  delete process.env.GITHUB_TOKEN;
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) throw new Error('no GITHUB_TOKEN must never reach GitHub');
    return geminiTextResponse('코드는 위와 같이 작성하면 됩니다.');
  });
  const noTokenRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: {
      prompt: 'jarvis-luna에 JarvisResearchAgent 리서치 에이전트 모듈 만들어서 저장해줘',
      traceId: 'JL-20261228-NOTKN1',
    },
  });
  assert.equal(noTokenRes.status, 200, 'no-token code request must still return 200');
  assert.equal(noTokenRes.json.llmMode, 'gemini');
  assert.equal(noTokenRes.json.codingIntent, true);
  assert.equal(noTokenRes.json.codePr, null, 'without GITHUB_TOKEN no PR flow may run');
  assert.equal(noTokenRes.json.prUrl, null);
  assert.equal(noTokenRes.json.codeSaveAvailable, false, 'no token → no one-click save button');
  assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);
  const noTokGemBody = JSON.parse(fetchCalls.find((c) => c.url.startsWith('https://generativelanguage.googleapis.com/')).body);
  const noTokSys = noTokGemBody.systemInstruction.parts[0].text;
  assert.ok(noTokSys.includes('집 PC 릴레이'), 'without token the old home-PC-relay boundary guidance stays');
  assert.ok(noTokSys.includes('GitHub 토큰'), 'without token the GitHub token boundary guidance stays');
  assert.equal(noTokSys.includes('PR 자동 생성 권한이 연결돼 있습니다'), false, 'must not claim PR permission without token');

  /* ================= 6. 시크릿 포함 코드 제안 → PR 커밋 거부 ================= */
  process.env.GITHUB_TOKEN = DUMMY_GITHUB_TOKEN;
  const leakProposal = {
    summary: '시크릿이 포함된 파일 제안',
    designNotes: [],
    files: [{ path: 'asi-server/src/leak.mjs', content: `export const leakedKey = "${DUMMY_LEAK_SECRET}";\n`, action: 'create' }],
    prTitle: '시크릿 포함 제안',
    prBody: '본문',
    limitations: [],
  };
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) throw new Error('secret-suspect code must never reach GitHub');
    return geminiTextResponse(JSON.stringify(leakProposal));
  });
  const leakRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: '보안 모듈 파일 만들어서 저장해줘', traceId: 'JL-20261228-LEAK01' },
  });
  assert.equal(leakRes.status, 200);
  assert.equal(leakRes.json.codePr.prCreated, false);
  assert.equal(leakRes.json.codePr.prBlocked, true, 'secret-suspect proposal must block PR creation');
  assert.equal(leakRes.json.prUrl, null);
  assert.equal(leakRes.json.codeSaveAvailable, false, 'blocked proposal must not offer the save button');
  assert.ok(leakRes.json.codeSaveReason.includes('시크릿'), 'block reason must mention secret');
  assert.ok(leakRes.json.finalAnswer.includes('PR 생성 차단'), 'finalAnswer must show the block reason');
  assert.equal(leakRes.raw.includes(DUMMY_LEAK_SECRET), false, 'detected secret value must never be echoed');
  assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);
  assertNoSecretInText(DUMMY_GITHUB_TOKEN, leakRes.raw, 'secret block response');
  assertNoSecretInText(DUMMY_GEMINI_KEY, leakRes.raw, 'secret block response');

  /* ================= 7. 경로 이탈 · 빈 제안 → PR 커밋 거부 ================= */
  const badPathProposal = {
    summary: '워크플로 파일 제안',
    designNotes: [],
    files: [{ path: '.github/workflows/pwn.yml', content: 'name: pwn\n', action: 'create' }],
    prTitle: '워크플로 제안',
    prBody: '본문',
    limitations: [],
  };
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) throw new Error('forbidden path must never reach GitHub');
    return geminiTextResponse(JSON.stringify(badPathProposal));
  });
  const badPathRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: '워크플로 모듈 파일 추가해줘', traceId: 'JL-20261228-PATH01' },
  });
  assert.equal(badPathRes.status, 200);
  assert.equal(badPathRes.json.codePr.prCreated, false);
  assert.equal(badPathRes.json.codePr.prBlocked, true);
  assert.equal(badPathRes.json.prUrl, null);
  assert.ok(badPathRes.json.finalAnswer.includes('PR 생성 차단'));
  assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);

  const emptyProposal = {
    summary: '빈 제안',
    designNotes: [],
    files: [],
    prTitle: '빈 제안',
    prBody: '본문',
    limitations: [],
  };
  resetFetch(async (rec) => {
    if (rec.url.startsWith('https://api.github.com/')) throw new Error('empty proposal must never reach GitHub');
    return geminiTextResponse(JSON.stringify(emptyProposal));
  });
  const emptyRes = await request('POST', '/api/asi/orchestrate', {
    token: VALID_TOKEN,
    body: { prompt: '새 기능 모듈 만들어서 저장해줘', traceId: 'JL-20261228-EMPT01' },
  });
  assert.equal(emptyRes.status, 200);
  assert.equal(emptyRes.json.codePr.prCreated, false);
  assert.equal(emptyRes.json.codePr.prBlocked, true);
  assert.ok(emptyRes.json.codePr.prBlockReason.includes('검증 실패') || emptyRes.json.codePr.prBlockReason.includes('파일'), 'empty proposal must be blocked with a reason');
  assert.equal(fetchCalls.some((c) => c.url.startsWith('https://api.github.com/')), false);

  /* ================= 8. app.js VM 추출 — reply.prCard 전달 확인 ================= */
  {
    const PARSER_START = hubApp.indexOf('// MEMORY_SAVE_PARSER_START');
    const PARSER_END = hubApp.indexOf('// MEMORY_SAVE_PARSER_END');
    assert.ok(PARSER_START >= 0 && PARSER_END > PARSER_START, 'MEMORY_SAVE parser block must exist');
    const parserSrc = hubApp.slice(PARSER_START, PARSER_END);
    const HANDLER_START = hubApp.indexOf('async function handleRuleCommand(cleanText, traceId) {');
    const HANDLER_END = hubApp.indexOf('/* ================= Safe DOM Renderers (Zero innerHTML) ================= */');
    assert.ok(HANDLER_START >= 0 && HANDLER_END > HANDLER_START, 'handler block must exist');
    const handlerSrc = hubApp.slice(HANDLER_START, HANDLER_END);

    let orchResponse = null;
    const sandbox = {
      console,
      setTimeout,
      clearTimeout,
      URL,
      resolveRouteMode,
      ROUTE_TEXT: { auto: '자동', rules: '규칙즉시', agents: '멀티에이전트', relay: '집PC릴레이', local: '로컬LLM', api: '외부API' },
      window: { location: { href: 'https://jarvis-luna.onrender.com/', protocol: 'https:' } },
      auth: { currentUser: null },
      countMemoryTiers: () => ({ episodic: 0, semantic: 0, procedural: 0 }),
      saveMemoryRecord: async () => null,
      selfAudit: () => ({ passed: 0, failed: 0, total: 0, checks: [] }),
      renderAuditPane: () => {},
      openResetModal: () => {},
      switchTab: () => {},
      updateModeButtons: () => {},
      ensureSignedIn: async () => ({ getIdToken: async () => 'auto-save-test-valid-token' }),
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
        if (String(url).includes('/api/asi/orchestrate')) {
          return { ok: true, status: 200, json: async () => orchResponse };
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
  routeMessage,
  setMode(m) { currentMode = m; },
};
`;
    vm.runInNewContext(script, sandbox);
    const api = sandbox.__api;

    api.setMode('agents');
    orchResponse = {
      finalAnswer: '[JARVIS LUNA 코드→GitHub PR 자동 저장 결과]\\n• PR 생성 완료: https://github.com/coarfamily-cyber/jarvis-luna/pull/88',
      gate: 0,
      codePr: {
        prCreated: true,
        prUrl: 'https://github.com/coarfamily-cyber/jarvis-luna/pull/88',
        prNumber: 88,
        branch: 'ai/code-20261228-123456-abcdef',
        filesCommitted: 2,
        files: [
          { path: 'asi-server/src/research-agent.mjs', action: 'create' },
          { path: 'asi-server/server.js', action: 'update' },
        ],
        repo: 'coarfamily-cyber/jarvis-luna',
        autoSaved: true,
        prBlocked: false,
        prBlockReason: '',
      },
      prUrl: 'https://github.com/coarfamily-cyber/jarvis-luna/pull/88',
      prBranch: 'ai/code-20261228-123456-abcdef',
      prFiles: ['asi-server/src/research-agent.mjs', 'asi-server/server.js'],
      codeSaveAvailable: false,
      codeSaveReason: '',
    };
    const okReply = await api.routeMessage('리서치 에이전트 모듈 만들어서 저장해줘', 'JL-20261228-VM0001');
    assert.equal(okReply.route, 'agents');
    assert.ok(okReply.prCard, 'reply must carry prCard when PR is created');
    assert.equal(okReply.prCard.prUrl, 'https://github.com/coarfamily-cyber/jarvis-luna/pull/88');
    assert.equal(okReply.prCard.branch, 'ai/code-20261228-123456-abcdef');
    assert.deepEqual(okReply.prCard.files, ['asi-server/src/research-agent.mjs', 'asi-server/server.js']);
    assert.equal(okReply.prCard.codeSaveAvailable, false);
    assert.equal(okReply.prCard.prBlocked, false);

    orchResponse = {
      finalAnswer: '설명형 답변입니다. [GitHub PR로 저장] 버튼으로 저장할 수 있습니다.',
      gate: 0,
      codePr: null,
      prUrl: null,
      prBranch: null,
      prFiles: [],
      codeSaveAvailable: true,
      codeSaveReason: '',
    };
    const qReply = await api.routeMessage('리서치 에이전트 코드 이렇게 만들어 어때?', 'JL-20261228-VM0002');
    assert.ok(qReply.prCard, 'question-type coding reply must carry prCard with save button availability');
    assert.equal(qReply.prCard.prUrl, '');
    assert.equal(qReply.prCard.codeSaveAvailable, true, 'question-type reply must offer [GitHub PR로 저장]');

    orchResponse = { finalAnswer: '일반 잡담 응답입니다.', gate: 0, codePr: null, prUrl: null, codeSaveAvailable: false };
    const plainReply = await api.routeMessage('오늘 날씨 어때?', 'JL-20261228-VM0003');
    assert.equal(plainReply.prCard, null, 'ordinary chat must not show a PR card');
  }

  console.log(
    'ASI auto-save PR verification PASS: intent detect (code exec vs question/explain) · githubPrReady:true system prompt (no home-PC-save instruction, new-branch PR guidance) · question-type no PR + codeSaveAvailable · execution instruction auto PR (ai/code-* branch → commits → PR #88, prUrl/prBranch/prFiles + finalAnswer link/branch/files) · githubPrReady:false blocked · secret/path/empty proposal blocked · app.js VM reply.prCard OK'
  );
} finally {
  for (const [k, v] of Object.entries(savedEnv)) {
    if (v !== undefined) process.env[k] = v;
    else delete process.env[k];
  }
  await new Promise((resolve) => server.close(resolve));
}
process.exit(0);
