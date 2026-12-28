#!/usr/bin/env node
/**
 * JARVIS LUNA · 자연어 기억 저장 핸들러(saveEp/savePr) 정합성 단위 테스트
 *
 * 검증 범위:
 *  1) index.html · jarvis-asi-chat.html(바이트 동일) · asi-server/src/app.js 세 곳의 파서가
 *     공백·반각(:)·전각(：) 콜론·존댓말(-요)·규칙/절차 기억 접두에서 "순수 본문"만 추출하는지
 *  2) 접두만 있고 본문이 빈 입력(메모해줘:, 기억해줘요, 메모해줘：   등)은 저장하지 않고 안내를 반환하는지
 *  3) 세 곳의 파서가 동일한 입력 집합을 파싱/거부하는지 + 라우터 분류(auto-router.mjs isSystemRuleCommand)와
 *     같은 접두 집합을 받는지 (JL-AUTO-006·007 회귀 방지)
 *
 * 실행: node tests/test_save_ep.mjs
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { isSystemRuleCommand } from '../asi-server/src/auto-router.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const MEMORY_KEY = 'jarvis_asi_v1_memory';
const TRACE_ID = 'JL-20261228-ABCDEF';

/* ================= 입력 행렬 ================= */
const EPISODIC_VALID = [
  '기억해줘 내일 회의',
  '기억해줘: 내일 회의',
  '기억해줘： 내일 회의',
  '기억해줘:내일 회의',
  '기억해줘요 내일 회의',
  '기억해줘요: 내일 회의',
  '기억해줘요： 내일 회의',
  '기억해 내일 회의',
  '기억해: 내일 회의',
  '기억해요 내일 회의',
  '기억해요： 내일 회의',
  '메모해줘 내일 회의',
  '메모해줘: 내일 회의',
  '메모해줘： 내일 회의',
  '메모해줘요 내일 회의',
  '메모해줘요: 내일 회의',
  '메모해줘요： 내일 회의',
  '메모해 내일 회의',
  '메모해요: 내일 회의',
  '  메모해줘 :  내일 회의  ',
];
const PROCEDURAL_VALID = [
  '규칙 기억 배포 전 감사 실행',
  '규칙 기억: 배포 전 감사 실행',
  '규칙 기억： 배포 전 감사 실행',
  '규칙 기억해 배포 전 감사 실행',
  '규칙 기억해요: 배포 전 감사 실행',
  '절차 기억 배포 전 감사 실행',
  '절차 기억: 배포 전 감사 실행',
  '절차 기억해요： 배포 전 감사 실행',
  '절차 기억해 배포 전 감사 실행',
];
const EMPTY_BODY = [
  '기억해줘',
  '기억해줘:',
  '기억해줘：   ',
  '기억해줘요',
  '기억해줘요:',
  '기억해줘요 :  ',
  '기억해',
  '기억해:',
  '메모해줘',
  '메모해줘:',
  '메모해줘：   ',
  '메모해줘요',
  '메모해줘요：',
  '메모해',
  '메모해요:  ',
  '규칙 기억',
  '규칙 기억:',
  '규칙 기억：   ',
  '절차 기억',
  '절차 기억:   ',
];
const NON_COMMANDS = [
  '메모해줘서 고마워',
  '기억해줘서 다행이야',
  '오늘 날씨 어때?',
  '',
  '   ',
];

/* ================= web(정적 페이지) VM 샌드박스 ================= */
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

function runStaticPage(html, seedStorage = {}) {
  const scriptMatch = html.match(/<script>([\s\S]*?)<\/script>/);
  assert.ok(scriptMatch, 'inline <script> block must exist');
  const elCache = new Map();
  const storage = new Map(Object.entries(seedStorage));
  const quietConsole = { log() {}, warn() {}, error() {}, info() {}, debug() {} };
  const sandbox = {
    console: quietConsole,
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
  const api = sandbox.window.jarvisAsiV22;
  assert.ok(api, 'window.jarvisAsiV22 must be exposed');
  assert.equal(typeof api.parseMemorySaveCommand, 'function', 'parseMemorySaveCommand must be exported for verification');
  assert.equal(typeof api.handleRuleCommand, 'function', 'handleRuleCommand must be exposed');
  return { api, storage };
}

function readMemoryStore(storage) {
  const raw = storage.get(MEMORY_KEY);
  assert.ok(raw, 'memory store must be persisted to localStorage after addMemory');
  return JSON.parse(raw);
}

/* ================= Cloud Hub app.js 파서 추출 ================= */
const appJsSrc = fs.readFileSync(path.join(ROOT, 'asi-server', 'src', 'app.js'), 'utf8');
function loadHubParser(src) {
  const start = src.indexOf('// MEMORY_SAVE_PARSER_START');
  const end = src.indexOf('// MEMORY_SAVE_PARSER_END');
  assert.ok(start !== -1 && end !== -1 && end > start, 'app.js must contain MEMORY_SAVE_PARSER_START/END markers');
  const parserSrc = src.slice(start, end);
  const ctx = {};
  vm.runInNewContext(parserSrc + '\nthis.parseMemorySaveCommand = parseMemorySaveCommand;', ctx);
  assert.equal(typeof ctx.parseMemorySaveCommand, 'function', 'app.js parser must be loadable');
  return ctx.parseMemorySaveCommand;
}

/* ================= 1. 세 파일 준비 ================= */
const indexHtml = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const chatHtml = fs.readFileSync(path.join(ROOT, 'jarvis-asi-chat.html'), 'utf8');
assert.equal(indexHtml, chatHtml, 'index.html and jarvis-asi-chat.html must stay byte-identical');

const indexPage = runStaticPage(indexHtml);
const chatPage = runStaticPage(chatHtml);
const hubParse = loadHubParser(appJsSrc);

const surfaces = [
  { name: 'index.html', parse: indexPage.api.parseMemorySaveCommand, api: indexPage.api },
  { name: 'jarvis-asi-chat.html', parse: chatPage.api.parseMemorySaveCommand, api: chatPage.api },
  { name: 'asi-server/src/app.js', parse: hubParse, api: null },
];

/* ================= 2. 파서: 순수 본문 추출 (세 곳 모두) ================= */
// VM(다른 렐름) 객체는 프로토타입이 달라 deepStrictEqual이 실패하므로 plain 필드로 정규화해 비교한다
function norm(r) {
  return r === null || r === undefined ? null : { tier: r.tier, body: r.body };
}

for (const s of surfaces) {
  for (const input of EPISODIC_VALID) {
    const r = norm(s.parse(input));
    assert.deepEqual(r, { tier: 'episodic', body: '내일 회의' }, `${s.name}: "${input}" → { episodic, "내일 회의" }`);
  }
  for (const input of PROCEDURAL_VALID) {
    const r = norm(s.parse(input));
    assert.deepEqual(r, { tier: 'procedural', body: '배포 전 감사 실행' }, `${s.name}: "${input}" → { procedural, "배포 전 감사 실행" }`);
  }
  for (const input of EMPTY_BODY) {
    const r = s.parse(input);
    assert.ok(r, `${s.name}: "${input}" must be recognized as a memory-save command`);
    assert.equal(r.body, '', `${s.name}: "${input}" must yield empty body`);
  }
  for (const input of NON_COMMANDS) {
    assert.equal(s.parse(input), null, `${s.name}: "${input}" must not be a memory-save command`);
  }
}

/* ================= 3. 세 곳 파서 결과 완전 일치 + 라우터 접두 집합 일치 ================= */
const ALL_MATRIX = [...EPISODIC_VALID, ...PROCEDURAL_VALID, ...EMPTY_BODY, ...NON_COMMANDS];
for (const input of ALL_MATRIX) {
  const a = norm(indexPage.api.parseMemorySaveCommand(input));
  const b = norm(chatPage.api.parseMemorySaveCommand(input));
  const c = norm(hubParse(input));
  assert.deepEqual(a, b, `index vs twin parser mismatch for "${input}"`);
  assert.deepEqual(a, c, `static vs hub parser mismatch for "${input}"`);
  // 라우터 분류(isSystemRuleCommand)와 같은 접두 집합: 저장 명령 인식 ⇔ 시스템 규칙 명령
  assert.equal(a !== null, isSystemRuleCommand(input), `router prefix set mismatch for "${input}"`);
  // 정적 페이지 자동 라우터: 저장 명령은 API 설정이 있어도 rules
  if (a !== null) {
    assert.equal(indexPage.api.classifyAutoMode(input), 'rules', `static classify must send "${input}" to rules`);
  }
}

/* ================= 4. 정적 페이지 핸들러: 실제 저장/빈 본문 거부 (index·twin 각각) ================= */
for (const page of [indexPage, chatPage]) {
  const { api, storage } = page;

  // 4-1) 4형태(공백·반각 콜론·전각 콜론·존댓말) 모두 "내일 회의"만 저장
  const episodeForms = [
    '기억해줘 내일 회의',
    '기억해줘: 내일 회의',
    '기억해줘： 내일 회의',
    '기억해줘요 내일 회의',
    '기억해줘요: 내일 회의',
    '메모해줘 내일 회의',
    '메모해줘: 내일 회의',
    '메모해줘： 내일 회의',
    '메모해줘요 내일 회의',
    '메모해요: 내일 회의',
  ];
  let prevLen = readMemoryStore(storage).episodic.length;
  for (const input of episodeForms) {
    const res = api.handleRuleCommand(input, TRACE_ID);
    assert.equal(res.route, 'rules', `"${input}" must reply on rules route`);
    assert.equal(res.memTier, 'episodic', `"${input}" must be episodic`);
    assert.equal(res.gate, 0, `"${input}" must be saved with gate 0`);
    assert.ok(res.text.includes('에피소드 기억에 저장했습니다.'), `"${input}" save message: ${res.text}`);
    const store = readMemoryStore(storage);
    assert.equal(store.episodic.length, prevLen + 1, `"${input}" must add exactly one episodic memory`);
    assert.equal(store.episodic[0].text, '내일 회의', `"${input}" must store pure body only (no prefix/colon)`);
    prevLen = store.episodic.length;
  }

  // 4-2) 절차/규칙 기억: 순수 본문만 procedural 로 저장
  const proceduralForms = [
    '규칙 기억 배포 전 감사 실행',
    '규칙 기억: 배포 전 감사 실행',
    '규칙 기억： 배포 전 감사 실행',
    '규칙 기억해요: 배포 전 감사 실행',
    '절차 기억: 배포 전 감사 실행',
  ];
  prevLen = readMemoryStore(storage).procedural.length;
  for (const input of proceduralForms) {
    const res = api.handleRuleCommand(input, TRACE_ID);
    assert.equal(res.gate, 0, `"${input}" must be saved with gate 0`);
    assert.equal(res.memTier, 'procedural', `"${input}" must be procedural`);
    assert.ok(res.text.includes('절차 기억에 저장했습니다.'), `"${input}" save message: ${res.text}`);
    const store = readMemoryStore(storage);
    assert.equal(store.procedural.length, prevLen + 1, `"${input}" must add exactly one procedural memory`);
    assert.equal(store.procedural[0].text, '배포 전 감사 실행', `"${input}" must store pure body only`);
    prevLen = store.procedural.length;
  }

  // 4-3) 빈 본문: 저장 거부(배열 길이 불변) + 짧은 안내 (3종 이상)
  const emptyInputs = ['메모해줘:', '기억해줘요', '메모해줘：   ', '기억해줘:', '규칙 기억:   ', '메모해줘요'];
  const before = readMemoryStore(storage);
  for (const input of emptyInputs) {
    const res = api.handleRuleCommand(input, TRACE_ID);
    assert.equal(res.gate, 1, `"${input}" empty body must return gate 1 guidance`);
    assert.ok(res.text.includes('비어 있습니다'), `"${input}" must return empty-body guidance: ${res.text}`);
    assert.equal(res.route, 'rules', `"${input}" stays on rules route`);
    const after = readMemoryStore(storage);
    assert.equal(after.episodic.length, before.episodic.length, `"${input}" must not save episodic memory`);
    assert.equal(after.semantic.length, before.semantic.length, `"${input}" must not save semantic memory`);
    assert.equal(after.procedural.length, before.procedural.length, `"${input}" must not save procedural memory`);
  }
}

/* ================= 5. Cloud Hub(app.js) 핸들러 소스 계약 확인 ================= */
assert.ok(appJsSrc.includes('const memSave = parseMemorySaveCommand(t);'), 'app.js handler must use parseMemorySaveCommand');
assert.ok(/if \(!memSave\.body\)[\s\S]{0,400}비어 있습니다/.test(appJsSrc), 'app.js must refuse empty body with guidance before saving');
assert.ok(appJsSrc.includes('await saveMemoryRecord(memSave.tier, memSave.body)'), 'app.js must save pure body with parsed tier');
assert.equal(/const saveEp = t\.match\(/.test(appJsSrc), false, 'app.js legacy saveEp regex must be removed');
assert.equal(/const savePr = t\.match\(/.test(appJsSrc), false, 'app.js legacy savePr regex must be removed');

// 정적 페이지도 레거시 saveEp/savePr 정규식이 남아있지 않아야 한다
assert.equal(/const saveEp = t\.match\(/.test(indexHtml), false, 'index.html legacy saveEp regex must be removed');
assert.equal(/const savePr = t\.match\(/.test(indexHtml), false, 'index.html legacy savePr regex must be removed');
assert.ok(indexHtml.includes('const SYSTEM_MEMORY_SAVE_RE = new RegExp('), 'static classifier must share the memory-save prefix source');
assert.ok(indexHtml.includes('parseMemorySaveCommand: parseMemorySaveCommand'), 'static page must export parseMemorySaveCommand for verification');

/* ================= 결과 ================= */
console.log('PASS test_save_ep.mjs');
console.log(` - 유효 본문(episodic ${EPISODIC_VALID.length} · procedural ${PROCEDURAL_VALID.length}) → 순수 본문만 저장`);
console.log(` - 빈 본문 ${EMPTY_BODY.length}종 → 파서 본문 '' · 정적 핸들러 저장 거부+안내`);
console.log(` - 비명령 ${NON_COMMANDS.length}종 → 파싱 거부`);
console.log(' - index.html · jarvis-asi-chat.html · asi-server/src/app.js 파서 결과 완전 일치 · auto-router.mjs 접두 집합 일치');
