import { useState } from 'react';
import type { Factor } from './FactorLeaderboard';
import { factorTitle, number } from './discoveryPresentation';

const steps = [
  { role: 'C1', title: 'Set research scope', kind: 'LLM',
    input: 'Frozen dates, costs, supported data and the admission policy.',
    output: 'A research brief with objectives and constraints. The model cannot change the benchmark or execution rules.' },
  { role: 'C3', title: 'Form a hypothesis', kind: 'LLM',
    input: 'The scope, prior themes and themes already explored in this batch.',
    output: 'An economic mechanism and a fresh seed theme, before Alpha101 formula retrieval.' },
  { role: 'C2', title: 'Retrieve knowledge', kind: 'LLM + retrieval',
    input: 'The seed, source cards, training diagnostics and a frozen development-memory snapshot.',
    output: 'One related and one different-family Alpha101 reference, a relevant failure and a paired-change experience when available. References inform the idea; they do not prescribe its formula.' },
  { role: 'C3', title: 'Invent a paired design', kind: 'LLM',
    input: 'The hypothesis, retrieved evidence and this candidate’s own earlier feedback.',
    output: 'A primary expression, one control expression, source IDs, a mechanism and a rationale for the key change. Unsupported operators and duplicate syntax are checked.' },
  { role: 'C4', title: 'Challenge the design', kind: 'LLM',
    input: 'The proposal and its knowledge context.',
    output: 'Concrete objections about timing, leakage, economic logic, redundancy and whether the control tests the claimed change.' },
  { role: 'C3', title: 'Defend each claim', kind: 'LLM',
    input: 'The proposal and every C4 issue.',
    output: 'An answer to every issue, including which objections are accepted. Unresolved blocking issues prevent execution.' },
  { role: 'C1', title: 'Review the design', kind: 'LLM',
    input: 'The proposal, challenge and defense.',
    output: 'Evaluate, revise or stop. A revision returns to C3; every seed has at most two revisions in total.' },
  { role: 'C5', title: 'Register exactly', kind: 'LLM + validation',
    input: 'The reviewed primary and control expressions and supported capabilities.',
    output: 'An executable experiment registration. C5 must preserve both expressions exactly; it cannot silently repair or replace a formula.' },
  { role: 'C6', title: 'Run paired backtests', kind: 'Deterministic tool',
    input: 'The registered pair and the same frozen market data and execution protocol used for baselines.',
    output: 'Signals, training-frozen direction and main/control daily ledgers. Five-day horizon; next-open execution; 10% NAV per leg; one-way cost of 1 bps.' },
  { role: 'C7', title: 'Score quality & novelty', kind: 'Deterministic tool',
    input: 'Backtest ledgers, comparable Alpha101 results and training-period reference signals.',
    output: 'IC, RankIC, ICIR, net return, Sharpe, drawdown, turnover, benchmark wins and similarity. Current v2: validation percentile ≥ 50 and training similarity < 0.70; no absolute RankIC or profitability gate.' },
  { role: 'C1', title: 'Decide from evidence', kind: 'LLM + selection rules',
    input: 'Measured metrics, paired-control differences, gate failures and remaining revisions.',
    output: 'Retain, revise or stop. At batch end, eligible candidates are ranked by validation RankIC and checked for redundancy against selected peers.' },
  { role: 'C8', title: 'Archive & remember', kind: 'Deterministic store',
    input: 'All proposals, failures, measurements and decisions, including unsuccessful versions.',
    output: 'Append-only SQLite records and evidence files. Completed-batch development experience becomes available to the next batch’s C2; the current batch’s shared memory stays frozen.' },
];

export function DiscoveryProcess({ cards, translated, baselines, example }: {
  cards: number; translated: number; baselines?: number; example?: Factor;
}) {
  const [active, setActive] = useState(2);
  const step = steps[active];
  return <section id="discovery-process" className="panel discovery-process">
    <div className="discovery-section-heading">
      <div><div className="eyebrow">01 / HOW DISCOVERY WORKS</div><h2>From classic knowledge to a new factor</h2></div>
      <span className="discovery-pill">Hypothesis → evidence → bounded revision</span>
    </div>
    <div className="knowledge-paths">
      <article className="knowledge-path"><span className="path-label">KNOWLEDGE / C2</span>
        <h3>{cards || '—'} source cards → ideas</h3>
        <p>Alpha101 formulas, operators and limitations help explain mechanisms. Retrieval follows the initial hypothesis and includes a different-family reference to broaden the search.</p>
        <a href="#knowledge-catalogue">Explore source cards ↓</a>
      </article>
      <article className="knowledge-path benchmark-path"><span className="path-label">BENCHMARK / C7</span>
        <h3>{translated || '—'} translated → {baselines ?? '—'} comparable</h3>
        <p>Computable implementations are frozen and evaluated with the same protocol. Wins compare mean RankIC in the same period; the denominator is the comparable set, not all 101 formulas.</p>
        <a href="#benchmark-preparation">Inspect the benchmark ↓</a>
      </article>
    </div>
    <p className="process-instruction">Select a step to inspect its actual responsibility, inputs and outputs. C1–C5 use the configured language model; C6–C8 execute code.</p>
    <div className="process-bands">
      {['Hypothesize & retrieve', 'Challenge & register', 'Execute & learn'].map((label, band) =>
        <div className="process-band" key={label}>
          <div className="process-band-label"><span>0{band + 1}</span>{label}</div>
          <div className="process-nodes">
            {steps.slice(band * 4, band * 4 + 4).map((s, i) => {
              const index = band * 4 + i;
              return <button type="button" className={`process-node ${active === index ? 'active' : ''}`}
                key={index} aria-pressed={active === index} aria-controls="process-inspector"
                onClick={() => setActive(index)}>
                <span className="process-node-meta"><span className={`role role-${s.role}`}>{s.role}</span><small>{String(index + 1).padStart(2, '0')}</small></span>
                <strong>{s.title}</strong><span className="process-node-kind">{s.kind}</span>
              </button>;
            })}
          </div>
        </div>)}
    </div>
    <div id="process-inspector" className="process-inspector" aria-live="polite">
      <div className="process-inspector-head"><span className={`role role-${step.role}`}>{step.role}</span>
        <h3>{step.title}</h3><span>{step.kind}</span></div>
      <div className="process-io"><div><h4>Receives</h4><p>{step.input}</p></div><div><h4>Produces</h4><p>{step.output}</p></div></div>
    </div>
    <div className="process-feedback">
      <p><strong>↶ Candidate feedback</strong> C1 → C3 · initial version + at most 2 revisions</p>
      <p><strong>↻ Development memory</strong> C8 → next batch’s C2 · successes, failures and paired changes</p>
    </div>
    {example && <aside className="process-example">
      <span className="path-label">ONE REAL ARCHIVED DESIGN</span><h3>{factorTitle(example)} · {example.candidate_id}</h3>
      <p>References: {example.source_factor_ids.join(' + ')} → C3’s registered expression → C6/C7 validation RankIC {number(example.metrics.validation?.rank_ic)}; strictly beats {example.comparison.validation?.beats}/{example.comparison.validation?.baseline_count} baselines.</p>
      <pre className="formula"><code>{example.expression}</code></pre>
      <p>Training froze direction at {example.direction}; the traded signal is direction × this expression. Full primary/control evidence appears below.</p>
    </aside>}
    <div className="process-release"><strong>Freeze → evaluate → mark every retained factor</strong>
      <p>Freeze the complete candidate list, directions and policy before opening the final window. The current 2023+ window is a historical review because it was opened previously. Its results stay outside development memory.</p>
    </div>
    {example && <div className="discovery-windows">
      <div><span>TRAINING</span><strong>{example.policy.train?.start} → {example.policy.train?.end}</strong><p>Freeze signal direction; measure reference similarity.</p></div>
      <div><span>VALIDATION</span><strong>{example.policy.validation?.start} → {example.policy.validation?.end}</strong><p>Compare RankIC percentiles; rank and select candidates.</p></div>
      <div><span>LATER EVALUATION</span><strong>{example.policy.test?.start} → {example.policy.test?.end}</strong><p>Mark all frozen candidates; keep results out of development memory.</p></div>
    </div>}
    <p className="process-footnote">Learning here means retrieving archived experiments and revising designs with measured feedback. The system does not fine-tune model weights.</p>
  </section>;
}
