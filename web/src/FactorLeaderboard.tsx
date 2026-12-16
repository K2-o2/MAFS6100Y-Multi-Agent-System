import { useState } from 'react';
import { benchmarkLabel } from './discoveryPresentation';

export type Phase = 'train' | 'validation' | 'test';
export type MetricValues = { rank_ic?: number | null; ic?: number | null; ic_ir?: number | null;
  rank_ic_ir?: number | null; net_return?: number | null; sharpe?: number | null;
  max_drawdown?: number | null; turnover?: number | null };
export type Metrics = MetricValues & { annual?: Record<string, MetricValues> };
export type Comparison = { comparable: boolean; baseline_count: number; beats: number | null;
  ties: number | null; percentile: number | null; beaten_factor_ids: string[]; tied_factor_ids: string[] };
export type Factor = { factor_key: string; study_id: string; logical_study_id: string; candidate_id: string;
  theme: string; expression: string; control_expression?: string; mechanism: string;
  direction?: number | null;
  library_factor_id?: string;
  benchmark_id?: string | null; benchmark_reference_set?: string | null;
  source_factor_ids: string[]; development_status: string; original_result_status: string;
  policy: { version: string; horizon?: number; min_percentile?: number; similarity_limit?: number | null;
    train?: { start: string; end: string };
    validation?: { start: string; end: string }; test?: { start: string; end: string } };
  metrics: Record<Phase, Metrics | null>;
  comparison: Record<Phase, Comparison | null>; maximum_training_similarity: number | null;
  similarity_comparable: boolean; nearest_reference_id?: string; test_mark: string;
  evaluation_context: { independent_final_test?: boolean; final_window_kind?: string };
  retrospective_screen?: { numeric_eligible: boolean; policy_version: string } | null;
  control_metrics?: Partial<Record<Phase, Metrics>> | null };
export type LeaderboardData = { ranking_phase: string; comparison_metric: string;
  restored_attempts_deduplicated: boolean; rows: Factor[] };
const fmt = (n: number | null | undefined, digits = 5) => n == null ? '—' : n.toFixed(digits);
const pct = (n: number | null | undefined) => n == null ? '—' : `${(100*n).toFixed(2)}%`;
const wins = (c: Comparison | null | undefined) => !c?.comparable ? '—'
  : `${c.beats}/${c.baseline_count}${c.ties ? ` (+${c.ties} tied)` : ''}`;
const admitted = (r: Factor) => r.development_status === 'development_selected'
  || r.development_status === 'numeric_eligible' || r.retrospective_screen?.numeric_eligible;
type StudyState = { status?: string; batch?: number };
function stage(r: Factor, state?: StudyState) {
  if (r.library_factor_id) return 'Admitted · Alpha101';
  if (r.development_status === 'development_selected') return `Development selected (${r.policy.version.endsWith('v2') ? 'v2' : 'v1'})`;
  if (r.development_status === 'numeric_eligible') {
    const batch = Number(r.candidate_id.match(/^b(\d+)-/)?.[1] ?? 0);
    const finished = state?.status === 'development_complete' || (state?.batch ?? 0) > batch;
    return finished ? 'Numeric eligible · not retained' : 'Numeric eligible · pending selection';
  }
  if (r.retrospective_screen?.numeric_eligible) return 'Retrospective v2 screen · pending registration';
  return r.original_result_status;
}
function testLabel(r: Factor) {
  if (r.test_mark === 'not_evaluated') return 'Not evaluated';
  return `${r.evaluation_context.independent_final_test === false ? 'Historical review' : 'Final test'}: ${r.test_mark}`;
}

export function FactorLeaderboard({ data, studyStates = {} }: {
  data?: LeaderboardData; studyStates?: Record<string, StudyState>;
}) {
  const [phase, setPhase] = useState<Phase>('validation');
  const [filter, setFilter] = useState('selected');
  const [scope, setScope] = useState('all');
  const [query, setQuery] = useState('');
  const all = data?.rows ?? [];
  const studies = Array.from(new Map(all.map(r => [r.logical_study_id, r.policy.version])).entries());
  const rows = all.filter(r => (scope === 'all' || r.logical_study_id === scope)
    && (filter === 'all' || (filter === 'library' ? r.library_factor_id : filter === 'selected'
      ? r.development_status === 'development_selected' : admitted(r)))
    && `${r.candidate_id} ${r.theme} ${r.expression} ${r.study_id}`.toLowerCase().includes(query.toLowerCase()));
  function download() {
    const blob = new Blob([JSON.stringify({ ranking_phase: 'validation', displayed_phase: phase,
      comparison_metric: 'mean_rank_ic', factors: rows }, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob); const anchor = document.createElement('a');
    anchor.href = url; anchor.download = 'factor-leaderboard.json'; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
  return <section className="panel" style={{ padding: 24 }}>
    <h2>Factor leaderboard</h2>
    <p>{all.length} measured versions · {all.filter(r => r.development_status === 'development_selected').length} development-selected · {all.filter(r => r.development_status === 'development_selected' && r.policy.version.endsWith('v2')).length} selected under v2</p>
    <p>Wins count strictly higher mean RankIC against each study’s frozen reference set in the same period. Ties are shown separately.</p>
    <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'end', marginBottom: 16 }}>
      <label>Show metrics for<br /><select aria-label="Leaderboard performance period" value={phase} onChange={e => setPhase(e.target.value as Phase)}>
        <option value="train">Training</option><option value="validation">Validation</option><option value="test">Test / historical review</option>
      </select></label>
      <label>Admission status<br /><select aria-label="Leaderboard admission filter" value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="library">In the Factor Library</option>
        <option value="eligible">Selected / numeric eligible / retrospective screen</option>
        <option value="selected">Development selected only</option><option value="all">All measured versions</option>
      </select></label>
      <label style={{ flex: '1 1 260px', minWidth: 0, maxWidth: '100%' }}>Study<br /><select style={{ width: '100%', maxWidth: '100%' }} aria-label="Leaderboard study filter" value={scope} onChange={e => setScope(e.target.value)}>
        <option value="all">All studies</option>
        {studies.map(([id, version]) => <option key={id} value={id}>{version} · {id}</option>)}
      </select></label>
      <input style={{ flex: '1 1 220px' }} aria-label="Search factor leaderboard" value={query} onChange={e => setQuery(e.target.value)} placeholder="Search factor, study or expression" />
      <button type="button" onClick={download} disabled={!rows.length}>Download JSON</button>
    </div>
    <p>Showing {rows.length} measured versions matching these filters. Recovery attempts are counted once.</p>
    <p>Order is fixed by validation RankIC. Net returns include 1 bps one-way cost. Each study uses its frozen qualification rules.</p>
    {!rows.length && <p>No measured factors match this filter yet. In-progress candidates appear after their registered backtest completes.</p>}
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12, margin: '16px 0' }}>
      {rows.slice(0, 3).map(r => <article key={r.factor_key} style={{ padding: 16, border: '1px solid #dbe5df', borderRadius: 10 }}>
        <strong>{r.candidate_id}</strong><p>{r.theme}</p>
        <p style={{ fontSize: 24, margin: '10px 0' }}>{wins(r.comparison[phase])} <small>{benchmarkLabel(r)} beaten</small></p>
        <p>RankIC {fmt(r.metrics[phase]?.rank_ic)} · Net {pct(r.metrics[phase]?.net_return)}</p>
        <small>{stage(r, studyStates[r.study_id])}</small>
      </article>)}
    </div>
    <div style={{ overflowX: 'auto' }}><table style={{ minWidth: 1200 }}>
      <thead><tr><th>Factor</th><th>Admission</th><th>Mean RankIC</th><th>Baselines beaten</th><th>Percentile</th><th>Net return</th><th>Sharpe</th><th>Max drawdown</th><th>Training similarity</th><th>Evaluation</th></tr></thead>
      <tbody>{rows.map(r => {
        const m = r.metrics[phase]; const c = r.comparison[phase];
        return <tr key={r.factor_key}>
          <td style={{ minWidth: 220, maxWidth: 280 }}><strong>{r.candidate_id}</strong><br /><small>{r.theme}</small><br /><small>{r.logical_study_id}</small></td>
          <td>{r.library_factor_id
            ? <a href={`?view=factors&factor=${encodeURIComponent(r.library_factor_id)}`}>{stage(r, studyStates[r.study_id])}</a>
            : stage(r, studyStates[r.study_id])}</td><td>{fmt(m?.rank_ic)}</td><td>{wins(c)}<br /><small>{benchmarkLabel(r)}</small>
            {c?.comparable && <><br /><meter min={0} max={c.baseline_count} value={c.beats ?? 0}
              aria-label={`${r.candidate_id} strictly beats ${c.beats} of ${c.baseline_count} baselines`} /></>}
          </td><td>{fmt(c?.percentile, 2)}</td>
          <td style={{ color: m?.net_return != null && m.net_return < 0 ? '#a33' : undefined }}>{pct(m?.net_return)}</td>
          <td>{fmt(m?.sharpe, 3)}</td><td>{pct(m?.max_drawdown)}</td>
          <td>{fmt(r.maximum_training_similarity, 4)}{!r.similarity_comparable && ' (incomplete)'}</td><td>{testLabel(r)}</td>
        </tr>;
      })}</tbody>
    </table></div>
    {rows.map(r => <details key={r.factor_key} style={{ marginTop: 14, borderTop: '1px solid #ddd', paddingTop: 12 }}>
      <summary><strong>{r.candidate_id}</strong> · Formula, full metrics and beaten baseline IDs</summary>
      <FactorEvidence factor={r} phase={phase} />
    </details>)}
  </section>;
}


export function FactorEvidence({ factor: r, phase }: { factor: Factor; phase: Phase }) {
  return <div className="factor-evidence">
      <p><strong>Archived proposal rationale</strong> · This records the original hypothesis. The training-frozen direction below determines the effective signal used in all reported metrics.</p>
      <p>{r.mechanism}</p>
      <p>Frozen policy: {r.policy.version} · Benchmark percentile ≥ {r.policy.min_percentile ?? '—'} · Training similarity &lt; {r.policy.similarity_limit ?? '—'}. Original result: {r.original_result_status}.</p>
      <p>Training: {r.policy.train?.start} to {r.policy.train?.end} · Validation: {r.policy.validation?.start} to {r.policy.validation?.end} · Test/review: {r.policy.test?.start} to {r.policy.test?.end}</p>
      <p>Portfolio: top/bottom stock deciles with 10% NAV per leg and rebalancing every {r.policy.horizon ?? 5} trading days. One-way actual-notional cost is 1 bps.</p>
      <p>Frozen comparison set: {benchmarkLabel(r)}.</p>
      <p>Expression</p><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{r.expression}</pre>
      <p>Training-frozen direction: {r.direction ?? '—'} · Effective signal = direction × registered expression. A negative direction reverses the raw expression.</p>
      <p>Registered control</p><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{r.control_expression ?? '—'}</pre>
      <p>Source references: {r.source_factor_ids.join(', ') || 'None registered'} · Nearest training reference: {r.nearest_reference_id ?? '—'}</p>
      <p>Similarity is the training-period mean of daily absolute cross-sectional Spearman correlations. The displayed maximum is across the reference set available when this version was evaluated. Batch selection separately checks redundancy among the batch's candidates.</p>
      <div style={{ overflowX: 'auto' }}><table style={{ minWidth: 1100 }}>
        <thead><tr><th>Period</th><th>Pearson IC</th><th>RankIC</th><th>ICIR</th><th>RankICIR</th><th>Net return</th><th>Sharpe</th><th>Max drawdown</th><th>Mean daily turnover</th><th>Baselines beaten</th></tr></thead>
        <tbody>{(['train', 'validation', 'test'] as Phase[]).map(p => {
          const m = r.metrics[p]; return <tr key={p}><td>{p}</td><td>{fmt(m?.ic)}</td><td>{fmt(m?.rank_ic)}</td>
            <td>{fmt(m?.ic_ir, 4)}</td><td>{fmt(m?.rank_ic_ir, 4)}</td><td>{pct(m?.net_return)}</td>
            <td>{fmt(m?.sharpe, 3)}</td><td>{pct(m?.max_drawdown)}</td><td>{pct(m?.turnover)}</td><td>{wins(r.comparison[p])}</td></tr>;
        })}</tbody>
      </table></div>
      {!!Object.keys(r.metrics[phase]?.annual ?? {}).length && <>
        <p>Annual performance in {phase}</p>
        <div style={{ overflowX: 'auto' }}><table style={{ minWidth: 650 }}>
          <thead><tr><th>Year</th><th>RankIC</th><th>Net return</th><th>Sharpe</th><th>Max drawdown</th><th>Mean daily turnover</th></tr></thead>
          <tbody>{Object.entries(r.metrics[phase]?.annual ?? {}).map(([year, m]) => <tr key={year}>
            <td>{year}</td><td>{fmt(m.rank_ic)}</td><td>{pct(m.net_return)}</td>
            <td>{fmt(m.sharpe, 3)}</td><td>{pct(m.max_drawdown)}</td><td>{pct(m.turnover)}</td>
          </tr>)}</tbody>
        </table></div>
      </>}
      {r.control_metrics?.validation && <p>Control validation: RankIC {fmt(r.control_metrics.validation.rank_ic)} · Net return {pct(r.control_metrics.validation.net_return)}</p>}
      <p>Strictly beaten in {phase}: {r.comparison[phase]?.beaten_factor_ids.join(', ') || 'None / not comparable'}.</p>
      {!!r.comparison[phase]?.tied_factor_ids.length && <p>Tied: {r.comparison[phase]?.tied_factor_ids.join(', ')}.</p>}
      {r.evaluation_context.independent_final_test === false && <p>The final window was previously opened; these results are a historical review.</p>}
  </div>;
}
