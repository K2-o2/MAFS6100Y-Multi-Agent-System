type Sample = { dates: number | null; stock_days: number | null };

export type CandidateDiagnosticReport = {
  status: 'measured'; source: 'registered' | 'retrospective';
  direction: number; horizon: number;
  quintiles: {
    groups: { group: number; mean_return: number | null; mean_excess: number | null;
      days: number | null; stock_days: number | null }[];
    dates_by_group_count: Record<string, number | null>;
  };
  holding_periods: { sample: Sample; periods: Record<string, number | null> };
  market_cap: (Sample & { group: 'small' | 'mid' | 'large'; rank_ic: number | null })[];
  simple_baseline: {
    id: string | null; expression: string | null;
    primary_rank_ic: number | null; control_rank_ic: number | null; delta_rank_ic: number | null;
    observations: number | null; eligible_dates: number | null; min_coverage: number | null;
  };
  parameter_sensitivity: {
    operator: string | null; original_window: number | null; sample: Sample;
    variants: { window: number; expression: string; rank_ic: number | null }[];
  } | null;
} | { status: 'unavailable'; source: 'registered' | 'retrospective'; reason: string | null };

const percentage = new Intl.NumberFormat('en', {
  style: 'percent', signDisplay: 'exceptZero', maximumFractionDigits: 3,
});
const integer = new Intl.NumberFormat('en');
const baselineNames: Record<string, string> = {
  'reversal-1d': '1-session reversal',
  'reversal-5d': '5-session reversal',
  'momentum-20d': '20-session momentum',
  'relative-volume-20d': '20-session relative volume',
};

function percent(value: number | null) {
  return value == null ? '—' : percentage.format(value);
}

function count(value: number | null) {
  return value == null ? '—' : integer.format(value);
}

function ic(value: number | null) {
  return value == null ? '—' : value.toFixed(4).replace(/^-/, '−');
}

export function CandidateDiagnostics({ report }: { report: CandidateDiagnosticReport }) {
  if (report.status === 'unavailable') {
    return <section className="pipeline-diagnostics"><h3>Validation diagnostics</h3>
      <p>{report.reason || 'There were too few labeled observations.'}</p></section>;
  }
  const { quintiles, holding_periods, market_cap, simple_baseline, parameter_sensitivity } = report;
  const scale = Math.max(0.00001, ...quintiles.groups.map(group => Math.abs(group.mean_excess ?? 0)));
  const label = report.source === 'retrospective' ? 'Validation diagnostics · retrospective' : 'Validation diagnostics';
  return <section className="pipeline-diagnostics" aria-label={label}>
    <h3>{label}</h3>
    <p>{report.horizon}-session open-to-open returns · training direction {report.direction > 0 ? '+1' : '−1'}</p>
    <h4>Forward returns by score group</h4>
    <p>Ties stay together. Returns are averaged across dates. Excess is relative to the eligible stock pool on each date.</p>
    <div className="pipeline-batch-table">
      <table aria-label="Five score groups and their forward returns">
        <thead><tr><th scope="col">Score group</th><th scope="col">Mean return</th>
          <th scope="col">Mean excess</th><th scope="col">Dates</th><th scope="col">Stock-days</th>
        </tr></thead>
        <tbody>{quintiles.groups.map(group => <tr key={group.group}>
          <th scope="row">Q{group.group}{group.group === 1 ? ' · Low' : group.group === 5 ? ' · High' : ''}</th>
          <td>{percent(group.mean_return)}</td>
          <td><div className="pipeline-excess">
            <div className="pipeline-chart-track" aria-hidden="true">
              {group.mean_excess != null && group.mean_excess !== 0 &&
                <span className={group.mean_excess < 0 ? 'negative' : 'positive'}
                  style={{ width: `${Math.abs(group.mean_excess) / scale * 50}%` }} />}
            </div>
            <span>{percent(group.mean_excess)}</span>
          </div></td>
          <td>{count(group.days)}</td><td>{count(group.stock_days)}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <p>Populated groups by date · {Object.entries(quintiles.dates_by_group_count)
      .filter(([, days]) => days != null && days > 0).map(([groups, days]) =>
        `${groups} groups on ${count(days)} dates`).join(' · ') || '—'}</p>
    <h4>RankIC by holding period</h4>
    <p>Shared sample across horizons · {count(holding_periods.sample.dates)} dates · {count(holding_periods.sample.stock_days)} stock-days</p>
    <dl className="pipeline-years">{Object.entries(holding_periods.periods).map(([period, rank]) =>
      <div key={period}><dt>{period} sessions</dt><dd>{ic(rank)}</dd></div>)}</dl>
    <h4>RankIC within market-cap groups</h4>
    <div className="pipeline-batch-table"><table>
      <thead><tr><th scope="col">Market cap</th><th scope="col">RankIC</th>
        <th scope="col">Dates</th><th scope="col">Stock-days</th></tr></thead>
      <tbody>{market_cap.map(row => <tr key={row.group}><th scope="row">
        {{ small: 'Small', mid: 'Mid', large: 'Large' }[row.group]}
      </th><td>{ic(row.rank_ic)}</td><td>{count(row.dates)}</td><td>{count(row.stock_days)}</td></tr>)}</tbody>
    </table></div>
    <h4>Simple baseline</h4>
    <p><strong>{baselineNames[simple_baseline.id ?? ''] ?? simple_baseline.id}</strong>
      {' · '}{count(simple_baseline.observations)} / {count(simple_baseline.eligible_dates)} shared dates
    </p>
    <code>{simple_baseline.expression}</code>
    <p>Candidate {ic(simple_baseline.primary_rank_ic)} · Baseline {ic(simple_baseline.control_rank_ic)}
      {' · Δ RankIC '}{ic(simple_baseline.delta_rank_ic)}</p>
    <h4>Lookback sensitivity</h4>
    {parameter_sensitivity ? <>
      <p><code>{parameter_sensitivity.operator}</code> window · {count(parameter_sensitivity.sample.dates)} shared dates
        {' · '}{count(parameter_sensitivity.sample.stock_days)} stock-days</p>
      <div className="pipeline-batch-table"><table>
        <thead><tr><th scope="col">Window</th><th scope="col">Formula</th>
          <th scope="col">RankIC</th></tr></thead>
        <tbody>{parameter_sensitivity.variants.map(row => <tr key={row.window}>
          <th scope="row">{row.window} sessions{row.window === parameter_sensitivity.original_window ? ' · Original' : ''}</th>
          <td><code>{row.expression}</code></td><td>{ic(row.rank_ic)}</td>
        </tr>)}</tbody>
      </table></div>
    </> : <p>Computed for candidates that passed development screening and had an adjustable lookback.</p>}
  </section>;
}
