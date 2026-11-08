import { useEffect, useState } from 'react';
import { listFactors, removeFactor } from './api';
import type { FactorEntry } from './types';

function num(value: number | null | undefined, digits = 3): string {
  return value == null ? '—' : value.toFixed(digits);
}

function pct(value: number | null | undefined): string {
  return value == null ? '—' : `${(value * 100).toFixed(2)}%`;
}

function shortDate(value: string): string {
  return value.slice(0, 10);
}

export function Factors({ onOpenRun }: { onOpenRun?: (runId: string) => void }) {
  const [factors, setFactors] = useState<FactorEntry[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listFactors()
      .then((data) => setFactors(data.factors))
      .catch((exc) => setError(String(exc)));
  }, []);

  const remove = async (factorId: string) => {
    try {
      await removeFactor(factorId);
      setFactors((current) => current.filter((item) => item.factor_id !== factorId));
    } catch (exc) {
      setError(String(exc));
    }
  };

  return (
    <div className="content">
      {error && <div className="alert error">{error}</div>}
      <div className="run-head">
        <div className="eyebrow">factor library</div>
        <div className="run-title">
          <h1>{factors.length} {factors.length === 1 ? 'factor' : 'factors'}</h1>
          <div className="run-tags">
            <span className="tag">curated</span>
          </div>
        </div>
      </div>
      {factors.length === 0 ? (
        <div className="empty">Evaluate a plan and save it from the factor panel.</div>
      ) : (
        <div className="factor-grid">
          {factors.map((factor) => (
            <article className="factor-card" key={factor.factor_id}>
              <div className="factor-card-head">
                <div>
                  <strong>{factor.name}</strong>
                  <span className={`chip ${factor.status}`}>{factor.status}</span>
                </div>
                <button className="button subtle" onClick={() => void remove(factor.factor_id)}>
                  remove
                </button>
              </div>
              <pre className="formula small">
                <code>{factor.expression}</code>
              </pre>
              <div className="factor-metrics">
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
              </div>
              <div className="factor-card-foot">
                <span>
                  H{factor.horizon_days} · {factor.direction} · {shortDate(factor.created)}
                </span>
                {onOpenRun && (
                  <button className="link" onClick={() => onOpenRun(factor.run_id)}>
                    {factor.run_id}
                  </button>
                )}
              </div>
              {factor.notes && <p className="factor-note">{factor.notes}</p>}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
