#!/usr/bin/env node
/**
 * JARVIS LUNA · 자동 의도 라우터 Ratchet 게이트 ID 스키마 회귀 테스트
 *
 *  1) 기본 골든셋(JL-AUTO-NNN) — 기존 동작 유지(accept)
 *  2) held-out v1(JL-HOLD-NNN)   — Ratchet 스키마 검증 통과(이전: id 형식 오류 exit 2)
 *  3) held-out v2(JL-HOLD2-NNN)  — Ratchet 스키마 검증 통과
 *  4) 알 수 없는 접두(JL-FOO-NNN) — 여전히 스키마 오류(exit 2)로 거부
 *
 * 스코어러(tests/auto_router_golden_scorer.mjs:124)의 ID 정규식과 동일 계약을 Ratchet도 지키는지 확인한다.
 */
import assert from 'node:assert/strict';
import cp from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const RATCHET = path.join(ROOT, 'tests', 'auto_router_ratchet.mjs');
const gold = (name) => path.join(ROOT, 'tests', 'golden', name);

function runRatchet(goldenAbs, baselineAbs) {
  const res = cp.spawnSync(process.execPath, [RATCHET, '--golden', goldenAbs, '--baseline', baselineAbs], {
    cwd: ROOT,
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
  });
  let report = null;
  try {
    report = JSON.parse(res.stdout || '');
  } catch (_) {
    report = null;
  }
  return { status: res.status, report, stderr: res.stderr || '' };
}

function assertAccepted(label, goldenFile, baselineFile) {
  const r = runRatchet(gold(goldenFile), gold(baselineFile));
  assert.ok(r.report, `${label}: Ratchet JSON 리포트 파싱 실패 (stderr: ${r.stderr.trim()})`);
  const schemaErrors = (r.report.reasons || []).filter((x) => /SCHEMA|INTEGRITY/.test(x.code || ''));
  assert.equal(schemaErrors.length, 0, `${label}: ID 스키마/무결성 오류가 없어야 함 → ${JSON.stringify(schemaErrors.slice(0, 3))}`);
  assert.equal(r.report.gates && r.report.gates.baseline_integrity && r.report.gates.baseline_integrity.passed, true, `${label}: 기준선 무결성 게이트 통과`);
  assert.equal(r.status, 0, `${label}: exit 0(accept) 기대, 실제 exit ${r.status}`);
  assert.equal(r.report.decision, 'accept', `${label}: decision accept 기대`);
  return r.report;
}

/* 1) 기본 골든셋(JL-AUTO) — 기존 동작 유지 */
const base = assertAccepted('golden_v1', 'auto_router_golden_v1.json', 'auto_router_baseline_v2.json');
assert.equal(`${base.after.weighted_points}/${base.after.weighted_total}`, '64/64', 'golden_v1 가중 점수 64/64 유지');

/* 2) held-out v1(JL-HOLD) — 이전에는 id 형식 오류로 exit 2 */
const hold1 = assertAccepted('heldout_v1', 'auto_router_heldout_v1.json', 'auto_router_heldout_baseline_v1.json');
assert.equal(`${hold1.before.weighted_points}/${hold1.before.weighted_total}`, '31/36', 'held-out v1 선고정 기준선 31/36 보존');
assert.ok(hold1.after.weighted_points >= hold1.before.weighted_points, 'held-out v1 가중 점수는 기준선 이상');

/* 3) held-out v2(JL-HOLD2) */
const hold2 = assertAccepted('heldout_v2', 'auto_router_heldout_v2.json', 'auto_router_heldout_baseline_v2.json');
assert.equal(`${hold2.before.weighted_points}/${hold2.before.weighted_total}`, '34/39', 'held-out v2 선고정 기준선 34/39 보존');
assert.ok(hold2.after.weighted_points >= hold2.before.weighted_points, 'held-out v2 가중 점수는 기준선 이상');

/* 4) 알 수 없는 ID 접두는 여전히 exit 2 (정규식이 과도하게 넓어지지 않았는지) */
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'jl-ratchet-id-'));
try {
  const badGolden = JSON.parse(fs.readFileSync(gold('auto_router_golden_v1.json'), 'utf8'));
  badGolden.cases[0].id = 'JL-FOO-001';
  const badPath = path.join(tmpDir, 'golden_bad_id.json');
  fs.writeFileSync(badPath, JSON.stringify(badGolden), 'utf8');
  const bad = runRatchet(badPath, gold('auto_router_baseline_v2.json'));
  assert.equal(bad.status, 2, '알 수 없는 ID 접두는 exit 2여야 함');
  assert.ok(bad.report && bad.report.decision === 'error', '알 수 없는 ID 접두는 error 판정');
  assert.ok((bad.report.reasons || []).some((x) => x.code === 'GOLDEN_SCHEMA_ERROR'), 'GOLDEN_SCHEMA_ERROR 사유 포함');
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}

console.log(
  `PASS test_auto_router_ratchet_heldout.mjs — golden_v1 ${base.after.weighted_points}/${base.after.weighted_total} accept · held-out v1 ${hold1.after.weighted_points}/${hold1.after.weighted_total} accept · held-out v2 ${hold2.after.weighted_points}/${hold2.after.weighted_total} accept · JL-FOO id exit 2`
);
