"""Member B integration seam. No data service, factor DSL or backtest implementation lives here."""

from __future__ import annotations

from typing import Protocol

from .contracts import ExecutionBundle, ExperimentPlan
from .runtime import InvalidResponse


class ExecutionGateway(Protocol):
    async def execute(self, plan: ExperimentPlan) -> ExecutionBundle: ...


def validate_execution(
    plan: ExperimentPlan, bundle: ExecutionBundle, *, allow_holdout: bool = False
) -> None:
    """Validate B artifacts before reporting; holdout needs explicit release."""
    if bundle.factor.plan_id != plan.plan_id or bundle.knowledge.research_id != plan.research_id:
        raise InvalidResponse("execution does not belong to this research plan")
    if bundle.factor.data_version != plan.snapshot_id:
        raise InvalidResponse("execution used an unregistered data version")
    if bundle.factor.signal_lag_days != plan.signal_lag_days:
        raise InvalidResponse("execution changed the signal lag")
    split = bundle.result.split
    if bundle.result.period != getattr(plan.splits, split):
        raise InvalidResponse("execution period differs from registered split")
    if split == "holdout" and not allow_holdout:
        raise InvalidResponse("holdout is locked; human release after spec freezing is required")


def execution_summary(
    plan: ExperimentPlan, bundle: ExecutionBundle, *, allow_holdout: bool = False
) -> str:
    validate_execution(plan, bundle, allow_holdout=allow_holdout)
    label = (
        "MOCK FIXTURE — no empirical conclusion" if bundle.result.is_mock else "Execution evidence"
    )
    lines = [
        f"{label}: {plan.plan_id}",
        f"Status: {bundle.result.status}",
        f"Validation: {bundle.validation.decision}",
        f"Knowledge disposition: {bundle.knowledge.disposition}",
    ]
    for metric in bundle.result.metrics:
        value = "unavailable" if metric.value is None else str(metric.value)
        lines.append(f"{metric.name}: {value} {metric.unit}")
    return "\n".join(lines)
