const IMPROVEMENTS = [
  {
    id: 'alpha101-admission',
    roles: 'C7 · C8',
    title: 'Use two thresholds for Alpha101 admission',
    purpose: 'Compare each measured candidate with the 101-factor benchmark and its training references.',
    steps: [
      {
        label: 'Validation RankIC · 50th percentile or higher',
        text: 'Rank the candidate’s validation RankIC within the frozen Alpha101 benchmark.',
      },
      {
        label: 'Maximum training similarity · below 0.60',
        text: 'Use the largest measured similarity among comparable training references.',
      },
    ],
    evidence: 'Factors shows the percentile, baselines beaten and maximum training similarity in each Alpha101 admission record.',
  },
  {
    id: 'validation-diagnostics',
    roles: 'C2 · C5 · C7',
    title: 'See where each candidate works',
    purpose: 'Use five validation diagnostics to see how performance varies across score groups, holding periods and stock sizes.',
    steps: [
      {
        label: 'Five score groups',
        text: 'Q1 to Q5 show average forward returns, excess returns relative to the eligible stock pool on each date, and date and stock-day counts. Tied scores stay together, and the report shows how often each number of groups was populated.',
      },
      {
        label: 'Lookback sensitivity',
        text: 'C5 registers two nearby windows before backtesting. For candidates that pass C7 with an adjustable lookback, all three windows are compared on the same stocks and dates. The official score uses the original window.',
      },
      {
        label: 'RankIC by holding period',
        text: 'Compare 1-, 3-, 5- and 10-session RankIC using the same entry timing, stocks and dates and the direction set in training. Each forward return ends within the validation window.',
      },
      {
        label: 'RankIC by market cap',
        text: 'Group stocks by their known market cap on the signal date. Report within-group RankIC and sample sizes for small, mid and large stocks.',
      },
      {
        label: 'Simple baseline',
        text: 'For new batches, C2 selects one predefined baseline before backtesting. C7 shows the candidate’s RankIC, the baseline’s RankIC and their difference on the same stocks and dates. The candidate’s ablation control also appears in the detail.',
      },
    ],
    evidence: 'In Mining Pipeline, choose a candidate under Candidate performance and expand “Inspect formula, control and validation diagnostics.” Reports computed for archived candidates are labeled retrospective.',
  },
  {
    id: 'paired-evaluation',
    roles: 'C5 · C6 · C7',
    title: 'Measure what the new formula adds',
    purpose: 'Compare the proposed factor with a control that removes the change under study.',
    steps: [
      {
        label: 'Register the comparison · C5',
        text: 'Record the change, the shared signal direction and the condition that would falsify the hypothesis.',
      },
      {
        label: 'Measure the difference · C6 and C7',
        text: 'Calculate paired RankIC on the same stocks and dates using one direction. Recalculate both validation portfolios using that direction and stocks with both signals available at signal time.',
      },
    ],
    evidence: 'In Candidate performance, expand “Inspect formula, control and validation diagnostics” to see each independently oriented strategy and yearly differences in RankIC, net return and turnover.',
  },
  {
    id: 'batch-feedback',
    roles: 'C8 · C2 · C3',
    title: 'Learn from earlier batches',
    purpose: 'Use measured successes and failures to shape the next proposal.',
    steps: [
      {
        label: 'Record the evidence · C8',
        text: 'Save duplicates and their matching references, cases where the control performed better, insufficient coverage and gains concentrated in one year.',
      },
      {
        label: 'Retrieve and revise · C2 and C3',
        text: 'C2 retrieves relevant positive and negative development examples by mechanism and prediction horizon. C3 explains what changes in the next formula and how to test it.',
      },
    ],
    evidence: 'Inspect Brief & evidence for the evidence retrieval trace and Candidate performance for development feedback. Historical review results stay outside the development memory.',
  },
];

export function Improvements({ study }: { study: string | null }) {
  const pipelineQuery = new URLSearchParams({ view: 'pipeline', ...(study ? { study } : {}) });

  return (
    <div className="content pipeline improvements">
      <header className="pipeline-hero improvements-hero">
        <div className="pipeline-hero-copy">
          <h1>Research Improvements</h1>
          <p>See how the discovery pipeline diagnoses candidate performance, measures a formula’s contribution and uses earlier results to guide new proposals.</p>
        </div>
        <a className="pipeline-action" href={`?${pipelineQuery}`}>
          Open Mining Pipeline <span aria-hidden="true">→</span>
        </a>
      </header>

      <div className="improvement-list">
        {IMPROVEMENTS.map(({ id, roles, title, purpose, steps, evidence }) => (
          <section className="pipeline-card improvement-card" key={id} aria-labelledby={id}>
            <div className="improvement-intro">
              <p className="pipeline-kicker">{roles}</p>
              <h2 id={id}>{title}</h2>
              <p>{purpose}</p>
            </div>
            <dl className="improvement-steps">
              {steps.map(({ label, text }) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>{text}</dd>
                </div>
              ))}
            </dl>
            <div className="improvement-evidence">
              <strong>Where to look</strong>
              <p>{evidence}</p>
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}
