"""Deterministic chair report: factual workflow results without another model call."""

from .orchestrator import ResearchResult, plan_digest


def render_report(result: ResearchResult) -> str:
    lines = [
        f"# Research report — {result.research_id}",
        "",
        f"Status: **{result.status}**",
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
    lines += ["", "## Independent review", ""]
    for review in result.reviews:
        lines += [
            f"### {review.hypothesis.title} — revision {review.hypothesis.revision}",
            "",
            f"Candidate: {review.hypothesis.hypothesis_id}; round: {review.round_number}",
            f"C4: {review.challenge.verdict}; C1: {review.decision.action}.",
            "",
            review.decision.rationale,
            "",
        ]
        lines.extend(
            f"- {i.severity}: {i.concern} Required test: {i.required_test}"
            for i in review.challenge.issues
        )
        lines.append("")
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
            "Round limit reached. These candidates are inconclusive.",
            "",
        ]
    lines += [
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
