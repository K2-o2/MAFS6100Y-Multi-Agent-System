import { useEffect, useState } from 'react';
import { FactorLeaderboard, type LeaderboardData } from './FactorLeaderboard';
import { DiscoveryProcess } from './DiscoveryProcess';
import { HistoricalFactorShowcase } from './HistoricalFactorShowcase';
import { matchesBenchmark, type BenchmarkFilter } from './discoveryPresentation';

type Metrics = { rank_ic: number | null; net_return: number | null; sharpe: number | null };
type Policy = { version: string; min_rank_ic: number | null; min_percentile: number;
  require_positive_net_return?: boolean; similarity_limit: number | null };
type Factor = { factor_id: string; original_formula: string; expression: string | null;
  status: string; exclusion_reasons: string[]; source: string };
type Baseline = { factor_id: string; status: string; direction?: number;
  metrics?: { train: Metrics; validation: Metrics } };
type Candidate = { candidate_id: string; expression: string; status: string;
  metrics?: { validation: Metrics }; benchmark_percentile?: number };
type PolicyReview = { review_id: string; original_study: string; new_policy: Policy;
  development_numeric_screen: { candidate_id: string; validation_rank_ic: number;
    validation_percentile: number; validation_net_return: number;
    maximum_training_similarity: number; new_numeric_eligible: boolean }[] };
type Data = { catalogue: Factor[]; benchmarks: { directory: string; computed: number;
  policy?: Policy | null;
  benchmark: { K: number; benchmark_id: string; data_profile?: string; rows: Baseline[] } | null;
  calibration: { quantiles: Record<string, number>; pairs: number } | null;
  threshold: { similarity_limit: number } | null }[];
  policy_reviews?: PolicyReview[]; leaderboard?: LeaderboardData;
  studies: { study_id: string;
    continuation?: { source_study: string; replayed_responses: number } | null;
    policy?: Policy | null; study_context?: { independent_final_test?: boolean } | null;
    state: { status: string; phase?: string; batch?: number;
    slot?: number; revision?: number; calls?: number; error_type?: string;
    accepted: Candidate[] } | null; test: { benchmark_K: number;
      test_period: { start: string; end: string };
      candidates: { candidate_id: string; test_mark: string; percentile?: number;
        metrics?: { test: Metrics } }[] } | null }[] };
const value = (x: number | null | undefined) => x == null ? '—' : x.toFixed(4);
function PolicySummary({ policy }: { policy: Policy | null | undefined }) {
  if (!policy) return null;
  const positiveReturn = policy.require_positive_net_return ?? policy.version === 'alpha101-discovery-v1';
  return <p>{policy.version} · {policy.min_rank_ic == null ? 'No absolute RankIC cutoff' : `RankIC ≥ ${policy.min_rank_ic}`}
    {' · '}Benchmark percentile ≥ {policy.min_percentile}
    {' · '}{positiveReturn ? 'Net return > 0 required' : 'Net return reported; profitability is not an admission gate'}
    {policy.similarity_limit != null && ` · Training similarity < ${policy.similarity_limit.toFixed(2)}`}</p>;
}

export function Discovery() {
  const [data, setData] = useState<Data | null>(null);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [benchmarkFilter, setBenchmarkFilter] = useState<BenchmarkFilter>('alpha101');
  const [benchmarkDirectory, setBenchmarkDirectory] = useState('');
  useEffect(() => {
    const load = () => fetch('/api/discovery').then(r => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    }).then(result => { setData(result); setError(''); }).catch(e => setError(String(e)));
    void load(); const timer = setInterval(load, 15000);
    return () => clearInterval(timer);
  }, []);
  const suites = data?.benchmarks ?? [];
  const primarySuite = suites.find(b => b.benchmark && (b.benchmark.data_profile ?? 'observed') === 'observed')
    ?? suites[0];
  const suite = suites.find(b => b.directory === benchmarkDirectory) ?? primarySuite;
  const leaderboard = data?.leaderboard;
  const displayedEvidence = leaderboard && {
    ...leaderboard, rows: leaderboard.rows.filter(r => matchesBenchmark(r, benchmarkFilter)),
  };
  const factors = data?.catalogue.filter(c => `${c.factor_id} ${c.original_formula}`.toLowerCase().includes(query.toLowerCase())) ?? [];
  return <div className="content discovery-view">
    <div className="eyebrow">C1 → C8 · KNOWLEDGE-ASSISTED DISCOVERY</div>
    <h1>WorldQuant101 → original factor research</h1>
    <p className="discovery-lead">Classic formulas supply knowledge and a frozen benchmark. Agents propose mechanisms, challenge new designs, measure paired experiments and carry development experience into the next batch.</p>
    <p>Five-day prediction · Next-open execution · 1 bps one-way cost · Training-frozen direction</p>
    <nav className="discovery-page-nav" aria-label="Discovery page sections">
      <a href="#discovery-process">Research process</a><a href="#historical-factors">Historical factors</a>
      <a href="#full-leaderboard">Full leaderboard</a><a href="#benchmark-preparation">Benchmark</a>
      <a href="#study-archive">Study archive</a><a href="#knowledge-catalogue">Source cards</a>
    </nav>
    {error && <div className="alert error">{error}</div>}
    <DiscoveryProcess cards={data?.catalogue.length ?? 0}
      translated={data?.catalogue.filter(c => c.expression != null).length ?? 0}
      baselines={primarySuite?.benchmark?.K}
      example={leaderboard?.rows.find(r => matchesBenchmark(r, 'alpha101') && r.development_status === 'development_selected' && r.policy.version.endsWith('v2'))} />
    <div className="showcase-toolbar">
      <label>Comparison set
        <select value={benchmarkFilter} onChange={e => setBenchmarkFilter(e.target.value as BenchmarkFilter)}>
          <option value="alpha101">Alpha101 baselines</option>
          <option value="target-controls-v1">Mining controls</option>
          <option value="all">All frozen sets</option>
        </select>
      </label>
    </div>
    <HistoricalFactorShowcase key={benchmarkFilter} data={displayedEvidence} />
    <div id="full-leaderboard"><FactorLeaderboard key={benchmarkFilter} data={displayedEvidence} studyStates={Object.fromEntries(
      (data?.studies ?? []).map(s => [s.study_id, s.state ?? {}])
    )} /></div>
    <details id="benchmark-preparation" className="panel discovery-archive" style={{ padding: 24 }}>
      <summary>Alpha101 benchmark preparation · {suite?.benchmark?.K ?? '—'} comparable implementations</summary>
      {suites.length > 1 && <label>Benchmark archive <select value={suite?.directory ?? ''} onChange={e => setBenchmarkDirectory(e.target.value)}>
        {suites.map(b => <option key={b.directory} value={b.directory}>
          {b.benchmark ? `${b.benchmark.K} comparable${b.benchmark.data_profile === 'close-adv' ? ' · Proxy inputs' : ''}` : 'In preparation'} · {b.directory}
        </option>)}
      </select></label>}
      <p>{data?.catalogue.length ?? 0} registered formulas · {suite?.computed ?? 0} calculated · {suite?.benchmark?.K ?? '—'} comparable baselines</p>
      <PolicySummary policy={suite?.policy} />
      <p>{suite?.threshold ? `Frozen training similarity limit: ${suite.threshold.similarity_limit}` : 'Similarity threshold awaits training-only calibration review. Candidate generation is locked.'}</p>
      {suite?.calibration && <p>Training pair similarities: {Object.entries(suite.calibration.quantiles).map(([q,x]) => `P${Number(q)*100}: ${value(x)}`).join(' · ')}</p>}
      <table><thead><tr><th>Baseline</th><th>Status</th><th>Direction</th><th>Train RankIC</th><th>Validation RankIC</th><th>Net return</th></tr></thead>
        <tbody>{suite?.benchmark?.rows.filter(r => r.metrics).map(r => <tr key={r.factor_id}>
          <td>{r.factor_id}</td><td>{r.status}</td><td>{r.direction}</td>
          <td>{value(r.metrics?.train.rank_ic)}</td><td>{value(r.metrics?.validation.rank_ic)}</td>
          <td>{r.metrics?.validation.net_return == null ? '—' : `${(r.metrics.validation.net_return*100).toFixed(2)}%`}</td>
        </tr>)}</tbody></table>
    </details>
    {!!data?.policy_reviews?.length && <details className="panel discovery-archive" style={{ padding: 24 }}>
      <summary>Admission policy review</summary>
      <p>Retrospective comparison using saved development metrics. Historical decisions and test marks are preserved.</p>
      {data.policy_reviews.map(review => <div key={review.review_id}>
        <PolicySummary policy={review.new_policy} />
        <p>Source study: {review.original_study}. Numeric eligibility still requires registration, C1 review and batch selection.</p>
        <table><thead><tr><th>Version</th><th>Validation RankIC</th><th>Percentile</th><th>Net return</th><th>Training similarity</th><th>Meets new numeric rules</th></tr></thead>
          <tbody>{review.development_numeric_screen.map(r => <tr key={r.candidate_id}>
            <td>{r.candidate_id}</td><td>{value(r.validation_rank_ic)}</td>
            <td>{value(r.validation_percentile)}</td><td>{(100*r.validation_net_return).toFixed(2)}%</td>
            <td>{value(r.maximum_training_similarity)}</td><td>{r.new_numeric_eligible ? 'Yes' : 'No'}</td>
          </tr>)}</tbody></table>
      </div>)}
    </details>}
    <details id="study-archive" className="panel discovery-archive" style={{ padding: 24 }}>
      <summary>Batch studies & final evaluation · archived attempts</summary>
      <p>3 batches × 5 initial candidates · At most 2 revisions · Batch-frozen memory · One paired ablation</p>
      {!data?.studies.length && <p>No batch study has started. Freeze the calibrated similarity threshold before launching.</p>}
      {data?.studies.map(s => <div key={s.study_id}><h3>{s.study_id}</h3>
        <PolicySummary policy={s.policy} />
        {s.study_context?.independent_final_test === false && <p>2023+ results are a historical review of a previously opened window.</p>}
        {s.continuation && <p>Continues {s.continuation.source_study} · {s.continuation.replayed_responses} saved model responses reused</p>}
        <p>{s.state?.status} · Batch {s.state?.batch ?? '—'} · {s.state?.phase}</p>
        {s.state?.status === 'running' && <p>Initial candidate {s.state.slot ?? '—'}/5 · Version {s.state.revision ?? '—'}/3 · Recorded model calls {s.state.calls ?? 0} (including restored calls)</p>}
        {s.state?.error_type && <p>Stopped with {s.state.error_type}. Completed calls and decisions remain archived.</p>}
        {!s.state?.accepted.length && <p>No development candidate has been retained.</p>}
        {s.state?.accepted.map(c => <p key={c.candidate_id}>{c.candidate_id}: <code>{c.expression}</code> · RankIC {value(c.metrics?.validation.rank_ic)} · Percentile {value(c.benchmark_percentile)}</p>)}
        <p>{s.test
          ? s.test.candidates.map(c => `${c.candidate_id}: ${c.test_mark}`).join(' · ') || 'No frozen candidates to test.'
          : s.state?.status === 'development_complete' && !s.state.accepted.length
            ? 'Development complete with no retained candidates. Final test has not been opened.'
            : 'Final test locked until the complete candidate list is frozen.'}</p>
        {s.test && <>
          <p>{s.study_context?.independent_final_test === false ? 'Historical review' : 'Final test'}: {s.test.test_period.start} to {s.test.test_period.end} · {s.test.benchmark_K} frozen baselines</p>
          <table><thead><tr><th>Candidate</th><th>Test RankIC</th><th>Percentile</th><th>Net return</th><th>Sharpe</th><th>Test mark</th></tr></thead>
            <tbody>{s.test.candidates.map(c => <tr key={c.candidate_id}>
              <td>{c.candidate_id}</td><td>{value(c.metrics?.test.rank_ic)}</td>
              <td>{value(c.percentile)}</td>
              <td>{c.metrics?.test.net_return == null ? '—' : `${(c.metrics.test.net_return*100).toFixed(2)}%`}</td>
              <td>{value(c.metrics?.test.sharpe)}</td><td>{c.test_mark}</td>
            </tr>)}</tbody></table>
        </>}
      </div>)}
    </details>
    <details id="knowledge-catalogue" className="panel discovery-archive" style={{ padding: 24 }}>
      <summary>Source catalogue · {data?.catalogue.length ?? 0} Alpha101 cards</summary>
      <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search factor ID or expression" aria-label="Search Alpha101" />
      {factors.map(c => <div key={c.factor_id} style={{ padding: '14px 0', borderBottom: '1px solid #ddd' }}>
        <strong>{c.factor_id}</strong> · {c.status} · <a href={c.source} target="_blank" rel="noreferrer">Original paper</a>
        <p><code>{c.original_formula}</code></p>
        {c.expression && <p>Implemented: <code>{c.expression}</code></p>}
        {!!c.exclusion_reasons.length && <p>Excluded: {c.exclusion_reasons.join(', ')}</p>}
      </div>)}
    </details>
  </div>;
}
