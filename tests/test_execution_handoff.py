import json
import runpy
from pathlib import Path

import pytest
from pydantic import ValidationError

from execution_layer.contracts import OUTCOME_ADAPTER, FinalResearchDecision
from execution_layer.handoff import validate_final_decision, validate_handoff
from research_layer.contracts import ExperimentPlan
from research_layer.runtime import InvalidResponse

ROOT = Path(__file__).resolve().parents[1]
generate = runpy.run_path(str(ROOT / "tools/build_execution_examples.py"))["generate"]


def fixture(name="completed"):
    return json.loads((ROOT / f"examples/execution/{name}.json").read_text(encoding="utf-8"))


def plan():
    return ExperimentPlan.model_validate_json(
        (ROOT / "examples/experiment_plan.json").read_text(encoding="utf-8")
    )


@pytest.mark.parametrize("name", ["completed", "failed"])
def test_handoff_roundtrip(name):
    outcome = OUTCOME_ADAPTER.validate_python(fixture(name))
    validate_handoff(plan(), outcome)
    assert OUTCOME_ADAPTER.validate_json(outcome.model_dump_json()) == outcome


def test_missing_cost_cannot_silently_drop_expensive_scenario():
    obj = fixture()
    obj["scenarios"].pop()
    with pytest.raises(InvalidResponse, match="cost scenarios"):
        validate_handoff(plan(), OUTCOME_ADAPTER.validate_python(obj))


def test_changed_plan_content_is_rejected():
    obj = fixture()
    obj["plan_sha256"] = "0" * 64
    with pytest.raises(InvalidResponse, match="content"):
        validate_handoff(plan(), OUTCOME_ADAPTER.validate_python(obj))


@pytest.mark.parametrize(
    "verdict,action", [("support", "review_candidate"), ("against", "revise_hypothesis")]
)
def test_mock_cannot_become_evidence(verdict, action):
    obj = fixture()
    obj["evidence_decision"].update(verdict=verdict, next_action=action)
    with pytest.raises(ValidationError, match="research conclusion"):
        OUTCOME_ADAPTER.validate_python(obj)


def test_early_dsl_failure_needs_no_factor_but_cannot_retry():
    obj = fixture("failed")
    obj["retryable"] = True
    with pytest.raises(ValidationError, match="transient"):
        OUTCOME_ADAPTER.validate_python(obj)


def test_handoff_rejects_missing_metric():
    obj = fixture()
    obj["scenarios"][0]["bundle"]["result"]["metrics"].pop()
    with pytest.raises(InvalidResponse, match="metric"):
        validate_handoff(plan(), OUTCOME_ADAPTER.validate_python(obj))


def test_duplicate_cost_rejected():
    obj = fixture()
    obj["scenarios"].append(obj["scenarios"][0])
    with pytest.raises(ValidationError, match="duplicate cost"):
        OUTCOME_ADAPTER.validate_python(obj)


def test_generated_artifacts_match(tmp_path):
    generate(tmp_path)
    for subdir in ("examples/execution", "schemas/execution"):
        for path in (tmp_path / subdir).glob("*.json"):
            assert json.loads(path.read_text()) == json.loads(
                (ROOT / subdir / path.name).read_text()
            )


def test_c1_cannot_accept_mock_or_early_failure():
    for name in ("completed", "failed"):
        outcome = OUTCOME_ADAPTER.validate_python(fixture(name))
        decision = FinalResearchDecision(
            decision_id="decision-1",
            run_id=outcome.run_id,
            research_id=outcome.research_id,
            plan_id=outcome.plan_id,
            action="accept_candidate",
            rationale="test",
            review_record=None,
        )
        with pytest.raises(InvalidResponse, match="acceptance"):
            validate_final_decision(outcome, decision)
