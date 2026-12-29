#!/usr/bin/env node
/**
 * JARVIS LUNA · 자동 의도 라우터 Ratchet 게이트 (읽기 전용 · 2단계)
 *
 * 목적: 자동 의도 라우터 규칙(auto-router.mjs · index.html)을 바꾼 뒤,
 *       1단계에서 실측한 기준선(baseline) 대비 "하나라도 나빠지면" 변경을 거부한다.
 *       코드를 고치지 않는 읽기 전용 게이트이며, 종료 코드로만 판정한다.
 *
 * 판정 (brief 2단계):
 *   ① 기준선 파일/스키마 무결성
 *   ② 이전 통과 문항 회귀 0건 (1건이라도 깨지면 reject)
 *   ③ P0 회귀 0건
 *   ④ 가중 점수 하락 0
 *   ⑤ 카테고리 점수 하락 0
 *
 * 종료 코드:
 *   0 = accept (모든 게이트 통과)
 *   1 = reject (회귀·점수 하락 발견)
 *   2 = 실행 오류 (파일 없음 / JSON·스키마·무결성 오류 / 스코어러 실패)
 *
 * 사용 예:
 *   node tests/auto_router_ratchet.mjs \
 *     --golden tests/golden/auto_router_golden_v1.json \
 *     --baseline tests/golden/auto_router_baseline_v1.json \
 *     --out tests/golden/auto_router_ratchet_report.json
 *
 *   --golden, --baseline 생략 시: tests/golden/auto_router_golden_v1.json,
 *   그리고 tests/golden/auto_router_baseline_v<가장 큰 번호>.json 을 사용합니다.
 *   --out 생략 시: JSON 리포트는 stdout으로만 출력합니다.
 */
import cp from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPORT_SCHEMA = 'jarvis-luna-auto-router-ratchet-v1';
const GOLDEN_SCHEMA = 'jarvis-luna-auto-router-golden-v1';
const BASELINE_SCHEMA = 'jarvis-luna-auto-router-baseline-v1';
const SCORER_SCHEMA = 'jarvis-luna-auto-router-score-v1';
const VALID_MODES = ['rules', 'relay', 'api', 'local', 'agents'];
const VALID_PRIORITIES = ['P0', 'P1', 'P2'];
const VALID_CATEGORIES = ['rules_system', 'relay_work', 'url_api', 'local_llm', 'natural_agents', 'manual_mode', 'empty'];
const DEFAULTS = {
  golden: 'tests/golden/auto_router_golden_v1.json',
  baselineDir: 'tests/golden',
  scorer: 'tests/auto_router_golden_scorer.mjs',
};

/* ================= 유틸 ================= */
function round4(n) {
  return Math.round(n * 10000) / 10000;
}

function sha256Text(text) {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex');
}

function sha256File(absPath) {
  return crypto.createHash('sha256').update(fs.readFileSync(absPath)).digest('hex');
}

function resolveInputPath(p) {
  if (path.isAbsolute(p)) return p;
  const fromCwd = path.resolve(process.cwd(), p);
  if (fs.existsSync(fromCwd)) return fromCwd;
  return path.resolve(ROOT, p);
}

function toRepoRel(absPath) {
  const rel = path.relative(ROOT, absPath);
  if (!rel || rel.startsWith('..')) return absPath;
  return rel.split(path.sep).join('/');
}

function findDefaultBaseline() {
  const dir = path.join(ROOT, DEFAULTS.baselineDir);
  let best = null;
  if (fs.existsSync(dir)) {
    for (const f of fs.readdirSync(dir)) {
      const m = f.match(/^auto_router_baseline_v(\d+)\.json$/);
      if (!m) continue;
      const n = Number(m[1]);
      if (!best || n > best.n) best = { n, file: path.join(dir, f) };
    }
  }
  return best ? best.file : path.join(dir, 'auto_router_baseline_v1.json');
}

/* ================= CLI ================= */
function parseArgs(argv) {
  const args = { golden: null, baseline: null, out: null, help: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--golden') args.golden = argv[++i];
    else if (a === '--baseline') args.baseline = argv[++i];
    else if (a === '--out') args.out = argv[++i];
    else if (a === '--help' || a === '-h') args.help = true;
    else throw new Error(`알 수 없는 인자: ${a}`);
  }
  return args;
}

function usage() {
  return [
    '사용법: node tests/auto_router_ratchet.mjs [옵션]',
    '  --golden <path>    골든셋 JSON (기본 tests/golden/auto_router_golden_v1.json)',
    '  --baseline <path>  기준선 JSON (기본 tests/golden/auto_router_baseline_v<최신번호>.json)',
    '  --out <path>       JSON 리포트 저장 경로',
    '  --help             이 도움말',
    '종료 코드: 0=accept, 1=reject(회귀/점수하락), 2=실행오류(파일/스키마/무결성)',
  ].join('\n');
}

/* ================= 스키마·무결성 검증 ================= */
function validateGolden(golden, errors) {
  if (!golden || typeof golden !== 'object' || Array.isArray(golden)) {
    errors.push('골든셋이 JSON 객체가 아닙니다');
    return false;
  }
  if (golden.schema !== GOLDEN_SCHEMA) errors.push(`golden.schema 불일치: 기대 ${GOLDEN_SCHEMA}, 실제 ${golden.schema}`);
  if (!Array.isArray(golden.cases) || golden.cases.length === 0) {
    errors.push('golden.cases 배열 누락/빈 배열');
    return false;
  }
  const weights = golden.scoring && golden.scoring.priorityWeight;
  if (!weights || typeof weights !== 'object') errors.push('golden.scoring.priorityWeight 누락');
  else for (const p of VALID_PRIORITIES) {
    if (!(typeof weights[p] === 'number' && weights[p] > 0)) errors.push(`priorityWeight.${p} 누락/비정상`);
  }
  const seen = new Set();
  golden.cases.forEach((c, idx) => {
    const tag = `golden.cases[${idx}]`;
    if (!c || typeof c !== 'object') { errors.push(`${tag}: 객체 아님`); return; }
    // 기본 골든셋은 JL-AUTO-NNN, 분리 측정용 held-out 확장셋은 JL-HOLD-NNN / JL-HOLD2-NNN (스코어러 정규식과 동일)
    if (typeof c.id !== 'string' || !/^JL-(?:AUTO|HOLD2?)-\d{3}$/.test(c.id)) errors.push(`${tag}: id 형식 오류 (JL-AUTO-NNN 또는 JL-HOLD-NNN / JL-HOLD2-NNN)`);
    else if (seen.has(c.id)) errors.push(`${tag}: 중복 id ${c.id}`);
    else seen.add(c.id);
    if (!VALID_CATEGORIES.includes(c.category)) errors.push(`${c.id || tag}: category 오류 (${c.category})`);
    if (!VALID_PRIORITIES.includes(c.priority)) errors.push(`${c.id || tag}: priority 오류 (${c.priority})`);
    if (!c.expected || typeof c.expected !== 'object') errors.push(`${c.id || tag}: expected 누락`);
    else {
      for (const s of ['hub', 'web']) {
        const v = c.expected[s];
        if (v !== null && !VALID_MODES.includes(v)) errors.push(`${c.id || tag}: expected.${s} 오류 (${v})`);
      }
      if (c.expected.hub === null && c.expected.web === null) errors.push(`${c.id || tag}: expected.hub/web 둘 다 null`);
    }
  });
  return errors.length === 0;
}

function validateBaseline(baseline, golden, goldenSha, errors) {
  if (!baseline || typeof baseline !== 'object' || Array.isArray(baseline)) {
    errors.push('기준선이 JSON 객체가 아닙니다');
    return false;
  }
  if (baseline.schema !== BASELINE_SCHEMA) errors.push(`baseline.schema 불일치: 기대 ${BASELINE_SCHEMA}, 실제 ${baseline.schema}`);
  if (typeof baseline.captured_at !== 'string' || !baseline.captured_at) errors.push('baseline.captured_at 누락');
  if (!baseline.scores || typeof baseline.scores !== 'object') errors.push('baseline.scores 누락');
  if (!baseline.cases || typeof baseline.cases !== 'object' || Array.isArray(baseline.cases)) {
    errors.push('baseline.cases 객체 누락');
    return false;
  }
  if (!baseline.sha256 || typeof baseline.sha256 !== 'object' || Array.isArray(baseline.sha256)) errors.push('baseline.sha256 맵 누락');
  else for (const [k, v] of Object.entries(baseline.sha256)) {
    if (typeof v !== 'string' || !/^[0-9a-f]{64}$/.test(v)) errors.push(`baseline.sha256[${k}] 형식 오류`);
  }
  if (baseline.golden_sha256 !== goldenSha) {
    errors.push(`baseline.golden_sha256 불일치: 기준선 ${baseline.golden_sha256} ≠ 현재 골든셋 ${goldenSha}`);
  }

  const goldenIds = golden.cases.map((c) => c.id);
  const goldenIdSet = new Set(goldenIds);
  for (const id of goldenIds) if (!(id in baseline.cases)) errors.push(`기준선에 골든 문항 누락: ${id}`);
  for (const id of Object.keys(baseline.cases)) if (!goldenIdSet.has(id)) errors.push(`기준선에 골든셋 외 문항 존재: ${id}`);

  const weights = (golden.scoring && golden.scoring.priorityWeight) || {};
  let passedCases = 0;
  let weightedPoints = 0;
  let weightedTotal = 0;
  for (const c of golden.cases) {
    const b = baseline.cases[c.id];
    if (!b || typeof b !== 'object') { errors.push(`${c.id}: 기준선 항목 객체 아님`); continue; }
    const w = weights[c.priority] || 0;
    weightedTotal += w;
    if (!b.expected || b.expected.hub !== c.expected.hub || b.expected.web !== c.expected.web) {
      errors.push(`${c.id}: 기준선 expected가 골든셋 expected와 다름`);
    }
    const actualHub = b.actual ? b.actual.hub : b.hub;
    const actualWeb = b.actual ? b.actual.web : b.web;
    const passHub = b.hub_pass;
    const passWeb = b.web_pass;

    if (c.expected.hub !== null) {
      if (!VALID_MODES.includes(actualHub)) errors.push(`${c.id}.hub: 기준선 actual 모드 오류 (${actualHub})`);
      if (typeof passHub !== 'boolean') errors.push(`${c.id}.hub: hub_pass 불리언 아님`);
      else if (passHub !== (actualHub === c.expected.hub)) errors.push(`${c.id}.hub: hub_pass(${passHub})가 actual(${actualHub}) vs expected(${c.expected.hub})와 불일치`);
    } else if (passHub !== null && passHub !== undefined) {
      errors.push(`${c.id}.hub: 비적용 표면인데 hub_pass=${passHub}`);
    }
    if (c.expected.web !== null) {
      if (!VALID_MODES.includes(actualWeb)) errors.push(`${c.id}.web: 기준선 actual 모드 오류 (${actualWeb})`);
      if (typeof passWeb !== 'boolean') errors.push(`${c.id}.web: web_pass 불리언 아님`);
      else if (passWeb !== (actualWeb === c.expected.web)) errors.push(`${c.id}.web: web_pass(${passWeb})가 actual(${actualWeb}) vs expected(${c.expected.web})와 불일치`);
    } else if (passWeb !== null && passWeb !== undefined) {
      errors.push(`${c.id}.web: 비적용 표면인데 web_pass=${passWeb}`);
    }

    const expectedCasePass = (c.expected.hub === null || passHub === true) && (c.expected.web === null || passWeb === true);
    if (typeof b.case_pass !== 'boolean') errors.push(`${c.id}: case_pass 불리언 아님`);
    else if (b.case_pass !== expectedCasePass) errors.push(`${c.id}: case_pass(${b.case_pass})가 표면 결과(${expectedCasePass})와 불일치`);
    if (expectedCasePass) {
      passedCases += 1;
      weightedPoints += w;
    }
  }

  const s = baseline.scores || {};
  const totalCases = golden.cases.length;
  if (s.total_cases !== totalCases) errors.push(`baseline.scores.total_cases(${s.total_cases}) ≠ ${totalCases}`);
  if (s.passed_cases !== passedCases) errors.push(`baseline.scores.passed_cases(${s.passed_cases}) ≠ 재계산(${passedCases})`);
  if (s.failed_cases !== totalCases - passedCases) errors.push(`baseline.scores.failed_cases(${s.failed_cases}) ≠ 재계산(${totalCases - passedCases})`);
  if (s.weighted_total !== weightedTotal) errors.push(`baseline.scores.weighted_total(${s.weighted_total}) ≠ 재계산(${weightedTotal})`);
  if (s.weighted_points !== weightedPoints) errors.push(`baseline.scores.weighted_points(${s.weighted_points}) ≠ 재계산(${weightedPoints})`);
  if (s.unweighted_points !== passedCases) errors.push(`baseline.scores.unweighted_points(${s.unweighted_points}) ≠ 재계산(${passedCases})`);
  if (s.unweighted_total !== totalCases) errors.push(`baseline.scores.unweighted_total(${s.unweighted_total}) ≠ ${totalCases}`);
  if (weightedTotal > 0 && s.weighted !== round4(weightedPoints / weightedTotal)) {
    errors.push(`baseline.scores.weighted(${s.weighted}) ≠ 재계산(${round4(weightedPoints / weightedTotal)})`);
  }
  if (s.categories && typeof s.categories === 'object') {
    for (const c of golden.cases) {
      const cat = s.categories[c.category];
      if (!cat) { errors.push(`baseline.scores.categories.${c.category} 누락`); break; }
    }
  } else {
    errors.push('baseline.scores.categories 누락');
  }
  return errors.length === 0;
}

function validateScorerReport(afterReport, golden, errors) {
  if (!afterReport || typeof afterReport !== 'object') { errors.push('스코어러 출력이 JSON 객체가 아닙니다'); return false; }
  if (afterReport.schema !== SCORER_SCHEMA) errors.push(`스코어러 리포트 schema 불일치: ${afterReport.schema}`);
  if (!Array.isArray(afterReport.cases)) { errors.push('스코어러 리포트 cases 배열 누락'); return false; }
  const byId = new Map();
  for (const c of afterReport.cases) {
    if (!c || typeof c.id !== 'string') { errors.push('스코어러 리포트 case.id 누락'); continue; }
    byId.set(c.id, c);
  }
  for (const c of golden.cases) {
    const a = byId.get(c.id);
    if (!a) { errors.push(`스코어러 리포트에 문항 누락: ${c.id}`); continue; }
    if (!a.actual || !a.pass) errors.push(`${c.id}: 스코어러 case actual/pass 누락`);
  }
  const s = afterReport.summary;
  if (!s || typeof s !== 'object') errors.push('스코어러 리포트 summary 누락');
  else {
    for (const k of ['weighted_points', 'weighted_total', 'passed_cases', 'failed_cases', 'total_cases']) {
      if (typeof s[k] !== 'number') errors.push(`스코어러 summary.${k} 누락/숫자 아님`);
    }
    if (!s.categories || typeof s.categories !== 'object') errors.push('스코어러 summary.categories 누락');
  }
  return errors.length === 0;
}

/* ================= 비교 ================= */
function runScorer(goldenAbs) {
  const scorerPath = path.join(ROOT, DEFAULTS.scorer);
  if (!fs.existsSync(scorerPath)) throw new Error(`스코어러 없음: ${toRepoRel(scorerPath)}`);
  const res = cp.spawnSync(process.execPath, [scorerPath, '--golden', goldenAbs, '--json'], {
    cwd: ROOT,
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
  });
  if (res.error) throw new Error(`스코어러 실행 실패: ${res.error.message}`);
  if (res.status !== 0) {
    const detail = (res.stderr || res.stdout || '').trim().split('\n').slice(-8).join(' | ');
    throw new Error(`스코어러 종료 코드 ${res.status}: ${detail}`);
  }
  let report;
  try {
    report = JSON.parse(res.stdout);
  } catch (e) {
    throw new Error(`스코어러 JSON 파싱 실패: ${e.message}`);
  }
  return report;
}

function compare(baseline, afterReport, golden) {
  const epsRaw = golden.scoring && typeof golden.scoring.regressionEpsilon === 'number'
    ? golden.scoring.regressionEpsilon
    : baseline.scoring && typeof baseline.scoring.regressionEpsilon === 'number'
      ? baseline.scoring.regressionEpsilon
      : 0;
  const eps = Number.isFinite(epsRaw) ? epsRaw : 0;

  const afterById = new Map(afterReport.cases.map((c) => [c.id, c]));
  const weights = golden.scoring.priorityWeight;
  const diffs = [];
  const regressedSurfaces = [];
  const regressedCases = [];
  const p0RegressedCases = [];
  const improvements = [];
  let beforePassed = 0;
  let afterPassed = 0;
  let beforeWeighted = 0;
  let afterWeighted = 0;
  let totalWeight = 0;

  for (const c of golden.cases) {
    const b = baseline.cases[c.id];
    const a = afterById.get(c.id);
    const w = weights[c.priority] || 0;
    totalWeight += w;
    if (b.case_pass) { beforePassed += 1; beforeWeighted += w; }
    if (a.pass.case) { afterPassed += 1; afterWeighted += w; }

    for (const s of ['hub', 'web']) {
      if (c.expected[s] === null) continue;
      const bPass = b[s === 'hub' ? 'hub_pass' : 'web_pass'];
      const bMode = b.actual ? b.actual[s] : b[s];
      const aPass = a.pass[s];
      const aMode = a.actual[s];
      if (bMode !== aMode || bPass !== aPass) {
        const change = bPass === false && aPass === true ? 'fixed' : bPass === true && aPass === false ? 'regressed' : 'changed';
        diffs.push({
          id: c.id,
          priority: c.priority,
          category: c.category,
          surface: s,
          expected: c.expected[s],
          before_mode: bMode,
          after_mode: aMode,
          before_pass: bPass,
          after_pass: aPass,
          change,
        });
      }
      if (bPass === true && aPass === false) {
        regressedSurfaces.push({
          id: c.id,
          priority: c.priority,
          category: c.category,
          surface: s,
          expected: c.expected[s],
          before_mode: bMode,
          after_mode: aMode,
        });
      }
    }

    if (b.case_pass === false && a.pass.case === true) {
      improvements.push({
        id: c.id,
        priority: c.priority,
        category: c.category,
        before: { hub: b.actual.hub, web: b.actual.web },
        after: { hub: a.actual.hub, web: a.actual.web },
      });
    }
    if (b.case_pass === true && a.pass.case === false) {
      regressedCases.push({ id: c.id, priority: c.priority, category: c.category });
      if (c.priority === 'P0') p0RegressedCases.push(c.id);
    }
  }

  const beforePoints = baseline.scores.weighted_points;
  const beforeTotal = baseline.scores.weighted_total;
  const afterPoints = afterReport.summary.weighted_points;
  const afterTotal = afterReport.summary.weighted_total;
  const beforeRatio = beforeTotal ? beforePoints / beforeTotal : 0;
  const afterRatio = afterTotal ? afterPoints / afterTotal : 0;
  const weightedDrop = afterRatio < beforeRatio - eps;

  const beforeCats = (baseline.scores && baseline.scores.categories) || {};
  const afterCats = (afterReport.summary && afterReport.summary.categories) || {};
  const catNames = [...new Set([...Object.keys(beforeCats), ...Object.keys(afterCats)])];
  const categoryRows = [];
  const categoryDrops = [];
  for (const cat of catNames) {
    const bc = beforeCats[cat];
    const ac = afterCats[cat];
    if (!bc || !ac) {
      const row = {
        category: cat,
        before_weighted: bc ? bc.weighted : null,
        after_weighted: ac ? ac.weighted : null,
        before_points: bc ? bc.weighted_points : null,
        before_total: bc ? bc.weighted_total : null,
        after_points: ac ? ac.weighted_points : null,
        after_total: ac ? ac.weighted_total : null,
        dropped: false,
        missing: !bc ? 'before' : 'after',
      };
      categoryRows.push(row);
      continue;
    }
    const bRatio = bc.weighted_total ? bc.weighted_points / bc.weighted_total : 0;
    const aRatio = ac.weighted_total ? ac.weighted_points / ac.weighted_total : 0;
    const dropped = aRatio < bRatio - eps;
    const row = {
      category: cat,
      before_weighted: round4(bRatio),
      after_weighted: round4(aRatio),
      before_points: bc.weighted_points,
      before_total: bc.weighted_total,
      after_points: ac.weighted_points,
      after_total: ac.weighted_total,
      dropped,
    };
    categoryRows.push(row);
    if (dropped) categoryDrops.push(row);
  }

  const reasons = [];
  for (const r of regressedSurfaces) {
    reasons.push({
      code: 'REGRESSION',
      message: `${r.id} [${r.priority}·${r.category}] ${r.surface} 회귀: ${r.before_mode}(PASS) → ${r.after_mode}(FAIL, 기대 ${r.expected})`,
      id: r.id,
      surface: r.surface,
    });
  }
  for (const id of p0RegressedCases) {
    const c = golden.cases.find((x) => x.id === id);
    reasons.push({
      code: 'P0_REGRESSION',
      message: `${id} [P0] 이전 통과 문항이 실패로 바뀜`,
      id,
      priority: 'P0',
      input: c ? c.input : null,
      expected: c ? c.expected : null,
    });
  }
  if (weightedDrop) {
    reasons.push({
      code: 'WEIGHTED_SCORE_DROP',
      message: `가중 점수 하락: ${beforePoints}/${beforeTotal} (${round4(beforeRatio)}) → ${afterPoints}/${afterTotal} (${round4(afterRatio)})`,
      before_weighted: round4(beforeRatio),
      after_weighted: round4(afterRatio),
      epsilon: eps,
    });
  }
  for (const d of categoryDrops) {
    reasons.push({
      code: 'CATEGORY_SCORE_DROP',
      message: `카테고리 점수 하락 [${d.category}]: ${d.before_points}/${d.before_total} (${d.before_weighted}) → ${d.after_points}/${d.after_total} (${d.after_weighted})`,
      category: d.category,
      before_weighted: d.before_weighted,
      after_weighted: d.after_weighted,
    });
  }

  return {
    gates: {
      regression: {
        passed: regressedSurfaces.length === 0 && regressedCases.length === 0,
        regressed_surface_count: regressedSurfaces.length,
        regressed_case_count: regressedCases.length,
        regressed_surfaces: regressedSurfaces,
        regressed_cases: regressedCases,
      },
      p0_regression: {
        passed: p0RegressedCases.length === 0,
        regressed_count: p0RegressedCases.length,
        regressed_ids: p0RegressedCases,
      },
      weighted_score: {
        passed: !weightedDrop,
        before_points: beforePoints,
        before_total: beforeTotal,
        before_weighted: round4(beforeRatio),
        after_points: afterPoints,
        after_total: afterTotal,
        after_weighted: round4(afterRatio),
        delta_points: afterPoints - beforePoints,
        epsilon: eps,
      },
      category_score: {
        passed: categoryDrops.length === 0,
        drop_count: categoryDrops.length,
        categories: categoryRows,
      },
    },
    reasons,
    diffs,
    improvements,
    before: {
      weighted: baseline.scores.weighted,
      weighted_points: beforePoints,
      weighted_total: beforeTotal,
      unweighted: baseline.scores.unweighted,
      unweighted_points: baseline.scores.unweighted_points,
      unweighted_total: baseline.scores.unweighted_total,
      passed_cases: beforePassed,
      failed_cases: golden.cases.length - beforePassed,
      failed_ids: baseline.scores.failed_ids || [],
      p0_failed_ids: baseline.scores.p0_failed_ids || [],
    },
    after: {
      weighted: afterReport.summary.weighted,
      weighted_points: afterPoints,
      weighted_total: afterTotal,
      unweighted: afterReport.summary.unweighted,
      unweighted_points: afterReport.summary.unweighted_points,
      unweighted_total: afterReport.summary.unweighted_total,
      passed_cases: afterPassed,
      failed_cases: golden.cases.length - afterPassed,
      failed_ids: afterReport.summary.failed_ids || [],
      p0_failed_ids: afterReport.summary.p0_failed_ids || [],
    },
    weighted_total_check: totalWeight,
  };
}

/* ================= 출력 ================= */
function emit(report, outAbs) {
  const json = JSON.stringify(report, null, 2) + '\n';
  if (outAbs) {
    fs.mkdirSync(path.dirname(outAbs), { recursive: true });
    fs.writeFileSync(outAbs, json, 'utf8');
  }
  process.stdout.write(json);
}

function errorReport(base, reasons) {
  return Object.assign(base, {
    decision: 'error',
    exit_code: 2,
    reasons,
  });
}

/* ================= main ================= */
function main() {
  let args;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (e) {
    const report = errorReport({
      schema: REPORT_SCHEMA,
      generated_at: new Date().toISOString(),
      root: ROOT,
    }, [{ code: 'ARG_ERROR', message: String(e.message || e) }]);
    report.usage = usage();
    emit(report, null);
    process.exitCode = 2;
    return;
  }
  if (args.help) {
    console.log(usage());
    return;
  }

  const goldenAbs = args.golden ? resolveInputPath(args.golden) : path.resolve(ROOT, DEFAULTS.golden);
  const baselineAbs = args.baseline ? resolveInputPath(args.baseline) : findDefaultBaseline();
  const outAbs = args.out ? path.resolve(process.cwd(), args.out) : null;

  const base = {
    schema: REPORT_SCHEMA,
    generated_at: new Date().toISOString(),
    root: ROOT,
    read_only: true,
    golden: { path: toRepoRel(goldenAbs), abs_path: goldenAbs },
    baseline: { path: toRepoRel(baselineAbs), abs_path: baselineAbs },
    gates: {
      baseline_integrity: { passed: false, errors: [] },
    },
  };

  // 1) 파일 로드
  const loadReasons = [];
  let goldenText = null;
  let golden = null;
  let baselineText = null;
  let baseline = null;
  if (!fs.existsSync(goldenAbs)) loadReasons.push({ code: 'GOLDEN_FILE_NOT_FOUND', message: `골든셋 파일 없음: ${goldenAbs}` });
  else {
    try {
      goldenText = fs.readFileSync(goldenAbs, 'utf8');
      golden = JSON.parse(goldenText);
    } catch (e) {
      loadReasons.push({ code: 'GOLDEN_LOAD_ERROR', message: `골든셋 로드/JSON 오류: ${e.message}` });
    }
  }
  if (!fs.existsSync(baselineAbs)) loadReasons.push({ code: 'BASELINE_FILE_NOT_FOUND', message: `기준선 파일 없음: ${baselineAbs}` });
  else {
    try {
      baselineText = fs.readFileSync(baselineAbs, 'utf8');
      baseline = JSON.parse(baselineText);
    } catch (e) {
      loadReasons.push({ code: 'BASELINE_LOAD_ERROR', message: `기준선 로드/JSON 오류: ${e.message}` });
    }
  }
  if (goldenText !== null) base.golden.sha256 = sha256Text(goldenText);
  if (baselineText !== null) base.baseline.sha256 = sha256Text(baselineText);
  if (baseline && baseline.schema) base.baseline.schema = baseline.schema;
  if (baseline && baseline.captured_at) base.baseline.captured_at = baseline.captured_at;
  if (baseline && baseline.commit) base.baseline.commit = baseline.commit;
  if (baseline && baseline.version) base.baseline.version = baseline.version;
  if (baseline && baseline.golden) base.baseline.golden = baseline.golden;
  if (golden && golden.version) base.golden.version = golden.version;
  if (golden && Array.isArray(golden.cases)) base.golden.case_count = golden.cases.length;

  if (loadReasons.length) {
    emit(errorReport(base, loadReasons), outAbs);
    process.exitCode = 2;
    return;
  }

  // 2) 골든셋 스키마 검증
  const goldenErrors = [];
  const goldenOk = validateGolden(golden, goldenErrors);
  if (!goldenOk) {
    base.gates.baseline_integrity = { passed: false, errors: goldenErrors };
    emit(errorReport(base, goldenErrors.map((msg) => ({ code: 'GOLDEN_SCHEMA_ERROR', message: msg }))), outAbs);
    process.exitCode = 2;
    return;
  }

  // 3) 기준선 파일/스키마 무결성 검사
  const integrityErrors = [];
  const integrityOk = validateBaseline(baseline, golden, base.golden.sha256, integrityErrors);
  base.gates.baseline_integrity = {
    passed: integrityOk,
    errors: integrityErrors,
    golden_sha256_match: baseline.golden_sha256 === base.golden.sha256,
    expected_case_count: golden.cases.length,
    baseline_case_count: baseline.cases ? Object.keys(baseline.cases).length : 0,
  };
  base.before = {
    weighted: baseline.scores ? baseline.scores.weighted : null,
    weighted_points: baseline.scores ? baseline.scores.weighted_points : null,
    weighted_total: baseline.scores ? baseline.scores.weighted_total : null,
    unweighted: baseline.scores ? baseline.scores.unweighted : null,
    unweighted_points: baseline.scores ? baseline.scores.unweighted_points : null,
    unweighted_total: baseline.scores ? baseline.scores.unweighted_total : null,
    passed_cases: baseline.scores ? baseline.scores.passed_cases : null,
    failed_cases: baseline.scores ? baseline.scores.failed_cases : null,
    failed_ids: baseline.scores ? baseline.scores.failed_ids : null,
    p0_failed_ids: baseline.scores ? baseline.scores.p0_failed_ids : null,
  };
  if (!integrityOk) {
    emit(errorReport(base, integrityErrors.map((msg) => ({ code: 'BASELINE_INTEGRITY_ERROR', message: msg }))), outAbs);
    process.exitCode = 2;
    return;
  }

  // 4) 현재 코드로 스코어러 실행
  let afterReport;
  try {
    afterReport = runScorer(goldenAbs);
  } catch (e) {
    emit(errorReport(base, [{ code: 'SCORER_ERROR', message: String(e.message || e) }]), outAbs);
    process.exitCode = 2;
    return;
  }
  const scorerErrors = [];
  if (!validateScorerReport(afterReport, golden, scorerErrors)) {
    base.gates.after_report_integrity = { passed: false, errors: scorerErrors };
    emit(errorReport(base, scorerErrors.map((msg) => ({ code: 'SCORER_REPORT_ERROR', message: msg }))), outAbs);
    process.exitCode = 2;
    return;
  }
  base.gates.after_report_integrity = { passed: true, errors: [] };

  // 5) 비교·판정
  const cmp = compare(baseline, afterReport, golden);
  const fileShaBefore = baseline.sha256 || {};
  const fileShaAfter = {};
  for (const f of afterReport.files || []) fileShaAfter[f.path] = f.sha256;
  const changedFiles = [];
  for (const p of new Set([...Object.keys(fileShaBefore), ...Object.keys(fileShaAfter)])) {
    if (fileShaBefore[p] !== fileShaAfter[p]) changedFiles.push({ path: p, before: fileShaBefore[p] || null, after: fileShaAfter[p] || null });
  }

  const decision = cmp.reasons.length === 0 ? 'accept' : 'reject';
  const exitCode = decision === 'accept' ? 0 : 1;
  const report = Object.assign(base, {
    decision,
    exit_code: exitCode,
    gates: Object.assign(base.gates, cmp.gates),
    reasons: cmp.reasons,
    before: Object.assign(base.before, cmp.before),
    after: Object.assign({}, cmp.after, { scorer_commit: (afterReport.target && afterReport.target.commit) || null }),
    diffs: cmp.diffs,
    improvements: cmp.improvements,
    file_sha256: {
      before: fileShaBefore,
      after: fileShaAfter,
      changed: changedFiles,
      note: '대상 파일 sha256 변경은 정보용입니다. 기준선 갱신은 승인 후 별도로 수행합니다.',
    },
    note: 'Ratchet 게이트(읽기 전용). 기준선 실측 대비 ① 이전 통과 문항 회귀 ② P0 회귀 ③ 가중 점수 하락 ④ 카테고리 점수 하락 중 하나라도 있으면 reject(exit 1). 스키마/파일/실행 오류는 exit 2.',
  });
  emit(report, outAbs);
  process.exitCode = exitCode;
}

try {
  main();
} catch (err) {
  const report = {
    schema: REPORT_SCHEMA,
    generated_at: new Date().toISOString(),
    decision: 'error',
    exit_code: 2,
    reasons: [{ code: 'UNEXPECTED_ERROR', message: String(err && err.stack ? err.stack : err) }],
  };
  process.stdout.write(JSON.stringify(report, null, 2) + '\n');
  process.exitCode = 2;
}
