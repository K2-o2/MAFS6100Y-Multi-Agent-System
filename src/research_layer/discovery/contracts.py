from typing import Literal

from pydantic import Field

from research_layer.contracts import Contract, Text


class Scope(Contract):
    objective: Text


class Seed(Contract):
    mechanism: Text
    theme: Text
    falsification: Text


class Knowledge(Contract):
    reference_ids: tuple[str, ...]
    interpretation: Text
    limitations: tuple[str, ...]


class Proposal(Contract):
    expression: str = Field(min_length=1, max_length=300)
    mechanism: Text
    change_rationale: Text
    source_factor_ids: tuple[str, ...]
    control_expression: str = Field(min_length=1, max_length=300)
    expected_improvement: Text


class Concern(Contract):
    issue_id: str
    concern: Text
    blocking: bool
    required_capability: str


class Challenge(Contract):
    issues: tuple[Concern, ...]


class Defense(Contract):
    answers: dict[str, str]
    accepted_issue_ids: tuple[str, ...]


class Design(Contract):
    expression: str
    control_expression: str
    extra_required_capabilities: tuple[str, ...]
    rationale: Text


class Review(Contract):
    action: Literal["evaluate", "retain", "revise", "stop"]
    overruled_issue_ids: tuple[str, ...]
    rationale: Text
