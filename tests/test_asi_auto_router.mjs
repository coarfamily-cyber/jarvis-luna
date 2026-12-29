#!/usr/bin/env node
/**
 * JARVIS LUNA · ✨ 자동 의도 라우터 단위 테스트
 *  1) asi-server/src/auto-router.js (Cloud Hub) 순수 분류 로직
 *  2) asi-server/src/app.js / public/index.html 연결 확인
 *  3) index.html · jarvis-asi-chat.html (GitHub Pages) 자동 모드 기본값·분류·1회성 마이그레이션
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import {
  classifyAutoMode,
  resolveRouteMode,
  isSystemRuleCommand,
  isLocalConnectQuery,
  isRelayWorkIntent,
  hasExternalUrl,
} from '../asi-server/src/auto-router.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

/* ================= 1. Cloud Hub 자동 분류 로직 ================= */
const cloudCtx = (over = {}) => ({
  relayOnline: false,
  apiConfigured: false,
  localActivated: false,
  localUrl: 'http://127.0.0.1:11434/v1/chat/completions', // 기본값이 채워져만 있는 상태
  hasRulesUrlLookup: false,
  ...over,
});

// 슬래시 명령·시스템 명령 → 항상 규칙 즉시 (다른 설정이 있어도 우선)
for (const cmd of ['/도움말', '/상태', '/감사', '/침투탐지', '/패치검증', '/보안점검', '/격리', '/가중치 추론 테스트', '/초기화']) {
  assert.equal(isSystemRuleCommand(cmd), true, `system command: ${cmd}`);
  assert.equal(
    classifyAutoMode(cmd, cloudCtx({ relayOnline: true, apiConfigured: true, localActivated: true })),
    'rules',
    `slash command must stay rules even with relay/api/local ready: ${cmd}`
  );
}
assert.equal(classifyAutoMode('기억해줘 내일 오전 9시 회의', cloudCtx({ apiConfigured: true })), 'rules', '자연어 기억 저장은 규칙 즉시');
assert.equal(classifyAutoMode('규칙 기억 배포 전 감사 실행', cloudCtx()), 'rules', '규칙 기억 저장은 규칙 즉시');

// 로컬 연결 상태 점검 경계 (JL-AUTO-028·JL-HOLD-017·JL-HOLD2-010·011): 상태 질의는 rules, 실행 요청은 local 유지
for (const q of ['로컬연결되었지', '로컬 모델 연결 상태 어때?', '로컬 서버 상태 확인해줘', '로컬 모델 꺼졌나요?', '로컬 모델 꺼진 상태야?']) {
  assert.equal(isLocalConnectQuery(q), true, `local connect query: ${q}`);
  assert.equal(classifyAutoMode(q, cloudCtx({ localActivated: true })), 'rules', `local connect query → rules: ${q}`);
}
for (const q of ['로컬 모델로 요약해줘', '로컬로 번역해줘']) {
  assert.equal(isLocalConnectQuery(q), false, `local execution request must not be connect query: ${q}`);
  assert.equal(classifyAutoMode(q, cloudCtx({ localActivated: true })), 'local', `local execution request must stay local: ${q}`);
}

// 자연어 질문·분석·대화·설계 → 멀티 에이전트 (기본 localUrl만 채워진 상태에서 local 오발동 금지)
for (const q of ['오늘 날씨 어때?', '안녕 반가워', '이번 주 고도화 전략 세워줘', '코드 설명해줘', '프로젝트 현황 분석해줘']) {
  assert.equal(classifyAutoMode(q, cloudCtx()), 'agents', `natural language → agents: ${q}`);
}
assert.equal(
  classifyAutoMode('오늘 날씨 어때?', cloudCtx({ localUrl: 'http://127.0.0.1:11434/v1/chat/completions', localActivated: false })),
  'agents',
  '기본 localUrl이 채워져 있어도 사용자가 활성화하지 않았으면 local로 가지 않는다'
);

// 집 PC 릴레이: 온라인 + 코드/파일 작업 의도일 때만
const relayWork = ['이 코드 파일 수정해서 적용해줘', 'git status 확인해줘', 'python 스크립트 실행해줘', 'README.md 읽어줘', '로컬 파일 열어줘', '패치해줘'];
for (const w of relayWork) {
  assert.equal(isRelayWorkIntent(w), true, `relay work intent: ${w}`);
  assert.equal(classifyAutoMode(w, cloudCtx({ relayOnline: true })), 'relay', `relay online + work → relay: ${w}`);
  assert.equal(classifyAutoMode(w, cloudCtx({ relayOnline: false })), 'agents', `relay offline + work → agents: ${w}`);
}
// held-out v1 미달 3건 보완 경계 (JL-HOLD-002·010·011): 질문형은 agents, 실행 지시는 relay 유지
for (const q of ['git commit이 뭔가요?', 'docker compose가 뭐예요?', '코드 리팩토링이랑 테스트 뭐부터 해야 해?', '에러 로그 볼 때 뭐부터 봐야 해?']) {
  assert.equal(isRelayWorkIntent(q), false, `question boundary must not be relay work: ${q}`);
  assert.equal(classifyAutoMode(q, cloudCtx({ relayOnline: true })), 'agents', `relay online + question boundary → agents: ${q}`);
}
for (const w of ['git push 해줘', '리팩토링 실행해줘', '테스트 파일 수정해줘', '이 코드에서 버그 원인 찾아줘', '이 함수에서 에러 원인 찾아줘']) {
  assert.equal(isRelayWorkIntent(w), true, `relay work must stay relay (no over-correction): ${w}`);
  assert.equal(classifyAutoMode(w, cloudCtx({ relayOnline: true })), 'relay', `relay online + work boundary → relay: ${w}`);
}
for (const q of ['좋은 자료 찾아줘', '최근 AI 뉴스 찾아줘']) {
  assert.equal(isRelayWorkIntent(q), false, `plain search without work context must not be relay: ${q}`);
  assert.equal(classifyAutoMode(q, cloudCtx({ relayOnline: true })), 'agents', `relay online + plain search → agents: ${q}`);
}

// 릴레이가 오프라인이면 코드 작업도 멀티 에이전트로 (릴레이 강제 안 함)
assert.equal(classifyAutoMode('파일 수정해줘', cloudCtx({ relayOnline: false, apiConfigured: true })), 'api', '오프라인 릴레이 + API 설정 시 자연어는 API로');
// 릴레이 > API > 로컬 > 에이전트 우선순위
assert.equal(
  classifyAutoMode('이 파일 코드 수정해줘', cloudCtx({ relayOnline: true, apiConfigured: true, localActivated: true })),
  'relay',
  '온라인 릴레이 작업 의도가 API/로컬보다 우선'
);
assert.equal(
  classifyAutoMode('오늘 날씨 어때?', cloudCtx({ apiConfigured: true, localActivated: true })),
  'api',
  'API 설정 시 자연어는 API (로컬보다 우선)'
);
assert.equal(classifyAutoMode('오늘 날씨 어때?', cloudCtx({ localActivated: true })), 'local', '로컬 활성화 시 자연어는 로컬');
assert.equal(classifyAutoMode('오늘 날씨 어때?', cloudCtx({ localActivated: true, localUrl: '' })), 'agents', '로컬 URL이 비면 local로 가지 않는다');

// URL 입력
assert.equal(hasExternalUrl('https://youtu.be/a2yueEeZ3Uw'), true);
assert.equal(hasExternalUrl('https://github.com/coarfamily-cyber/jarvis-luna'), true);
assert.equal(hasExternalUrl('youtu.be/a2yueEeZ3Uw'), true);
assert.equal(hasExternalUrl('일반 텍스트'), false);
assert.equal(classifyAutoMode('이 영상 요약해줘 https://youtu.be/a2yueEeZ3Uw', cloudCtx({ apiConfigured: true })), 'api', 'URL + API 설정 → api');
assert.equal(classifyAutoMode('이 저장소 분석해줘 https://github.com/coarfamily-cyber/jarvis-luna', cloudCtx()), 'agents', 'URL + API 미설정 → agents (죽은 규칙 응답 회피)');
assert.equal(
  classifyAutoMode('이 영상 요약해줘 https://youtu.be/a2yueEeZ3Uw', cloudCtx({ hasRulesUrlLookup: true, apiConfigured: true })),
  'rules',
  '규칙 즉시 URL 조회가 있는 페이지에서는 URL을 규칙으로'
);

// 수동 모드 강제 지정 유지: auto일 때만 분류, 수동 선택 모드는 그대로
for (const manual of ['rules', 'agents', 'relay', 'local', 'api']) {
  const r = resolveRouteMode(manual, '이 코드 파일 수정해줘', cloudCtx({ relayOnline: true, apiConfigured: true, localActivated: true }));
  assert.equal(r.mode, manual, `manual mode must be preserved: ${manual}`);
  assert.equal(r.autoRouted, false, `manual mode is not autoRouted: ${manual}`);
}
const autoResolved = resolveRouteMode('auto', '/상태', cloudCtx());
assert.deepEqual(autoResolved, { mode: 'rules', autoRouted: true });

/* ================= 2. Cloud Hub 소스 연결 확인 ================= */
const hubApp = fs.readFileSync(path.join(ROOT, 'asi-server', 'src', 'app.js'), 'utf8');
const hubHtml = fs.readFileSync(path.join(ROOT, 'asi-server', 'public', 'index.html'), 'utf8');
assert.ok(hubApp.includes("import { resolveRouteMode } from './auto-router.mjs';"), 'app.js must import auto-router.js');
assert.ok(hubApp.includes("let currentMode = 'auto';"), 'Cloud Hub default mode must be auto');
assert.ok(/function classifyAutoMode\(cleanText\)/.test(hubApp), 'app.js must define classifyAutoMode(cleanText)');
assert.ok(hubApp.includes("'자동→' + routeLabel"), 'auto route chip label must be rendered');
assert.ok(hubApp.includes('autoFrom'), 'auto provenance must be carried on messages');
assert.ok(hubHtml.includes('data-mode="auto" aria-pressed="true">✨ 자동'), 'Cloud Hub auto button must be default');
assert.ok(hubHtml.includes('data-mode="rules" aria-pressed="false">규칙 즉시'), 'existing manual rules button must remain');
for (const mode of ['agents', 'relay', 'local', 'api']) {
  assert.ok(hubHtml.includes(`data-mode="${mode}"`), `existing manual ${mode} button must remain`);
}

/* ================= 3. GitHub Pages (index.html / jarvis-asi-chat.html) ================= */
const staticIndex = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const staticChat = fs.readFileSync(path.join(ROOT, 'jarvis-asi-chat.html'), 'utf8');
assert.equal(staticIndex, staticChat, 'index.html and jarvis-asi-chat.html must stay identical');
assert.ok(staticIndex.includes('data-mode="auto" aria-pressed="true">✨ 자동'), 'static auto button must be default');
assert.ok(staticIndex.includes('function classifyAutoMode(cleanText)'), 'static page must define classifyAutoMode');
assert.ok(staticIndex.includes("'자동→'"), 'static page must render auto route chip');

function makeEl(tag) {
  return {
    tagName: String(tag || 'div').toUpperCase(),
    className: '',
    textContent: '',
    value: '',
    style: {},
    dataset: {},
    children: [],
    childNodes: [],
    classList: {
      _set: new Set(),
      add(c) { this._set.add(c); },
      remove(c) { this._set.delete(c); },
      toggle(c, f) { if (f === undefined) { if (this._set.has(c)) this._set.delete(c); else this._set.add(c); return this._set.has(c); } if (f) this._set.add(c); else this._set.delete(c); return f; },
      contains(c) { return this._set.has(c); },
    },
    setAttribute() {},
    addEventListener() {},
    appendChild(child) { this.children.push(child); this.childNodes.push(child); return child; },
    replaceChildren() { this.children = []; this.childNodes = []; },
    remove() {},
    click() {},
    focus() {},
    select() {},
    scrollHeight: 44,
    scrollTop: 0,
    get lastChild() { return this.children[this.children.length - 1] || null; },
  };
}

function runStaticPage(seedStorage = {}) {
  const scriptMatch = staticChat.match(/<script>([\s\S]*?)<\/script>/);
  assert.ok(scriptMatch, 'static inline script must exist');
  const elCache = new Map();
  const storage = new Map(Object.entries(seedStorage));
  const sandbox = {
    console,
    setTimeout,
    clearTimeout,
    requestAnimationFrame(fn) { fn(); },
    URL,
    Blob: class Blob { constructor(p) { this.p = p; } },
    FileReader: class FileReader {},
    Buffer,
    TextDecoder,
    atob: (s) => Buffer.from(s, 'base64').toString('binary'),
    fetch: async () => ({ ok: false, status: 503, json: async () => ({}) }),
    navigator: {},
    document: {
      body: makeEl('body'),
      createElement: (tag) => makeEl(tag),
      getElementById(id) {
        if (!elCache.has(id)) elCache.set(id, makeEl('div'));
        return elCache.get(id);
      },
      querySelectorAll: () => [],
      addEventListener() {},
    },
    window: null,
  };
  sandbox.window = {
    location: { href: 'https://coarfamily-cyber.github.io/jarvis-luna/jarvis-asi-chat.html', protocol: 'https:' },
    localStorage: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
    },
  };
  vm.runInNewContext(scriptMatch[1], sandbox);
  return sandbox.window.jarvisAsiV22;
}

// 3-1. 새 방문자: 기본 auto + 설정 없음 → 규칙 즉시(자유대화·URL 실시간 조회)
const apiDefault = runStaticPage();
assert.equal(apiDefault.getCurrentMode(), 'auto', 'static default mode must be auto');
assert.equal(apiDefault.classifyAutoMode('/도움말'), 'rules', 'static slash → rules');
assert.equal(apiDefault.classifyAutoMode('기억해줘 테스트'), 'rules', 'static 기억 저장 → rules');
assert.equal(apiDefault.classifyAutoMode('https://youtu.be/a2yueEeZ3Uw 요약해줘'), 'rules', 'static URL → rules (실시간 URL 조회)');
assert.equal(apiDefault.classifyAutoMode('오늘 날씨 어때?'), 'rules', 'static no config natural language → rules 자유대화');
assert.equal(apiDefault.classifyAutoMode('로컬연결되었지'), 'rules', 'static local connect query → rules');

// 3-2. 이전 기본값('rules')이 저장된 기존 방문자: 1회성 마이그레이션으로 auto
const apiMigrated = runStaticPage({ jarvis_asi_v1_mode: JSON.stringify('rules') });
assert.equal(apiMigrated.getCurrentMode(), 'auto', 'legacy stored rules must migrate to auto once');

// 3-3. API 설정 시 → 자연어는 api, 명령·URL은 rules
const apiKeyConfig = JSON.stringify({
  localUrl: '',
  localModel: 'qwen2.5:0.5b',
  apiUrl: 'https://api.example.com/v1/chat/completions',
  apiModel: 'test-model',
  apiKey: 'test-key-placeholder',
});
const apiWithApi = runStaticPage({ jarvis_asi_v1_config: apiKeyConfig });
assert.equal(apiWithApi.classifyAutoMode('오늘 날씨 어때?'), 'api', 'static API configured natural language → api');
assert.equal(apiWithApi.classifyAutoMode('/상태'), 'rules', 'static slash stays rules with API configured');
assert.equal(apiWithApi.classifyAutoMode('https://github.com/owner/repo 등록해줘'), 'rules', 'static GitHub URL stays rules with API configured');

// 3-4. 로컬 서버 URL만 설정 시 → 자연어는 local, 명령은 rules
const localConfig = JSON.stringify({
  localUrl: 'http://127.0.0.1:11434/v1/chat/completions',
  localModel: 'qwen2.5:0.5b',
  apiUrl: '',
  apiModel: '',
  apiKey: '',
});
const apiWithLocal = runStaticPage({ jarvis_asi_v1_config: localConfig });
assert.equal(apiWithLocal.classifyAutoMode('오늘 날씨 어때?'), 'local', 'static local configured natural language → local');
assert.equal(apiWithLocal.classifyAutoMode('/도움말'), 'rules', 'static slash stays rules with local configured');
assert.equal(apiWithLocal.classifyAutoMode('로컬연결되었지'), 'rules', 'static local connect query stays rules');
assert.equal(apiWithLocal.classifyAutoMode('로컬 모델 꺼졌나요?'), 'rules', 'static local off-state query → rules (JL-HOLD2-010)');
assert.equal(apiWithLocal.classifyAutoMode('로컬 모델로 요약해줘'), 'local', 'static local execution request stays local');
assert.equal(apiWithLocal.classifyAutoMode('로컬로 번역해줘'), 'local', 'static local translate request stays local');

// 3-5. 정적 페이지 자동 라우팅 실행(routeMessage): auto 칩 표시용 auto=true, 실패 시 규칙 폴백해도 auto 모드 유지
const tid = 'JL-20261228-ABCDEF';
const rSlash = await apiDefault.routeMessage('/상태', tid);
assert.equal(rSlash.route, 'rules', 'static auto /상태 must route to rules');
assert.equal(rSlash.auto, true, 'static auto route must be flagged auto');
const rChat = await apiDefault.routeMessage('오늘 기분 어때?', tid);
assert.equal(rChat.route, 'rules', 'static auto natural language without config → rules');
assert.equal(rChat.auto, true, 'static auto natural language flagged auto');
const rApiFail = await apiWithApi.routeMessage('오늘 날씨 어때?', tid);
assert.equal(rApiFail.route, 'rules', 'static API failure in auto falls back to rules');
assert.equal(rApiFail.auto, true, 'static API fallback stays auto-flagged');
assert.ok(rApiFail.text.includes('자동으로 [규칙 즉시]로 처리했어요'), 'static API fallback must include notice');
assert.equal(apiWithApi.getCurrentMode(), 'auto', 'static auto fallback must not leave auto mode');
const rLocalFail = await apiWithLocal.routeMessage('오늘 날씨 어때?', tid);
assert.equal(rLocalFail.route, 'rules', 'static local failure in auto falls back to rules');
assert.equal(rLocalFail.auto, true, 'static local fallback stays auto-flagged');
assert.ok(rLocalFail.text.includes('자동으로 [규칙 즉시]로 처리했어요'), 'static local fallback must include notice');
assert.equal(apiWithLocal.getCurrentMode(), 'auto', 'static local fallback must not leave auto mode');

console.log('ASI auto intent router verification PASS: cloud classify (rules/relay/api/local/agents), manual mode preserved, static auto default + migration + classify + route fallback');
