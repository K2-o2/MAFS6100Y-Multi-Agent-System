import { useEffect, useMemo, useState } from 'react';
import type { Data } from 'plotly.js';
import { Chart } from './Chart';
import { evaluatePlan, getRun, listRuns, saveFactor } from './api';
import { Benchmarks } from './Benchmarks';
import { Factors } from './Factors';
import type { Entry, MatrixBlock, RunDetail, RunSummary } from './types';

type View = 'runs' | 'benchmarks' | 'factors';

const ROLE_NAME: Record<string, string> = {
  C1: 'chair',
  C2: 'evidence',
  C3: 'proposer',
  C4: 'challenger',
  C5: 'designer',
};

const OP_LABEL: Record<string, string> = {
  brief: 'brief',
  evidence: 'evidence',
  proposal: 'proposal',
  challenge: 'challenge',
  defense: 'defense',
  ruling: 'ruling',
  plan: 'plan',
};

function compact(value: number | null | undefined): string {
  if (value == null) return '—';
  return value >= 1000 ? `${(value / 1000).toFixed(value >= 10000 ? 0 : 1)}k` : String(value);
}

function num(value: number | null | undefined, digits = 3): string {
  if (value == null) return '—';
  return value.toFixed(digits);
}

function pct(value: number | null | undefined): string {
  if (value == null) return '—';
  return `${(value * 100).toFixed(2)}%`;
}

function money(value: number | null | undefined): string {
  if (value == null) return '—';
  return `$${value.toFixed(3)}`;
}

function issueLabel(issue: { issue_id: string; concern?: string }): string {
  if (/i\d+$/i.test(issue.issue_id) && issue.concern) {
    const words = issue.concern.replace(/^(The|A|An)\s+/i, '').split(/\s+/);
    return `${words.slice(0, 6).join(' ')}${words.length > 6 ? '…' : ''}`;
  }
  const segments = issue.issue_id.split('-').filter((part) => !/^[A-Z]\d+$/i.test(part));
  return segments.slice(-3).join(' ');
}

function shortHypothesis(id: string): string {
  const match = id.match(/(?:^|[^A-Za-z0-9])H(\d+)(?:[^0-9]|$)/i);
  if (match) return `H${match[1]}`;
  return id.split(/[-_]/)[0];
}

function statusClass(status: string): string {
  return status.replace(/[^a-z_]/g, '');
}

function hypothesisIds(entry: Entry, blocks: MatrixBlock[]): string[] {
  const ids = new Set<string>();
  if (entry.hypothesis_id) ids.add(entry.hypothesis_id);
  for (const id of entry.hypotheses ?? []) ids.add(id);
  for (const hyp of entry.summary.hypotheses ?? []) {
    if (hyp.hypothesis_id) ids.add(hyp.hypothesis_id);
  }
  for (const block of blocks) {
    if (entry.operation === 'chair_brief' || entry.operation === 'evidence') {
      ids.add(block.hypothesis_id);
    }
  }
  return [...ids];
}

export function App() {
  const params = new URLSearchParams(window.location.search);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [view, setView] = useState<View>(() => {
    const raw = params.get('view');
    return raw === 'benchmarks' || raw === 'factors' ? raw : 'runs';
  });
  const [selected, setSelected] = useState<string | null>(params.get('run'));
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [planId, setPlanId] = useState<string | null>(null);
  const [filter, setFilter] = useState<string | null>(params.get('filter'));
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listRuns()
      .then((rows) => {
        setRuns(rows);
        setSelected((current) => current ?? rows[0]?.id ?? null);
      })
      .catch((exc) => setError(String(exc)));
  }, []);

  useEffect(() => {
    setSaved(null);
  }, [selected, planId]);

  useEffect(() => {
    if (!selected) return;
    let active = true;
    const load = () => {
      getRun(selected)
        .then((next) => {
          if (!active) return;
          setDetail(next);
          setPlanId((current) =>
            next.plans.some((plan) => plan.plan_id === current)
              ? current
              : (next.plans[0]?.plan_id ?? null),
          );
        })
        .catch((exc) => active && setError(String(exc)));
    };
    load();
    const timer = setInterval(load, 6000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [selected]);

  const plans = detail?.plans ?? [];
  const plan = plans.find((item) => item.plan_id === planId) ?? plans[0];
  const report = plan ? detail?.sandbox?.[plan.plan_id] : undefined;
  const bundle = plan ? detail?.executions?.[plan.plan_id] : undefined;

  const candidates = useMemo(
    () => new Set(detail?.matrix.map((block) => block.hypothesis_id) ?? []),
    [detail],
  );

  const changeFilter = (value: string | null) => {
    setFilter(value);
    const query = new URLSearchParams(window.location.search);
    if (value) query.set('filter', value);
    else query.delete('filter');
    history.replaceState(null, '', `?${query.toString()}`);
  };

  const navigate = (next: View, runId?: string) => {
    setView(next);
    if (runId) setSelected(runId);
    const query = new URLSearchParams();
    const run = runId ?? selected;
    if (run && next === 'runs') query.set('run', run);
    if (next !== 'runs') query.set('view', next);
    history.replaceState(null, '', query.toString() ? `?${query}` : '');
  };

  const evaluate = async () => {
    if (!selected || !plan) return;
    setBusy(true);
    setError(null);
    try {
      const result = await evaluatePlan(selected, plan.plan_id);
      setDetail((current) =>
        current
          ? {
              ...current,
              sandbox: { ...current.sandbox, [plan.plan_id]: result.report },
              executions: { ...current.executions, [plan.plan_id]: result.bundle },
            }
          : current,
      );
    } catch (exc) {
      setError(String(exc));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!selected || !plan) return;
    setError(null);
    try {
      await saveFactor(selected, plan.plan_id, plan.plan_id);
      setSaved(plan.plan_id);
    } catch (exc) {
      setError(String(exc));
    }
  };

  return (
    <div className="app">
      <Sidebar
        view={view}
        onView={navigate}
        runs={runs}
        selected={selected}
        onSelect={(id) => navigate('runs', id)}
      />
      <main>
        <div className="topbar">
          <div className="crumb">
            {view === 'runs' ? (
              <>
                runs<span>/</span>
                {detail?.summary.research_id ?? '—'}
              </>
            ) : (
              view
            )}
          </div>
          {view === 'runs' && detail && (
            <div className="connection">
              <i className={`dot ${statusClass(detail.summary.status)}`} />
              {detail.summary.status.replaceAll('_', ' ')}
              {detail.summary.stop_reason ? ` · ${detail.summary.stop_reason}` : ''}
            </div>
          )}
        </div>
        {view === 'benchmarks' ? (
          <Benchmarks />
        ) : view === 'factors' ? (
          <Factors onOpenRun={(runId) => navigate('runs', runId)} />
        ) : !detail ? (
          <div className="content">
            <div className="empty">Loading runs…</div>
          </div>
        ) : (
          <div className="content">
            <RunHead detail={detail} />
            {error && <div className="alert error">{error}</div>}
            <MetricStrip detail={detail} candidates={candidates.size} />
            <Matrix blocks={detail.matrix} filter={filter} />
            <div className="workbench">
              <section className="panel debate-panel">
                <div className="panel-title">
                  <h2>Debate</h2>
                  <div className="filters">
                    <button
                      className={`filter ${filter == null ? 'active' : ''}`}
                      onClick={() => changeFilter(null)}
                    >
                      all
                    </button>
                    {[...candidates].map((id) => (
                      <button
                        key={id}
                        className={`filter ${filter === id ? 'active' : ''}`}
                        onClick={() => changeFilter(id === filter ? null : id)}
                        title={id}
                      >
                        {shortHypothesis(id)}
                      </button>
                    ))}
                  </div>
                </div>
                <Feed entries={detail.transcript} blocks={detail.matrix} filter={filter} />
              </section>
              <aside className="factor-column">
                <FactorPanel
                  plans={plans}
                  plan={plan}
                  report={report}
                  bundle={bundle}
                  busy={busy}
                  saved={saved === plan?.plan_id}
                  onEvaluate={evaluate}
                  onSave={save}
                  onSelectPlan={setPlanId}
                />
              </aside>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

function Sidebar({
  view,
  onView,
  runs,
  selected,
  onSelect,
}: {
  view: View;
  onView: (view: View) => void;
  runs: RunSummary[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const nav: { id: View; label: string }[] = [
    { id: 'runs', label: 'Runs' },
    { id: 'benchmarks', label: 'Benchmarks' },
    { id: 'factors', label: 'Factors' },
  ];
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brandmark">M</div>
        <div>
          <strong>Research</strong>
          <span>multi-agent</span>
        </div>
      </div>
      <nav className="nav">
        {nav.map((item) => (
          <button
            key={item.id}
            className={`navitem ${view === item.id ? 'active' : ''}`}
            onClick={() => onView(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>
      {view === 'runs' && <div className="navlabel">Recent</div>}
      {view === 'runs' && <div className="runlist">
        {runs.map((run) => (
          <button
            key={run.id}
            className={`runlink ${selected === run.id ? 'active' : ''}`}
            onClick={() => onSelect(run.id)}
          >
            <i className={`dot ${statusClass(run.status)}`} />
            <span className="runlabel" title={run.research_id}>
              {run.id}
            </span>
            <small>{run.plans}</small>
          </button>
        ))}
      </div>}
      <div className="sidebar-foot">
        <span>{runs.length} runs</span>
        <span>icap-1</span>
      </div>
    </aside>
  );
}

function RunHead({ detail }: { detail: RunDetail }) {
  const { summary, request, cost } = detail;
  return (
    <div className="run-head">
      <div className="eyebrow">
        {summary.as_of} · {summary.universe}
      </div>
      <div className="run-title">
        <h1>{request.question || summary.question}</h1>
        <div className="run-tags">
          <span className="tag">{summary.model ?? 'mock'}</span>
          <span className="tag ghost">{money(cost.estimated_usd)}</span>
        </div>
      </div>
    </div>
  );
}

function MetricStrip({ detail, candidates }: { detail: RunDetail; candidates: number }) {
  const { summary, cost } = detail;
  return (
    <div className="metrics">
      <div className="metric">
        <span>Plans</span>
        <strong>{summary.plans}</strong>
        <small>{candidates} candidates</small>
      </div>
      <div className="metric">
        <span>Calls</span>
        <strong>{summary.calls}</strong>
        <small>{detail.transcript.length} turns</small>
      </div>
      <div className="metric">
        <span>Tokens</span>
        <strong>{compact(cost.total_tokens)}</strong>
        <small>
          in {compact(cost.input_tokens)} / out {compact(cost.output_tokens)}
        </small>
      </div>
      <div className="metric">
        <span>Cost</span>
        <strong>{money(cost.estimated_usd)}</strong>
        <small>est. off-peak</small>
      </div>
    </div>
  );
}

function FilteredEntries({
  entries,
  blocks,
  filter,
}: {
  entries: Entry[];
  blocks: MatrixBlock[];
  filter: string | null;
}) {
  if (!filter) return <>{entries.map((entry) => <Turn key={entry.call_id} entry={entry} />)}</>;
  return (
    <>
      {entries
        .filter((entry) => {
          const ids = hypothesisIds(entry, blocks);
          return ids.length === 0 || ids.includes(filter);
        })
        .map((entry) => (
          <Turn key={entry.call_id} entry={entry} filter={filter} />
        ))}
    </>
  );
}

function Feed({
  entries,
  blocks,
  filter,
}: {
  entries: Entry[];
  blocks: MatrixBlock[];
  filter: string | null;
}) {
  const rounds = useMemo(
    () => [...new Set(entries.map((entry) => entry.round))].sort((a, b) => a - b),
    [entries],
  );
  return (
    <div className="feed">
      {rounds.map((round) => {
        const subset = entries.filter((entry) => entry.round === round);
        return (
          <section className="round" key={round}>
            <div className="round-mark">
              <span>R{round}</span>
              <i />
            </div>
            <div className="round-body">
              <FilteredEntries entries={subset} blocks={blocks} filter={filter} />
            </div>
          </section>
        );
      })}
    </div>
  );
}

function Turn({ entry, filter }: { entry: Entry; filter?: string | null }) {
  const summary = entry.summary;
  const label = entry.kind === 'proposal' && summary.revision ? 'revision' : OP_LABEL[entry.kind] ?? entry.kind;
  return (
    <article className={`turn role-${entry.role}`}>
      <div className="turn-head">
        <span className={`role role-${entry.role}`} title={ROLE_NAME[entry.role]}>
          {entry.role}
        </span>
        <span className="turn-kind">{label}</span>
        {entry.hypothesis_id && (
          <span className="turn-hyp">{shortHypothesis(entry.hypothesis_id)}</span>
        )}
        <span className="turn-meta">
          {entry.seconds != null ? `${entry.seconds.toFixed(0)}s` : ''}
          {entry.tokens != null ? ` · ${compact(entry.tokens)}` : ''}
        </span>
      </div>
      <div className="turn-body">
        {entry.error && <div className="alert error">{entry.error}</div>}
        {entry.kind === 'brief' && <Brief summary={summary} />}
        {entry.kind === 'evidence' && <Evidence summary={summary} />}
        {entry.kind === 'proposal' && <Proposal summary={summary} filter={filter} />}
        {entry.kind === 'challenge' && <Challenge summary={summary} />}
        {entry.kind === 'defense' && <Defense summary={summary} />}
        {entry.kind === 'ruling' && <Ruling summary={summary} filter={filter} />}
        {entry.kind === 'plan' && <PlanTurn summary={summary} />}
      </div>
    </article>
  );
}

function Brief({ summary }: { summary: Record<string, any> }) {
  const criteria: string[] = summary.success_criteria ?? [];
  const constraints: string[] = summary.constraints ?? [];
  return (
    <>
      <p className="lede clamp-3">{summary.objective}</p>
      <details className="more">
        <summary>
          {criteria.length} criteria · {constraints.length} constraints
        </summary>
        <ol className="criteria">
          {criteria.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ol>
      </details>
    </>
  );
}

function Evidence({ summary }: { summary: Record<string, any> }) {
  const claims: { claim: string; evidence_ids: string[] }[] = summary.claims ?? [];
  const limits: string[] = summary.limitations ?? [];
  return (
    <>
      <ul className="claims">
        {claims.map((claim) => (
          <li key={claim.claim}>
            <p className="clamp-2">{claim.claim}</p>
            <div className="chips">
              {(claim.evidence_ids ?? []).map((id) => (
                <span className="chip mono" key={id}>
                  {id}
                </span>
              ))}
            </div>
          </li>
        ))}
      </ul>
      <details className="more">
        <summary>{limits.length} limits</summary>
        <ul className="limits">
          {limits.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </details>
    </>
  );
}

function Formula({ value, small = false }: { value: string; small?: boolean }) {
  return (
    <pre className={`formula ${small ? 'small' : ''}`}>
      <code>{value}</code>
    </pre>
  );
}

function Proposal({ summary, filter }: { summary: Record<string, any>; filter?: string | null }) {
  const hypotheses = (summary.hypotheses ?? []).filter(
    (hyp: Record<string, any>) => !filter || hyp.hypothesis_id === filter,
  );
  return (
    <div className="hypo-grid">
      {hypotheses.map((hyp: Record<string, any>) => (
        <div className="hypo" key={hyp.hypothesis_id}>
          <div className="hypo-head">
            <strong>{hyp.title}</strong>
            <span className="mono">r{hyp.revision}</span>
          </div>
          {summary.previous_expressions?.[hyp.hypothesis_id] &&
            summary.previous_expressions[hyp.hypothesis_id] !== hyp.conceptual_expression && (
              <div className="formula-diff">
                <code>{summary.previous_expressions[hyp.hypothesis_id]}</code>
                <span>→</span>
              </div>
            )}
          <Formula value={hyp.conceptual_expression} small />
          <div className="chips">
            <span className="chip">{hyp.direction}</span>
            {hyp.horizon_tier && <span className="chip">{hyp.horizon_tier}</span>}
            <span className="chip">L {hyp.lookback_days}</span>
            <span className="chip">H {hyp.holding_period_days}</span>
          </div>
          <p className="clamp-2">{hyp.mechanism}</p>
        </div>
      ))}
    </div>
  );
}

function IssueList({ issues }: { issues: any[] }) {
  if (!issues?.length) return <p className="muted">no issue</p>;
  return (
    <ul className="issue-list">
      {issues.map((issue) => (
        <li className={`issue sev-${issue.severity}`} key={issue.issue_id}>
          <i className={`sevdot ${issue.severity}`} />
          <div>
            <div className="issue-head">
              <code>{issue.issue_id}</code>
              <span className="cat">{issue.category}</span>
              {issue.blocker_kind && issue.blocker_kind !== 'design' && (
                <span className={`kindtag ${issue.blocker_kind}`}>{issue.blocker_kind}</span>
              )}
            </div>
            <p className="clamp-3">{issue.concern}</p>
            <details className="more">
              <summary>test</summary>
              <p>{issue.required_test}</p>
            </details>
          </div>
        </li>
      ))}
    </ul>
  );
}

function Challenge({ summary }: { summary: Record<string, any> }) {
  const verdicts: any[] = summary.prior_issue_verdicts ?? [];
  return (
    <>
      <div className="verdict-row">
        <span className={`verdict ${summary.verdict}`}>{summary.verdict}</span>
        <span className="muted">{summary.issues?.length ?? 0} issues</span>
        {summary.revision_delta && (
          <span className={`chip ${summary.revision_delta.expression_changed ? 'changed' : 'unchanged'}`}>
            Δ {summary.revision_delta.expression_changed ? 'formula' : 'text'}
          </span>
        )}
        {verdicts.length > 0 && (
          <span className="prior">
            {verdicts.map((item) => (
              <span className={`chip ${item.status}`} key={item.issue_id} title={item.rationale}>
                {item.issue_id.replace(/^.*-/, '')} {item.status.replace('_', ' ')}
              </span>
            ))}
          </span>
        )}
      </div>
      <IssueList issues={summary.issues ?? []} />
    </>
  );
}

function Defense({ summary }: { summary: Record<string, any> }) {
  return (
    <ul className="defense-list">
      {(summary.defenses ?? []).map((item: Record<string, any>) => (
        <li key={item.issue_id}>
          <div className="defense-head">
            <span className={`stance ${item.stance}`}>{item.stance}</span>
            <code>{item.issue_id}</code>
          </div>
          <p className="clamp-3">{item.argument}</p>
        </li>
      ))}
    </ul>
  );
}

function Ruling({ summary, filter }: { summary: Record<string, any>; filter?: string | null }) {
  const decisions = (summary.decisions ?? []).filter(
    (decision: Record<string, any>) => !filter || decision.hypothesis_id === filter,
  );
  return (
    <div className="decisions">
      {decisions.map((decision: Record<string, any>) => (
        <div className="decision" key={decision.hypothesis_id}>
          <div className="decision-head">
            <span className={`action ${decision.action}`}>{decision.action}</span>
            <strong>{shortHypothesis(decision.hypothesis_id)}</strong>
            <span className="mono">r{decision.revision}</span>
          </div>
          <p className="clamp-3">{decision.rationale}</p>
          <div className="chips">
            {(decision.rulings ?? []).map((ruling: Record<string, any>) => (
              <span className={`chip ${ruling.ruling}`} key={ruling.issue_id} title={ruling.rationale}>
                {ruling.issue_id.replace(/^.*-/, '')}
              </span>
            ))}
            {(decision.resolved_issue_ids ?? []).map((id: string) => (
              <span className="chip resolved" key={id}>
                {id.replace(/^.*-/, '')}
              </span>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

function PlanTurn({ summary }: { summary: Record<string, any> }) {
  const tests: any[] = summary.tests ?? [];
  return (
    <>
      <Formula value={summary.expression} small />
      <div className="chips">
        <span className="chip">{summary.direction}</span>
        <span className="chip">L {summary.signal_lag_days}</span>
        <span className="chip">H {summary.holding_period_days}</span>
        {(summary.costs_bps ?? []).map((cost: number) => (
          <span className="chip" key={cost}>
            {cost} bps
          </span>
        ))}
      </div>
      <details className="more">
        <summary>{tests.length} tests</summary>
        <ol className="tests">
          {tests.map((test) => (
            <li key={test.test_id}>
              <code>{test.test_id}</code>
              <p>{test.procedure}</p>
              <div className="chips">
                {(test.addresses_issue_ids ?? []).map((id: string) => (
                  <span className="chip mono" key={id}>
                    {id.replace(/^.*-/, '')}
                  </span>
                ))}
              </div>
            </li>
          ))}
        </ol>
      </details>
    </>
  );
}

function FactorPanel({
  plans,
  plan,
  report,
  bundle,
  busy,
  saved,
  onEvaluate,
  onSave,
  onSelectPlan,
}: {
  plans: Record<string, any>[];
  plan: Record<string, any> | undefined;
  report: Record<string, any> | undefined;
  bundle: Record<string, any> | undefined;
  busy: boolean;
  saved: boolean;
  onEvaluate: () => void;
  onSave: () => void;
  onSelectPlan: (id: string) => void;
}) {
  const metrics = report?.metrics ?? {};
  const values: any[] = bundle?.result?.metrics ?? [];
  const metric = (name: string) => values.find((item) => item.name === name)?.value;
  const rankIc = metrics.rank_ic ?? metric('rank_ic');
  const icIr = metrics.ic_ir ?? metric('ic_ir');
  const net = metrics.net_quantile_spread ?? metric('net_quantile_spread');
  const coverage = report?.mean_coverage ?? metric('mean_coverage');
  const yearly: Record<string, number> = report?.yearly_rank_ic ?? {};
  const years = Object.keys(yearly);
  const icData: Data[] = [
    {
      type: 'bar',
      x: years,
      y: years.map((year) => yearly[year]),
      marker: { color: years.map((year) => (yearly[year] >= 0 ? '#2f7d68' : '#b06a4f')) },
    },
  ];
  const quantiles: number[] = report?.quantile_mean_returns ?? [];
  const quantileData: Data[] = [
    {
      type: 'bar',
      x: quantiles.map((_, index) => String(index + 1)),
      y: quantiles,
      marker: { color: '#5b9a87' },
    },
  ];
  return (
    <section className="panel factor-panel">
      <div className="panel-title">
        <h2>Factor</h2>
        {plans.length > 1 && (
          <select value={plan?.plan_id ?? ''} onChange={(event) => onSelectPlan(event.target.value)}>
            {plans.map((item) => (
              <option key={item.plan_id} value={item.plan_id}>
                {item.plan_id}
              </option>
            ))}
          </select>
        )}
      </div>
      {!plan ? (
        <div className="panel-body muted">No plan cleared the gate.</div>
      ) : (
        <div className="panel-body">
          <button
            className="formula-copy"
            title="Copy expression"
            onClick={() => navigator.clipboard?.writeText(plan.factor.conceptual_expression)}
          >
            <Formula value={plan.factor.conceptual_expression} />
          </button>
          <div className="chips">
            <span className="chip">{plan.factor.direction}</span>
            <span className="chip">H {plan.holding_period_days}</span>
            <span className="chip">lag {plan.signal_lag_days}</span>
            {(plan.costs_bps ?? []).map((cost: number) => (
              <span className="chip" key={cost}>
                {cost} bps
              </span>
            ))}
          </div>
          <div className="factor-metrics">
            <div className="fmetric">
              <span>Rank IC</span>
              <strong>{num(rankIc, 4)}</strong>
            </div>
            <div className="fmetric">
              <span>ICIR</span>
              <strong>{num(icIr, 3)}</strong>
            </div>
            <div className="fmetric">
              <span>Net spread</span>
              <strong>{pct(net)}</strong>
            </div>
            <div className="fmetric">
              <span>Coverage</span>
              <strong>{pct(coverage)}</strong>
            </div>
          </div>
          {report ? (
            <div className="charts">
              <div className="chart-card">
                <h3>Rank IC by year</h3>
                <Chart data={icData} height={150} />
              </div>
              <div className="chart-card">
                <h3>Quantile forward returns</h3>
                <Chart data={quantileData} height={150} />
              </div>
            </div>
          ) : null}
          <div className="evaluate-row">
            {report ? (
              <button className="button subtle" disabled={saved} onClick={onSave}>
                {saved ? 'saved' : 'save to library'}
              </button>
            ) : (
              <button className="button primary" disabled={busy} onClick={onEvaluate}>
                {busy ? 'evaluating…' : 'evaluate'}
              </button>
            )}
            <span className="muted">sandbox reference</span>
          </div>
          <details className="more">
            <summary>{plan.tests.length} tests</summary>
            <ol className="tests">
              {plan.tests.map((test: any) => (
                <li key={test.test_id}>
                  <code>{test.test_id}</code>
                  <p>{test.procedure}</p>
                </li>
              ))}
            </ol>
          </details>
          {bundle && (
            <div className="factor-note">
              sandbox · {bundle.validation?.decision}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function Matrix({ blocks, filter }: { blocks: MatrixBlock[]; filter?: string | null }) {
  if (!blocks.length) return null;
  return (
    <section className="panel matrix-panel">
      <div className="panel-title">
        <h2>Issues</h2>
      </div>
      <div className="matrix-wrap">
        {blocks.map((block) => {
          const counts = block.issues.reduce<Record<string, number>>((acc, issue) => {
            acc[issue.status] = (acc[issue.status] ?? 0) + 1;
            return acc;
          }, {});
          return (
            <div
              className={`candidate ${filter && block.hypothesis_id !== filter ? 'dim' : ''}`}
              key={block.hypothesis_id}
            >
              <div className="candidate-head">
                <strong>{block.hypothesis_id}</strong>
                <span>
                  {counts.sustained ?? 0} sustained · {counts.resolved ?? 0} resolved
                </span>
              </div>
              <div
                className="matrix"
                style={{
                  gridTemplateColumns: `minmax(170px, 1fr) repeat(${block.rounds.length}, 18px)`,
                }}
              >
                <div className="mrow head">
                  <span />
                  {block.rounds.map((round) => (
                    <span key={round}>R{round}</span>
                  ))}
                </div>
                {block.issues.map((issue) => (
                  <div className="mrow" key={issue.issue_id}>
                    <span
                      className="ilabel"
                      title={`${issue.issue_id} · ${issue.category} · ${issue.concern ?? ''}`}
                    >
                      <i className={`sevdot ${issue.severity}`} />
                      <span className="ilabel-text">{issueLabel(issue)}</span>
                      {issue.repeats > 0 && <em>×{issue.repeats + 1}</em>}
                    </span>
                    {block.rounds.map((round, index) => (
                      <span
                        className={`cell ${issue.cells[index] ?? ''}`}
                        key={round}
                        title={`${issue.issue_id} · R${round} · ${issue.cells[index] || '—'}`}
                      />
                    ))}
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
