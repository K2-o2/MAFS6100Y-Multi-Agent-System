import test from 'node:test';
import assert from 'node:assert/strict';
import { benchmarkLabel, matchesBenchmark, selectHistoricalFactors } from '../src/discoveryPresentation.ts';

function factor(id, rankIC, overrides = {}) {
  return { factor_key: `study:policy:${id}`, candidate_id: id,
    development_status: 'development_selected',
    metrics: { validation: { rank_ic: rankIC, net_return: .01 }, test: null },
    comparison: { validation: { comparable: true, percentile: 60 }, test: null }, ...overrides };
}

test('matches the frozen benchmark set before ranking showcase evidence', () => {
  const original = factor('b1-c1-r1', .02);
  const mining = factor('b1-c2-r1', .06, { benchmark_reference_set: 'target-controls-v1' });
  const rows = [mining, original];
  assert.deepEqual(selectHistoricalFactors(rows.filter(r => matchesBenchmark(r, 'alpha101')), 1), [original]);
  assert.deepEqual(rows.filter(r => matchesBenchmark(r, 'target-controls-v1')), [mining]);
  assert.deepEqual(rows.filter(r => matchesBenchmark(r, 'all')), rows);
  assert.equal(benchmarkLabel(original), 'Alpha101 baselines');
  assert.equal(benchmarkLabel(mining), 'Mining controls');
});

test('requires finite comparable validation evidence, without a profitability gate', () => {
  const loss = factor('b1-c1-r1', .01, { metrics: { validation: { rank_ic: .01, net_return: -.1 } } });
  const missing = factor('b1-c2-r1', null);
  const low = factor('b1-c3-r1', .1, { comparison: { validation: { comparable: true, percentile: 49.99 } } });
  const noncomparable = factor('b1-c4-r1', .1, { comparison: { validation: { comparable: false, percentile: 100 } } });
  const nullPercentile = factor('b1-c5-r1', .1, { comparison: { validation: { comparable: true, percentile: null } } });
  assert.deepEqual(selectHistoricalFactors([loss, missing, low, noncomparable, nullPercentile]), [loss]);
});

test('does not select or reorder using later evaluation', () => {
  const highValidation = factor('b1-c1-r1', .02, { test_mark: 'not_qualified', metrics: { validation: { rank_ic: .02 }, test: { rank_ic: -.2 } } });
  const highReview = factor('b1-c2-r1', .01, { test_mark: 'qualified', metrics: { validation: { rank_ic: .01 }, test: { rank_ic: .9 } } });
  assert.deepEqual(selectHistoricalFactors([highReview, highValidation], 1), [highValidation]);
});

test('keeps the best measured revision per initial candidate and frozen policy', () => {
  const first = factor('b1-c1-r1', .01);
  const best = factor('b1-c1-r2', .03);
  const otherStudy = factor('b1-c1-r1', .02, { factor_key: 'other:policy:b1-c1-r1' });
  const otherPolicy = factor('b1-c1-r1', .025, { factor_key: 'study:v2:b1-c1-r1' });
  assert.deepEqual(selectHistoricalFactors([first, otherStudy, best, otherPolicy]), [best, otherPolicy, otherStudy]);
});

test('presentation never promotes a rejected design or mutates its evidence', () => {
  const rejected = factor('b1-c1-r1', .03, { development_status: 'not_selected', original_result_status: 'redundant', maximum_training_similarity: .99 });
  const before = structuredClone(rejected);
  assert.equal(selectHistoricalFactors([rejected])[0].development_status, 'not_selected');
  assert.deepEqual(rejected, before);
});

test('caps the gallery at twelve, with deterministic ties and no input reordering', () => {
  const rows = Array.from({ length: 15 }, (_, i) => factor(`b1-c${String(i).padStart(2, '0')}-r1`, .01)).reverse();
  const before = rows.map(r => r.factor_key);
  const selected = selectHistoricalFactors(rows);
  assert.equal(selected.length, 12);
  assert.equal(selected[0].candidate_id, 'b1-c00-r1');
  assert.deepEqual(rows.map(r => r.factor_key), before);
});

test('handles an empty archive and a disabled showcase limit', () => {
  assert.deepEqual(selectHistoricalFactors([]), []);
  assert.deepEqual(selectHistoricalFactors([factor('b1-c1-r1', .1)], 0), []);
});
