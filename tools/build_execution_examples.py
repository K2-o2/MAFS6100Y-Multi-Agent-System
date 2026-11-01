"""Regenerate B proposal schemas and explicitly synthetic handoff fixtures."""

import json
from pathlib import Path

from execution_layer.contracts import (
    OUTCOME_ADAPTER,
    DataCatalog,
    EvidenceDecision,
    ExecutionFailure,
    ExecutionSuccess,
    FinalResearchDecision,
    ScenarioResult,
)
from execution_layer.handoff import validate_handoff
from research_layer.contracts import ExecutionBundle, ExperimentPlan
from research_layer.orchestrator import plan_digest

ROOT = Path(__file__).resolve().parents[1]


def generate(root: Path = ROOT) -> None:
    plan = ExperimentPlan.model_validate_json(
        (ROOT / "examples/experiment_plan.json").read_text(encoding="utf-8")
    )
    fixture = json.loads((ROOT / "examples/execution_bundle.json").read_text(encoding="utf-8"))
    scenarios = []
    for index, cost in enumerate(plan.costs_bps):
        data = json.loads(json.dumps(fixture))
        result_id, validation_id = f"mock-result-{index}", f"mock-validation-{index}"
        data["result"].update(
            result_id=result_id,
            metrics=[
                {"name": name, "value": None, "unit": "unavailable-mock"} for name in plan.metrics
            ],
        )
        data["validation"].update(result_id=result_id, validation_id=validation_id)
        data["knowledge"].update(
            record_id=f"mock-record-{index}", result_id=result_id, validation_id=validation_id
        )
        scenarios.append(
            ScenarioResult(cost_bps=cost, bundle=ExecutionBundle.model_validate(data), artifacts=())
        )
    envelope = dict(
        run_id="mock-run-1",
        research_id=plan.research_id,
        plan_id=plan.plan_id,
        plan_sha256=plan_digest(plan),
    )
    completed = ExecutionSuccess(
        **envelope,
        split="validation",
        scenarios=tuple(scenarios),
        evidence_decision=EvidenceDecision(
            verdict="insufficient",
            next_action="more_evidence",
            rationale="Synthetic fixtures exercise JSON handoff only; no numerical evidence.",
        ),
    )
    failed = ExecutionFailure(
        **envelope,
        stage="compile",
        code="DSL_INVALID",
        detail="Synthetic unsupported-operator failure.",
        retryable=False,
    )
    for name, value in (("completed", completed), ("failed", failed)):
        validate_handoff(plan, value)
        path = root / "examples/execution" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value.model_dump_json(indent=2) + "\n", encoding="utf-8")
    schemas = {
        "ExecutionOutcome": OUTCOME_ADAPTER.json_schema(),
        "DataCatalog": DataCatalog.model_json_schema(),
        "FinalResearchDecision": FinalResearchDecision.model_json_schema(),
    }
    for name, schema in schemas.items():
        path = root / "schemas/execution" / f"{name}.schema.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    generate()
    print("Generated and validated synthetic completed/failed handoffs and B schemas.")
