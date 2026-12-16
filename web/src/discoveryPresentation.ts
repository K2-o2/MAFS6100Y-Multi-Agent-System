import type { Factor } from './FactorLeaderboard';

export type BenchmarkFilter = 'alpha101' | 'target-controls-v1' | 'all';

export function matchesBenchmark(factor: Factor, filter: BenchmarkFilter) {
  return filter === 'all' || (factor.benchmark_reference_set ?? 'alpha101') === filter;
}

export function benchmarkLabel(factor: Factor) {
  if (factor.benchmark_reference_set === 'target-controls-v1') return 'Mining controls';
  return factor.benchmark_reference_set ? 'Frozen baselines' : 'Alpha101 baselines';
}

// A presentation shortlist, never a change to a study's frozen admission decision.
// Use validation evidence only; later review results must not select the showcase.
export function selectHistoricalFactors(rows: Factor[], limit = 12): Factor[] {
  const ranked = rows.filter(r => {
    const c = r.comparison.validation;
    return c?.comparable && Number.isFinite(c.percentile) && c.percentile! >= 50
      && Number.isFinite(r.metrics.validation?.rank_ic);
  }).sort((a, b) => b.metrics.validation!.rank_ic! - a.metrics.validation!.rank_ic!
    || a.factor_key.localeCompare(b.factor_key));
  const seen = new Set<string>();
  return ranked.filter(r => {
    const initial = r.candidate_id.replace(/-r\d+$/, '');
    const studyPolicy = r.factor_key.slice(0, r.factor_key.lastIndexOf(':'));
    const key = `${studyPolicy}:${initial}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, Math.max(0, limit));
}

const titles: Record<string, string> = {
  'study-20261117-001:b1-c4-r2': 'Return × turnover reversal',
  'study-20261117-001:b3-c1-r2': 'Neutralized opening location',
  'study-20261118-v2-001:b1-c2-r1': 'Directional range reversal',
  'study-20261118-v2-001:b1-c3-r1': 'Volume-weighted open reversal',
  'study-20261118-v2-001:b2-c1-r1': 'Turnover-weighted close location',
  'study-20261118-v2-001:b2-c2-r3': 'Extreme-price volume imbalance',
  'study-20261118-v2-001:b2-c3-r2': 'Volume-weighted close location',
  'study-20261118-v2-001:b2-c4-r3': 'Overnight / intraday asymmetry',
  'study-20261118-v2-001:b2-c5-r2': 'Volume–range divergence',
  'study-20261118-v2-001:b3-c3-r3': 'Normalized volume–range divergence',
  'study-20261118-v2-001:b3-c5-r1': 'Turnover-weighted breakout reversal',
};
export const factorTitle = (r: Factor) => titles[`${r.logical_study_id}:${r.candidate_id}`] ?? r.theme;
export const number = (n: number | null | undefined, digits = 5) =>
  n == null || !Number.isFinite(n) ? '—' : n.toFixed(digits);
export const percent = (n: number | null | undefined) =>
  n == null || !Number.isFinite(n) ? '—' : `${(100 * n).toFixed(2)}%`;
export function admissionLabel(r: Factor) {
  if (r.library_factor_id) return 'Admitted · Alpha101';
  if (r.development_status === 'development_selected') return 'Development selected';
  if (r.retrospective_screen?.numeric_eligible) return 'Retrospective screen only';
  if (r.original_result_status === 'redundant') return 'Not selected · similarity';
  return `Not selected · ${r.original_result_status}`;
}
