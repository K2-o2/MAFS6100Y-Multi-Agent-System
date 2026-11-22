import { useEffect, useRef, useState } from 'react';
import { checkSchool, getSchoolConfiguration, getWorkflow, launchWorkflow, listWorkflows } from './api';
import type { SchoolCheck, SchoolConfiguration } from './api';
import { Chart } from './Chart';
import { WorkflowTrace } from './WorkflowTrace';
import type { WorkflowTraceData } from './WorkflowTrace';

export interface WorkflowJob {
  job_id: string;
  mode: 'demo' | 'local' | 'market' | 'hkust';
  provider?: string;
  model?: string | null;
  created: string;
  status: string;
  active_call?: string | null;
  state: {
    phase: string;
    cycle: number;
    stop_reason: string | null;
    calls: number;
    charged_tokens: number;
    execution_attempts: number;
    accepted_registration_ids: string[];
  } | null;
}

interface AttemptDetail {
  attempt: {
    cycle: number;
    plan_id: string;
    hypothesis_id: string;
    registration_id: string;
    parent_registration_id: string | null;
    revision: number;
  };
  assessment: {
    verdict: string;
    metrics?: Record<string, Record<string, number | null>>;
    checks?: { name: string; passed: boolean; detail: string }[];
    limitations?: string[];
    unexecuted_requirements?: string[];
    failure?: { stage: string; code: string; detail: string };
  } | null;
  decision: { action: string; rationale: string } | null;
  curves: Record<string, { date: string; nav: number }[]>;
}

export interface WorkflowDetail extends WorkflowJob {
  readiness?: {status: string; affected_assets: number; gap_counts: Record<string, number>;
    errors: string[]; technical_ready: boolean} | null;
  trace?: WorkflowTraceData;
  details: AttemptDetail[];
  packages: { registration_id: string; file: string }[];
  failure: { error_type: string; detail: string;
    diagnostics?: { error_type: string; detail?: string; validation_codes?: string[] }[];
  } | null;
}

const labels: Record<string, string> = {
  starting: 'Starting', running: 'Running', completed: 'Completed', stopped: 'Stopped',
  failed: 'Execution failed', interrupted: 'Interrupted', unknown: 'Connection unknown',
  freezing_data: 'Freezing data', c1_c5_research: 'C1–C5 research discussion', plans_ready: 'Plans ready',
  checking_model: 'Checking school model access',
  checking_data: 'Checking data readiness', data_not_ready: 'Data not ready',
  c6_train: 'C6 training backtest', c6_validation: 'C6 validation backtest', c7_assessment: 'C7 metric assessment',
  c1_execution_review: 'C1 execution review', c8_decision_archived: 'C8 decision archived',
  c3_execution_revision: 'C3 hypothesis revision', finished: 'Workflow finished',
  insufficient_evidence: 'Insufficient evidence', cycle_limit: 'Research cycle limit reached',
  budget_exhausted: 'Shared budget exhausted', time_budget_exhausted: 'Time budget exhausted',
  no_viable_hypothesis: 'No viable hypothesis', research_inconclusive: 'Research discussion inconclusive',
  execution_failed: 'Execution issue unresolved', chair_stopped: 'C1 stopped the study', cancelled: 'Cancelled',
  support: 'Metric gates met', against: 'Metric gates not met', insufficient: 'Insufficient evidence', invalid: 'Invalid evidence',
  accept_candidate: 'Accept candidate', revise_hypothesis: 'Revise hypothesis',
  repair_execution: 'Retry transient execution failure', stop: 'Stop',
};
const label = (value: string) => labels[value] ?? value;
const metricRows = [
  ['rank_ic', 'Mean RankIC', 'number'], ['ic_ir', 'ICIR', 'number'],
  ['net_return', 'Cumulative net return', 'percent'], ['sharpe', 'Sharpe', 'number'],
  ['max_drawdown', 'Maximum drawdown', 'percent'], ['turnover', 'Mean daily turnover (one-way)', 'percent'],
  ['total_fees', 'Transaction fees (simulation units)', 'amount'],
  ['mean_label_coverage', 'Label pairing coverage', 'percent'],
  ['ic_observations', 'Valid IC observations', 'amount'],
];

function valueText(value: number | null | undefined, kind: string) {
  if (value == null) return '—';
  if (kind === 'percent') return `${(value * 100).toFixed(2)}%`;
  return value.toLocaleString('en-US', { maximumFractionDigits: kind === 'amount' ? 2 : 4 });
}

export function Workflows() {
  const [jobs, setJobs] = useState<WorkflowJob[]>([]);
  const [selected, setSelected] = useState<string | null>(
    new URLSearchParams(window.location.search).get('workflow'),
  );
  const [detail, setDetail] = useState<WorkflowDetail | null>(null);
  const [mode, setMode] = useState<'demo' | 'local' | 'market' | 'hkust'>('demo');
  const [school, setSchool] = useState<SchoolConfiguration | null>(null);
  const [schoolCheck, setSchoolCheck] = useState<SchoolCheck | null>(null);
  const [schoolBusy, setSchoolBusy] = useState(false);
  const [schoolSeconds, setSchoolSeconds] = useState(0);
  const [model, setModel] = useState('');
  const [idea, setIdea] = useState('');
  const [train, setTrain] = useState('');
  const [validation, setValidation] = useState('');
  const [end, setEnd] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(crypto.randomUUID());

  useEffect(() => {
    if (!schoolBusy) return;
    const started = Date.now();
    const timer = setInterval(() => setSchoolSeconds(Math.floor((Date.now() - started) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [schoolBusy]);

  useEffect(() => {
    if (mode !== 'hkust') return;
    let active = true;
    getSchoolConfiguration().then((value) => {
      if (active) { setSchool(value); setModel((old) => old || value.default_model); }
    }).catch((exc) => { if (active) setError(String(exc)); });
    return () => { active = false; };
  }, [mode]);

  const testSchool = async (probe: boolean) => {
    setSchoolBusy(true); setSchoolSeconds(0); setError(null);
    try {
      const value = await checkSchool(model, probe);
      setSchoolCheck(value);
      if (!value.model_available) setError('This model is not in the school model list. Choose an available model.');
    } catch (exc) { setError(String(exc)); }
    finally { setSchoolBusy(false); }
  };

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const rows = await listWorkflows();
        if (active) {
          setJobs(rows);
          setSelected((current) => current ?? rows[0]?.job_id ?? null);
        }
      } catch (exc) { if (active) setError(String(exc)); }
    };
    void load();
    const timer = setInterval(() => void load(), 4000);
    return () => { active = false; clearInterval(timer); };
  }, []);

  useEffect(() => {
    setDetail(null);
    if (!selected) return;
    let active = true;
    const load = async () => {
      try {
        const row = await getWorkflow(selected);
        if (active) setDetail(row);
      } catch (exc) { if (active) setError(String(exc)); }
    };
    void load();
    const timer = setInterval(() => void load(), 4000);
    return () => { active = false; clearInterval(timer); };
  }, [selected]);

  const choose = (id: string) => {
    setSelected(id);
    const query = new URLSearchParams({ view: 'workflows', workflow: id });
    history.replaceState(null, '', `?${query}`);
  };
  const launch = async () => {
    setBusy(true); setError(null);
    try {
      const result = await launchWorkflow({ request_id: requestId.current, mode, idea,
        ...(mode === 'hkust' ? { model } : {}),
        train_start: train || null, validation_start: validation || null,
        validation_end: end || null });
      choose(result.job_id);
      requestId.current = crypto.randomUUID();
      setJobs(await listWorkflows());
    } catch (exc) { setError(String(exc)); }
    finally { setBusy(false); }
  };

  const openExample = async () => {
    setBusy(true); setError(null);
    try {
      const result = await launchWorkflow({ request_id: 'factor-walkthrough-en-v1', mode: 'demo',
        idea: '', train_start: null, validation_start: null, validation_end: null });
      choose(result.job_id);
      setJobs(await listWorkflows());
    } catch (exc) { setError(String(exc)); }
    finally { setBusy(false); }
  };

  return <div className="content workflows">
    <div className="run-head"><div className="eyebrow">C1 → C8</div>
      <h1>Research Workflow</h1><p>Research plan → Train / validation backtests → Metric assessment → C1 review → Bounded revisions</p>
    </div>
    {error && <div className="alert error" role="alert">{error}</div>}
    <section className="panel workflow-example">
      <div><div className="eyebrow">Reusable example · No API required</div><h2>Explore C1–C8 with one factor</h2>
        <p>Five-day reversal → Challenge and review → Frozen plan → Backtests → Assessment → Research package.</p>
        <p className="muted">Scripted role outputs and synthetic prices; C6 / C7 run the calculations. Reopening reuses the same example.</p></div>
      <button className="button primary" disabled={busy} onClick={() => void openExample()}>
        {busy ? 'Opening…' : 'Open factor walkthrough'}</button>
    </section>
    {detail?.trace && <WorkflowTrace key={detail.job_id} trace={detail.trace} />}
    <details className="panel workflow-launch-options"><summary>Launch another study (synthetic / market data)</summary>
    <section className="workflow-launch">
      <h2>Launch a study</h2>
      <label>Run mode<select value={mode} onChange={(e) => setMode(e.target.value as 'demo' | 'local' | 'market' | 'hkust')}>
        <option value="demo">Synthetic demo · No API</option>
        <option value="local">Local data · Scripted roles · No API</option>
        <option value="hkust">Market data · HKUST</option>
        <option value="market">Market data · DeepSeek</option>
      </select></label>
      {mode === 'hkust' && <div className="workflow-school">
        <p>{school?.configured ? 'School key detected. Load the available models, then test the connection.'
          : 'No school key detected. Configure your HKUST key in the local terminal and restart the server. This page does not accept keys.'}</p>
        <label>School model<input list="school-models" value={model}
          onChange={(e) => { setModel(e.target.value); setSchoolCheck(null); }} /></label>
        <datalist id="school-models">{schoolCheck?.models.map((id) => <option value={id} key={id} />)}</datalist>
        <div className="workflow-school-actions">
          <button className="button" disabled={schoolBusy || !school?.configured || !model}
            onClick={() => void testSchool(false)}>Load school models</button>
          <button className="button" disabled={schoolBusy || !school?.configured || !model}
            onClick={() => void testSchool(true)}>Test one structured response</button>
        </div>
        {schoolBusy && <p role="status">Checking the school API… elapsed: {schoolSeconds} s; total timeout: 90 s.</p>}
        {schoolCheck && <p role="status">School API returned {schoolCheck.models.length} models. 
          {schoolCheck.probe && `Structured response passed: ${schoolCheck.probe.model}, input ${schoolCheck.probe.input_tokens} / output ${schoolCheck.probe.output_tokens} tokens.`}</p>}
        <p className="muted">Loading the list only queries model access. The structured test generates one short response and uses school credit. HKUST and the official DeepSeek API use separate keys.</p>
      </div>}
      {mode !== 'demo' && <div className="launch-fields">
        <label className="wide">Economic idea<textarea value={idea} onChange={(e) => setIdea(e.target.value)}
          placeholder="For example: price reversal after temporary liquidity shocks" /></label>
        <label>Training start<input type="date" value={train} onChange={(e) => setTrain(e.target.value)} /></label>
        <label>Validation start<input type="date" value={validation} onChange={(e) => setValidation(e.target.value)} /></label>
        <label>Validation end<input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
      </div>}
      <p>Fixed one-way cost: 1 bps. Long and short exposure: 10% each. Initial study plus at most two revisions. Metrics-only assessment; holdout remains locked.</p>
      <p className="muted">{mode === 'demo' ? 'Synthetic data checks the workflow. It is expected to stop with insufficient evidence.'
        : mode === 'local' ? 'Uses server-configured data with scripted C1–C5 roles and real C6 / C7 calculations. No API required.'
        : 'Uses server-configured market data and model credentials; model calls incur charges. Leave dates blank to use the default research windows.'}</p>
      <button className="button primary" disabled={busy || schoolBusy || (mode === 'hkust' && (!school?.configured || !model))} onClick={() => void launch()}>
        {busy ? 'Starting…' : mode === 'demo' ? 'Run full demo' : 'Start research workflow'}
      </button>
    </section></details>
    <section className="panel workflow-jobs"><h2>Research jobs</h2>
      {!jobs.length && <p className="muted">No research workflow jobs yet.</p>}
      {jobs.map((job) => <button key={job.job_id} className={`workflow-job ${selected === job.job_id ? 'selected' : ''}`}
        onClick={() => choose(job.job_id)}><span>{job.mode === 'demo' ? 'Synthetic demo' : job.mode === 'local' ? 'Local data · Scripted roles' : job.mode === 'hkust' ? 'Market study · HKUST' : 'Market study · DeepSeek'}</span>
        <span>{label(job.status)} · Cycle {job.state?.cycle ?? 0}</span>
        <small>{new Date(job.created).toLocaleString('en-US')}</small></button>)}
    </section>
    {detail && <>
      <section className="panel workflow-status" aria-live="polite">
        <h2>{label(detail.status)} · {label(detail.state?.phase ?? 'starting')}</h2>
        {detail.model && <p>Model provider: {detail.provider} · {detail.model}</p>}
        <p>Cycle {detail.state?.cycle ?? 0} / 3 · {detail.provider === 'mock' ? 'scripted role calls' : 'model calls'} {detail.state?.calls ?? 0} ·
          {detail.provider === 'mock' ? 'Simulated tokens' : 'Token'} {detail.state?.charged_tokens.toLocaleString('en-US') ?? 0} · Executions {detail.state?.execution_attempts ?? 0}</p>
        {detail.state?.stop_reason && <p>Stop reason: {label(detail.state.stop_reason)}</p>}
        {detail.readiness && <div className="workflow-readiness">
          <p>Data coverage: {detail.readiness.status} · Affected assets: {detail.readiness.affected_assets}</p>
          {!detail.readiness.technical_ready && <p>Required source data is incomplete or invalid.
            Research stopped before model generation. No assets were removed or prices filled.</p>}
          <p>{Object.entries(detail.readiness.gap_counts).map(([name, count]) => `${name}: ${count}`).join(' · ')}</p>
          {detail.readiness.errors.map((error, i) => <p key={i}>{error}</p>)}
        </div>}
        {detail.status === 'unknown' && <p>The server restarted or lost its process connection. Saved records are retained; the job will not restart automatically.</p>}
        {detail.active_call && <p>Waiting for model operation: {detail.active_call}</p>}
        {detail.failure && <div className="alert error"><p>{detail.failure.detail}</p>
          {detail.failure.diagnostics?.map((item, index) => <p key={index}>
            {item.error_type}: {item.detail ?? item.validation_codes?.join(', ') ?? 'See the local audit log'}
          </p>)}
        </div>}
      </section>
      {detail.details.map((row, index) => <section className="panel workflow-attempt" key={`${row.attempt.registration_id}-${index}`}>
        <h2>Cycle {row.attempt.cycle} · {row.attempt.hypothesis_id} · r{row.attempt.revision}</h2>
        <p className="mono">{row.attempt.plan_id}{row.attempt.parent_registration_id ? ' · Continues the previous plan' : ''}</p>
        <p><strong>{row.assessment ? label(row.assessment.verdict) : 'Executing'}</strong></p>
        {row.assessment?.failure && <p className="alert error">{row.assessment.failure.code}: {row.assessment.failure.detail}</p>}
        {row.assessment?.metrics && <div className="workflow-table-wrap"><table className="workflow-table">
          <thead><tr><th>Metric</th><th>Training</th><th>Validation</th></tr></thead>
          <tbody>{metricRows.map(([key, title, kind]) => <tr key={key}><th>{title}</th>
            <td>{valueText(row.assessment?.metrics?.train?.[key], kind)}</td>
            <td>{valueText(row.assessment?.metrics?.validation?.[key], kind)}</td></tr>)}</tbody>
        </table></div>}
        {Object.keys(row.curves).length > 0 && <div className="workflow-curves">
          {Object.entries(row.curves).map(([split, points]) => <div key={split}>
            <h3>{split === 'train' ? 'Training' : 'Validation'} net asset value</h3>
            <Chart data={[{ type: 'scatter', mode: 'lines', x: points.map((p) => p.date), y: points.map((p) => p.nav) }]} />
          </div>)}
        </div>}
        {!!row.assessment?.checks?.length && <details><summary>C7 assessment checks</summary>
          {row.assessment.checks.map((check) => <p key={check.name}>{check.passed ? '✓' : '○'} {check.name}: {check.detail}</p>)}
          {!!row.assessment.unexecuted_requirements?.length && <p>Unexecuted requirements: {row.assessment.unexecuted_requirements.join('; ')}</p>}
        </details>}
        {row.decision && <div className="workflow-decision"><h3>C1: {label(row.decision.action)}</h3><p>{row.decision.rationale}</p></div>}
        {!!row.assessment?.limitations?.length && <details><summary>Assumptions and limitations</summary>
          {row.assessment.limitations.map((text) => <p key={text}>{text}</p>)}
        </details>}
      </section>)}
      {!!detail.packages.length && <section className="panel workflow-packages"><h2>Research packages</h2>
        <p>Download each research package for your teammate to import into their local store. Keep all cycles to retain the full history.</p>
        {detail.packages.map((p, i) => <a key={p.registration_id} className="button"
          href={`/api/workflows/${encodeURIComponent(detail.job_id)}/packages/${encodeURIComponent(p.registration_id)}`}>
          Download package {i + 1}</a>)}
      </section>}
    </>}
  </div>;
}
