"""Compile registered formulas and freeze FactorSpec identities."""

from research_layer.contracts import ExperimentPlan, FactorSpec
from research_layer.orchestrator import plan_digest

from .contracts import DataCatalog
from .dsl import ExpressionError, compile_formula
from .protocol import C6Protocol, digest


class FieldUnavailable(ExpressionError):
    pass


class CoreFactorEngineer:
    def __init__(self, protocol: C6Protocol):
        self.protocol = protocol

    def build_spec(self, plan: ExperimentPlan, catalog: DataCatalog) -> FactorSpec:
        self.protocol.check_plan(plan)
        compiled = compile_formula(plan.factor.conceptual_expression)
        if not set(plan.factor.required_fields) <= set(catalog.available_fields):
            raise FieldUnavailable("plan requests fields absent from the data catalog")
        if not compiled.required_fields <= set(plan.factor.required_fields):
            raise FieldUnavailable("formula uses fields not declared in the experiment plan")
        if compiled.lookback > plan.factor.lookback_days:
            raise ExpressionError("declared lookback is shorter than the formula's causal history")
        if catalog.snapshot_id != plan.snapshot_id:
            raise ValueError("factor catalog differs from registered data snapshot")
        version = digest(
            {
                "plan": plan_digest(plan),
                "protocol": self.protocol.model_dump(mode="json"),
                "snapshot": catalog.snapshot_id,
            }
        )
        return FactorSpec(
            factor_id="factor-"
            + digest({"expression": compiled.expression, "direction": plan.factor.direction})[:24],
            plan_id=plan.plan_id,
            expression=compiled.expression,
            dsl_version=self.protocol.dsl_version,
            factor_version="c6-" + version[:32],
            data_version=catalog.snapshot_id,
            parameters_frozen=True,
            signal_lag_days=plan.signal_lag_days,
        )

    async def build(self, plan: ExperimentPlan, catalog: DataCatalog) -> FactorSpec:
        return self.build_spec(plan, catalog)
