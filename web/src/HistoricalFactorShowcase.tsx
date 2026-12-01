import { useState } from 'react';
import { FactorEvidence, type Factor, type LeaderboardData } from './FactorLeaderboard';
import { admissionLabel, benchmarkLabel, factorTitle, number, percent, selectHistoricalFactors } from './discoveryPresentation';

function WinsBar({ factor, phase }: { factor: Factor; phase: 'validation' | 'test' }) {
  const c = factor.comparison[phase];
  const available = c?.comparable && c.beats != null && c.baseline_count > 0;
  return <div aria-label={`${phase === 'test' ? 'Later evaluation' : 'Validation'}: ${available ? `${c.beats} of ${c.baseline_count} ${benchmarkLabel(factor)} beaten` : 'not evaluated'}`} className={`showcase-bar ${phase === 'test' ? 'review' : ''} ${available ? '' : 'unavailable'}`}>
    <span className="showcase-bar-track"><i style={{ width: available ? `${100 * c.beats! / c.baseline_count}%` : '0%' }} /></span>
    <span>{available ? `${c.beats}/${c.baseline_count}` : 'Not evaluated'}</span>
  </div>;
}

export function HistoricalFactorShowcase({ data }: { data?: LeaderboardData }) {
  const shortlist = selectHistoricalFactors(data?.rows ?? []);
  const [filter, setFilter] = useState('all');
  const [phase, setPhase] = useState<'validation' | 'test'>('validation');
  const selected = shortlist.filter(r => r.development_status === 'development_selected');
  const qualified = selected.filter(r => r.test_mark === 'qualified');
  const rows = shortlist.filter(r => filter === 'all' || (filter === 'selected'
    ? r.development_status === 'development_selected' : filter === 'qualified'
      ? r.test_mark === 'qualified' : r.development_status !== 'development_selected'));
  function download() {
    const blob = new Blob([JSON.stringify({ selection_basis: 'Validation percentile >= 50; highest validation RankIC per initial candidate; at most 12; not an admission decision',
      ranking_phase: 'validation', displayed_phase: phase, factors: rows }, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob); const a = document.createElement('a');
    a.href = url; a.download = 'historical-factor-showcase.json'; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
  return <section id="historical-factors" className="panel historical-showcase">
    <div className="discovery-section-heading">
      <div><div className="eyebrow">02 / SAVED RESEARCH RESULTS</div><h2>Historical factor showcase</h2></div>
      <span className="discovery-pill">Real archived backtests · no new model calls</span>
    </div>
    <p className="showcase-intro">A validation shortlist, with outcomes kept visible. These examples illustrate promising research and its limits; a high benchmark score alone does not imply admission or profitability.</p>
    <div className="showcase-stats">
      <div><strong>{data ? shortlist.length : '—'}</strong><span>Historical examples</span><small>Validation percentile ≥ 50</small></div>
      <div><strong>{data ? selected.length : '—'}</strong><span>Development selected</span><small>{selected.filter(r => r.policy.version.endsWith('v2')).length} under v2; older policies preserved</small></div>
      <div><strong>{data ? qualified.length : '—'}</strong><span>Passed later evaluation</span><small>Current v2 passes are historical reviews</small></div>
      <div><strong>{data ? shortlist.length - selected.length : '—'}</strong><span>High score, not selected</span><small>Similarity rejection / retrospective screen</small></div>
    </div>
    <div className="showcase-comparison">
      <div className="showcase-chart-heading"><h3>How many baselines did each factor beat?</h3>
        <div className="showcase-legend"><span><i /> Validation</span><span><i /> Later evaluation</span></div></div>
      <p>Strictly higher mean RankIC; ties are excluded from wins. Order is fixed by validation RankIC. Empty later bars mean not evaluated.</p>
      <div className="showcase-chart">
        {shortlist.map((r, i) => <a href={`#factor-example-${i}`} onClick={() => setFilter('all')} className="showcase-chart-row" key={r.factor_key}>
          <span className="showcase-chart-label"><strong>{String(i + 1).padStart(2, '0')} · {factorTitle(r)}</strong><small>{r.candidate_id} · {benchmarkLabel(r)}</small></span>
          <div><WinsBar factor={r} phase="validation" /><WinsBar factor={r} phase="test" /></div>
        </a>)}
      </div>
    </div>
    <div className="showcase-toolbar">
      <label>Show examples<select aria-label="Showcase admission filter" value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="all">All historical examples</option><option value="selected">Development selected</option>
        <option value="qualified">Passed later evaluation</option><option value="not_selected">High score, not selected</option>
      </select></label>
      <label>Card metrics<select aria-label="Showcase performance period" value={phase} onChange={e => setPhase(e.target.value as 'validation' | 'test')}>
        <option value="validation">Validation</option><option value="test">Later evaluation</option>
      </select></label>
      <button type="button" onClick={download} disabled={!rows.length}>Download displayed evidence</button>
      <span>{rows.length} of {shortlist.length} examples</span>
    </div>
    <div className="showcase-cards">
      {rows.map(r => {
        const m = r.metrics[phase]; const c = r.comparison[phase];
        const i = shortlist.findIndex(s => s.factor_key === r.factor_key);
        const isSelected = r.development_status === 'development_selected';
        return <article id={`factor-example-${i}`} className="showcase-factor" key={r.factor_key}>
          <div className="showcase-factor-top"><span className="showcase-factor-number">{String(i + 1).padStart(2, '0')}</span>
            <span className={`showcase-status ${isSelected ? 'selected' : 'not-selected'}`}>{admissionLabel(r)}</span></div>
          <h3>{factorTitle(r)}</h3><p className="showcase-factor-id">{r.candidate_id} · {r.policy.version} · {r.logical_study_id}</p>
          <div className="showcase-score"><strong>{c?.comparable ? `${c.beats}/${c.baseline_count}` : '—'}</strong>
            <span>{benchmarkLabel(r)} beaten in {phase === 'test' ? 'later evaluation' : 'validation'}<small>Percentile {c?.comparable ? number(c.percentile, 2) : '—'}</small></span></div>
          <div className="showcase-factor-metrics">
            <div><span>Mean RankIC</span><strong>{number(m?.rank_ic)}</strong></div>
            <div><span>Net return · 1 bps</span><strong className={m?.net_return != null && m.net_return < 0 ? 'negative' : ''}>{percent(m?.net_return)}</strong></div>
            <div><span>Sharpe</span><strong>{number(m?.sharpe, 3)}</strong></div>
            <div><span>Max drawdown</span><strong>{percent(m?.max_drawdown)}</strong></div>
          </div>
          <p className="showcase-similarity">Max training similarity <strong>{number(r.maximum_training_similarity, 4)}</strong>{!r.similarity_comparable && ' · incomplete'}<br />Sources: {r.source_factor_ids.join(', ') || 'None registered'}</p>
          <p className={`showcase-evaluation ${r.test_mark === 'qualified' ? 'passed' : ''}`}>
            {r.test_mark === 'not_evaluated' ? 'Later evaluation: not evaluated' : `${r.evaluation_context.independent_final_test === false ? 'Historical review' : 'Final test'}: ${r.test_mark.replaceAll('_', ' ')}`}
          </p>
          {r.retrospective_screen?.numeric_eligible && !isSelected && <p className="showcase-similarity">Archived v1 decision preserved. Passing a retrospective v2 screen does not register or admit this factor.</p>}
          <pre className="showcase-expression"><code>{r.expression}</code></pre>
          <details className="showcase-evidence"><summary>Full metrics, control & beaten baseline IDs</summary><FactorEvidence factor={r} phase={phase} /></details>
        </article>;
      })}
    </div>
    {!data && <p>Loading saved factor evidence…</p>}
    {data && !shortlist.length && <p>No saved comparable versions meet the presentation screen yet.</p>}
    <p className="process-footnote">Presentation rule: at most 12 initial candidates with validation percentile ≥ 50, keeping the highest-validation-RankIC version per candidate and frozen policy. Selection never uses later evaluation scores. Titles are short display labels; registered expressions and historical decisions are unchanged.</p>
  </section>;
}
