import { useEffect, useMemo, useState } from 'react';
import { listBenchmarks } from './api';
import type { BenchmarkRun, Issue } from './types';

function pct(value: number | null | undefined): string {
  return value == null ? '—' : `${(value * 100).toFixed(0)}%`;
}

export function Benchmarks() {
  const [runs, setRuns] = useState<BenchmarkRun[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listBenchmarks()
      .then((data) => {
        setRuns(data.benchmarks);
        setSelected((current) => current ?? data.benchmarks[0]?.id ?? null);
      })
      .catch((exc) => setError(String(exc)));
  }, []);

  const run = runs.find((item) => item.id === selected) ?? runs[0];
  const blocking = useMemo(
    () => run?.rows.filter((row) => row.score.blocking).length ?? 0,
    [run],
  );

  return (
    <div className="content">
      {error && <div className="alert error">{error}</div>}
      <div className="run-head">
        <div className="eyebrow">C4 seed benchmark</div>
        <div className="run-title">
          <h1>{run ? `${run.passed} / ${run.seeds} seeds` : 'No benchmark yet'}</h1>
          {run && (
            <div className="run-tags">
              <span className="tag">{run.provider}</span>
              <span className="tag ghost">${run.estimated_usd.toFixed(3)}</span>
            </div>
          )}
        </div>
      </div>
      {run && (
        <>
          <div className="metrics">
            <div className="metric">
              <span>Hit rate</span>
              <strong>{pct(run.hit_rate)}</strong>
              <small>{run.passed} of {run.seeds}</small>
            </div>
            <div className="metric">
              <span>Seeds</span>
              <strong>{run.seeds}</strong>
              <small>{blocking} blocking</small>
            </div>
            <div className="metric">
              <span>Cost</span>
              <strong>${run.estimated_usd.toFixed(3)}</strong>
              <small>est. off-peak</small>
            </div>
            <div className="metric">
              <span>Run</span>
              <strong className="metric-id">{run.id}</strong>
              <small>{new Date(run.created).toLocaleDateString()}</small>
            </div>
          </div>
          <section className="panel">
            <div className="panel-title">
              <h2>Seeds</h2>
              {runs.length > 1 && (
                <select value={run.id} onChange={(event) => setSelected(event.target.value)}>
                  {runs.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.id}
                    </option>
                  ))}
                </select>
              )}
            </div>
            <div className="bench-list">
              {run.rows.map((row) => (
                <details className="bench-seed" key={row.seed_id}>
                  <summary>
                    <span className={`bench-state ${row.score.pass ? 'pass' : 'fail'}`}>
                      {row.score.pass ? 'pass' : 'fail'}
                    </span>
                    <strong>{row.label}</strong>
                    <span className="bench-cats">
                      {(row.score.categories ?? []).join(' · ')}
                    </span>
                    <span className="bench-time">{row.elapsed_seconds}s</span>
                    <span className="bench-toggle">›</span>
                  </summary>
                  <div className="bench-detail">
                    {row.error && <div className="alert error">{row.error}</div>}
                    {row.score.blocking != null && (
                      <span className={`chip ${row.score.blocking ? 'sustained' : 'resolved'}`}>
                        {row.score.blocking ? 'blocking' : 'no blocking'}
                      </span>
                    )}
                    {(row.report?.issues ?? []).map((issue: Issue) => (
                      <div className="bench-issue" key={issue.issue_id}>
                        <div>
                          <code>{issue.issue_id}</code>
                          <span className="cat">{issue.category}</span>
                          <span className={`sevdot ${issue.severity}`} />
                        </div>
                        <p>{issue.concern}</p>
                      </div>
                    ))}
                    {row.attempts > 1 && <span className="muted">{row.attempts} attempts</span>}
                  </div>
                </details>
              ))}
            </div>
          </section>
        </>
      )}
    </div>
  );
}
