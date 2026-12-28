#!/usr/bin/env node
/**
 * JARVIS LUNA · 자동 의도 라우터 골든셋 스코어러 (읽기 전용 · 1단계)
 *
 * - 대상 코드를 수정하지 않습니다. 순수 함수/VM 샌드박스 호출만 합니다.
 * - hub 표면: asi-server/src/auto-router.mjs :: resolveRouteMode(수동/auto) / classifyAutoMode
 * - web 표면: index.html 인라인 스크립트를 VM에서 실행해 window.jarvisAsiV22.classifyAutoMode
 * - 출력: 문항별 expected vs actual, 카테고리별 점수, 가중 점수(/64), 비가중 점수(/30),
 *         미달 케이스 상세. --json 이면 JSON 리포트만 stdout, --out 이면 JSON 파일 저장.
 * - 종료 코드: 측정 완료 시 0 (미달이 있어도 0). 스키마/로드/실행 오류 시 2.
 *
 * 사용 예:
 *   node tests/auto_router_golden_scorer.mjs \
 *     --golden tests/golden/auto_router_golden_v1.json \
 *     --out tests/golden/auto_router_result.json
 *   node tests/auto_router_golden_scorer.mjs --json
 *   node tests/auto_router_golden_scorer.mjs --baseline-out tests/golden/auto_router_baseline_v1.json
 */
import crypto from 'node:crypto';
import cp from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const GOLDEN_SCHEMA = 'jarvis-luna-auto-router-golden-v1';
const REPORT_SCHEMA = 'jarvis-luna-auto-router-score-v1';
const BASELINE_SCHEMA = 'jarvis-luna-auto-router-baseline-v1';
const VALID_MODES = ['rules', 'relay', 'api', 'local', 'agents'];
const VALID_PRIORITIES = ['P0', 'P1', 'P2'];
const VALID_CATEGORIES = ['rules_system', 'relay_work', 'url_api', 'local_llm', 'natural_agents', 'manual_mode', 'empty'];
const VALID_WEB_CONFIGS = [null, 'api', 'local'];
const DEFAULTS = {
  autoRouterMjs: 'asi-server/src/auto-router.mjs',
  appJs: 'asi-server/src/app.js',
  staticHtml: 'index.html',
  staticHtmlTwin: 'jarvis-asi-chat.html',
  golden: 'tests/golden/auto_router_golden_v1.json',
};
const DEFAULT_CTX = {
  relayOnline: false,
  apiConfigured: false,
  localActivated: false,
  localUrl: 'http://127.0.0.1:11434/v1/chat/completions',
  hasRulesUrlLookup: false,
};

/* ================= CLI ================= */
function parseArgs(argv) {
  const args = { golden: null, out: null, baselineOut: null, json: false, help: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--golden') args.golden = argv[++i];
    else if (a === '--out') args.out = argv[++i];
    else if (a === '--baseline-out') args.baselineOut = argv[++i];
    else if (a === '--json') args.json = true;
    else if (a === '--help' || a === '-h') args.help = true;
    else throw new Error(`알 수 없는 인자: ${a}`);
  }
  return args;
}

function usage() {
  return [
    '사용법: node tests/auto_router_golden_scorer.mjs [옵션]',
    '  --golden <path>        골든셋 JSON (기본 tests/golden/auto_router_golden_v1.json)',
    '  --out <path>           JSON 리포트 저장 경로',
    '  --baseline-out <path>  실측 기준선 스냅샷 저장 경로',
    '  --json                 JSON 리포트만 stdout으로 출력',
    '  --help                 이 도움말',
  ].join('\n');
}

/* ================= 유틸 ================= */
function sha256File(absPath) {
  return crypto.createHash('sha256').update(fs.readFileSync(absPath)).digest('hex');
}

function sha256Text(text) {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex');
}

function resolveFromRoot(p) {
  return path.isAbsolute(p) ? p : path.resolve(ROOT, p);
}

function toRepoRel(absPath) {
  const rel = path.relative(ROOT, absPath);
  return rel.split(path.sep).join('/');
}

function round4(n) {
  return Math.round(n * 10000) / 10000;
}

function pct(n) {
  return `${(n * 100).toFixed(2)}%`;
}

function gitHead() {
  try {
    return cp.execSync('git rev-parse HEAD', { cwd: ROOT, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
  } catch (_) {
    return null;
  }
}

/* ================= 골든셋 스키마 검증 ================= */
function validateGolden(golden) {
  const errors = [];
  if (!golden || typeof golden !== 'object') throw new Error('골든셋이 JSON 객체가 아닙니다');
  if (golden.schema !== GOLDEN_SCHEMA) errors.push(`schema 불일치: 기대 ${GOLDEN_SCHEMA}, 실제 ${golden.schema}`);
  if (typeof golden.version !== 'string' || !golden.version) errors.push('version 누락');
  const weights = golden.scoring && golden.scoring.priorityWeight;
  if (!weights || typeof weights !== 'object') errors.push('scoring.priorityWeight 누락');
  else for (const p of VALID_PRIORITIES) if (typeof weights[p] !== 'number' || !(weights[p] > 0)) errors.push(`priorityWeight.${p} 누락/비정상`);
  if (!Array.isArray(golden.cases) || golden.cases.length === 0) errors.push('cases 배열 누락/빈 배열');
  const seen = new Set();
  for (const [idx, c] of (Array.isArray(golden.cases) ? golden.cases : []).entries()) {
    const tag = `cases[${idx}]`;
    if (!c || typeof c !== 'object') { errors.push(`${tag}: 객체 아님`); continue; }
    // 기본 골든셋은 JL-AUTO-NNN, 분리 측정용 held-out 확장셋은 JL-HOLD-NNN / JL-HOLD2-NNN (라우터 무수정 선고정)
    if (typeof c.id !== 'string' || !/^JL-(?:AUTO|HOLD2?)-\d{3}$/.test(c.id)) errors.push(`${tag}: id 형식 오류 (JL-AUTO-NNN 또는 JL-HOLD-NNN / JL-HOLD2-NNN)`);
    else if (seen.has(c.id)) errors.push(`${tag}: 중복 id ${c.id}`);
    else seen.add(c.id);
    if (!VALID_CATEGORIES.includes(c.category)) errors.push(`${c.id || tag}: category 오류 (${c.category})`);
    if (typeof c.input !== 'string') errors.push(`${c.id || tag}: input 문자열 아님`);
    if (!c.ctx || typeof c.ctx !== 'object') errors.push(`${c.id || tag}: ctx 객체 아님`);
    if (!VALID_WEB_CONFIGS.includes(c.webConfig === undefined ? null : c.webConfig)) errors.push(`${c.id || tag}: webConfig 오류 (${c.webConfig})`);
    if (c.requestedMode !== undefined && !(c.requestedMode === 'auto' || VALID_MODES.includes(c.requestedMode))) errors.push(`${c.id || tag}: requestedMode 오류 (${c.requestedMode})`);
    if (!c.expected || typeof c.expected !== 'object') errors.push(`${c.id || tag}: expected 객체 아님`);
    else {
      for (const surface of ['hub', 'web']) {
        const v = c.expected[surface];
        if (v !== null && !VALID_MODES.includes(v)) errors.push(`${c.id || tag}: expected.${surface} 오류 (${v})`);
      }
      if (c.expected.hub === null && c.expected.web === null) errors.push(`${c.id || tag}: expected.hub/web 둘 다 null`);
    }
    if (!VALID_PRIORITIES.includes(c.priority)) errors.push(`${c.id || tag}: priority 오류 (${c.priority})`);
    if (typeof c.rationale !== 'string' || !c.rationale) errors.push(`${c.id || tag}: rationale 누락`);
    if (typeof c.source !== 'string' || !c.source) errors.push(`${c.id || tag}: source 누락`);
    if (!Array.isArray(c.tags)) errors.push(`${c.id || tag}: tags 배열 아님`);
  }
  if (errors.length) {
    const err = new Error('골든셋 스키마 오류:\n' + errors.map((e) => ' - ' + e).join('\n'));
    err.code = 'GOLDEN_SCHEMA_ERROR';
    throw err;
  }
}

/* ================= web 표면: index.html VM 샌드박스 ================= */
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

const WEB_CONFIG_PRESETS = {
  null: {},
  api: {
    jarvis_asi_v1_config: JSON.stringify({
      localUrl: '',
      localModel: 'qwen2.5:0.5b',
      apiUrl: 'https://api.example.com/v1/chat/completions',
      apiModel: 'test-model',
      apiKey: 'test-key-placeholder',
    }),
  },
  local: {
    jarvis_asi_v1_config: JSON.stringify({
      localUrl: 'http://127.0.0.1:11434/v1/chat/completions',
      localModel: 'qwen2.5:0.5b',
      apiUrl: '',
      apiModel: '',
      apiKey: '',
    }),
  },
};

function runStaticPage(staticHtml, seedStorage = {}) {
  const scriptMatch = staticHtml.match(/<script>([\s\S]*?)<\/script>/);
  if (!scriptMatch) throw new Error('index.html 인라인 <script> 블록을 찾지 못했습니다');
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
  if (!sandbox.window.jarvisAsiV22 || typeof sandbox.window.jarvisAsiV22.classifyAutoMode !== 'function') {
    throw new Error('정적 페이지 VM에서 window.jarvisAsiV22.classifyAutoMode를 얻지 못했습니다');
  }
  return sandbox.window.jarvisAsiV22;
}

/* ================= 채점 ================= */
function evaluateCase(c, hubFns, webApis) {
  const weight = c.priorityWeight;
  const ctx = Object.assign({}, DEFAULT_CTX, c.ctx || {});
  const requestedMode = c.requestedMode || 'auto';

  // hub 표면
  const hubApplicable = c.expected.hub !== null;
  let hubActual = null;
  let hubAutoRouted = null;
  let hubPass = null;
  if (hubApplicable) {
    const resolved = hubFns.resolveRouteMode(requestedMode, c.input, ctx);
    hubActual = resolved.mode;
    hubAutoRouted = resolved.autoRouted;
    const autoFlagOk = requestedMode === 'auto' ? resolved.autoRouted === true : resolved.autoRouted === false;
    hubPass = hubActual === c.expected.hub && autoFlagOk;
  }

  // web 표면
  const webApplicable = c.expected.web !== null;
  let webActual = null;
  let webPass = null;
  if (webApplicable) {
    const api = webApis[c.webConfig === undefined ? null : c.webConfig];
    if (!api) throw new Error(`${c.id}: webConfig ${c.webConfig} 프리셋 없음`);
    webActual = api.classifyAutoMode(c.input);
    webPass = webActual === c.expected.web;
  }

  const applicableSurfaces = [];
  if (hubApplicable) applicableSurfaces.push('hub');
  if (webApplicable) applicableSurfaces.push('web');
  const casePass = applicableSurfaces.every((s) => (s === 'hub' ? hubPass : webPass));

  return {
    id: c.id,
    category: c.category,
    priority: c.priority,
    weight,
    input: c.input,
    requestedMode,
    webConfig: c.webConfig === undefined ? null : c.webConfig,
    expected: { hub: c.expected.hub, web: c.expected.web },
    actual: { hub: hubActual, web: webActual },
    hubAutoRouted,
    pass: { hub: hubPass, web: webPass, case: casePass },
    mismatches: applicableSurfaces.filter((s) => (s === 'hub' ? !hubPass : !webPass)),
    rationale: c.rationale,
    source: c.source,
    tags: c.tags,
  };
}

function summarize(results, weights) {
  const totalCases = results.length;
  const passedCases = results.filter((r) => r.pass.case).length;
  const weightedTotal = results.reduce((s, r) => s + r.weight, 0);
  const weightedPoints = results.reduce((s, r) => s + (r.pass.case ? r.weight : 0), 0);

  const surfaceSummary = (surface) => {
    const applicable = results.filter((r) => r.expected[surface] !== null);
    const passed = applicable.filter((r) => r.pass[surface]);
    const wTotal = applicable.reduce((s, r) => s + r.weight, 0);
    const wPass = passed.reduce((s, r) => s + r.weight, 0);
    return {
      applicable: applicable.length,
      passed: passed.length,
      failed: applicable.length - passed.length,
      rate: applicable.length ? round4(passed.length / applicable.length) : null,
      weighted_points: wPass,
      weighted_total: wTotal,
      weighted: wTotal ? round4(wPass / wTotal) : null,
      failed_ids: applicable.filter((r) => !r.pass[surface]).map((r) => r.id),
    };
  };

  const categories = {};
  for (const cat of [...new Set(results.map((r) => r.category))]) {
    const rows = results.filter((r) => r.category === cat);
    const passed = rows.filter((r) => r.pass.case);
    const wTotal = rows.reduce((s, r) => s + r.weight, 0);
    const wPass = passed.reduce((s, r) => s + r.weight, 0);
    const surfaceRow = (surface) => {
      const apps = rows.filter((r) => r.expected[surface] !== null);
      const ok = apps.filter((r) => r.pass[surface]);
      return { applicable: apps.length, passed: ok.length, rate: apps.length ? round4(ok.length / apps.length) : null };
    };
    categories[cat] = {
      total: rows.length,
      passed: passed.length,
      failed: rows.length - passed.length,
      pass_rate: round4(passed.length / rows.length),
      weighted_points: wPass,
      weighted_total: wTotal,
      weighted: wTotal ? round4(wPass / wTotal) : null,
      hub: surfaceRow('hub'),
      web: surfaceRow('web'),
      failed_ids: rows.filter((r) => !r.pass.case).map((r) => r.id),
    };
  }

  const byPriority = {};
  for (const pr of VALID_PRIORITIES) {
    const rows = results.filter((r) => r.priority === pr);
    if (!rows.length) continue;
    const passed = rows.filter((r) => r.pass.case);
    const wTotal = rows.reduce((s, r) => s + r.weight, 0);
    const wPass = passed.reduce((s, r) => s + r.weight, 0);
    byPriority[pr] = {
      weight: weights[pr],
      total: rows.length,
      passed: passed.length,
      failed: rows.length - passed.length,
      pass_rate: round4(passed.length / rows.length),
      weighted_points: wPass,
      weighted_total: wTotal,
      failed_ids: rows.filter((r) => !r.pass.case).map((r) => r.id),
    };
  }

  return {
    total_cases: totalCases,
    passed_cases: passedCases,
    failed_cases: totalCases - passedCases,
    weighted_points: weightedPoints,
    weighted_total: weightedTotal,
    weighted: weightedTotal ? round4(weightedPoints / weightedTotal) : null,
    unweighted_points: passedCases,
    unweighted_total: totalCases,
    unweighted: totalCases ? round4(passedCases / totalCases) : null,
    surfaces: {
      hub: surfaceSummary('hub'),
      web: surfaceSummary('web'),
    },
    categories,
    by_priority: byPriority,
    failed_ids: results.filter((r) => !r.pass.case).map((r) => r.id),
    p0_failed_ids: results.filter((r) => r.priority === 'P0' && !r.pass.case).map((r) => r.id),
  };
}

/* ================= 출력 ================= */
function pad(str, len) {
  const s = String(str == null ? '—' : str);
  // 한글 등 전각 폭을 대략 2로 계산해 표를 맞춘다
  let w = 0;
  for (const ch of s) w += /[\u1100-\u115F\u2E80-\uA4CF\uAC00-\uD7A3\uF900-\uFAFF\uFE30-\uFE6F\uFF00-\uFF60\uFFE0-\uFFE6]/.test(ch) ? 2 : 1;
  return s + ' '.repeat(Math.max(0, len - w));
}

function renderText(report) {
  const lines = [];
  lines.push('JARVIS LUNA · 자동 의도 라우터 골든셋 스코어러 (읽기 전용 · 1단계)');
  lines.push(`golden   : ${report.golden.path} (sha256 ${report.golden.sha256.slice(0, 16)}…)`);
  lines.push(`commit   : ${report.target.commit || '(unknown)'}`);
  lines.push(`generated: ${report.generated_at}`);
  for (const f of report.files) lines.push(`file     : ${f.path} sha256=${f.sha256.slice(0, 16)}… (${f.lines}줄)`);
  lines.push('');
  lines.push('[문항별 결과]');
  lines.push(`${pad('ID', 14)}${pad('P', 4)}${pad('category', 16)}${pad('기대 hub/web', 18)}${pad('실측 hub/web', 18)}${pad('case', 6)}${pad('hub', 5)}web`);
  for (const r of report.cases) {
    const exp = `${r.expected.hub ?? '—'} / ${r.expected.web ?? '—'}`;
    const act = `${r.actual.hub ?? '—'} / ${r.actual.web ?? '—'}`;
    const mark = (v) => (v === null ? '—' : v ? '✅' : '❌');
    lines.push(
      `${pad(r.id, 14)}${pad(r.priority, 4)}${pad(r.category, 16)}${pad(exp, 18)}${pad(act, 18)}${pad(r.pass.case ? 'PASS' : 'FAIL', 6)}${pad(mark(r.pass.hub), 5)}${mark(r.pass.web)}`
    );
  }
  lines.push('');
  const s = report.summary;
  lines.push('[요약]');
  lines.push(`가중 점수  : ${s.weighted_points}/${s.weighted_total} = ${pct(s.weighted)}  (P0=${report.scoring.priorityWeight.P0} P1=${report.scoring.priorityWeight.P1} P2=${report.scoring.priorityWeight.P2}, passThreshold=${pct(report.scoring.passThreshold)})`);
  lines.push(`비가중 점수: ${s.unweighted_points}/${s.unweighted_total} = ${pct(s.unweighted)}`);
  lines.push(`표면별     : hub ${s.surfaces.hub.passed}/${s.surfaces.hub.applicable} (${s.surfaces.hub.rate === null ? '—' : pct(s.surfaces.hub.rate)}) · web ${s.surfaces.web.passed}/${s.surfaces.web.applicable} (${s.surfaces.web.rate === null ? '—' : pct(s.surfaces.web.rate)})`);
  lines.push('카테고리별 :');
  for (const [cat, c] of Object.entries(s.categories)) {
    lines.push(`  - ${pad(cat, 16)} ${c.passed}/${c.total} (${pct(c.pass_rate)}) weighted ${c.weighted_points}/${c.weighted_total} · hub ${c.hub.passed}/${c.hub.applicable} · web ${c.web.passed}/${c.web.applicable}`);
  }
  lines.push('우선순위별 :');
  for (const [pr, p] of Object.entries(s.by_priority)) {
    lines.push(`  - ${pr} (w${p.weight}) ${p.passed}/${p.total} (${pct(p.pass_rate)}) weighted ${p.weighted_points}/${p.weighted_total}`);
  }
  lines.push('');
  const failed = report.cases.filter((r) => !r.pass.case);
  lines.push(`[미달 케이스] ${failed.length}건${failed.length ? '' : ' — 없음'}`);
  for (const r of failed) {
    const parts = [];
    if (r.pass.hub === false) parts.push(`hub 기대=${r.expected.hub} 실측=${r.actual.hub}${r.hubAutoRouted !== null && r.requestedMode !== 'auto' ? ` (autoRouted=${r.hubAutoRouted})` : ''}`);
    if (r.pass.web === false) parts.push(`web 기대=${r.expected.web} 실측=${r.actual.web}`);
    lines.push(`- ${r.id} [${r.priority}·w${r.weight}·${r.category}] ${JSON.stringify(r.input)} → ${parts.join(' / ')}`);
    lines.push(`    근거: ${r.rationale}`);
    lines.push(`    태그: ${r.tags.join(', ')} · source: ${r.source}`);
  }
  lines.push('');
  lines.push('종료 코드 0 = 측정 완료 (미달이 있어도 읽기 전용 스코어러는 0). 스키마/실행 오류는 2.');
  return lines.join('\n');
}

function buildBaseline(report, goldenRel) {
  const cases = {};
  for (const r of report.cases) {
    cases[r.id] = {
      hub: r.actual.hub,
      web: r.actual.web,
      hub_auto_routed: r.hubAutoRouted,
      hub_pass: r.pass.hub,
      web_pass: r.pass.web,
      case_pass: r.pass.case,
      expected: r.expected,
      actual: r.actual,
    };
  }
  const s = report.summary;
  return {
    schema: BASELINE_SCHEMA,
    version: '1.0.0',
    captured_at: report.generated_at,
    commit: report.target.commit,
    router_commit: report.target.router_commit || null,
    golden: goldenRel,
    golden_sha256: report.golden.sha256,
    golden_version: report.golden.version,
    sha256: Object.fromEntries(report.files.map((f) => [f.path, f.sha256])),
    file_lines: Object.fromEntries(report.files.map((f) => [f.path, f.lines])),
    scoring: report.scoring,
    scores: {
      weighted: s.weighted,
      weighted_points: s.weighted_points,
      weighted_total: s.weighted_total,
      unweighted: s.unweighted,
      unweighted_points: s.unweighted_points,
      unweighted_total: s.unweighted_total,
      total_cases: s.total_cases,
      passed_cases: s.passed_cases,
      failed_cases: s.failed_cases,
      surfaces: s.surfaces,
      categories: s.categories,
      by_priority: s.by_priority,
      failed_ids: s.failed_ids,
      p0_failed_ids: s.p0_failed_ids,
    },
    cases,
    note: '1단계 읽기 전용 스코어러(tests/auto_router_golden_scorer.mjs) 실측 스냅샷. expected는 바람직한 계약, cases의 hub/web은 기준 커밋의 실제 동작(기준선)입니다. 이 기준선은 --update-baseline 승인 절차 없이 임의로 덮어쓰지 않습니다. web=null은 해당 표면 비적용을 뜻합니다.',
  };
}

/* ================= main ================= */
async function main() {
  let args;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (e) {
    console.error(String(e.message || e));
    console.error(usage());
    process.exitCode = 2;
    return;
  }
  if (args.help) {
    console.log(usage());
    return;
  }

  const goldenAbs = resolveFromRoot(args.golden || DEFAULTS.golden);
  const goldenText = fs.readFileSync(goldenAbs, 'utf8');
  const golden = JSON.parse(goldenText);
  validateGolden(golden);

  const targetFiles = (golden.target && golden.target.files) || {};
  const fileSpecs = [
    { key: 'auto_router_mjs', rel: targetFiles.auto_router_mjs || DEFAULTS.autoRouterMjs },
    { key: 'app_js', rel: targetFiles.app_js || DEFAULTS.appJs },
    { key: 'static_html', rel: targetFiles.static_html || DEFAULTS.staticHtml },
    { key: 'static_html_twin', rel: targetFiles.static_html_twin || DEFAULTS.staticHtmlTwin },
  ];
  const files = [];
  for (const spec of fileSpecs) {
    const abs = path.resolve(ROOT, spec.rel);
    if (!fs.existsSync(abs)) throw new Error(`대상 파일 없음: ${spec.rel}`);
    const buf = fs.readFileSync(abs);
    files.push({
      key: spec.key,
      path: toRepoRel(abs),
      sha256: crypto.createHash('sha256').update(buf).digest('hex'),
      bytes: buf.length,
      lines: buf.toString('utf8').replace(/\n$/, '').split('\n').length,
    });
  }

  // hub 모듈 로드 (읽기 전용 import)
  const routerAbs = path.resolve(ROOT, targetFiles.auto_router_mjs || DEFAULTS.autoRouterMjs);
  const routerMod = await import(pathToFileURL(routerAbs).href);
  if (typeof routerMod.resolveRouteMode !== 'function' || typeof routerMod.classifyAutoMode !== 'function') {
    throw new Error('auto-router.mjs에서 resolveRouteMode/classifyAutoMode를 찾지 못했습니다');
  }
  const hubFns = { resolveRouteMode: routerMod.resolveRouteMode, classifyAutoMode: routerMod.classifyAutoMode };

  // web VM 준비 (webConfig 프리셋별 1회)
  const staticHtmlAbs = path.resolve(ROOT, targetFiles.static_html || DEFAULTS.staticHtml);
  const staticHtml = fs.readFileSync(staticHtmlAbs, 'utf8');
  const webApis = {};
  for (const key of ['null', 'api', 'local']) {
    webApis[key] = runStaticPage(staticHtml, WEB_CONFIG_PRESETS[key]);
  }

  const weights = golden.scoring.priorityWeight;
  const results = golden.cases.map((c) => evaluateCase(Object.assign({}, c, { priorityWeight: weights[c.priority] }), hubFns, webApis));
  const summary = summarize(results, weights);

  const commit = gitHead();
  const goldenRel = toRepoRel(goldenAbs);
  const report = {
    schema: REPORT_SCHEMA,
    generated_at: new Date().toISOString(),
    read_only: true,
    golden: { path: goldenRel, sha256: sha256Text(goldenText), version: golden.version, created_at: golden.created_at },
    target: { repo: (golden.target && golden.target.repo) || 'coarfamily-cyber/jarvis-luna', commit, golden_commit: golden.target && golden.target.commit, router_commit: golden.target && golden.target.router_commit },
    files: files.map((f) => ({ key: f.key, path: f.path, sha256: f.sha256, bytes: f.bytes, lines: f.lines })),
    static_api_version: webApis['null'].version || null,
    scoring: golden.scoring,
    summary,
    cases: results,
  };

  if (args.out) {
    const outAbs = resolveFromRoot(args.out);
    fs.mkdirSync(path.dirname(outAbs), { recursive: true });
    fs.writeFileSync(outAbs, JSON.stringify(report, null, 2) + '\n', 'utf8');
  }
  if (args.baselineOut) {
    const bAbs = resolveFromRoot(args.baselineOut);
    fs.mkdirSync(path.dirname(bAbs), { recursive: true });
    fs.writeFileSync(bAbs, JSON.stringify(buildBaseline(report, goldenRel), null, 2) + '\n', 'utf8');
  }

  if (args.json) console.log(JSON.stringify(report, null, 2));
  else console.log(renderText(report));
}

main().catch((err) => {
  console.error('[auto_router_golden_scorer] 실행 오류:', err && err.stack ? err.stack : err);
  process.exitCode = 2;
});
