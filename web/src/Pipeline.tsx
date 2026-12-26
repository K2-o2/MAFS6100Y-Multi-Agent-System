import { useEffect, useState } from 'react';
import { getPipelineStudy, listPipelineStudies } from './api';
import { CandidateDiagnostics, type CandidateDiagnosticReport } from './CandidateDiagnostics';
import { ALPHA101_ADMISSION_TEXT } from './alpha101Admission';
import './pipeline.css';

const STAGES = [
  { id: 'brief', name: 'Brief & evidence', roles: 'C1 · C2 · C3', title: 'Start with a testable hypothesis',
    description: 'The chair sets the research scope. A seed hypothesis guides retrieval of measured reference factors and prior experiments.' },
  { id: 'debate', name: 'Debate', roles: 'C3 · C4 · C1', title: 'Propose, challenge, defend',
    description: 'The proposer pairs a factor with a control. The challenger tests the logic and data timing. The chair decides whether to evaluate, revise or stop.' },
  { id: 'registration', name: 'Registration', roles: 'C5', title: 'Freeze the experiment',
    description: 'The designer registers both formulas and supported inputs for the paired experiment. The original formulas are preserved for audit.' },
  { id: 'backtest', name: 'Backtest & gates', roles: 'C6 · C7 · C1', title: 'Measure the factor and its control',
    description: 'Code backtests the pair on the same data and applies quality and novelty checks. The chair reviews the measured results before the batch is selected.' },
  { id: 'review', name: 'Review & library', roles: 'C8 · Review', title: 'Check whether the signal holds up',
    description: 'The research archive preserves evidence and decisions for future batches. A separate review of the frozen candidates checks how they perform in the later window.' },
] as const;

type Stage = typeof STAGES[number]['id'];
type Call = {
  id: number; role: string; title: string; source: 'live' | 'replayed' | 'recorded';
  status: 'running' | 'succeeded' | 'failed' | 'interrupted'; tokens: number | null;
  note?: string | null;
};
type Period = { start: string | null; end: string | null };
type Metrics = {
  rank_ic: number | null; net_return: number | null; coverage: number | null; turnover?: number | null;
  yearly_rank_ic: Record<string, number>;
};
type MatchedRankIC = {
  direction: number; direction_source: string | null; observations: number | null;
  eligible_dates: number | null; min_coverage: number | null;
  primary_rank_ic: number | null; control_rank_ic: number | null; delta_rank_ic: number | null;
  annual: Record<string, number | null>;
};
type PortfolioDeltas = { delta_net_return: number | null; delta_turnover: number | null };
type MatchedPortfolio = PortfolioDeltas & {
  annual: Record<string, PortfolioDeltas>; portfolio_available: boolean;
};
type Candidate = {
  id: string; theme: string | null; mechanism: string | null; control_note: string | null;
  formula: string | null; control: string | null;
  validation_passed: boolean | null; retained: boolean; evaluated: boolean;
  decision: 'admitted' | 'withheld' | 'eligible' | 'unmeasured' | 'review_passed' | 'pending_review' | 'not_retained';
  reason: string | null;
  benchmark_percentile: number | null;
  maximum_training_similarity: number | null;
  factor_id?: string;
  train: Metrics; validation: Metrics; later: Metrics; control_validation: Metrics;
  strategy_directions?: { primary: number | null; control: number | null };
  matched_rank_ic?: MatchedRankIC | null;
  matched_portfolio?: MatchedPortfolio | null;
  diagnostics?: CandidateDiagnosticReport | null;
  feedback_tags?: string[];
};

export type PipelineSummary = {
  id: string; status: string; updated_at: string; horizon: number | null;
  target: number | null; min_percentile: number | null; reviewed: boolean;
  maximum_similarity?: number | null;
  reviewed_rank_ic_floor?: number | null;
  prescreen?: { registered: number; eligible: number } | null;
  campaign: string | null; lane: string | null; theme: string | null;
  phase: string | null; batch: number | null; slot: number | null; calls_used: number | null;
  completed_pairs: number | null; max_calls: number | null; admitted_count: number;
  max_tokens: number | null; charged_tokens: number | null;
};

export type PipelineStudy = PipelineSummary & {
  model: string | null; periods: Record<'train' | 'validation' | 'later', Period>;
  independent_review: boolean; minimum_retention: number;
  calls: Record<Exclude<Stage, 'review'>, { count: number; items: Call[] }>;
  call_counts: { live: number; replayed: number; recorded: number; live_tokens: number };
  candidates: Candidate[]; candidate_count: number;
  batch_progress: BatchProgress;
};

type BatchCounts = { proposed: number; measured: number; qualified: number; selected: number };
type BatchProgress = BatchCounts & {
  planned: number | null; completed: number; current: number | null;
  initial_target: number | null; initial_current: number | null;
  slot: number | null; revision: number | null;
  batches: (BatchCounts & { number: number; status: 'complete' | 'running' | 'incomplete';
    initial_candidates: number | null })[];
};

const SOURCE_LABEL = { live: 'Live', replayed: 'Verified replay', recorded: 'Recorded' };
const CALL_STATUS = { running: 'In progress', succeeded: 'Completed', failed: 'Failed', interrupted: 'Interrupted' };
const DECISION_LABEL = {
  admitted: 'Admitted to the factor library',
  withheld: 'Library admission withheld',
  eligible: 'Eligible for the factor library',
  unmeasured: 'Awaiting admission evidence',
  review_passed: 'Later review passed',
  pending_review: 'Awaiting later review',
  not_retained: 'Not retained for review',
};
const fmt = new Intl.NumberFormat('en', { maximumFractionDigits: 0 });
const signedPercent = new Intl.NumberFormat('en', { style: 'percent', maximumFractionDigits: 2, signDisplay: 'exceptZero' });

function number(value: number | null | undefined): string {
  return value == null ? '—' : value.toFixed(4).replace(/^-/, '−');
}

function isActive(status?: string) {
  return status === 'queued' || status === 'running' || status === 'in_progress' || status === 'reviewing';
}

function studyStatus(study: PipelineSummary) {
  if (study.status === 'queued') return 'Queued';
  if (study.status === 'reviewing') return 'Historical review';
  if (study.status === 'admitted') return 'Admitted';
  if (study.status === 'no_admission') return 'No admission';
  if (study.status === 'budget_exhausted') return 'Budget exhausted';
  if (study.status === 'failed') return 'Stopped with an error';
  if (study.reviewed) return 'Review recorded';
  if (isActive(study.status)) return 'Running';
  if (study.status === 'development_complete') return 'Development complete';
  return study.status.replaceAll('_', ' ');
}

function years(period?: Period) {
  if (!period?.start || !period.end) return '';
  const [start, end] = [period.start.slice(0, 4), period.end.slice(0, 4)];
  return start === end ? start : `${start}–${end}`;
}

function stageState(stage: Stage, study: PipelineStudy | null, candidate?: Candidate) {
  if (!study) return 'Awaiting study';
  if (stage === 'review') {
    if (candidate?.decision === 'admitted') return 'Admitted';
    if (candidate?.decision === 'withheld') return 'Withheld';
    if (candidate?.decision === 'review_passed') return 'Reviewed';
    if (candidate?.retained) return 'Awaiting review';
    return 'No frozen candidate';
  }
  const subset = study.calls[stage];
  if (subset.items.some((call) => call.status === 'running')) return 'In progress';
  if (stage === 'backtest' && candidate?.evaluated) return 'Measured';
  if (subset.count) return `${subset.count} ${subset.count === 1 ? 'call' : 'calls'}`;
  return isActive(study.status) ? 'Pending' : 'No record';
}

export function Pipeline() {
  const [studies, setStudies] = useState<PipelineSummary[] | null>(null);
  const [selected, setSelected] = useState(() => new URLSearchParams(location.search).get('study') ?? '');
  const [study, setStudy] = useState<PipelineStudy | null>(null);
  const [candidateId, setCandidateId] = useState(() => new URLSearchParams(location.search).get('candidate') ?? '');
  const [stageId, setStageId] = useState<Stage>('debate');
  const [listError, setListError] = useState(false);
  const [detailError, setDetailError] = useState(false);
  const activeStudy = study?.id === selected ? study : null;

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    let interval = 15000;
    async function refresh() {
      try {
        const data = await listPipelineStudies(controller.signal);
        if (controller.signal.aborted) return;
        interval = data.studies.some((row) => isActive(row.status)) ? 5000 : 15000;
        setStudies(data.studies);
        setListError(false);
        setSelected((current) => data.studies.some((row) => row.id === current) ? current : (data.default_id ?? ''));
      } catch {
        if (!controller.signal.aborted) setListError(true);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, interval);
      }
    }
    void refresh();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, []);

  useEffect(() => {
    if (!selected) {
      setStudy(null);
      setDetailError(false);
      return;
    }
    const controller = new AbortController();
    let timer: number;
    let interval = 15000;
    async function refresh() {
      try {
        const next = await getPipelineStudy(selected, controller.signal);
        if (controller.signal.aborted) return;
        interval = isActive(next.status) ? 5000 : 15000;
        setStudy(next);
        setDetailError(false);
      } catch {
        if (!controller.signal.aborted) setDetailError(true);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, interval);
      }
    }
    void refresh();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [selected]);

  function selectStudy(id: string) {
    setSelected(id);
    setCandidateId('');
    setDetailError(false);
    const query = new URLSearchParams(location.search);
    query.set('study', id);
    query.delete('candidate');
    history.replaceState(null, '', `?${query}`);
  }

  const candidate = activeStudy?.candidates.find((row) => row.id === candidateId) ?? activeStudy?.candidates[0];
  const stage = STAGES.find((item) => item.id === stageId) ?? STAGES[1];
  const picker = activeStudy ?? studies?.find((row) => row.id === selected);
  const validationTarget = [];
  if (picker?.target != null) {
    validationTarget.push(`RankIC ≥ ${number(picker.target)}`);
  }
  if (picker?.min_percentile != null && picker.min_percentile > 0) {
    validationTarget.push(`Benchmark percentile ≥ ${picker.min_percentile}`);
  }
  if (picker?.maximum_similarity != null) {
    validationTarget.push(`Training similarity < ${picker.maximum_similarity.toFixed(2)}`);
  }
  const laterWindow = activeStudy?.independent_review ? 'Independent test' : 'Historical review';

  return (
    <div className="content pipeline">
      <header className="pipeline-hero">
        <div className="pipeline-hero-copy">
          <p className="pipeline-kicker">Research workbench / Automated discovery</p>
          <h1>Factor Mining Pipeline</h1>
          <p>Follow an idea from model debate to paired backtesting and the factor library’s admission decision.</p>
        </div>
        <dl className="pipeline-hero-meta">
          <div><dt>Model</dt><dd>{activeStudy?.model?.split('/').pop() ?? '—'}</dd></div>
          <div><dt>Holding period</dt><dd>{picker?.horizon != null ? `${picker.horizon} trading days` : '—'}</dd></div>
          <div>
            <dt>{picker?.reviewed_rank_ic_floor != null && picker.target != null && validationTarget.length === 1
              ? 'Reviewed RankIC floor' : 'Validation target'}</dt>
            <dd>{validationTarget.join(' · ') || '—'}</dd>
          </div>
        </dl>
      </header>

      {studies && <ParallelJobs studies={studies} selected={selected} onSelect={selectStudy} />}
      <div className="pipeline-study-bar">
        <div className="pipeline-study-input">
          <label htmlFor="pipeline-study">Discovery study</label>
          <select id="pipeline-study" value={selected} disabled={!studies?.length}
            onChange={(event) => selectStudy(event.target.value)}>
            {!studies?.length && <option value="">{studies ? 'No study artifacts' : 'Loading studies…'}</option>}
            {studies?.map((row) => <option key={row.id} value={row.id}>{row.id}</option>)}
          </select>
        </div>
        {picker && <span className={`pipeline-study-status ${['failed', 'budget_exhausted'].includes(picker.status) ? 'warning' : ''}`}>
          <i aria-hidden="true" />{studyStatus(picker)}
        </span>}
      </div>
      {(listError || detailError) && <div className="pipeline-message" role="status">
        {activeStudy ? 'Refresh failed. Showing the last available record.' : 'Study records are temporarily unavailable. Retrying automatically.'}
      </div>}
      {picker?.theme && <p className="pipeline-study-theme">{picker.theme}</p>}
      {activeStudy?.batch_progress && <StudyBatches progress={activeStudy.batch_progress} />}

      <section className="pipeline-process" aria-labelledby="pipeline-process-title">
        <div className="pipeline-section-head pipeline-stage-heading">
          <div>
            <h2 id="pipeline-process-title">Production stages</h2>
            <p>Select a stage to inspect the working record.</p>
          </div>
          <a className="pipeline-action" href={`?${new URLSearchParams({
            view: 'improvements',
            ...(selected ? { study: selected } : {}),
          })}`}>Research Improvements <span aria-hidden="true">→</span></a>
        </div>
        <ol className="pipeline-stages">
          {STAGES.map((item, index) => {
            const state = stageState(item.id, activeStudy, candidate);
            return <li key={item.id}>
              <button type="button" aria-pressed={item.id === stage.id} aria-controls="pipeline-evidence"
                className={state === 'Withheld' ? 'withheld' : ''} onClick={() => setStageId(item.id)}>
                <span className="pipeline-step-index" aria-hidden="true">{index + 1}</span>
                <strong>{item.name}</strong>
                <span className="pipeline-step-roles">{item.roles}</span>
                <span className="pipeline-step-status">{state}</span>
              </button>
            </li>;
          })}
        </ol>
      </section>

      <div className="pipeline-grid">
        <section className="pipeline-card" id="pipeline-evidence" aria-labelledby="pipeline-stage-title">
          <div className="pipeline-card-head">
            <p className="pipeline-kicker">{stage.name} / {stage.roles}</p>
            <h2 id="pipeline-stage-title">{stage.title}</h2>
            <p>{stage.description}</p>
          </div>
          {stage.id !== 'review' ? <CallTrace study={activeStudy} stage={stage.id} /> : (
            <div className="pipeline-review-detail">
              <h3>{activeStudy?.maximum_similarity != null ? 'Alpha101 admission' : 'Historical review'}</h3>
              <p>{activeStudy
                ? (activeStudy.maximum_similarity != null ? ALPHA101_ADMISSION_TEXT :
                  `The archived review compares later RankIC with ${Math.round(activeStudy.minimum_retention * 100)}% of positive validation RankIC.`)
                : ALPHA101_ADMISSION_TEXT}</p>
              {candidate?.reason && <p><strong>Recorded decision.</strong> {candidate.reason}</p>}
              {activeStudy?.reviewed && !activeStudy.independent_review && (
                <p>This historical review was used for research assessment. An independent final test is still outstanding.</p>
              )}
            </div>
          )}
        </section>

        <section className="pipeline-card pipeline-results" aria-labelledby="pipeline-results-title">
          <div className="pipeline-card-head">
            <p className="pipeline-kicker">Measured evidence</p>
            <h2 id="pipeline-results-title">Candidate performance</h2>
            {activeStudy && activeStudy.candidate_count > 1 && <label className="pipeline-candidate-input">
              Candidate
              <select value={candidate?.id ?? ''} onChange={(event) => setCandidateId(event.target.value)}>
                {activeStudy.candidates.map((row) => <option key={row.id} value={row.id}>
                  {row.id}{row.theme ? ` · ${row.theme}` : ''}
                </option>)}
              </select>
              {activeStudy.candidate_count > activeStudy.candidates.length && <small>
                Showing {activeStudy.candidates.length} of {activeStudy.candidate_count} candidates.
              </small>}
            </label>}
          </div>
          {activeStudy && candidate ? <Performance study={activeStudy} candidate={candidate} laterWindow={laterWindow} /> :
            <p className="pipeline-empty">{activeStudy ? 'No candidate results have been recorded for this study.' :
              studies?.length === 0 ? 'Measured results will appear when discovery studies are archived.' : 'Waiting for a study record.'}</p>}
        </section>
      </div>
    </div>
  );
}

const BATCH_METRICS = [
  ['proposed', 'Proposed versions'],
  ['measured', 'Backtested versions'],
  ['qualified', 'Passed development gates'],
  ['selected', 'Selected for review'],
] as const;

const BATCH_STATUS = { complete: 'Complete', running: 'Running', incomplete: 'Incomplete' };

function StudyBatches({ progress }: { progress: BatchProgress }) {
  const planned = progress.planned == null ? '' : ` of ${progress.planned}`;
  const initialTracked = progress.initial_current != null ||
    progress.batches.some((row) => row.initial_candidates != null);
  return (
    <section className="pipeline-card pipeline-batches" aria-labelledby="pipeline-batches-title">
      <div className="pipeline-section-head">
        <h2 id="pipeline-batches-title">Batch progress</h2>
        <p>{progress.current != null
          ? [
              `Batch ${progress.current}${planned}`,
              progress.slot != null && `Candidate ${progress.slot}`,
              progress.revision != null && `Revision ${progress.revision}`,
            ].filter(Boolean).join(' · ')
          : `${progress.completed}${planned} batches completed`}</p>
      </div>
      <dl className="pipeline-batch-totals">
        {BATCH_METRICS.map(([key, label]) => <div key={key}>
          <dt>{label}</dt><dd>{fmt.format(progress[key])}</dd>
        </div>)}
      </dl>
      {progress.batches.length > 0 && <div className="pipeline-batch-table">
        <table aria-label="Factor counts by batch">
          <thead><tr>
            <th scope="col">Batch</th><th scope="col">Status</th>
            {initialTracked && <th scope="col">Initial candidates</th>}
            <th scope="col">Proposed</th><th scope="col">Backtested</th>
            <th scope="col">Passed gates</th><th scope="col">Selected</th>
          </tr></thead>
          <tbody>{progress.batches.map((row) => <tr key={row.number}>
            <th scope="row">Batch {row.number}</th>
            <td>{BATCH_STATUS[row.status]}</td>
            {initialTracked && <td>{row.initial_candidates ?? (row.number === progress.current
              ? progress.initial_current : null) ?? '—'} / {progress.initial_target ?? '—'}</td>}
            {BATCH_METRICS.map(([key]) => <td key={key}>{fmt.format(row[key])}</td>)}
          </tr>)}</tbody>
        </table>
      </div>}
    </section>
  );
}

function ParallelJobs({ studies, selected, onSelect }: {
  studies: PipelineSummary[]; selected: string; onSelect: (id: string) => void;
}) {
  const recent = new Set(studies.filter((study) => study.campaign).slice(0, 6).map((study) => study.id));
  const jobs = studies.filter((study) => isActive(study.status) || recent.has(study.id));
  if (!jobs.length) return null;
  const activeCount = jobs.filter((study) => isActive(study.status) && study.status !== 'queued').length;
  return (
    <section className="pipeline-parallel" aria-labelledby="pipeline-parallel-title">
      <div className="pipeline-section-head">
        <h2 id="pipeline-parallel-title">Parallel jobs</h2>
        <p>{activeCount} active · {jobs.length} shown</p>
      </div>
      <div className="pipeline-lanes">
        {jobs.map((job) => (
          <button type="button" className="pipeline-lane" key={job.id}
            aria-pressed={job.id === selected} onClick={() => onSelect(job.id)}>
            <span className={`pipeline-lane-status ${['failed', 'budget_exhausted'].includes(job.status) ? 'warning' : ''}`}>
              <i aria-hidden="true" />{studyStatus(job)}
            </span>
            <strong>{(job.lane ?? job.id.replace(/^study-\d{8}-/, '')).replaceAll('-', ' ')}</strong>
            <span>{[
              job.horizon != null && `H${job.horizon}`,
              job.batch != null && `Batch ${job.batch}${job.slot != null ? ` · Candidate ${job.slot}` : ''}`,
              job.phase === 'backtest' && 'Backtesting',
              job.phase === 'screening' && 'Screening fixed candidates',
            ].filter(Boolean).join(' · ') || 'Preparing study'}</span>
            <span className="pipeline-lane-counts">
              <span>{job.calls_used ?? 0}{job.max_calls != null && ` / ${job.max_calls}`} model calls</span>
              <span>{job.completed_pairs ?? 0} evaluated pairs</span>
              {job.prescreen && <span>{job.prescreen.eligible} / {job.prescreen.registered} passed prescreen</span>}
              {job.max_tokens != null && job.charged_tokens != null &&
                <span>{fmt.format(job.charged_tokens)} / {fmt.format(job.max_tokens)} budget tokens</span>}
              {job.admitted_count > 0 && <span>{job.admitted_count} admitted</span>}
            </span>
          </button>
        ))}
      </div>
    </section>
  );
}

function CallTrace({ study, stage }: { study: PipelineStudy | null; stage: Exclude<Stage, 'review'> }) {
  const group = study?.calls[stage];
  const counts = study?.call_counts;
  const sources = (['live', 'replayed', 'recorded'] as const).flatMap((source) =>
    counts?.[source] ? [`${counts[source]} ${SOURCE_LABEL[source].toLowerCase()}`] : []);
  return (
    <>
      {group?.items.length ? <ol className="pipeline-calls">
        {group.count > group.items.length && <li className="pipeline-call-limit">Latest {group.items.length} of {group.count} calls in this stage</li>}
        {group.items.map((call) => <li key={call.id} className="pipeline-call">
          <span className="pipeline-role">{call.role}</span>
          <div className="pipeline-call-body">
            <strong>{call.title}</strong>
            <div className="pipeline-call-meta">
              <span>{SOURCE_LABEL[call.source]}</span><span>{CALL_STATUS[call.status]}</span>
              {call.tokens != null && <span>{fmt.format(call.tokens)} tokens</span>}
            </div>
            {call.note && <details>
              <summary>Read output summary</summary>
              <p>{call.note}</p>
            </details>}
          </div>
        </li>)}
      </ol> : <p className="pipeline-empty">
        {study ? 'No model calls are recorded for this stage.' : 'Archived model calls will appear here.'}
      </p>}
      {counts && sources.length > 0 && <p className="pipeline-call-total">
        <strong>Study-wide calls</strong> {sources.join(' · ')}
        {counts.live > 0 && <span>{fmt.format(counts.live_tokens)} observed live tokens</span>}
      </p>}
    </>
  );
}

function Performance({ study, candidate, laterWindow }: { study: PipelineStudy; candidate: Candidate; laterWindow: string }) {
  const windows = [
    { label: 'Training', period: study.periods.train, metrics: candidate.train },
    { label: 'Validation', period: study.periods.validation, metrics: candidate.validation },
    { label: laterWindow, period: study.periods.later, metrics: candidate.later },
  ];
  const scale = Math.max(0.01, Math.abs(study.target ?? 0), ...windows.map(({ metrics }) => Math.abs(metrics.rank_ic ?? 0)));
  const hasScores = windows.some(({ metrics }) => metrics.rank_ic != null);
  const rankIcChange = candidate.later.rank_ic != null && candidate.validation.rank_ic != null
    ? candidate.later.rank_ic - candidate.validation.rank_ic : null;
  return (
    <>
      <div className="pipeline-factor-label">
        <code>{candidate.id}</code>
        {candidate.theme && <span>{candidate.theme}</span>}
      </div>
      {hasScores && <div className="pipeline-chart" aria-label="RankIC by evaluation window">
        <div className="pipeline-chart-title"><strong>RankIC</strong><span>Zero at center</span></div>
        {windows.map(({ label, period, metrics }) => {
          const value = metrics.rank_ic;
          return <div className="pipeline-chart-row" key={label}>
            <div className="pipeline-window"><span>{label}</span><small>{years(period)}</small></div>
            <div className="pipeline-chart-track" aria-hidden="true">
              {value != null && value !== 0 && <span className={value < 0 ? 'negative' : 'positive'}
                style={{ width: `${Math.abs(value) / scale * 50}%` }} />}
            </div>
            <strong className={value != null && value < 0 ? 'negative' : ''}>{number(value)}</strong>
          </div>;
        })}
      </div>}
      <div className={`pipeline-verdict ${candidate.decision}`}>
        <strong>{DECISION_LABEL[candidate.decision]}</strong>
        {study.maximum_similarity != null ? <>
          <p>Validation percentile {candidate.benchmark_percentile?.toFixed(2) ?? '—'}
            {' · '}Maximum training similarity {number(candidate.maximum_training_similarity)}</p>
          {candidate.reason && <p>{candidate.reason}</p>}
        </> : <p>
          {candidate.validation_passed === true ? 'Validation gates passed. ' :
            candidate.validation_passed === false ? 'Validation gates did not pass. ' : ''}
          {candidate.reason ?? (candidate.decision === 'pending_review' ? 'The frozen candidate is awaiting a complete later review.' :
            candidate.decision === 'admitted' ? 'The candidate cleared the frozen review and retention gates.' :
            candidate.decision === 'review_passed' ? 'The candidate cleared the later-window review.' :
            'The study did not select this candidate for later review.')}
        </p>}
        {rankIcChange != null && <span>Change from validation {rankIcChange > 0 ? '+' : ''}{number(rankIcChange)}</span>}
        {candidate.factor_id && <a className="pipeline-report-link" href={`?view=factors&factor=${encodeURIComponent(candidate.factor_id)}`}>
          Open Factor Report
        </a>}
      </div>
      <details className="pipeline-factor-detail">
        <summary>Inspect formula, control and validation diagnostics</summary>
        {candidate.mechanism && <p>{candidate.mechanism}</p>}
        {candidate.formula && <div><h3>Registered factor</h3><code>{candidate.formula}</code></div>}
        {candidate.control && <div><h3>Registered control</h3><code>{candidate.control}</code></div>}
        {candidate.control_note && <p>{candidate.control_note}</p>}
        {candidate.control_validation.rank_ic != null && <div>
          <h3>Validation strategies · independently calibrated</h3>
          {([
            { label: 'Primary', metrics: candidate.validation, sign: candidate.strategy_directions?.primary },
            { label: 'Control', metrics: candidate.control_validation, sign: candidate.strategy_directions?.control },
          ]).map(({ label, metrics, sign }) => <p key={label}>
            <strong>{label}{sign != null && ` (direction ${sign > 0 ? '+1' : '−1'})`}</strong>
            {' · RankIC '}{number(metrics.rank_ic)}
            {metrics.net_return != null && ` · net return ${signedPercent.format(metrics.net_return)}`}
            {metrics.turnover != null && ` · turnover ${signedPercent.format(metrics.turnover)}`}
          </p>)}
        </div>}
        {candidate.matched_rank_ic && <MatchedRankICDetail pair={candidate.matched_rank_ic}
          portfolio={candidate.matched_portfolio} />}
        {candidate.diagnostics && <CandidateDiagnostics report={candidate.diagnostics} />}
        {!!candidate.feedback_tags?.length && <p>
          <strong>Development feedback</strong> {candidate.feedback_tags.map(tag => tag.replaceAll('_', ' ')).join(' · ')}
        </p>}
        {windows.filter(({ metrics }) => metrics.rank_ic != null).map(({ label, metrics }) => <div key={label}>
          <h3>{label}</h3>
          {metrics.net_return != null && <p>Net return {signedPercent.format(metrics.net_return)}</p>}
          {metrics.coverage != null && <p>Signal coverage {fmt.format(metrics.coverage * 100)}%</p>}
          {Object.entries(metrics.yearly_rank_ic).length > 0 && <dl className="pipeline-years">
            {Object.entries(metrics.yearly_rank_ic).map(([year, value]) =>
              <div key={year}><dt>{year}</dt><dd>{number(value)}</dd></div>)}
          </dl>}
        </div>)}
      </details>
    </>
  );
}

function MatchedRankICDetail({ pair, portfolio }: {
  pair: MatchedRankIC; portfolio?: MatchedPortfolio | null;
}) {
  const basis = pair.direction_source === 'proposal' ? 'registered hypothesis' : 'primary training';
  return <div>
    <h3>Matched validation RankIC · primary minus control</h3>
    <p>Shared direction {pair.direction > 0 ? '+1' : '−1'} ({basis}) · {pair.observations ?? 0} / {pair.eligible_dates ?? 0} paired dates</p>
    {pair.min_coverage != null && <p>Minimum common coverage {fmt.format(pair.min_coverage * 100)}%</p>}
    <p>Primary {number(pair.primary_rank_ic)} · Control {number(pair.control_rank_ic)} · Δ {number(pair.delta_rank_ic)}</p>
    {portfolio?.portfolio_available && <p>
      Matched portfolio Δ net return {deltaPercent(portfolio.delta_net_return)} · Δ turnover {deltaPercent(portfolio.delta_turnover)}
    </p>}
    {portfolio && !portfolio.portfolio_available && <p>Matched portfolio metrics unavailable</p>}
    {Object.keys(pair.annual).length > 0 && <div className="pipeline-batch-table">
      <table aria-label="Annual differences between primary and control">
        <thead><tr><th scope="col">Year</th><th scope="col">Δ RankIC</th>
          {portfolio?.portfolio_available && <><th scope="col">Δ Net return</th><th scope="col">Δ Turnover</th></>}
        </tr></thead>
        <tbody>{Object.entries(pair.annual).map(([year, delta]) => <tr key={year}>
          <th scope="row">{year}</th><td>{number(delta)}</td>
          {portfolio?.portfolio_available && <>
            <td>{deltaPercent(portfolio.annual[year]?.delta_net_return)}</td>
            <td>{deltaPercent(portfolio.annual[year]?.delta_turnover)}</td>
          </>}
        </tr>)}</tbody>
      </table>
    </div>}
  </div>;
}

function deltaPercent(value: number | null | undefined) {
  return value == null ? '—' : signedPercent.format(value);
}
