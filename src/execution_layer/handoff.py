"""Validate B's proposed envelope against an unchanged A experiment plan."""

from research_layer.contracts import ExperimentPlan
from research_layer.execution import validate_execution
from research_layer.orchestrator import plan_digest
from research_layer.runtime import InvalidResponse

from .contracts import ExecutionFailure, ExecutionOutcome, FinalResearchDecision


def validate_handoff(plan: ExperimentPlan, outcome: ExecutionOutcome) -> None:
    if (outcome.research_id, outcome.plan_id, outcome.plan_sha256) != (
        plan.research_id,
        plan.plan_id,
        plan_digest(plan),
    ):
        raise InvalidResponse("handoff does not match registered plan content")
    if isinstance(outcome, ExecutionFailure):
        return
    if {s.cost_bps for s in outcome.scenarios} != set(plan.costs_bps):
        raise InvalidResponse("handoff must include exactly all registered cost scenarios")
    for scenario in outcome.scenarios:
        validate_execution(plan, scenario.bundle)
        result = scenario.bundle.result
        if result.status == "succeeded":
            names = [m.name for m in result.metrics]
            if len(names) != len(set(names)) or not set(plan.metrics) <= set(names):
                raise InvalidResponse("successful scenario must include every planned metric once")


def validate_final_decision(outcome: ExecutionOutcome, decision: FinalResearchDecision) -> None:
    if (decision.run_id, decision.research_id, decision.plan_id) != (
        outcome.run_id,
        outcome.research_id,
        outcome.plan_id,
    ):
        raise InvalidResponse("final decision references another execution")
    if decision.action == "accept_candidate" and (
        isinstance(outcome, ExecutionFailure)
        or outcome.evidence_decision.verdict != "support"
        or decision.review_record is None
    ):
        raise InvalidResponse("candidate acceptance needs supported evidence and review record")
