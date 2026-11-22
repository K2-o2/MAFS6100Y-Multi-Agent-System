"""Frozen first-release execution settings, separate from A's experiment contract."""

import hashlib
import json
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from research_layer.contracts import Contract, ExperimentPlan, Identifier
from research_layer.orchestrator import plan_digest

from .contracts import Sha256


def canonical(value) -> bytes:
    if isinstance(value, Contract):
        value = value.model_dump(mode="json")
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def digest(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


class ExecutionProtocol(Contract):
    """V1 supports only the choices agreed for the first accounting engine.

    Validation beyond the RankIC gate is deliberately not specified here yet.
    These settings do not turn the sandbox into a formal execution engine.
    """

    protocol_version: Literal["local-long-short-v1"] = "local-long-short-v1"
    long_exposure: Literal[0.1] = 0.1
    short_exposure: Literal[0.1] = 0.1
    long_selection_fraction: Literal[0.1] = 0.1
    short_selection_fraction: Literal[0.1] = 0.1
    weighting: Literal["equal_within_leg"] = "equal_within_leg"
    exposure_reset: Literal["scheduled_rebalance_only"] = "scheduled_rebalance_only"
    signal_time: Literal["after_close"] = "after_close"
    execution_price: Literal["open_after_registered_lag"] = "open_after_registered_lag"
    valuation_price: Literal["daily_close"] = "daily_close"
    label_price: Literal["open_to_open"] = "open_to_open"
    holding_policy: Literal["holding_equals_rebalance"] = "holding_equals_rebalance"
    transaction_cost: Literal["one_way_actual_notional"] = "one_way_actual_notional"
    borrow_rate_annual: Literal[0.0] = 0.0
    cash_rate_annual: Literal[0.0] = 0.0
    collateral_rate_annual: Literal[0.0] = 0.0
    short_proceeds_rate_annual: Literal[0.0] = 0.0
    missing_price_policy: Literal["fail_execution"] = "fail_execution"
    min_train_rank_ic: Literal[0.05] = 0.05
    min_validation_rank_ic: Literal[0.03] = 0.03
    max_feedback_revisions: Literal[2] = 2
    holdout_policy: Literal["locked"] = "locked"

    def check_plan(self, plan: ExperimentPlan) -> None:
        if plan.holding_period_days != plan.rebalance_every_days:
            raise ValueError("v1 requires holding_period_days == rebalance_every_days")


class C6Protocol(ExecutionProtocol):
    """Version two makes the agreed accounting details explicit; v1 hashes stay intact."""

    protocol_version: Literal["local-long-short-v2"] = "local-long-short-v2"
    price_basis: Literal["adjusted_simulation_units"] = "adjusted_simulation_units"
    selection: Literal["floor_count_permno_ties"] = "floor_count_permno_ties"
    rebalance_trades: Literal["net_delta"] = "net_delta"
    target_nav: Literal["open_before_transaction_cost"] = "open_before_transaction_cost"
    end_policy: Literal["complete_cycles_then_cash"] = "complete_cycles_then_cash"
    collateral_policy: Literal["restricted_proceeds_plus_short_market_value"] = (
        "restricted_proceeds_plus_short_market_value"
    )
    dsl_version: Literal["research-core-v1"] = "research-core-v1"
    initial_nav: float = Field(default=1000000, gt=0, allow_inf_nan=False)
    annualization_days: Literal[252] = 252
    sharpe_reference_rate: Literal[0.0] = 0.0


class MetricsProtocol(C6Protocol):
    protocol_version: Literal["local-long-short-v3"] = "local-long-short-v3"
    validation_mode: Literal["metrics-only"] = "metrics-only"
    validation_registry: Literal["metric-checks-v1"] = "metric-checks-v1"
    fixed_one_way_cost_bps: Literal[1.0] = 1.0

    def check_plan(self, plan: ExperimentPlan) -> None:
        super().check_plan(plan)
        if plan.costs_bps != (1.0,):
            raise ValueError("metrics-only v3 requires exactly one cost scenario: 1 bps")


RegisteredProtocol = Annotated[
    ExecutionProtocol | C6Protocol | MetricsProtocol, Field(discriminator="protocol_version")
]


class Registration(Contract):
    registration_id: Identifier
    plan: ExperimentPlan
    protocol: RegisteredProtocol
    plan_sha256: Sha256
    # Caller-supplied provenance: dirty trees are recorded, never called clean releases.
    code_commit: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    code_dirty: bool

    def identity(self) -> dict:
        return self.model_dump(mode="json", exclude={"registration_id"})

    @model_validator(mode="after")
    def consistent(self) -> Self:
        self.protocol.check_plan(self.plan)
        if self.plan_sha256 != plan_digest(self.plan):
            raise ValueError("registration plan hash mismatch")
        if self.registration_id != "reg-" + digest(self.identity()):
            raise ValueError("registration identity mismatch")
        return self

    @classmethod
    def create(
        cls, plan: ExperimentPlan, protocol: ExecutionProtocol, code_commit: str, code_dirty: bool
    ) -> Self:
        fields = {
            "schema_version": "0.1.0",
            "plan": plan.model_dump(mode="json"),
            "protocol": protocol.model_dump(mode="json"),
            "plan_sha256": plan_digest(plan),
            "code_commit": code_commit,
            "code_dirty": code_dirty,
        }
        return cls.model_validate({"registration_id": "reg-" + digest(fields), **fields})
