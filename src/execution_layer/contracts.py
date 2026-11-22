"""Additive B proposal; the existing research_layer v0.1 contracts remain authoritative."""

from typing import Annotated, Literal, Self

from pydantic import Field, TypeAdapter, model_validator

from research_layer.contracts import Contract, ExecutionBundle, Identifier, NonNegative, Text

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ArtifactRef(Contract):
    uri: Text
    sha256: Sha256
    media_type: Text


class DataCatalog(Contract):
    snapshot_id: Identifier
    available_fields: tuple[Identifier, ...] = Field(min_length=1)
    manifest: ArtifactRef
    adjustment_status: Literal["unverified", "audited"]
    limitations: tuple[Text, ...]


class ScenarioResult(Contract):
    """One cost scenario in one split; reuse A's existing result objects."""

    cost_bps: NonNegative
    bundle: ExecutionBundle
    artifacts: tuple[ArtifactRef, ...]


class EvidenceDecision(Contract):
    verdict: Literal["support", "against", "insufficient", "invalid"]
    rationale: Text
    next_action: Literal[
        "review_candidate", "revise_hypothesis", "more_evidence", "repair_execution"
    ]

    @model_validator(mode="after")
    def routing(self) -> Self:
        routes = {
            "support": "review_candidate",
            "against": "revise_hypothesis",
            "insufficient": "more_evidence",
            "invalid": "repair_execution",
        }
        if self.next_action != routes[self.verdict]:
            raise ValueError("next_action conflicts with evidence verdict")
        return self


class ExecutionEnvelope(Contract):
    proposal_version: Literal["b-phase1-draft-1", "b-c6-v1", "b-c7-metrics-v1"] = "b-phase1-draft-1"
    protocol_version: Literal[
        "daily-open-v1-draft", "local-long-short-v2", "local-long-short-v3"
    ] = "daily-open-v1-draft"
    run_id: Identifier
    research_id: Identifier
    plan_id: Identifier
    plan_sha256: Sha256


class ExecutionSuccess(ExecutionEnvelope):
    """Completed handoff, not an assertion of profitability or hypothesis support."""

    kind: Literal["completed"] = "completed"
    split: Literal["train", "validation", "holdout"]
    scenarios: tuple[ScenarioResult, ...] = Field(min_length=1)
    evidence_decision: EvidenceDecision

    @model_validator(mode="after")
    def consistent(self) -> Self:
        costs = [s.cost_bps for s in self.scenarios]
        if len(costs) != len(set(costs)):
            raise ValueError("duplicate cost scenario")
        factors = set()
        for scenario in self.scenarios:
            b = scenario.bundle
            if (b.factor.plan_id, b.knowledge.research_id, b.result.split) != (
                self.plan_id,
                self.research_id,
                self.split,
            ):
                raise ValueError("scenario references differ from envelope")
            factors.add(
                (
                    b.factor.factor_id,
                    b.factor.factor_version,
                    b.factor.expression,
                    b.factor.data_version,
                    b.factor.signal_lag_days,
                )
            )
            if self.evidence_decision.verdict in ("support", "against") and (
                b.result.is_mock or b.result.status != "succeeded"
            ):
                raise ValueError("mock or failed execution cannot support a research conclusion")
            if self.evidence_decision.verdict == "support" and b.validation.decision != "pass":
                raise ValueError("support requires passing validation in every scenario")
        if len(factors) != 1:
            raise ValueError("phase-one proposal permits one frozen factor per plan")
        return self


class ExecutionFailure(ExecutionEnvelope):
    """Usable before a factor, backtest or validation ID exists."""

    kind: Literal["failed"] = "failed"
    stage: Literal["data", "compile", "backtest", "validate", "archive"]
    code: Literal[
        "DSL_INVALID",
        "FIELD_UNAVAILABLE",
        "DATA_QUALITY_FAILED",
        "TOOL_TIMEOUT",
        "TOOL_FAILED",
        "CONTRACT_MISMATCH",
        "HOLDOUT_LOCKED",
        "INSUFFICIENT_CAPITAL",
        "INSUFFICIENT_DATA",
        "UNSUPPORTED_PLAN",
    ]
    detail: Text
    retryable: bool

    @model_validator(mode="after")
    def retry_policy(self) -> Self:
        if self.retryable and self.code not in ("TOOL_TIMEOUT", "TOOL_FAILED"):
            raise ValueError("only transient tool failures may be retried")
        return self


ExecutionOutcome = Annotated[ExecutionSuccess | ExecutionFailure, Field(discriminator="kind")]
OUTCOME_ADAPTER = TypeAdapter(ExecutionOutcome)


class FinalResearchDecision(Contract):
    """C1 decision event for C8 to append after execution evidence is archived."""

    decision_id: Identifier
    run_id: Identifier
    research_id: Identifier
    plan_id: Identifier
    action: Literal["accept_candidate", "revise_hypothesis", "repair_execution", "stop"]
    rationale: Text
    review_record: ArtifactRef | None
