"""The sandbox gateway must satisfy the same contract as member B's execution seam."""

import json
from pathlib import Path

from research_layer.contracts import ExperimentPlan
from research_layer.execution import execution_summary, validate_execution
from sandbox.gateway import SandboxGateway, build_bundle

ROOT = Path(__file__).resolve().parents[1]


def plan() -> ExperimentPlan:
    return ExperimentPlan.model_validate_json(
        (ROOT / "examples" / "experiment_plan.json").read_text(encoding="utf-8")
    )


def test_bundle_matches_the_execution_contract():
    bundle = build_bundle(
        plan(),
        {
            "n_signal_dates": 900,
            "mean_coverage": 0.99,
            "metrics": {
                "rank_ic": 0.03,
                "ic_ir": 0.2,
                "quantile_spread": 0.01,
                "net_quantile_spread": 0.008,
            },
        },
    )
    validate_execution(plan(), bundle)
    assert bundle.result.is_mock is True
    assert bundle.validation.decision == "inconclusive"
    assert bundle.knowledge.disposition == "inconclusive"
    metrics = {metric.name: metric.value for metric in bundle.result.metrics}
    assert metrics["rank_ic"] == 0.03
    assert metrics["ic_ir"] == 0.2
    assert metrics["sharpe"] is None
    assert "MOCK FIXTURE" in execution_summary(plan(), bundle)


def test_gateway_marks_a_dead_factor_as_failed():
    bundle = build_bundle(
        plan(),
        {"n_signal_dates": 0, "mean_coverage": 0.0, "metrics": {"rank_ic": None}},
    )
    assert bundle.result.status == "failed"
    assert bundle.result.failure_reason
    assert bundle.validation.decision == "inconclusive"


def test_gateway_serializes_to_json():
    gateway = SandboxGateway(ROOT / "data")
    assert gateway.name == "sandbox-reference"
    bundle = build_bundle(
        plan(),
        {"n_signal_dates": 10, "mean_coverage": 0.9, "metrics": {"rank_ic": 0.01}},
    )
    json.loads(bundle.model_dump_json())
