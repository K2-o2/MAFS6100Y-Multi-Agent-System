"""Deterministic development double. It does not read prices or simulate financial performance."""

from __future__ import annotations

import json
from typing import Literal

from .contracts import (
    ChallengeIssue,
    ChallengeReport,
    EvidenceAssessment,
    EvidenceClaim,
    EvidencePacket,
    ExperimentPlan,
    FactorProposal,
    Hypothesis,
    HypothesisBatch,
    HypothesisDecision,
    PlannedTest,
    ResearchBrief,
    ResearchRequest,
    RoundDecision,
)
from .runtime import ModelRequest, ModelResponse


class MockProvider:
    name = "deterministic-mock"

    def __init__(
        self, scenario: Literal["pass", "revise_once", "reject", "always_revise"] = "pass"
    ):
        self.scenario = scenario

    async def generate(self, request: ModelRequest) -> ModelResponse:
        p = json.loads(request.payload_json)
        operation = request.operation
        if operation == "chair_brief":
            r = ResearchRequest.model_validate(p["request"])
            value = ResearchBrief(
                brief_id=f"brief-{r.research_id}",
                research_id=r.research_id,
                objective=r.question,
                universe=r.universe,
                research_as_of=r.research_as_of,
                constraints=r.constraints,
                success_criteria=(
                    "Prespecified validation tests survive costs and alternative "
                    "explanations; a null result remains a valid outcome.",
                ),
            )
        elif operation == "evidence":
            evidence = EvidencePacket.model_validate(p["evidence"])
            value = EvidenceAssessment(
                brief_id=p["brief"]["brief_id"],
                claims=(
                    EvidenceClaim(
                        claim="Only schema and file availability are established.",
                        evidence_ids=(evidence.items[0].evidence_id,),
                    ),
                ),
                limitations=evidence.limitations,
            )
        elif operation == "hypotheses":
            if "revisions" in p:
                hypotheses = []
                for review in p["revisions"]:
                    old = Hypothesis.model_validate(review["hypothesis"])
                    hypotheses.append(
                        old.model_copy(
                            update={
                                "revision": old.revision + 1,
                                "mechanism": old.mechanism
                                + " Test the liquidity alternative separately.",
                            }
                        )
                    )
            else:
                hypotheses = [
                    Hypothesis(
                        hypothesis_id=f"h-{index}",
                        brief_id=p["brief"]["brief_id"],
                        revision=1,
                        title="Short-horizon reversal"
                        if index == 1
                        else "Medium-horizon continuation",
                        mechanism=(
                            "Temporary liquidity demand may reverse."
                            if index == 1
                            else "Slow information diffusion may produce continuation."
                        ),
                        prediction="Signed rank IC should remain positive after controls.",
                        conceptual_expression=(
                            "-return(close, 5)"
                            if index == 1
                            else "return(close, 60) - return(close, 5)"
                        ),
                        required_fields=("close",),
                        lookback_days=5 if index == 1 else 60,
                        holding_period_days=5,
                        direction="positive",
                        evidence_ids=(p["evidence"]["items"][0]["evidence_id"],),
                        assumptions=(
                            "Economic mechanism is untested; transaction costs may erase it.",
                        ),
                        falsification="Reject if validation rank IC <= 0 or costs erase alpha.",
                    )
                    for index in range(1, min(p["max_hypotheses"], 2) + 1)
                ]
            value = HypothesisBatch(hypotheses=tuple(hypotheses))
        elif operation == "challenge":
            h = Hypothesis.model_validate(p["hypothesis"])
            needs_revision = (
                self.scenario == "always_revise"
                or self.scenario == "revise_once"
                and h.revision == 1
            )
            verdict = (
                "reject" if self.scenario == "reject" else "revise" if needs_revision else "pass"
            )
            value = ChallengeReport(
                challenge_id=f"c-{h.hypothesis_id}-r{h.revision}",
                hypothesis_id=h.hypothesis_id,
                revision=h.revision,
                verdict=verdict,
                issues=(
                    ChallengeIssue(
                        issue_id="liquidity-confounding",
                        category="economic",
                        severity="blocking"
                        if needs_revision or verdict == "reject"
                        else "test_required",
                        concern="Liquidity demand could explain the apparent effect.",
                        required_test="Compare results with liquidity controls and costs.",
                    ),
                ),
                alternative_explanation="A liquidity premium may explain any observed effect.",
            )
        elif operation == "chair_decision":
            value = RoundDecision(
                decisions=tuple(
                    HypothesisDecision(
                        hypothesis_id=c["hypothesis_id"],
                        revision=c["revision"],
                        action={"pass": "advance", "revise": "revise", "reject": "reject"}[
                            c["verdict"]
                        ],
                        rationale="Follow the independent review; evidence remains untested.",
                    )
                    for c in p["challenges"]
                )
            )
        elif operation == "design":
            r = ResearchRequest.model_validate(p["request"])
            h = Hypothesis.model_validate(p["hypothesis"])
            c = ChallengeReport.model_validate(p["challenge"])
            tests = tuple(
                PlannedTest(
                    test_id=f"test-{issue.issue_id}",
                    purpose=issue.concern,
                    procedure=issue.required_test,
                    addresses_issue_ids=(issue.issue_id,),
                )
                for issue in c.issues
            ) + (
                PlannedTest(
                    test_id="temporal-integrity",
                    purpose="Prevent leakage and selection bias.",
                    procedure="Audit PIT membership, positive signal lag, adjustment conventions "
                    "and purge overlapping label intervals at each boundary.",
                    addresses_issue_ids=(),
                ),
                PlannedTest(
                    test_id="robustness",
                    purpose="Control statistical selection.",
                    procedure="Register all trials; compare subperiods and label permutations; "
                    "adjust inference for serial dependence and multiple testing.",
                    addresses_issue_ids=(),
                ),
            )
            value = ExperimentPlan(
                plan_id=f"plan-{h.hypothesis_id}-r{h.revision}",
                research_id=r.research_id,
                hypothesis_id=h.hypothesis_id,
                revision=h.revision,
                snapshot_id=p["evidence"]["snapshot_id"],
                universe=r.universe,
                factor=FactorProposal(
                    conceptual_expression=h.conceptual_expression,
                    required_fields=h.required_fields,
                    lookback_days=h.lookback_days,
                    direction=h.direction,
                ),
                splits=r.splits,
                holding_period_days=h.holding_period_days,
                signal_lag_days=1,
                rebalance_every_days=5,
                purge_calendar_days=10,
                costs_bps=(0, 5, 10, 20),
                metrics=("rank_ic", "ic_ir", "sharpe", "max_drawdown", "turnover"),
                tests=tests,
                point_in_time_membership=True,
                holdout_policy="locked_until_spec_and_parameters_frozen",
                rejection_criteria=(
                    h.falsification,
                    "Reject on temporal-integrity failures or unstable subperiod signs.",
                ),
            )
        else:
            raise ValueError(f"unknown mock operation: {operation}")
        # Synthetic usage is explicitly a test accounting fixture, not a tokenizer measurement.
        return ModelResponse(value.model_dump_json(), input_tokens=100, output_tokens=200)
