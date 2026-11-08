"""Sandbox-backed ExecutionGateway for development.

Member B owns the real C6/C7 engine. This adapter plugs the sandbox reference evaluator into the
same gateway seam so the research run can be exercised end to end before B is ready. Results are
marked `is_mock=True` and `inconclusive`; they can never be accepted as empirical evidence.
"""

from __future__ import annotations

from pathlib import Path

from research_layer.contracts import (
    BacktestResult,
    ExecutionBundle,
    ExperimentPlan,
    FactorSpec,
    KnowledgeRecord,
    MetricValue,
    ValidationCheck,
    ValidationReport,
)
from research_layer.execution import validate_execution

from .engine import load_panel, max_window, parse
from .evaluator import ENGINE_NAME, evaluate_window

REFERENCE_WARNING = (
    "Sandbox reference evaluator, not member B's C6/C7. Overlapping daily labels are not purged; "
    "no portfolio accounting, borrow cost or corporate-action audit. is_mock=True."
)


def _metric(name: str, value: float | None, unit: str) -> MetricValue:
    return MetricValue(name=name, value=value, unit=unit)


def build_bundle(plan: ExperimentPlan, report: dict) -> ExecutionBundle:
    metrics = report["metrics"]
    planned = {
        "rank_ic": (metrics.get("rank_ic"), "correlation"),
        "ic_ir": (metrics.get("ic_ir"), "ratio"),
        "sharpe": (None, "ratio"),
        "max_drawdown": (None, "fraction"),
        "turnover": (None, "fraction"),
    }
    values = [_metric(name, planned[name][0], planned[name][1]) for name in plan.metrics]
    values += [
        _metric("quantile_spread", metrics.get("quantile_spread"), "return"),
        _metric("net_quantile_spread", metrics.get("net_quantile_spread"), "return"),
        _metric("mean_coverage", report.get("mean_coverage"), "fraction"),
        _metric("signal_dates", float(report["n_signal_dates"]), "count"),
    ]
    succeeded = report["n_signal_dates"] > 0 and metrics.get("rank_ic") is not None
    factor = FactorSpec(
        factor_id=f"{plan.plan_id}-sandbox",
        plan_id=plan.plan_id,
        expression=plan.factor.conceptual_expression,
        dsl_version="sandbox-dsl-1",
        factor_version="sandbox-v1",
        data_version=plan.snapshot_id,
        parameters_frozen=True,
        signal_lag_days=plan.signal_lag_days,
    )
    result = BacktestResult(
        result_id=f"{plan.plan_id}-sandbox-result",
        plan_id=plan.plan_id,
        factor_id=factor.factor_id,
        factor_version=factor.factor_version,
        data_version=factor.data_version,
        split="validation",
        period=plan.splits.validation,
        status="succeeded" if succeeded else "failed",
        metrics=tuple(values),
        warnings=(REFERENCE_WARNING,),
        failure_reason=None if succeeded else "sandbox produced no valid signal dates",
        is_mock=True,
    )
    coverage = report.get("mean_coverage") or 0.0
    validation = ValidationReport(
        validation_id=f"{plan.plan_id}-sandbox-validation",
        result_id=result.result_id,
        decision="inconclusive",
        checks=(
            ValidationCheck(
                name="signal_dates",
                passed=report["n_signal_dates"] >= 60,
                detail=f"{report['n_signal_dates']} signal dates",
            ),
            ValidationCheck(
                name="coverage",
                passed=coverage >= 0.9,
                detail=f"mean coverage {coverage:.2%}",
            ),
            ValidationCheck(
                name="rank_ic_available",
                passed=metrics.get("rank_ic") is not None,
                detail="rank IC computed" if metrics.get("rank_ic") is not None else "no IC",
            ),
        ),
        limitations=(
            REFERENCE_WARNING,
            "Validation only; the locked holdout is never accessed.",
            "Sandbox results are marked mock and cannot support acceptance.",
        ),
        is_mock=True,
    )
    knowledge = KnowledgeRecord(
        record_id=f"{plan.plan_id}-sandbox-knowledge",
        research_id=plan.research_id,
        plan_id=plan.plan_id,
        result_id=result.result_id,
        validation_id=validation.validation_id,
        disposition="inconclusive",
        artifact_uri=f"execution/{plan.plan_id}.json",
    )
    bundle = ExecutionBundle(
        factor=factor, result=result, validation=validation, knowledge=knowledge
    )
    validate_execution(plan, bundle)
    return bundle


class SandboxGateway:
    name = "sandbox-reference"
    engine = ENGINE_NAME

    def __init__(self, data_root: Path, *, max_assets: int = 150):
        self.data_root = data_root
        self.max_assets = max_assets

    def evaluate_report(
        self, plan: ExperimentPlan, window: str = "validation", *, diagnostics: bool = False
    ) -> dict:
        period = getattr(plan.splits, window, None)
        if period is None:
            raise ValueError(f"plan has no {window} window")
        expression = plan.factor.conceptual_expression
        lookback = max_window(parse(expression))
        panel = load_panel(
            self.data_root,
            period.start,
            period.end,
            lookback=lookback,
            holding=plan.holding_period_days,
            lag=plan.signal_lag_days,
            max_assets=self.max_assets,
        )
        if diagnostics:
            from .diagnostics import build_report

            return build_report(
                panel,
                expression,
                start=period.start,
                end=period.end,
                direction=plan.factor.direction,
                lag=plan.signal_lag_days,
                holding=plan.holding_period_days,
                cost_bps=max(plan.costs_bps),
            )
        return evaluate_window(
            panel,
            expression,
            start=period.start,
            end=period.end,
            direction=plan.factor.direction,
            lag=plan.signal_lag_days,
            holding=plan.holding_period_days,
            cost_bps=max(plan.costs_bps),
        )

    async def execute(self, plan: ExperimentPlan) -> ExecutionBundle:
        return build_bundle(plan, self.evaluate_report(plan))
