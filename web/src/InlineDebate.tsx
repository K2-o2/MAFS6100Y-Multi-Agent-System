import { useEffect, useState } from 'react';
import { getRun } from './api';
import type { Entry, RunDetail } from './types';

function textFor(entry: Entry): string[] {
  const summary = entry.summary ?? {};
  if (entry.operation === 'proposal') {
    return (summary.hypotheses ?? []).map(
      (hyp: Record<string, any>) =>
        `${hyp.title ?? hyp.hypothesis_id} — \`${hyp.conceptual_expression}\` · ` +
        `${hyp.horizon_tier ?? 'legacy'} H${hyp.holding_period_days}`,
    );
  }
  if (entry.operation === 'challenge') {
    return (summary.issues ?? []).map(
      (issue: Record<string, any>) =>
        `[${issue.severity}/${issue.category}] ${issue.concern}`,
    );
  }
  if (entry.operation === 'defense') {
    return (summary.defenses ?? []).map(
      (defense: Record<string, any>) =>
        `[${defense.stance}] ${defense.argument}`,
    );
  }
  if (entry.operation === 'ruling') {
    return (summary.decisions ?? []).map(
      (decision: Record<string, any>) =>
        `${decision.action} ${decision.hypothesis_id}: ${decision.rationale}`,
    );
  }
  if (entry.operation === 'plan') {
    const factor = summary.factor ?? summary.plan?.factor ?? {};
    return [
      `${summary.plan_id ?? 'plan'} — \`${factor.conceptual_expression ?? ''}\` · ` +
        `H${summary.holding_period_days ?? ''}`,
    ];
  }
  if (entry.operation === 'brief') {
    return [summary.question ?? summary.research_id ?? 'research brief'];
  }
  if (entry.operation === 'evidence') {
    return [summary.assessment ?? `${summary.evidence_ids?.length ?? 0} evidence items`];
  }
  return [];
}

export function InlineDebate({
  runId,
  onOpenRun,
}: {
  runId: string;
  onOpenRun?: (runId: string) => void;
}) {
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (runId === 'sandbox-screen') return;
    getRun(runId)
      .then(setDetail)
      .catch((exc) => setError(String(exc)));
  }, [runId]);

  if (runId === 'sandbox-screen') {
    return <div className="empty">This screen has no debate artifact.</div>;
  }
  if (error) {
    return /unknown run/i.test(error) ? (
      <div className="empty">
        This archived factor points to a local run record that is not in this checkout. Debate
        records live under runs/ and are not committed to Git.
      </div>
    ) : (
      <div className="alert error">{error}</div>
    );
  }
  if (!detail) return <div className="empty">Loading debate…</div>;

  let round = 0;
  return (
    <div className="inline-debate">
      <div className="inline-debate-head">
        <span>{detail.transcript.length} turns · {detail.summary.status}</span>
        {onOpenRun && (
          <button className="button subtle" onClick={() => onOpenRun(runId)}>
            open full run
          </button>
        )}
      </div>
      {detail.transcript.map((entry) => {
        const header = entry.round !== round;
        round = entry.round;
        const lines = textFor(entry);
        return (
          <div key={entry.call_id}>
            {header && <div className="inline-round">round {entry.round}</div>}
            <div className={`inline-turn ${entry.operation}`}>
              <div className="inline-turn-head">
                <span>{entry.role}</span>
                <span>{entry.operation}</span>
                {entry.model && <span className="muted">{entry.model}</span>}
              </div>
              {lines.length ? (
                lines.map((line, index) => (
                  <p className="inline-text" key={index}>
                    {line.length > 520 ? `${line.slice(0, 520)}…` : line}
                  </p>
                ))
              ) : (
                <p className="inline-text muted">recorded</p>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
