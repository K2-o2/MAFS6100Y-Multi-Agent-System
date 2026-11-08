"""Versioned A/B contracts. JSON is the boundary; never execute model-generated expressions."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(min_length=1, max_length=12000)]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")]
PositiveInt = Annotated[int, Field(gt=0)]
NonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]


def _compact_formula(value: str) -> str:
    """A conceptual factor formula, not a methodology paragraph.

    C6 owns DSL semantics; A only enforces that the expression stays a single compact line so
    preconditions and controls do not get smuggled into the formula.
    """
    if "\n" in value or "\r" in value:
        raise ValueError("conceptual expression must be a single line")
    if len(value.split()) > 24:
        raise ValueError("conceptual expression must be a compact formula, not prose")
    return value


Formula = Annotated[str, Field(min_length=1, max_length=300), AfterValidator(_compact_formula)]
HORIZON_TIERS = {"short": 5, "medium": 10, "long": 20}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_version: Literal["0.1.0"] = "0.1.0"


class DateRange(Contract):
    start: date
    end: date

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must not exceed end")
        return self


class TimeSplits(Contract):
    train: DateRange
    validation: DateRange
    holdout: DateRange
    # Optional post-acceptance stability window; never used for mining or revision.
    decay: DateRange | None = None

    @model_validator(mode="after")
    def disjoint(self) -> Self:
        if not self.train.end < self.validation.start <= self.validation.end < self.holdout.start:
            raise ValueError("train, validation and holdout must be chronological and disjoint")
        if self.decay is not None and not self.holdout.end < self.decay.start <= self.decay.end:
            raise ValueError("decay must follow the holdout window")
        return self


class ResearchRequest(Contract):
    research_id: Identifier
    question: Text
    universe: Text
    research_as_of: date
    splits: TimeSplits
    constraints: tuple[Text, ...] = ()

    @model_validator(mode="after")
    def cutoff(self) -> Self:
        if not self.splits.validation.end <= self.research_as_of < self.splits.holdout.start:
            raise ValueError("research_as_of must include validation and precede locked holdout")
        return self


class EvidenceItem(Contract):
    evidence_id: Identifier
    source: Text
    summary: Text
    available_at: date
    kind: Literal["metadata", "observation"]


class EvidencePacket(Contract):
    snapshot_id: Identifier
    available_fields: tuple[Identifier, ...]
    items: tuple[EvidenceItem, ...]
    limitations: tuple[Text, ...]


class ResearchBrief(Contract):
    brief_id: Identifier
    research_id: Identifier
    objective: Text
    universe: Text
    research_as_of: date
    constraints: tuple[Text, ...]
    success_criteria: tuple[Text, ...] = Field(min_length=1)


class EvidenceClaim(Contract):
    claim: Text
    evidence_ids: tuple[Identifier, ...] = Field(min_length=1)


class EvidenceAssessment(Contract):
    brief_id: Identifier
    claims: tuple[EvidenceClaim, ...] = Field(min_length=1)
    limitations: tuple[Text, ...] = Field(min_length=1)


class Hypothesis(Contract):
    hypothesis_id: Identifier
    brief_id: Identifier
    revision: PositiveInt
    title: Text
    mechanism: Text
    prediction: Text
    conceptual_expression: Formula
    required_fields: tuple[Identifier, ...] = Field(min_length=1)
    lookback_days: PositiveInt
    # short=5, medium=10, long=20 trading days; legacy hypotheses may omit it.
    horizon_tier: Literal["short", "medium", "long"] | None = None
    holding_period_days: PositiveInt
    direction: Literal["positive", "negative"]
    evidence_ids: tuple[Identifier, ...] = Field(min_length=1)
    assumptions: tuple[Text, ...] = Field(min_length=1)
    falsification: Text

    @model_validator(mode="after")
    def horizon(self) -> Self:
        if (
            self.horizon_tier is not None
            and self.holding_period_days != HORIZON_TIERS[self.horizon_tier]
        ):
            raise ValueError("holding_period_days must match the horizon tier")
        return self


class HypothesisBatch(Contract):
    hypotheses: tuple[Hypothesis, ...] = Field(min_length=1, max_length=8)


class ChallengeIssue(Contract):
    issue_id: Identifier
    category: Literal["leakage", "selection", "economic", "statistical", "cost", "data", "horizon"]
    severity: Literal["blocking", "test_required", "advisory"]
    concern: Text
    required_test: Text
    # Optional grounding: an attack that cites no evidence stays a conjecture, not an observation.
    evidence_ids: tuple[Identifier, ...] = ()
    # What would have to change to close this issue: the formula, the design, or the data.
    blocker_kind: Literal["formula", "design", "data"] = "design"


class PriorIssueVerdict(Contract):
    """C4 must close the loop on every prior sustained blocking issue, explicitly."""

    issue_id: Identifier
    status: Literal["resolved", "still_open"]
    rationale: Text


class ChallengeReport(Contract):
    challenge_id: Identifier
    hypothesis_id: Identifier
    revision: PositiveInt
    verdict: Literal["pass", "revise", "reject"]
    issues: tuple[ChallengeIssue, ...]
    alternative_explanation: Text
    # Required when the challenger reports no issue; an unexplained pass is not auditable.
    no_issue_justification: Text | None = None
    prior_issue_verdicts: tuple[PriorIssueVerdict, ...] = ()

    @model_validator(mode="after")
    def consistent(self) -> Self:
        ids = [x.issue_id for x in self.issues]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate challenge issue IDs")
        verdict_ids = [x.issue_id for x in self.prior_issue_verdicts]
        if len(set(verdict_ids)) != len(verdict_ids):
            raise ValueError("duplicate prior issue verdicts")
        if self.verdict == "pass" and any(x.severity == "blocking" for x in self.issues):
            raise ValueError("blocking issues cannot pass")
        if self.verdict != "pass" and not self.issues:
            raise ValueError("revise or reject requires at least one issue")
        if not self.issues and self.no_issue_justification is None:
            raise ValueError("a challenge without issues needs no_issue_justification")
        return self


class DefenseStatement(Contract):
    """C3's response to one issue. Accepting a defect and contesting it are both auditable."""

    issue_id: Identifier
    stance: Literal["accept", "contest"]
    argument: Text
    evidence_ids: tuple[Identifier, ...] = ()
    proposed_change: Text | None = None

    @model_validator(mode="after")
    def change_for_accept(self) -> Self:
        if self.stance == "accept" and self.proposed_change is None:
            raise ValueError("an accepted issue must state the proposed change")
        return self


class DefenseReport(Contract):
    hypothesis_id: Identifier
    revision: PositiveInt
    defenses: tuple[DefenseStatement, ...]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        ids = [d.issue_id for d in self.defenses]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate defended issue IDs")
        return self


class IssueRuling(Contract):
    """C1's per-issue adjudication. A sustained defect blocks; an overruled one does not."""

    issue_id: Identifier
    ruling: Literal["sustained", "overruled"]
    rationale: Text


class IssueRecord(Contract):
    """One row of the debate ledger: the issue, its state, C3's defense and C1's ruling."""

    issue: ChallengeIssue
    status: Literal["open", "answered", "sustained", "overruled", "resolved"]
    defense: DefenseStatement | None = None
    ruling: IssueRuling | None = None
    first_round: PositiveInt
    last_round: PositiveInt
    repeats: int = 0


class HypothesisLedger(Contract):
    hypothesis_id: Identifier
    issues: tuple[IssueRecord, ...]


class HypothesisDecision(Contract):
    hypothesis_id: Identifier
    revision: PositiveInt
    action: Literal["advance", "revise", "reject"]
    rationale: Text
    # Only issues newly raised in this round are ruled here; earlier rulings stay in the ledger.
    rulings: tuple[IssueRuling, ...] = ()
    # Prior sustained issues the chair considers repaired by this revision.
    resolved_issue_ids: tuple[Identifier, ...] = ()

    @model_validator(mode="after")
    def unique_rulings(self) -> Self:
        ids = [r.issue_id for r in self.rulings]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate issue rulings")
        resolved = list(self.resolved_issue_ids)
        if len(set(resolved)) != len(resolved):
            raise ValueError("duplicate resolved issues")
        if set(resolved) & set(ids):
            raise ValueError("an issue cannot be both ruled and resolved in one decision")
        return self


class RoundDecision(Contract):
    decisions: tuple[HypothesisDecision, ...] = Field(min_length=1)


class PlannedTest(Contract):
    test_id: Identifier
    purpose: Text
    procedure: Text
    addresses_issue_ids: tuple[Identifier, ...]


class FactorProposal(Contract):
    conceptual_expression: Formula
    required_fields: tuple[Identifier, ...] = Field(min_length=1)
    lookback_days: PositiveInt
    direction: Literal["positive", "negative"]


class ExperimentPlan(Contract):
    plan_id: Identifier
    research_id: Identifier
    hypothesis_id: Identifier
    revision: PositiveInt
    snapshot_id: Identifier
    universe: Text
    factor: FactorProposal
    splits: TimeSplits
    holding_period_days: PositiveInt
    signal_lag_days: PositiveInt
    rebalance_every_days: PositiveInt
    purge_calendar_days: PositiveInt
    costs_bps: tuple[NonNegative, ...] = Field(min_length=2)
    metrics: tuple[Literal["rank_ic", "ic_ir", "sharpe", "max_drawdown", "turnover"], ...] = Field(
        min_length=1
    )
    tests: tuple[PlannedTest, ...] = Field(min_length=1)
    point_in_time_membership: Literal[True]
    holdout_policy: Literal["locked_until_spec_and_parameters_frozen"]
    rejection_criteria: tuple[Text, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def leakage_guards(self) -> Self:
        if self.purge_calendar_days < self.holding_period_days:
            raise ValueError("purge gap cannot be shorter than the holding period")
        # Gap is specified in calendar days; B must additionally purge overlapping label intervals.
        pairs = [
            (self.splits.train, self.splits.validation),
            (self.splits.validation, self.splits.holdout),
        ]
        if self.splits.decay is not None:
            pairs.append((self.splits.holdout, self.splits.decay))
        for left, right in pairs:
            if (right.start - left.end).days <= self.purge_calendar_days:
                raise ValueError("split gap must exceed purge_calendar_days")
        if len(set(self.costs_bps)) < 2:
            raise ValueError("at least two distinct transaction cost scenarios are required")
        test_ids = [t.test_id for t in self.tests]
        if len(set(test_ids)) != len(test_ids):
            raise ValueError("duplicate test IDs")
        return self


# Member B's initial boundary proposal. A never evaluates expressions or calculates these metrics.
class FactorSpec(Contract):
    factor_id: Identifier
    plan_id: Identifier
    expression: Text
    dsl_version: Identifier
    factor_version: Identifier
    data_version: Identifier
    parameters_frozen: Literal[True]
    signal_lag_days: PositiveInt


class MetricValue(Contract):
    name: Text
    value: float | None
    unit: Text


class BacktestResult(Contract):
    result_id: Identifier
    plan_id: Identifier
    factor_id: Identifier
    factor_version: Identifier
    data_version: Identifier
    split: Literal["train", "validation", "holdout"]
    period: DateRange
    status: Literal["succeeded", "failed"]
    metrics: tuple[MetricValue, ...]
    warnings: tuple[Text, ...]
    failure_reason: Text | None
    is_mock: bool

    @model_validator(mode="after")
    def status_fields(self) -> Self:
        if self.status == "failed" and self.failure_reason is None:
            raise ValueError("failed backtests require a failure_reason")
        if self.status == "succeeded" and self.failure_reason is not None:
            raise ValueError("successful backtests cannot have a failure_reason")
        return self


class ValidationCheck(Contract):
    name: Text
    passed: bool
    detail: Text


class ValidationReport(Contract):
    validation_id: Identifier
    result_id: Identifier
    decision: Literal["pass", "fail", "inconclusive"]
    checks: tuple[ValidationCheck, ...] = Field(min_length=1)
    limitations: tuple[Text, ...]
    is_mock: bool

    @model_validator(mode="after")
    def pass_requires_checks(self) -> Self:
        if self.decision == "pass" and not all(x.passed for x in self.checks):
            raise ValueError("a passing validation cannot contain failed checks")
        return self


class KnowledgeRecord(Contract):
    record_id: Identifier
    research_id: Identifier
    plan_id: Identifier
    result_id: Identifier
    validation_id: Identifier
    disposition: Literal["accepted", "rejected", "inconclusive"]
    artifact_uri: Text


class ExecutionBundle(Contract):
    factor: FactorSpec
    result: BacktestResult
    validation: ValidationReport
    knowledge: KnowledgeRecord

    @model_validator(mode="after")
    def references(self) -> Self:
        f, r, v, k = self.factor, self.result, self.validation, self.knowledge
        if not f.plan_id == r.plan_id == k.plan_id:
            raise ValueError("execution plan references do not match")
        if (r.factor_id, r.factor_version, r.data_version) != (
            f.factor_id,
            f.factor_version,
            f.data_version,
        ):
            raise ValueError("factor/data version mismatch")
        if v.result_id != r.result_id or k.result_id != r.result_id:
            raise ValueError("result references do not match")
        if k.validation_id != v.validation_id or r.is_mock != v.is_mock:
            raise ValueError("validation reference/mock flag mismatch")
        if k.disposition == "accepted" and (
            r.is_mock or r.status != "succeeded" or v.decision != "pass"
        ):
            raise ValueError("acceptance requires successful non-mock validated evidence")
        return self
