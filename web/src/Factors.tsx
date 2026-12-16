import { useEffect, useState } from 'react';
import type { Data, Layout } from 'plotly.js';
import { Chart } from './Chart';
import { InlineDebate } from './InlineDebate';
import { listFactors, removeFactor } from './api';
import { ALPHA101_ADMISSION_TEXT } from './alpha101Admission';
import type { FactorEntry } from './types';

const QUANTILE_STOPS = ['#50759a', '#348c8d', '#72935c', '#b79449', '#b66955'];
const WINDOW_ORDER = ['train', 'validation', 'holdout', 'decay'] as const;
const WINDOW_LABEL: Record<string, string> = {
  train: 'train',
  validation: 'validation',
  holdout: 'OOS',
  decay: 'decay',
};
const WINDOW_COLOR: Record<string, string> = {
  train: '#7a93a8',
  validation: '#2f7d68',
  holdout: '#b79449',
  decay: '#b66955',
};

function quantilePalette(count: number): string[] {
  return Array.from({ length: count }, (_, index) => {
    const position = count === 1 ? 2 : (index / (count - 1)) * (QUANTILE_STOPS.length - 1);
    const left = Math.floor(position);
    const right = Math.min(left + 1, QUANTILE_STOPS.length - 1);
    const mix = position - left;
    const channel = (color: string, offset: number) =>
      parseInt(color.slice(offset, offset + 2), 16);
    return (
      '#' +
      [1, 3, 5]
        .map((offset) =>
          Math.round(
            channel(QUANTILE_STOPS[left], offset) * (1 - mix) +
              channel(QUANTILE_STOPS[right], offset) * mix,
          )
            .toString(16)
            .padStart(2, '0'),
        )
        .join('')
    );
  });
}

function num(value: number | null | undefined, digits = 3): string {
  return value == null || !Number.isFinite(value) ? '—' : value.toFixed(digits);
}

function pct(value: number | null | undefined, digits = 2): string {
  return value == null || !Number.isFinite(value) ? '—' : `${(value * 100).toFixed(digits)}%`;
}

function shortDate(value: string): string {
  return value.slice(0, 10);
}

function rollingMean(values: number[], window = 20): number[] {
  return values.map((_, index) => {
    if (index + 1 < window) return NaN;
    let total = 0;
    for (let offset = index + 1 - window; offset <= index; offset++) total += values[offset];
    return total / window;
  });
}

function histogram(values: number[], bins = 20) {
  if (!values.length) return { x: [] as number[], y: [] as number[], width: [] as number[] };
  const low = Math.min(...values);
  const high = Math.max(...values);
  const count = high > low ? bins : 1;
  const width = high > low ? (high - low) / count : 0.05;
  const start = high > low ? low : low - width / 2;
  const counts = Array<number>(count).fill(0);
  for (const value of values) {
    counts[Math.min(count - 1, Math.floor((value - start) / width))]++;
  }
  return {
    x: counts.map((_, index) => start + (index + 0.5) * width),
    y: counts,
    width: counts.map(() => width),
  };
}

function yearlyRows(factor: FactorEntry) {
  const history = factor.yearly_history ?? [];
  if (history.length) return [...history].sort((a, b) => a.year - b.year);
  return Object.entries(factor.yearly_rank_ic ?? {})
    .map(([year, ic]) => ({ year: Number(year), ic, window: 'validation' }))
    .sort((a, b) => a.year - b.year);
}

function FactorReport({
  factor,
  onOpenRun,
  onRemove,
}: {
  factor: FactorEntry;
  onOpenRun?: (runId: string) => void;
  onRemove: () => void;
}) {
  const [tab, setTab] = useState<'performance' | 'debate'>(() =>
    new URLSearchParams(window.location.search).get('tab') === 'debate'
      ? 'debate'
      : 'performance',
  );
  const diagnostics = factor.diagnostics;
  const mined = factor.provenance?.engine === 'discovery-c6-c7';
  const admission = factor.provenance?.alpha101_admission;
  const studyLink = `?${new URLSearchParams({
    view: 'pipeline', study: factor.run_id, candidate: factor.plan_id,
  })}`;
  const windowLabel = (label: string) => mined && label === 'decay'
    ? (factor.provenance.independent_final_test ? 'Independent test' : 'Historical review')
    : (WINDOW_LABEL[label] ?? label);
  const daily = diagnostics?.daily_ic ?? [];
  const yearly = yearlyRows(factor);
  const quantileMeans = factor.quantile_mean_returns ?? [];
  const palette = quantilePalette(
    factor.quantiles || quantileMeans.length || 10,
  );
  const labels = quantileMeans.map((_, index) => `Q${index + 1}`);
  const excess = factor.quantile_mean_excess ?? [];
  const meanPercentile = factor.quantile_mean_return_percentile ?? [];
  const medianPercentile = factor.quantile_median_return_percentile ?? [];
  const hac = diagnostics?.hac?.[0];
  const percentileValues = [...meanPercentile, ...medianPercentile].filter(
    (value): value is number => value != null && Number.isFinite(value),
  );
  const percentileLow = percentileValues.length ? Math.min(...percentileValues) : 0.5;
  const percentileHigh = percentileValues.length ? Math.max(...percentileValues) : 0.5;
  const percentilePadding = Math.max(0.005, (percentileHigh - percentileLow) * 0.2);
  const percentileRange: [number, number] = [
    Math.max(0, percentileLow - percentilePadding),
    Math.min(1, percentileHigh + percentilePadding),
  ];
  const coverageSeries = diagnostics?.coverage_series ?? [];
  const coverageValues = coverageSeries.flatMap((row) => [
    row.n_universe,
    row.n_factor,
    row.n_pairs,
  ]).filter((value): value is number => value != null);
  const coverageLow = coverageValues.length ? Math.min(...coverageValues) : 0;
  const coverageHigh = coverageValues.length ? Math.max(...coverageValues) : 1;
  const coveragePadding = Math.max(2, (coverageHigh - coverageLow) * 0.2);
  const coverageRange: [number, number] = [
    Math.max(0, coverageLow - coveragePadding),
    coverageHigh + coveragePadding,
  ];
  const windowNames = WINDOW_ORDER.filter((name) => factor.windows?.[name]);
  const validationWindow = factor.provenance?.validation as
    | { start?: string; end?: string }
    | undefined;

  const yearlyData: Data[] = [
    {
      type: 'bar',
      x: yearly.map((row) => String(row.year)),
      y: yearly.map((row) => row.ic ?? NaN),
      marker: { color: yearly.map((row) => WINDOW_COLOR[row.window] ?? '#2f7d68') },
      customdata: yearly.map((row) => windowLabel(row.window)),
      hovertemplate: '%{x} · %{customdata}<br>Rank IC %{y:.4f}<extra></extra>',
    },
  ];
  const dailyData: Data[] = [
    {
      type: 'scatter',
      mode: 'lines',
      x: daily.map((row) => row.date),
      y: daily.map((row) => row.rank_ic),
      name: 'daily',
      line: { color: '#b5c8c1', width: 1 },
      hovertemplate: '%{x}<br>Rank IC %{y:.4f}<extra></extra>',
    },
    {
      type: 'scatter',
      mode: 'lines',
      x: daily.map((row) => row.date),
      y: rollingMean(daily.map((row) => row.rank_ic), 20),
      name: '20d',
      line: { color: '#0e695b', width: 2 },
      hovertemplate: '%{x}<br>20d mean %{y:.4f}<extra></extra>',
    },
  ];
  const quantileData: Data[] = [
    {
      type: 'bar',
      x: labels,
      y: quantileMeans,
      marker: { color: palette },
      hovertemplate: '%{x}<br>forward return %{y:.3%}<extra></extra>',
    },
  ];
  const excessData: Data[] = [
    {
      type: 'bar',
      x: labels,
      y: excess.map((value) => value ?? NaN),
      marker: { color: palette },
      hovertemplate: '%{x}<br>excess %{y:.3%}<extra></extra>',
    },
  ];
  const percentileData: Data[] = [
    {
      type: 'scatter',
      mode: 'lines+markers',
      x: labels,
      y: meanPercentile.map((value) => value ?? NaN),
      name: 'mean',
      line: { color: '#0e695b', width: 2 },
    },
    {
      type: 'scatter',
      mode: 'lines+markers',
      x: labels,
      y: medianPercentile.map((value) => value ?? NaN),
      name: 'median',
      line: { color: '#b57840', width: 2, dash: 'dash' },
    },
  ];
  const histogramData = histogram(daily.map((row) => row.rank_ic));
  const distributionData: Data[] = [
    {
      type: 'bar',
      x: histogramData.x,
      y: histogramData.y,
      width: histogramData.width,
      marker: { color: '#719f98' },
      hovertemplate: 'IC %{x:.4f}<br>days %{y}<extra></extra>',
    },
  ];
  const acfData: Data[] = [
    {
      type: 'bar',
      x: (diagnostics?.acf ?? []).map((row) => row.lag),
      y: (diagnostics?.acf ?? []).map((row) => row.correlation),
      marker: { color: '#83a89d' },
      hovertemplate: 'lag %{x}<br>corr %{y:.3f}<extra></extra>',
    },
  ];
  const phaseData: Data[] = [
    {
      type: 'bar',
      x: (diagnostics?.phases ?? []).map((row) => row.phase),
      y: (diagnostics?.phases ?? []).map((row) => row.mean),
      marker: { color: '#719f98' },
      hovertemplate: 'phase %{x}<br>mean IC %{y:.3f}<extra></extra>',
    },
  ];
  const monthlyData: Data[] = [
    {
      type: 'bar',
      x: (diagnostics?.monthly_ic ?? []).map((row) => row.month),
      y: (diagnostics?.monthly_ic ?? []).map((row) => row.rank_ic),
      marker: {
        color: (diagnostics?.monthly_ic ?? []).map((row) =>
          row.rank_ic >= 0 ? '#408780' : '#cc9a75',
        ),
      },
      hovertemplate: '%{x}<br>Rank IC %{y:.4f}<extra></extra>',
    },
  ];
  const stabilityData: Data[] = [
    {
      type: 'bar',
      x: (diagnostics?.monthly_stability ?? []).map((row) => row.month),
      y: (diagnostics?.monthly_stability ?? []).map((row) => row.monotonicity ?? NaN),
      marker: {
        color: (diagnostics?.monthly_stability ?? []).map((row) =>
          row.monotonicity == null
            ? '#c5cec7'
            : row.monotonicity >= 0
              ? '#408780'
              : '#cc9a75',
        ),
      },
      hovertemplate: '%{x}<br>monotonicity %{y:.2f}<extra></extra>',
    },
  ];
  const coverageData: Data[] = [
    {
      type: 'scatter',
      mode: 'lines',
      x: (diagnostics?.coverage_series ?? []).map((row) => row.date),
      y: (diagnostics?.coverage_series ?? []).map((row) => row.n_universe),
      name: 'universe',
      line: { color: '#b0bbb5', width: 1 },
    },
    ...(coverageSeries.some((row) => row.n_factor != null) ? [{
      type: 'scatter',
      mode: 'lines',
      x: coverageSeries.map((row) => row.date),
      y: coverageSeries.map((row) => row.n_factor ?? null),
      name: 'factor',
      line: { color: '#408780', width: 1.5 },
    } as Data] : []),
    {
      type: 'scatter',
      mode: 'lines',
      x: (diagnostics?.coverage_series ?? []).map((row) => row.date),
      y: (diagnostics?.coverage_series ?? []).map((row) => row.n_pairs),
      name: 'pairs',
      line: { color: '#b39776', width: 1.5 },
    },
  ];

  const dateLayout: Partial<Layout> = {
    xaxis: { type: 'date', tickformat: '%Y-%m', showgrid: false, zeroline: false },
    margin: { l: 38, r: 8, t: 8, b: 26 },
  };
  const percentLayout: Partial<Layout> = {
    yaxis: { tickformat: '.2%', gridcolor: '#edf0ed' },
    margin: { l: 48, r: 8, t: 8, b: 26 },
  };
  const indexLayout: Partial<Layout> = {
    yaxis: { tickformat: '.3f', gridcolor: '#edf0ed', zeroline: true, zerolinecolor: '#c5cec7' },
    margin: { l: 38, r: 8, t: 8, b: 26 },
  };

  return (
    <article className="factor-report">
      <div className="factor-report-head">
        <div>
          <div className="factor-report-title">
            <h2>{factor.name}</h2>
            <span className={`chip ${factor.status}`}>{factor.status}</span>
          </div>
          <div className="factor-report-sub">
            {factor.horizon_tier ? `${factor.horizon_tier} · ` : ''}H{factor.horizon_days} ·{' '}
            {factor.direction} · {quantileMeans.length > 0 && `${factor.quantiles ?? quantileMeans.length} quantiles · `}
            {factor.provenance?.engine ?? 'sandbox'}
          </div>
        </div>
        <button className="button subtle" onClick={onRemove}>
          remove
        </button>
      </div>

      <pre className="formula">
        <code>{factor.expression}</code>
      </pre>

      <div className="factor-admission-summary">
        {admission ? <>
          <strong>Admitted under the Alpha101 rule</strong>
          <span>Validation percentile {num(admission.validation_percentile, 2)}
            {' · '}{admission.baselines_beaten} / {admission.baseline_count} baselines beaten
            {' · '}Maximum training similarity {num(admission.maximum_training_similarity, 4)}</span>
        </> : <span>Earlier admission record</span>}
      </div>

      <div className="factor-tabs">
        <button
          className={tab === 'performance' ? 'active' : ''}
          onClick={() => setTab('performance')}
        >
          metrics
        </button>
        <button
          className={tab === 'debate' ? 'active' : ''}
          onClick={() => setTab('debate')}
        >
          debate
        </button>
      </div>

      {tab === 'performance' ? (
        <>
      <div className="factor-report-metrics">
        <div className="fmetric">
          <span>Rank IC</span>
          <strong>{num(factor.metrics.rank_ic, 4)}</strong>
        </div>
        <div className="fmetric">
          <span>ICIR</span>
          <strong>{num(factor.metrics.ic_ir, 3)}</strong>
        </div>
        <div className="fmetric">
          <span>{mined ? 'Sharpe' : 'HAC t'}</span>
          <strong>{num(mined ? factor.metrics.sharpe : hac?.t, 2)}</strong>
        </div>
        <div className="fmetric">
          <span>{mined ? 'Max drawdown' : '95% CI'}</span>
          <strong className="small">
            {mined ? pct(factor.metrics.max_drawdown) : `${num(hac?.ci_low, 4)} ~ ${num(hac?.ci_high, 4)}`}
          </strong>
        </div>
        <div className="fmetric">
          <span>Positive IC</span>
          <strong>{pct(diagnostics?.positive_ratio, 1)}</strong>
        </div>
        <div className="fmetric">
          <span>{mined ? 'Net return' : 'Net spread'}</span>
          <strong>{pct(mined ? factor.metrics.net_return : factor.metrics.net_quantile_spread)}</strong>
        </div>
        <div className="fmetric">
          <span>{mined ? 'Turnover' : 'Monotonicity'}</span>
          <strong>{mined ? pct(factor.metrics.turnover) : num(factor.metrics.monotonicity, 2)}</strong>
        </div>
        <div className="fmetric">
          <span>Coverage</span>
          <strong>{pct(factor.metrics.coverage)}</strong>
        </div>
      </div>

      {windowNames.length > 1 && (
        <div className="factor-windows">
          <div className="fw-row fw-head">
            <span>window</span>
            <span>IC</span>
            <span>ICIR</span>
            <span>{mined ? 'Net return' : 'Net'}</span>
          </div>
          {windowNames.map((name) => {
            const item = factor.windows![name];
            return (
              <div className="fw-row" key={name}>
                <span className="fw-label">{windowLabel(name)}</span>
                <span>{num(item.rank_ic, 4)}</span>
                <span>{num(item.ic_ir, 2)}</span>
                <span>{pct(mined ? item.net_return : item.net_quantile_spread)}</span>
              </div>
            );
          })}
        </div>
      )}

      {(diagnostics?.hac?.length ?? 0) > 0 && (
        <details className="factor-hac">
          <summary>HAC bandwidths</summary>
          <table>
            <thead>
              <tr>
                <th>lag</th>
                <th>se</th>
                <th>t</th>
                <th>95% CI</th>
              </tr>
            </thead>
            <tbody>
              {diagnostics?.hac?.map((row) => (
                <tr key={row.lag}>
                  <td>{row.lag}</td>
                  <td>{num(row.se, 5)}</td>
                  <td>{num(row.t, 2)}</td>
                  <td>
                    {num(row.ci_low, 4)} ~ {num(row.ci_high, 4)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}

      <div className="factor-charts">
        <div className="factor-chart wide">
          <h3>Rank IC by year</h3>
          <div className="chart-legend">
            {windowNames.map((name) => (
              <span key={name}>
                <i style={{ background: WINDOW_COLOR[name] }} />
                {windowLabel(name)}
              </span>
            ))}
          </div>
          <Chart
            data={yearlyData}
            height={230}
            layout={{
              xaxis: { type: 'category', showgrid: false },
              yaxis: { tickformat: '.3f', gridcolor: '#edf0ed', zeroline: true },
              margin: { l: 42, r: 8, t: 8, b: 26 },
            }}
          />
        </div>
        {daily.length > 0 && (
          <div className="factor-chart wide">
            <h3>Rank IC · daily / 20d mean</h3>
            <Chart data={dailyData} height={240} layout={dateLayout} />
          </div>
        )}
        {(!mined || quantileMeans.length > 0) && <div className="factor-chart">
          <h3>Quantile forward returns · {factor.quantiles ?? quantileMeans.length}</h3>
          <Chart data={quantileData} height={230} layout={percentLayout} />
        </div>}
        {excess.some((value) => value != null) && (
          <div className="factor-chart">
            <h3>Layer excess vs universe</h3>
            <Chart data={excessData} height={230} layout={percentLayout} />
          </div>
        )}
        {meanPercentile.some((value) => value != null) && (
          <div className="factor-chart">
            <h3>Return percentile</h3>
            <Chart
              data={percentileData}
              height={230}
              layout={{
                ...percentLayout,
                yaxis: { tickformat: '.1%', gridcolor: '#edf0ed', range: percentileRange },
                shapes: [
                  {
                    type: 'line',
                    xref: 'paper',
                    x0: 0,
                    x1: 1,
                    yref: 'y',
                    y0: 0.5,
                    y1: 0.5,
                    line: { color: '#899398', width: 1, dash: 'dot' },
                  },
                ],
              }}
            />
          </div>
        )}
        {daily.length > 0 && (
          <div className="factor-chart">
            <h3>IC distribution</h3>
            <Chart
              data={distributionData}
              height={230}
              layout={{
                bargap: 0.05,
                xaxis: { showgrid: false, zeroline: true },
                yaxis: { tickformat: ',d', gridcolor: '#edf0ed', rangemode: 'tozero' },
                margin: { l: 42, r: 8, t: 8, b: 26 },
              }}
            />
          </div>
        )}
        {(diagnostics?.acf.length ?? 0) > 0 && (
          <div className="factor-chart">
            <h3>IC autocorrelation</h3>
            <Chart data={acfData} height={230} layout={indexLayout} />
          </div>
        )}
        {(diagnostics?.phases.length ?? 0) > 0 && (
          <div className="factor-chart">
            <h3>Non-overlap phase test</h3>
            <Chart
              data={phaseData}
              height={230}
              layout={{
                ...indexLayout,
                xaxis: { title: { text: 'trading-day offset' }, showgrid: false },
              }}
            />
          </div>
        )}
        {(diagnostics?.monthly_ic.length ?? 0) > 0 && (
          <div className="factor-chart wide">
            <h3>Monthly Rank IC</h3>
            <Chart data={monthlyData} height={210} layout={dateLayout} />
          </div>
        )}
        {(diagnostics?.monthly_stability.length ?? 0) > 0 && (
          <div className="factor-chart wide">
            <h3>Monthly layer stability</h3>
            <Chart
              data={stabilityData}
              height={210}
              layout={{
                ...dateLayout,
                yaxis: {
                  range: [-1, 1],
                  tickformat: '.2f',
                  gridcolor: '#edf0ed',
                  zeroline: true,
                  zerolinecolor: '#899398',
                },
                bargap: 0.18,
              }}
            />
          </div>
        )}
        {(diagnostics?.coverage_series.length ?? 0) > 0 && (
          <div className="factor-chart wide">
            <h3>Research coverage</h3>
            <Chart
              data={coverageData}
              height={210}
              layout={{
                ...dateLayout,
                yaxis: { tickformat: ',d', gridcolor: '#edf0ed', range: coverageRange },
              }}
            />
          </div>
        )}
      </div>

      <dl className="factor-provenance">
        <div>
          <dt>source</dt>
          <dd>
            {mined ? (
              <a className="link" href={studyLink}>{factor.run_id}</a>
            ) : factor.run_id === 'sandbox-screen' ? (
              <span>sandbox screen</span>
            ) : onOpenRun ? (
              <button className="link" onClick={() => onOpenRun(factor.run_id)}>
                {factor.run_id}
              </button>
            ) : (
              factor.run_id
            )}
            <span> / {factor.plan_id}</span>
          </dd>
        </div>
        <div>
          <dt>validation window</dt>
          <dd>
            {validationWindow?.start ?? '—'} → {validationWindow?.end ?? '—'}
          </dd>
        </div>
        <div>
          <dt>signal dates</dt>
          <dd>{factor.metrics.signal_dates ?? '—'}</dd>
        </div>
        {typeof factor.provenance?.reviewed_rank_ic_floor === 'number' && <div>
          <dt>reviewed RankIC floor</dt>
          <dd>{num(factor.provenance.reviewed_rank_ic_floor, 4)}</dd>
        </div>}
        <div>
          <dt>saved</dt>
          <dd>{shortDate(factor.created)}</dd>
        </div>
      </dl>

      {factor.notes && <p className="factor-note">{factor.notes}</p>}
        </>
      ) : mined ? (
        <a className="link" href={studyLink}>Open recorded debate in Mining Pipeline</a>
      ) : (
        <InlineDebate runId={factor.run_id} onOpenRun={onOpenRun} />
      )}
    </article>
  );
}

export function Factors({ onOpenRun }: { onOpenRun?: (runId: string) => void }) {
  const [factors, setFactors] = useState<FactorEntry[]>([]);
  const [selected, setSelected] = useState<string | null>(
    () => new URLSearchParams(window.location.search).get('factor'),
  );
  const [collapsed, setCollapsed] = useState(
    () => new URLSearchParams(window.location.search).get('collapsed') === '1',
  );
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listFactors()
      .then((data) => {
        const ordered = [...data.factors].sort((a, b) => {
          const first = a.provenance?.alpha101_admission;
          const second = b.provenance?.alpha101_admission;
          return Number(!!second) - Number(!!first)
            || (second?.validation_percentile ?? 0) - (first?.validation_percentile ?? 0)
            || b.created.localeCompare(a.created);
        });
        setFactors(ordered);
        setSelected((current) => current ?? ordered[0]?.factor_id ?? null);
      })
      .catch((exc) => setError(String(exc)));
  }, []);

  const remove = async (factorId: string) => {
    try {
      await removeFactor(factorId);
      setFactors((current) => {
        const next = current.filter((item) => item.factor_id !== factorId);
        setSelected((chosen) => (chosen === factorId ? (next[0]?.factor_id ?? null) : chosen));
        return next;
      });
    } catch (exc) {
      setError(String(exc));
    }
  };

  const current = factors.find((factor) => factor.factor_id === selected) ?? factors[0];
  const admitted = factors.filter((factor) => factor.provenance?.alpha101_admission).length;
  return (
    <div className="content content-wide">
      {error && <div className="alert error">{error}</div>}
      <div className="run-head">
        <div className="eyebrow">factor library</div>
        <div className="run-title">
          <h1>
            {factors.length} {factors.length === 1 ? 'factor' : 'factors'}
          </h1>
          <div className="run-tags">
            <button className="button subtle" onClick={() => setCollapsed((value) => !value)}>
              {collapsed ? 'show list' : 'hide list'}
            </button>
          </div>
        </div>
        <div className="factor-admission-summary">
          <strong>Alpha101 admission · {admitted} factors</strong>
          <span>{ALPHA101_ADMISSION_TEXT}</span>
        </div>
      </div>
      {factors.length === 0 ? (
        <div className="empty">Evaluate a plan and save it from the factor panel.</div>
      ) : (
        <div className={`factor-workbench ${collapsed ? 'collapsed' : ''}`}>
          <div className="factor-list">
            {factors.map((factor) => (
              <button
                key={factor.factor_id}
                className={`factor-row ${current?.factor_id === factor.factor_id ? 'active' : ''}`}
                onClick={() => setSelected(factor.factor_id)}
              >
                <div className="factor-row-head">
                  <strong>{factor.name}</strong>
                  <span className={`chip ${factor.status}`}>{factor.status}</span>
                </div>
                <code>{factor.expression}</code>
                <div className="factor-row-meta">
                  IC {num(factor.metrics.rank_ic, 3)} · ICIR {num(factor.metrics.ic_ir, 2)} · H
                  {factor.horizon_days}
                </div>
                <div className="factor-row-meta">
                  {factor.provenance?.alpha101_admission
                    ? `Percentile ${num(factor.provenance.alpha101_admission.validation_percentile, 2)} · Similarity ${num(factor.provenance.alpha101_admission.maximum_training_similarity, 4)}`
                    : 'Earlier admission'}
                </div>
              </button>
            ))}
          </div>
          {current && (
            <FactorReport
              factor={current}
              onOpenRun={onOpenRun}
              onRemove={() => void remove(current.factor_id)}
            />
          )}
        </div>
      )}
    </div>
  );
}
