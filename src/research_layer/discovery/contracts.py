from typing import Literal

from pydantic import Field

from research_layer.contracts import Contract, ExperimentPlan, FactorProposal, Text


class Scope(Contract):
    objective: Text


class Seed(Contract):
    mechanism: Text
    theme: Text
    falsification: Text


class IndependentSeed(Seed):
    comparison_direction: Literal[-1, 1]
    calculation_idea: str = Field(min_length=1, max_length=400)


class Knowledge(Contract):
    reference_ids: tuple[str, ...]
    interpretation: Text
    limitations: tuple[str, ...]
    simple_baseline_id: Literal[
        "reversal-1d", "reversal-5d", "momentum-20d", "relative-volume-20d"
    ] | None = None


class ProposalRationale(Contract):
    mechanism: Text
    change_rationale: Text
    source_factor_ids: tuple[str, ...]
    expected_improvement: Text
    comparison_direction: Literal[-1, 1] | None = None
    falsification: Text | None = None


class FrozenProposalAssessment(Contract):
    source_factor_ids: tuple[str, ...]
    expected_improvement: Text


class Proposal(ProposalRationale):
    expression: str = Field(min_length=1, max_length=1500)
    control_expression: str = Field(min_length=1, max_length=1500)
    development_evidence_id: str | None = Field(
        default=None, pattern=r"^evidence-[0-9a-f]{24}$"
    )


class Concern(Contract):
    issue_id: str
    concern: Text
    blocking: bool
    required_capability: str


class Challenge(Contract):
    issues: tuple[Concern, ...]


class FrozenChallenge(Challenge):
    issues: tuple[Concern, ...] = Field(max_length=2)


class Defense(Contract):
    answers: dict[str, str]
    accepted_issue_ids: tuple[str, ...]


class DesignRationale(Contract):
    extra_required_capabilities: tuple[str, ...]
    rationale: Text


class FrozenDesignAssessment(Contract):
    rationale: Text
    caveats: tuple[Text, ...]


class Design(DesignRationale):
    expression: str
    control_expression: str


class Review(Contract):
    action: Literal["evaluate", "retain", "revise", "stop"]
    overruled_issue_ids: tuple[str, ...]
    rationale: Text


class ExecutionReview(Review):
    action: Literal["retain", "revise", "stop"]
    overruled_issue_ids: tuple[str, ...] = Field(max_length=0)


class DiscoveryFactorProposal(FactorProposal):
    conceptual_expression: str = Field(min_length=1, max_length=1500)


class DiscoveryPlan(ExperimentPlan):
    factor: DiscoveryFactorProposal
