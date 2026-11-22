from datetime import date
from typing import Literal, Self

from pydantic import Field, model_serializer, model_validator

from execution_layer.protocol import digest
from research_layer.contracts import Contract, DateRange


class DiscoveryPolicy(Contract):
    version: Literal["alpha101-discovery-v1", "alpha101-discovery-v2"] = "alpha101-discovery-v2"
    train: DateRange = DateRange(start=date(2000, 1, 1), end=date(2019, 12, 1))
    validation: DateRange = DateRange(start=date(2020, 1, 1), end=date(2022, 12, 1))
    test: DateRange = DateRange(start=date(2023, 1, 1), end=date(2026, 9, 30))
    horizon: Literal[5] = 5
    signal_lag: Literal[1] = 1
    cost_bps: Literal[1.0] = 1.0
    batches: Literal[3] = 3
    candidates_per_batch: Literal[5] = 5
    max_revisions: Literal[2] = 2
    min_rank_ic: float | None = Field(default=None, ge=-1, le=1)
    min_percentile: float = Field(default=50.0, ge=0, le=100)
    require_positive_net_return: bool = False
    similarity_limit: float | None = Field(default=None, gt=0, lt=1)
    # A common comparison mask is defined from inputs, never from future outcomes.
    warmup_sessions: int = Field(default=252, ge=252, le=1500)
    min_daily_coverage: float = Field(default=0.95, gt=0, le=1)
    min_similarity_overlap: float = Field(default=0.90, gt=0, le=1)
    min_similarity_days: int = Field(default=60, ge=3)
    significance_tests: Literal[False] = False
    similarity_window: Literal["train"] = "train"
    knowledge_mode: Literal["hypothesis_then_retrieval"] = "hypothesis_then_retrieval"
    final_test_action: Literal["mark_all_frozen_candidates"] = "mark_all_frozen_candidates"

    @model_validator(mode="before")
    @classmethod
    def legacy_defaults(cls, value):
        if isinstance(value, dict) and value.get("version") == "alpha101-discovery-v1":
            return {
                "min_rank_ic": 0.01,
                "min_percentile": 60.0,
                "require_positive_net_return": True,
                **value,
            }
        return value

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if not self.train.end < self.validation.start <= self.validation.end < self.test.start:
            raise ValueError("train, validation and test must be strictly separated")
        if self.version == "alpha101-discovery-v1" and (
            self.min_rank_ic != 0.01
            or self.min_percentile != 60.0
            or not self.require_positive_net_return
        ):
            raise ValueError(
                "v1 gates are frozen; register a v2 policy for different admission rules"
            )
        return self

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        result = handler(self)
        if self.version == "alpha101-discovery-v1":
            # This field did not exist in v1. Preserve archived policy IDs and release equality.
            if not self.require_positive_net_return:
                raise ValueError("v1 requires its original positive-net-return gate")
            result.pop("require_positive_net_return", None)
        return result

    @property
    def policy_id(self):
        return "policy-" + digest(self)


CAPABILITIES = {
    "primary": "Five-day open-to-open labels; daily IC/RankIC; existing C6 ledger at 1 bps.",
    "benchmark": "Fixed subset, training-frozen direction, common coverage and percentile.",
    "novelty": "Training absolute Spearman, AST fingerprint and batch-end selection.",
    "ablation": "One registered expression with the key modification removed, same protocol.",
    "diagnostics": "Annual descriptive metrics; no annual hard gate or significance tests.",
    "unsupported": "Corporate-action audits, capacity/borrow tests, causal identification.",
}
