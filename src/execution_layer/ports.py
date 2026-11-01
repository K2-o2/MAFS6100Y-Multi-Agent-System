"""Phase-two implementation boundaries; Protocol declarations perform no execution."""

from datetime import date
from typing import Literal, Protocol

from research_layer.contracts import (
    BacktestResult,
    EvidencePacket,
    ExperimentPlan,
    FactorSpec,
    ValidationReport,
)

from .contracts import (
    ArtifactRef,
    DataCatalog,
    EvidenceDecision,
    ExecutionOutcome,
    FinalResearchDecision,
    ScenarioResult,
)


class DataService(Protocol):
    def catalog(self, snapshot_id: str) -> DataCatalog: ...
    def evidence(self, snapshot_id: str, research_as_of: date) -> EvidencePacket: ...
    def panel(
        self, snapshot_id: str, start: date, end: date, fields: tuple[str, ...]
    ) -> ArtifactRef: ...


class FactorEngineer(Protocol):
    async def build(self, plan: ExperimentPlan, catalog: DataCatalog) -> FactorSpec: ...


class Evaluator(Protocol):
    async def evaluate(
        self,
        plan: ExperimentPlan,
        factor: FactorSpec,
        *,
        split: Literal["train", "validation"],
        cost_bps: float,
    ) -> BacktestResult: ...


class StatisticalValidator(Protocol):
    async def validate(
        self, plan: ExperimentPlan, factor: FactorSpec, result: BacktestResult
    ) -> ValidationReport: ...

    async def assess(
        self, plan: ExperimentPlan, scenarios: tuple[ScenarioResult, ...]
    ) -> EvidenceDecision: ...


class KnowledgeStore(Protocol):
    async def append(self, outcome: ExecutionOutcome, *, idempotency_key: str) -> ArtifactRef: ...
    async def append_decision(
        self, decision: FinalResearchDecision, *, idempotency_key: str
    ) -> ArtifactRef: ...
    async def search_development(self, query: str, limit: int = 10) -> tuple[ArtifactRef, ...]: ...


class ScenarioGateway(Protocol):
    async def execute(
        self, plan: ExperimentPlan, *, split: Literal["train", "validation"]
    ) -> ExecutionOutcome: ...
