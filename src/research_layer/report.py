"""Deterministic chair report: factual workflow results without another model call."""

from .orchestrator import ResearchResult, plan_digest


def render_report(result: ResearchResult) -> str:
    lines = [
        f"# Research report — {result.research_id}",
        "",
        f"Status: **{result.status}** (stop reason: {result.stop_reason})",
        f"Provider: {result.provider_name}; model: {result.model or 'not applicable'}",
        "",
        result.brief.objective,
        "",
        "This report records research design only. No backtest has been run and no factor "
        "has been accepted. Execution and numerical validation belong to C6–C8.",
        "",
        "## Scope",
        "",
        f"Universe: {result.brief.universe}",
        f"Research cutoff: {result.brief.research_as_of}",
        "",
        "## Evidence limits",
        "",
    ]
    lines.extend(f"- {item}" for item in result.evidence_assessment.limitations)
    readiness = result.data_readiness or {}
    if readiness.get("flags"):
        lines += ["## Data readiness", ""]
        for flag in readiness["flags"]:
            note = (readiness.get("notes") or {}).get(flag, "")
            lines.append(f"- `{flag}`: {note}")
        lines.append("")
    lines += ["", "## Debate record", ""]
    final = {issue.issue.issue_id: issue for ledger in result.ledgers for issue in ledger.issues}
    for review in result.reviews:
        lines += [
            f"### {review.hypothesis.title} — revision {review.hypothesis.revision}",
            "",
            f"Candidate: {review.hypothesis.hypothesis_id}; round: {review.round_number}",
            f"C4: {review.challenge.verdict}; C1: {review.decision.action}.",
            "",
            review.decision.rationale,
            "",
            "| Issue | Severity | C3 stance | Final status | C1 rationale |",
            "| --- | --- | --- | --- | --- |",
        ]
        stance = {}
        if review.defense is not None:
            stance = {d.issue_id: d.stance for d in review.defense.defenses}
        for issue in review.challenge.issues:
            record = final.get(issue.issue_id)
            status = record.status if record else "unknown"
            reason = record.ruling.rationale if record and record.ruling else ""
            lines.append(
                f"| `{issue.issue_id}` | {issue.severity} | "
                f"{stance.get(issue.issue_id, 'not requested')} | {status} | {reason} |"
            )
        lines += [
            "",
            f"Alternative explanation: {review.challenge.alternative_explanation}",
            "",
        ]
        if review.challenge.no_issue_justification:
            lines += [f"No-issue justification: {review.challenge.no_issue_justification}", ""]
    lines += ["## Registered experiment designs", ""]
    if not result.plans:
        lines += ["No experiment design cleared the research gate.", ""]
    for p in result.plans:
        lines += [
            f"### {p.plan_id}",
            "",
            f"Hypothesis: {p.hypothesis_id}, revision {p.revision}",
            f"Plan SHA-256: `{plan_digest(p)}`",
            f"Data snapshot: `{p.snapshot_id}`",
            "",
            f"Conceptual expression: `{p.factor.conceptual_expression}`",
            "",
            f"Train: {p.splits.train.start} to {p.splits.train.end}",
            f"Validation: {p.splits.validation.start} to {p.splits.validation.end}",
            f"Locked holdout: {p.splits.holdout.start} to {p.splits.holdout.end}",
            *(
                [f"Decay window: {p.splits.decay.start} to {p.splits.decay.end}"]
                if p.splits.decay is not None
                else []
            ),
            "",
            f"Signal lag: {p.signal_lag_days} trading day(s); "
            f"cost scenarios (bps): {', '.join(map(str, p.costs_bps))}.",
            "",
        ]
        lines.extend(f"- {t.test_id}: {t.procedure}" for t in p.tests)
        lines += ["", "Rejection criteria:", ""]
        lines.extend(f"- {text}" for text in p.rejection_criteria)
        lines.append("")
    if result.unresolved_hypothesis_ids:
        lines += [
            "## Unresolved candidates",
            "",
            ", ".join(result.unresolved_hypothesis_ids),
            "",
            f"Debate stopped by: {result.stop_reason}. These candidates are inconclusive.",
            "",
        ]
    lines += [
        "## Issue ledger summary",
        "",
    ]
    for ledger in result.ledgers:
        counts = {"open": 0, "answered": 0, "sustained": 0, "overruled": 0, "resolved": 0}
        for issue in ledger.issues:
            counts[issue.status] += 1
        lines.append(
            f"- {ledger.hypothesis_id}: {len(ledger.issues)} issue(s); "
            f"sustained={counts['sustained']}, overruled={counts['overruled']}, "
            f"resolved={counts['resolved']}, answered={counts['answered']}, "
            f"open={counts['open']}"
        )
    lines += [
        "",
        "## Runtime accounting",
        "",
        f"Model attempts: {result.calls}",
        f"Observed tokens: {result.observed_tokens}",
        f"Charged tokens including uncertain failed calls: {result.charged_tokens}",
        "",
        "Mock-provider usage values are synthetic test fixtures. "
        "Plans require member B's DSL validation and both members' interface review.",
        "",
    ]
    return "\n".join(lines)
