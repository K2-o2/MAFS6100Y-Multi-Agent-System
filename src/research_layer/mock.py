"""Deterministic development double. It does not read prices or simulate financial performance.

Scenarios exercise the debate protocol, not market outcomes:
- pass: one test_required issue, C3 accepts, C1 sustains, C5 designs around it.
- revise_once: a blocking issue forces one revision; the second round passes.
- reject: a blocking leakage defect ends the candidate.
- always_revise: a new blocking defect appears every round until the round cap.
- stable: the challenger repeats the same defect, so the ledger cannot grow and the run stops.
- defense_wins: C3 contests a blocking issue and C1 overrules it, allowing advancement.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Literal

from .contracts import (
    ChallengeIssue,
    ChallengeReport,
    DefenseReport,
    DefenseStatement,
    EvidenceAssessment,
    EvidenceClaim,
    EvidencePacket,
    ExperimentPlan,
    FactorProposal,
    Hypothesis,
    HypothesisBatch,
    HypothesisDecision,
    IssueRuling,
    PlannedTest,
    PriorIssueVerdict,
    ResearchBrief,
    ResearchRequest,
    RoundDecision,
)
from .runtime import ModelRequest, ModelResponse

Scenario = Literal["pass", "revise_once", "reject", "always_revise", "stable", "defense_wins"]


def _issue(
    issue_id: str,
    category: str,
    severity: str,
    concern: str,
    test: str,
    evidence_ids: tuple[str, ...] = (),
    blocker_kind: str = "design",
) -> ChallengeIssue:
    return ChallengeIssue(
        issue_id=issue_id,
        category=category,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        concern=concern,
        required_test=test,
        evidence_ids=evidence_ids,
        blocker_kind=blocker_kind,  # type: ignore[arg-type]
    )


class MockProvider:
    name = "deterministic-mock"

    def __init__(self, scenario: Scenario = "pass", *, metrics_only: bool = False):
        self.scenario = scenario
        self.metrics_only = metrics_only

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
            value = self._hypotheses(p)
        elif operation == "challenge":
            value = self._challenge(p)
        elif operation == "defense":
            value = self._defense(p)
        elif operation == "chair_decision":
            value = self._chair(p)
        elif operation == "design":
            value = self._design(p)
        elif operation == "execution_review":
            value = request.response_type.model_validate(
                {
                    "action": p["recommended_action"],
                    "rationale": "Fixture follows the evidence and remaining limits.",
                }
            )
        else:
            raise ValueError(f"unknown mock operation: {operation}")
        # Synthetic usage is explicitly a test accounting fixture, not a tokenizer measurement.
        return ModelResponse(value.model_dump_json(), input_tokens=100, output_tokens=200)

    def _hypotheses(self, p: dict) -> HypothesisBatch:
        if "revisions" in p:
            hypotheses = []
            for item in p["revisions"]:
                old = Hypothesis.model_validate(item["hypothesis"])
                issues = item.get("sustained_issues", [])
                addressed = "; ".join(row["issue_id"] for row in issues) or "no open issue"
                hypotheses.append(
                    old.model_copy(
                        update={
                            "revision": old.revision + 1,
                            "mechanism": old.mechanism
                            + f" Revised to address sustained issues: {addressed}.",
                            "assumptions": (
                                *old.assumptions,
                                "Revision targets the sustained defects.",
                            ),
                        }
                    )
                )
                if self.metrics_only and item.get("execution_feedback"):
                    hypotheses[-1] = hypotheses[-1].model_copy(
                        update={"conceptual_expression": f"-({old.conceptual_expression})"}
                    )
            return HypothesisBatch(hypotheses=tuple(hypotheses))
        hypotheses = []
        for index in range(1, min(p["max_hypotheses"], 2) + 1):
            hypotheses.append(
                Hypothesis(
                    hypothesis_id=f"h-{index}",
                    brief_id=p["brief"]["brief_id"],
                    revision=1,
                    title="Short-horizon reversal" if index == 1 else "Medium-horizon continuation",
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
                    horizon_tier="short",
                    holding_period_days=5,
                    direction="positive",
                    evidence_ids=(p["evidence"]["items"][0]["evidence_id"],),
                    assumptions=(
                        "Economic mechanism is untested; transaction costs may erase it.",
                    ),
                    falsification="Reject if validation rank IC <= 0 or costs erase alpha.",
                )
            )
        return HypothesisBatch(hypotheses=tuple(hypotheses))

    def _challenge(self, p: dict) -> ChallengeReport:
        h = Hypothesis.model_validate(p["hypothesis"])
        if self.metrics_only:
            return ChallengeReport(
                challenge_id=f"fixture-{h.hypothesis_id}-r{h.revision}",
                hypothesis_id=h.hypothesis_id,
                revision=h.revision,
                verdict="pass",
                issues=(),
                alternative_explanation="Mock structural review establishes no empirical result.",
                no_issue_justification="Workflow fixture; formal metrics run separately.",
            )
        evidence_id = p["evidence"]["items"][0]["evidence_id"]
        if self.scenario == "pass":
            issues = (
                _issue(
                    "liquidity-confounding",
                    "economic",
                    "test_required",
                    "Liquidity demand could explain the apparent effect.",
                    "Compare liquidity-controlled validation results and cost scenarios.",
                    (evidence_id,),
                ),
            )
            verdict = "pass"
        elif self.scenario == "revise_once":
            if h.revision == 1:
                issues = (
                    _issue(
                        "liquidity-confounding",
                        "economic",
                        "blocking",
                        "The mechanism is indistinguishable from a liquidity premium.",
                        "Show the effect survives liquidity controls and a size-matched sample.",
                        (evidence_id,),
                    ),
                )
                verdict = "revise"
            else:
                issues = (
                    _issue(
                        "cost-sensitivity",
                        "cost",
                        "test_required",
                        "The horizon may not survive round-trip costs.",
                        "Report net performance across at least two cost scenarios.",
                    ),
                )
                verdict = "pass"
        elif self.scenario == "reject":
            issues = (
                _issue(
                    "look-ahead-label",
                    "leakage",
                    "blocking",
                    "The stated label may use information unavailable at the signal date.",
                    "Audit the label construction and signal timestamp.",
                    (evidence_id,),
                ),
            )
            verdict = "reject"
        elif self.scenario == "always_revise":
            round_number = p["round"]
            category = ("statistical", "cost", "data")[(round_number - 1) % 3]
            issues = (
                _issue(
                    f"unresolved-defect-r{round_number}",
                    category,
                    "blocking",
                    f"Round {round_number} still has an unresolved {category} defect.",
                    "Resolve the defect with a pre-registered design change.",
                ),
            )
            verdict = "revise"
        elif self.scenario == "stable":
            issues = (
                _issue(
                    "liquidity-confounding",
                    "economic",
                    "blocking",
                    "The mechanism is indistinguishable from a liquidity premium.",
                    "Show the effect survives liquidity controls and a size-matched sample.",
                    (evidence_id,),
                ),
            )
            verdict = "revise"
        elif self.scenario == "data_blocker":
            issues = (
                _issue(
                    "missing-vintage-field",
                    "data",
                    "blocking",
                    "The membership file has no revision vintage date, so point-in-time "
                    "membership cannot be reconstructed.",
                    "Provide an audited vintage/revision field for every interval.",
                    blocker_kind="data",
                ),
            )
            verdict = "revise"
        elif self.scenario == "same_category":
            if h.revision == 1:
                issues = (
                    _issue(
                        "economic-overlap-1",
                        "economic",
                        "blocking",
                        "The signal may be a size exposure rather than reversal.",
                        "Control for size in the ranking.",
                    ),
                )
            else:
                issues = (
                    _issue(
                        "economic-overlap-2",
                        "economic",
                        "blocking",
                        "The same size exposure still explains the residual spread.",
                        "Show the effect within size buckets.",
                    ),
                )
            verdict = "revise"
        elif self.scenario == "defense_wins":
            issues = (
                _issue(
                    "size-exposure",
                    "selection",
                    "blocking",
                    "The effect may be a small-cap exposure rather than the stated mechanism.",
                    "Neutralize by market cap and re-test the signed prediction.",
                    (evidence_id,),
                ),
            )
            verdict = "revise"
        else:
            raise ValueError(f"unknown mock scenario: {self.scenario}")
        verdicts = tuple(
            PriorIssueVerdict(
                issue_id=row["issue_id"],
                status="still_open" if self.scenario in {"stable", "data_blocker"} else "resolved",
                rationale=(
                    "The defect is unchanged."
                    if self.scenario in {"stable", "data_blocker"}
                    else "The revision changed the design that caused this defect."
                ),
            )
            for row in p.get("prior_blocking_issues", [])
        )
        return ChallengeReport(
            challenge_id=f"c-{h.hypothesis_id}-r{h.revision}",
            hypothesis_id=h.hypothesis_id,
            revision=h.revision,
            verdict=verdict,
            issues=issues,
            alternative_explanation="A known risk exposure may explain any observed effect.",
            prior_issue_verdicts=verdicts,
        )

    def _defense(self, p: dict) -> DefenseReport:
        h = Hypothesis.model_validate(p["hypothesis"])
        evidence_id = p["evidence"]["items"][0]["evidence_id"]
        contest = self.scenario == "defense_wins"
        defenses = tuple(
            DefenseStatement(
                issue_id=issue["issue_id"],
                stance="contest" if contest else "accept",
                argument=(
                    "The proposed control already separates this exposure from the mechanism."
                    if contest
                    else "The defect is real; the revision will change the design accordingly."
                ),
                evidence_ids=(evidence_id,) if contest else (),
                proposed_change=None
                if contest
                else "Tighten the falsification condition and add the requested control.",
            )
            for issue in p["issues"]
        )
        return DefenseReport(
            hypothesis_id=h.hypothesis_id,
            revision=h.revision,
            defenses=defenses,
        )

    def _chair(self, p: dict) -> RoundDecision:
        decisions = []
        for case in p["cases"]:
            h = Hypothesis.model_validate(case["hypothesis"])
            challenge = ChallengeReport.model_validate(case["challenge"])
            new_ids = list(case["new_issue_ids"])
            ledger = {row["issue_id"]: row for row in case["issue_ledger"]}
            defense = case.get("defense")
            stance = {d["issue_id"]: d["stance"] for d in (defense or {}).get("defenses", [])}
            rulings = []
            for issue_id in new_ids:
                overruled = stance.get(issue_id) == "contest"
                rulings.append(
                    IssueRuling(
                        issue_id=issue_id,
                        ruling="overruled" if overruled else "sustained",
                        rationale=(
                            "The defense shows the control already addresses the concern."
                            if overruled
                            else "The defect remains after reviewing the defense."
                        ),
                    )
                )
            # The challenger must say whether each prior blocking issue was fixed; C1 follows it.
            verdicts = case.get("prior_issue_verdicts") or []
            resolved = (
                tuple(v["issue_id"] for v in verdicts if v["status"] == "resolved")
                if h.revision > 1
                else ()
            )
            maintained = {
                row["issue_id"]: row["status"] == "sustained" for row in case["issue_ledger"]
            }
            for verdict in verdicts:
                maintained[verdict["issue_id"]] = verdict["status"] == "still_open"
            for ruling in rulings:
                maintained[ruling.issue_id] = ruling.ruling == "sustained"
            blocking = any(
                ledger[issue_id]["severity"] == "blocking" and sustained
                for issue_id, sustained in maintained.items()
                if issue_id in ledger
            )
            if challenge.verdict == "reject":
                action = "reject"
            elif blocking:
                action = "revise"
            else:
                action = "advance"
            decisions.append(
                HypothesisDecision(
                    hypothesis_id=h.hypothesis_id,
                    revision=h.revision,
                    action=action,
                    rationale="Follow the per-issue rulings; a null result remains possible.",
                    rulings=tuple(rulings),
                    resolved_issue_ids=resolved,
                )
            )
        return RoundDecision(decisions=tuple(decisions))

    def _design(self, p: dict) -> ExperimentPlan:
        r = ResearchRequest.model_validate(p["request"])
        h = Hypothesis.model_validate(p["hypothesis"])
        sustained = p.get("sustained_issues", [])
        if p.get("execution_profile") == "metrics-only":
            from execution_layer.metric_validation import REJECTION_CRITERIA, metric_tests

            return ExperimentPlan(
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
                rebalance_every_days=h.holding_period_days,
                purge_calendar_days=10,
                costs_bps=(1.0,),
                metrics=("rank_ic", "ic_ir", "sharpe", "max_drawdown", "turnover"),
                tests=metric_tests(),
                point_in_time_membership=True,
                holdout_policy="locked_until_spec_and_parameters_frozen",
                rejection_criteria=REJECTION_CRITERIA,
            )
        tests = tuple(
            PlannedTest(
                test_id=f"test-{row['issue_id']}",
                purpose=row["concern"],
                procedure=row["required_test"],
                addresses_issue_ids=(row["issue_id"],),
            )
            for row in sustained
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
        return ExperimentPlan(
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


class WalkthroughProvider(MockProvider):
    """Teaching fixture: one explicit boundary issue, linked to an actual C7 procedure."""

    name = "deterministic-walkthrough"

    def __init__(self):
        super().__init__(metrics_only=True)

    def _hypotheses(self, p):
        batch = super()._hypotheses(p)
        return batch.model_copy(
            update={
                "hypotheses": tuple(
                    h.model_copy(
                        update={
                            "title": "Five-day short-term reversal",
                            "mechanism": (
                                "Teaching hypothesis: temporary liquidity shocks may displace "
                                "prices and lead to reversal. This scripted mechanism has not "
                                "been established by real market evidence."
                            ),
                            "prediction": "Stocks with larger five-day declines may rank higher "
                            "in subsequent five-day returns.",
                            "assumptions": (
                                "Synthetic prices and scripted roles only exercise the workflow.",
                            ),
                        }
                    )
                    if h.conceptual_expression == "-return(close, 5)"
                    else h
                    for h in batch.hypotheses
                )
            }
        )

    def _challenge(self, p):
        h = Hypothesis.model_validate(p["hypothesis"])
        return ChallengeReport(
            challenge_id=f"walkthrough-{h.hypothesis_id}-r{h.revision}",
            hypothesis_id=h.hypothesis_id,
            revision=h.revision,
            verdict="pass",
            issues=(
                _issue(
                    "DEMO-LABEL-BOUNDARY",
                    "leakage",
                    "test_required",
                    "Forward labels that cross the training / validation boundary mix sample "
                    "information. Verify the boundary during execution.",
                    "Check sample dates and forward-label boundaries using the frozen "
                    "C7 boundary procedure.",
                ),
            ),
            alternative_explanation="A scripted challenge does not establish reversal. "
            "Synthetic data cannot qualify a real research candidate.",
        )

    def _defense(self, p):
        report = super()._defense(p)
        return report.model_copy(
            update={
                "defenses": tuple(
                    d.model_copy(
                        update={
                            "argument": "Accept the concern: C5 will register the boundary check, "
                            "and C6 will generate labels within each sample.",
                            "proposed_change": "Link this issue to the C7 c7-boundaries procedure.",
                        }
                    )
                    for d in report.defenses
                )
            }
        )

    def _chair(self, p):
        report = super()._chair(p)
        return report.model_copy(
            update={
                "decisions": tuple(
                    d.model_copy(
                        update={
                            "rationale": (
                                "Retain the boundary issue as a required experimental check. "
                                "Advance to C5 design; a research conclusion still requires "
                                "execution evidence."
                            ),
                        }
                    )
                    for d in report.decisions
                )
            }
        )

    def _design(self, p):
        plan = super()._design(p)
        issue_ids = tuple(row["issue_id"] for row in p.get("sustained_issues", []))
        return plan.model_copy(
            update={
                "tests": tuple(
                    test.model_copy(update={"addresses_issue_ids": issue_ids})
                    if test.test_id == "c7-boundaries"
                    else test
                    for test in plan.tests
                )
            }
        )

    async def generate(self, request):
        response = await super().generate(request)
        output = json.loads(response.content)
        if request.operation == "evidence":
            output["claims"][0]["claim"] = (
                "Only the snapshot, fields and file availability are established. "
                "There is no factor-performance evidence yet."
            )
        elif request.operation == "execution_review":
            payload = json.loads(request.payload_json)
            if payload["evidence_verdict"] == "insufficient":
                output["rationale"] = (
                    "C6 and C7 completed the calculations, but synthetic inputs cannot "
                    "qualify a real research candidate. Stop this teaching run and retain "
                    "the metrics, ledgers and decision for C8 archiving."
                )
        validated = request.response_type.model_validate(output)
        return replace(response, content=validated.model_dump_json())
