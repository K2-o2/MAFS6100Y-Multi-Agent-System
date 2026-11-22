import { useState } from 'react';

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
interface TraceRecord {
  role: string;
  operation: string;
  call_id?: number;
  input: Record<string, Json>;
  output: Record<string, Json>;
}
export interface WorkflowTraceData {
  is_demo: boolean;
  is_local: boolean;
  provenance: string;
  factor: {
    title: string;
    expression: string;
    mechanism: string | null;
    holding_period_days: number;
    direction: string;
    plan: {
      rebalance_every_days: number;
      signal_lag_days: number;
      costs_bps: number[];
      splits: Record<string, { start: string; end: string } | null>;
    } | null;
  } | null;
  stages: { id: string; title: string; description: string; status: string; records: TraceRecord[] }[];
  final_reviews: TraceRecord[];
}

const names: Record<string, string> = {
  chair_brief: 'C1 research brief', evidence: 'C2 evidence assessment', hypotheses: 'C3 factor hypothesis',
  challenge: 'C4 independent challenge', defense: 'C3 defense', chair_decision: 'C1 debate ruling',
  design: 'C5 frozen experiment plan', backtest: 'C6 backtest result', assessment: 'C7 assessment result',
  archive_decision: 'C8 decision archive', export_package: 'C8 research package export',
};
const states: Record<string, string> = {
  completed: 'Recorded', failed: 'Execution failed', pending: 'Pending', unreached: 'Not reached',
};
const explanations: Record<string, [string, string]> = {
  C1: ['Define the research scope', 'Define the question, universe, sample windows and success criteria before observing backtest results.'],
  C2: ['Separate evidence from data limitations', 'Check the snapshot, fields and availability dates. Disclose price-adjustment and membership assumptions. File availability does not establish an economic mechanism.'],
  C3: ['Turn the idea into an executable factor', 'Specify the expression, direction, lookback, holding horizon and falsification criteria. Revisions keep the hypothesis identity and increment its version.'],
  C4: ['Challenge → Defense → Issue-by-issue ruling', 'C4 checks leakage, selection bias, economic reasoning, data and costs. C3 responds; C1 advances, revises or rejects. Expand the archived records below to inspect the exchange.'],
  C5: ['Freeze the plan before calculating', 'Freeze the expression, samples, next-open execution rule and 1 bps one-way cost. The holding horizon equals the rebalance interval; holdout remains locked.'],
  C6: ['Compute NAV and the trading ledger', 'Training and validation start with independent capital. Select stocks by signal, trade position differences at the next open, mark at the close and charge actual traded notional. Missing required prices stop execution.'],
  C7: ['Recompute metrics from the ledger', 'Compute RankIC, ICIR, net return, Sharpe, maximum drawdown and turnover. Require training RankIC ≥ 0.05, validation RankIC ≥ 0.03 and validation net return > 0. Assessment is metrics-only.'],
  C8: ['Make the experiment auditable and shareable', 'Archive the plan, execution evidence and final C1 decision. Export a research package your teammate can import. The generated download is available below.'],
};

function snippets(record: TraceRecord): string[] {
  const o = record.output;
  const result: string[] = [];
  for (const key of ['objective', 'claim', 'mechanism', 'prediction', 'rationale', 'detail', 'no_issue_justification']) {
    if (typeof o[key] === 'string') result.push(o[key] as string);
  }
  for (const key of ['hypotheses', 'claims', 'issues', 'decisions', 'defenses']) {
    const items = o[key];
    if (Array.isArray(items)) for (const item of items) {
      if (!item || typeof item !== 'object' || Array.isArray(item)) continue;
      const text = item.concern ?? item.argument ?? item.rationale ?? item.claim ?? item.mechanism;
      if (typeof text === 'string') result.push(text);
    }
  }
  if (!result.length && typeof o.verdict === 'string') result.push(`Assessment: ${o.verdict}`);
  if (!result.length && typeof o.split === 'string') result.push(`${o.split === 'train' ? 'Training' : 'Validation'}: ${o.kind}`);
  if (!result.length && o.packages) result.push('The research package is ready to download and import into another local store.');
  return result;
}

export function WorkflowTrace({ trace }: { trace: WorkflowTraceData }) {
  const [selected, setSelected] = useState(0);
  const stage = trace.stages[selected];
  const factor = trace.factor;
  const reference = factor?.expression.replace(/\s/g, '') === '-return(close,5)';
  const [heading, explanation] = explanations[stage.id];
  return <section className="panel workflow-trace" aria-label="C1–C8 factor walkthrough">
    <div className="trace-heading"><div>
      <div className="eyebrow">Factor research · Workflow replay</div>
      <h2>{trace.is_demo && reference ? 'Five-day short-term reversal' : factor?.title ?? 'Research workflow records'}</h2>
    </div><span className={`trace-badge ${trace.is_demo ? 'demo' : ''}`}>
      {trace.is_demo ? 'Synthetic demo · Not market evidence' : trace.is_local ? 'Local workflow · Scripted roles' : 'Market research records'}
    </span></div>
    <p className="muted">{trace.provenance}. Each stage uses saved records from this run. Select C1–C8 to explore.</p>
    {factor && <div className="trace-factor">
      <code>{factor.expression}</code>
      <p>{reference ? 'A larger price decline over the past five trading days produces a higher signal. Rank stocks by this signal to form the long-short portfolio.' : factor.mechanism}</p>
      <div className="trace-facts">
        <span>Holding horizon <strong>{factor.holding_period_days} trading {factor.holding_period_days === 1 ? 'day' : 'days'}</strong></span>
        <span>Direction <strong>{factor.direction === 'positive' ? 'Positive' : 'Negative'}</strong></span>
        {factor.plan && <>
          <span>Rebalance interval <strong>{factor.plan.rebalance_every_days} {factor.plan.rebalance_every_days === 1 ? 'day' : 'days'}</strong></span>
          <span>Execution lag <strong>{factor.plan.signal_lag_days} {factor.plan.signal_lag_days === 1 ? 'day' : 'days'}</strong></span>
          <span>One-way cost <strong>{factor.plan.costs_bps.join(' / ')} bps</strong></span>
          <span>Holdout <strong>Locked</strong></span>
        </>}
      </div>
      {trace.is_demo && <p className="trace-demo-note">20 synthetic stocks. Select the top and bottom 10% (2 stocks per leg), with 10% NAV exposure per leg. Role responses are scripted Mock outputs; C6 / C7 actually compute the ledger and metrics.</p>}
    </div>}
    <div className="trace-steps" role="tablist" aria-label="Research stages">
      {trace.stages.map((item, index) => <button key={item.id} type="button" role="tab"
        id={`trace-tab-${item.id}`} aria-controls={`trace-panel-${item.id}`}
        aria-selected={selected === index} className={`trace-step ${selected === index ? 'active' : ''} ${item.status}`}
        onClick={() => setSelected(index)}>
        <strong>{item.id}</strong><span>{item.title}</span><small>{states[item.status]}</small>
      </button>)}
    </div>
    <div className="trace-stage" role="tabpanel" id={`trace-panel-${stage.id}`} aria-labelledby={`trace-tab-${stage.id}`}>
      <div className="trace-stage-head"><h3>{stage.id} · {heading}</h3><span>{states[stage.status]} · {stage.records.length} {stage.records.length === 1 ? 'record' : 'records'}</span></div>
      <p>{explanation}</p><p className="muted">{stage.description}</p>
      {!stage.records.length && <p className="trace-empty">This run has not reached this stage. No output records are available.</p>}
      {stage.records.map((record, index) => <article className="trace-record" key={`${stage.id}-${record.call_id ?? index}`}>
        <h4>{names[record.operation] ?? record.operation}{record.call_id != null && <small> · Call #{record.call_id}</small>}</h4>
        {snippets(record).map((text, i) => <p key={i}>{text}</p>)}
        <div className="trace-io">
          <details><summary>Input record</summary><pre>{JSON.stringify(record.input, null, 2)}</pre></details>
          <details><summary>Output record</summary><pre>{JSON.stringify(record.output, null, 2)}</pre></details>
        </div>
      </article>)}
      <div className="trace-controls">
        <button className="button" disabled={selected === 0} onClick={() => setSelected(selected - 1)}>← Previous</button>
        <span>{selected + 1} / 8</span>
        <button className="button" disabled={selected === 7} onClick={() => setSelected(selected + 1)}>Next →</button>
      </div>
    </div>
    {trace.final_reviews.length > 0 && <div className="trace-feedback">
      <strong>C7 → C1 review → C8 archive</strong>
      {trace.is_demo && <p>The walkthrough has finished. Synthetic evidence cannot qualify a real research candidate, so C1 stops and C8 archives the decision.</p>}
      {trace.final_reviews.map((record, i) => <details key={i}><summary>View final C1 review #{record.call_id}</summary>
        <pre>{JSON.stringify(record.output, null, 2)}</pre></details>)}
    </div>}
  </section>;
}
