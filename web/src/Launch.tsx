import { useState } from 'react';
import { launchRun } from './api';
import type { RunSummary } from './types';

function statusClass(status: string): string {
  return status.replace(/[^a-z_]/g, '');
}

export function Launch({
  runs,
  onOpenRun,
  onLaunched,
}: {
  runs: RunSummary[];
  onOpenRun: (runId: string) => void;
  onLaunched: (runId: string) => void;
}) {
  const [idea, setIdea] = useState('');
  const [trainStart, setTrainStart] = useState('');
  const [validationStart, setValidationStart] = useState('');
  const [validationEnd, setValidationEnd] = useState('');
  const [candidates, setCandidates] = useState('2');
  const [rounds, setRounds] = useState('3');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ordered = [...runs].sort((a, b) => b.created.localeCompare(a.created));

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await launchRun({
        idea,
        train_start: trainStart || undefined,
        validation_start: validationStart || undefined,
        validation_end: validationEnd || undefined,
        max_candidates: Number(candidates),
        max_rounds: Number(rounds),
      });
      onLaunched(result.run_id);
    } catch (exc) {
      setError(String(exc));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="content">
      <div className="run-head">
        <div className="eyebrow">new research</div>
        <div className="run-title">
          <h1>Launch a debate</h1>
          <div className="run-tags">
            <span className="tag">deepseek-flash</span>
          </div>
        </div>
      </div>
      {error && <div className="alert error">{error}</div>}
      <div className="launch-grid">
        <section className="panel launch-form">
          <div className="panel-title">
            <h2>Research brief</h2>
          </div>
          <div className="launch-fields">
            <label className="wide">
              <span>economic idea</span>
              <textarea
                value={idea}
                onChange={(event) => setIdea(event.target.value)}
                placeholder="leave blank for free exploration"
                rows={5}
              />
            </label>
            <label>
              <span>train start</span>
              <input
                type="date"
                value={trainStart}
                onChange={(event) => setTrainStart(event.target.value)}
                placeholder="2000-01-01"
              />
            </label>
            <label>
              <span>validation start</span>
              <input
                type="date"
                value={validationStart}
                onChange={(event) => setValidationStart(event.target.value)}
                placeholder="2020-01-01"
              />
            </label>
            <label>
              <span>validation end</span>
              <input
                type="date"
                value={validationEnd}
                onChange={(event) => setValidationEnd(event.target.value)}
                placeholder="2022-12-01"
              />
            </label>
            <label>
              <span>candidates</span>
              <select value={candidates} onChange={(event) => setCandidates(event.target.value)}>
                <option value="1">1</option>
                <option value="2">2</option>
                <option value="3">3</option>
                <option value="4">4</option>
              </select>
            </label>
            <label>
              <span>rounds</span>
              <select value={rounds} onChange={(event) => setRounds(event.target.value)}>
                <option value="1">1</option>
                <option value="2">2</option>
                <option value="3">3</option>
              </select>
            </label>
          </div>
          <div className="launch-actions">
            <button className="button primary" disabled={busy} onClick={() => void submit()}>
              {busy ? 'launching…' : 'launch'}
            </button>
            <span className="muted">validation 2020–2022 · holdout optional</span>
          </div>
        </section>
        <section className="panel launch-runs">
          <div className="panel-title">
            <h2>Recent runs</h2>
            <span>{ordered.length}</span>
          </div>
          {ordered.length === 0 ? (
            <div className="empty">No runs yet.</div>
          ) : (
            <div className="launch-run-list">
              {ordered.map((run) => (
                <button className="launch-run" key={run.id} onClick={() => onOpenRun(run.id)}>
                  <i className={`dot ${statusClass(run.status)}`} />
                  <span className="launch-run-id">{run.id}</span>
                  <span>{run.status.replaceAll('_', ' ')}</span>
                  <small>{run.plans} plans · {run.calls} calls</small>
                </button>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
