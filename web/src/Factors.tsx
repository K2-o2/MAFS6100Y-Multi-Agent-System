import { useEffect, useState } from 'react';
import type { Data } from 'plotly.js';
import { Chart } from './Chart';
import { listFactors, removeFactor } from './api';
import type { FactorEntry } from './types';

const GREEN = '#2f7d68';
const RUST = '#c07a5e';
const WINDOW_LABEL: Record<string, string> = {
  validation: 'validation',
  holdout: 'OOS',
  decay: 'decay',
};

function num(value: number | null | undefined, digits = 3): string {
  return value == null ? '—' : value.toFixed(digits);
}

function pct(value: number | null | undefined, digits = 2): string {
  return value == null ? '—' : `${(value * 100).toFixed(digits)}%`;
}

function shortDate(value: string): string {
  return value.slice(0, 10);
}

function statusClass(status: string): string {
  return `chip ${status}`;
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
  const yearly = factor.yearly_rank_ic ?? {};
  const years = Object.keys(yearly).sort();
  const yearlyData: Data[] = [
    {
      type: 'bar',
      x: years,
      y: years.map((year) => yearly[year]),
      marker: { color: years.map((year) => (yearly[year] >= 0 ? GREEN : RUST)) },
      hovertemplate: '%{x}: %{y:.3f}<extra></extra>',
    },
  ];
  const quantiles = factor.quantile_mean_returns ?? [];
  const quantileData: Data[] = [
    {
      type: 'bar',
      x: quantiles.map((_, index) => `Q${index + 1}`),
      y: quantiles,
      marker: { color: quantiles.map((value) => (value >= 0 ? GREEN : RUST)) },
      hovertemplate: '%{x}: %{y:.3%}<extra></extra>',
    },
  ];
  const window = factor.provenance?.validation as { start?: string; end?: string } | undefined;

  return (
    <article className="factor-report">
      <div className="factor-report-head">
        <div>
          <div className="factor-report-title">
            <h2>{factor.name}</h2>
            <span className={statusClass(factor.status)}>{factor.status}</span>
          </div>
          <div className="factor-report-sub">
            {factor.horizon_tier ? `${factor.horizon_tier} · ` : ''}H{factor.horizon_days} ·{' '}
            {factor.direction} · {factor.provenance?.engine ?? 'sandbox'}
          </div>
        </div>
        <button className="button subtle" onClick={onRemove}>
          remove
        </button>
      </div>

      <pre className="formula">
        <code>{factor.expression}</code>
      </pre>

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
          <span>Net spread</span>
          <strong>{pct(factor.metrics.net_quantile_spread)}</strong>
        </div>
        <div className="fmetric">
          <span>Quantile spread</span>
          <strong>{pct(factor.metrics.quantile_spread)}</strong>
        </div>
        <div className="fmetric">
          <span>Monotonicity</span>
          <strong>{num(factor.metrics.monotonicity, 2)}</strong>
        </div>
        <div className="fmetric">
          <span>Coverage</span>
          <strong>{pct(factor.metrics.coverage)}</strong>
        </div>
      </div>

      {factor.windows && Object.keys(factor.windows).length > 1 && (
        <div className="factor-windows">
          <div className="fw-row fw-head">
            <span />
            <span>IC</span>
            <span>ICIR</span>
            <span>Net</span>
          </div>
          {["validation", "holdout", "decay"]
            .filter((name) => factor.windows?.[name])
            .map((name) => {
              const item = factor.windows![name];
              return (
                <div className="fw-row" key={name}>
                  <span className="fw-label">{WINDOW_LABEL[name]}</span>
                  <span>{num(item.rank_ic, 4)}</span>
                  <span>{num(item.ic_ir, 2)}</span>
                  <span>{pct(item.net_quantile_spread)}</span>
                </div>
              );
            })}
        </div>
      )}

      <div className="factor-charts">
        <div className="factor-chart">
          <h3>Rank IC by year</h3>
          {years.length ? (
            <Chart
              data={yearlyData}
              height={150}
              layout={{
                xaxis: { type: 'category' },
                margin: { l: 36, r: 8, t: 8, b: 24 },
              }}
            />
          ) : (
            <div className="muted">no series</div>
          )}
        </div>
        <div className="factor-chart">
          <h3>Quantile forward returns</h3>
          {quantiles.length ? (
            <Chart data={quantileData} height={150} />
          ) : (
            <div className="muted">no series</div>
          )}
        </div>
      </div>

      <dl className="factor-provenance">
        <div>
          <dt>source</dt>
          <dd>
            {onOpenRun ? (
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
          <dt>window</dt>
          <dd>
            {window?.start ?? '—'} → {window?.end ?? '—'}
          </dd>
        </div>
        <div>
          <dt>signal dates</dt>
          <dd>{factor.metrics.signal_dates ?? '—'}</dd>
        </div>
        <div>
          <dt>saved</dt>
          <dd>{shortDate(factor.created)}</dd>
        </div>
      </dl>

      {factor.notes && <p className="factor-note">{factor.notes}</p>}
    </article>
  );
}

export function Factors({ onOpenRun }: { onOpenRun?: (runId: string) => void }) {
  const [factors, setFactors] = useState<FactorEntry[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listFactors()
      .then((data) => {
        const ordered = [...data.factors].sort((a, b) => b.created.localeCompare(a.created));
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

  return (
    <div className="content">
      {error && <div className="alert error">{error}</div>}
      <div className="run-head">
        <div className="eyebrow">factor library</div>
        <div className="run-title">
          <h1>
            {factors.length} {factors.length === 1 ? 'factor' : 'factors'}
          </h1>
          <div className="run-tags">
            <span className="tag">curated</span>
          </div>
        </div>
      </div>
      {factors.length === 0 ? (
        <div className="empty">Evaluate a plan and save it from the factor panel.</div>
      ) : (
        <div className="factor-workbench">
          <div className="factor-list">
            {factors.map((factor) => (
              <button
                key={factor.factor_id}
                className={`factor-row ${current?.factor_id === factor.factor_id ? 'active' : ''}`}
                onClick={() => setSelected(factor.factor_id)}
              >
                <div className="factor-row-head">
                  <strong>{factor.name}</strong>
                  <span className={statusClass(factor.status)}>{factor.status}</span>
                </div>
                <code>{factor.expression}</code>
                <div className="factor-row-meta">
                  IC {num(factor.metrics.rank_ic, 3)} · ICIR {num(factor.metrics.ic_ir, 2)} · H
                  {factor.horizon_days}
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
