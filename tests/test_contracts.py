import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from research_layer import contracts
from research_layer.cli import export_schemas
from research_layer.contracts import DateRange, ExecutionBundle, ExperimentPlan, ResearchRequest
from research_layer.execution import execution_summary, validate_execution
from research_layer.runtime import InvalidResponse
from research_layer.sample import sample_request

ROOT = Path(__file__).resolve().parents[1]


def example(name):
    return json.loads((ROOT / "examples" / f"{name}.json").read_text())


@pytest.mark.parametrize(
    "model,file",
    [
        ("ResearchRequest", "research_request"),
        ("EvidencePacket", "evidence_packet"),
        ("ResearchBrief", "research_brief"),
        ("Hypothesis", "hypothesis"),
        ("ChallengeReport", "challenge_report"),
        ("ExperimentPlan", "experiment_plan"),
        ("ExecutionBundle", "execution_bundle"),
    ],
)
def test_examples_roundtrip(model, file):
    cls = getattr(contracts, model)
    value = cls.model_validate(example(file))
    assert cls.model_validate_json(value.model_dump_json()) == value


def test_schemas_do_not_drift(tmp_path):
    export_schemas(tmp_path)
    for generated in tmp_path.glob("*.json"):
        assert json.loads(generated.read_text()) == json.loads(
            (ROOT / "schemas" / generated.name).read_text()
        )


def test_rejects_unknown_fields_and_non_finite_metrics():
    data = sample_request().model_dump(mode="json")
    with pytest.raises(ValidationError):
        ResearchRequest.model_validate({**data, "secret_extra": "invalid"})
    with pytest.raises(ValidationError):
        contracts.MetricValue(name="sharpe", value=float("nan"), unit="ratio")


def test_overlapping_dates_and_future_research_cutoff():
    data = sample_request().model_dump(mode="json")
    data["splits"]["train"]["end"] = data["splits"]["validation"]["start"]
    with pytest.raises(ValidationError, match="disjoint"):
        ResearchRequest.model_validate(data)
    data = sample_request().model_dump(mode="json")
    data["research_as_of"] = "2024-01-01"
    with pytest.raises(ValidationError, match="holdout"):
        ResearchRequest.model_validate(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("signal_lag_days", 0),
        ("costs_bps", [5, 5]),
        ("purge_calendar_days", 1),
        ("point_in_time_membership", False),
        ("holdout_policy", "unlocked"),
    ],
)
def test_plan_design_guards(field, value):
    obj = example("experiment_plan")
    obj[field] = value
    with pytest.raises(ValidationError):
        ExperimentPlan.model_validate(obj)


def test_mock_execution_cannot_be_accepted():
    obj = example("execution_bundle")
    obj["knowledge"]["disposition"] = "accepted"
    with pytest.raises(ValidationError, match="non-mock"):
        ExecutionBundle.model_validate(obj)


def test_execution_versions_and_holdout_release():
    plan = ExperimentPlan.model_validate(example("experiment_plan"))
    bundle = ExecutionBundle.model_validate(example("execution_bundle"))
    validate_execution(plan, bundle)
    assert "MOCK FIXTURE" in execution_summary(plan, bundle)
    data = bundle.model_dump(mode="json")
    data["result"]["factor_version"] = "unregistered-version"
    with pytest.raises(ValidationError, match="version mismatch"):
        ExecutionBundle.model_validate(data)
    data = bundle.model_dump(mode="json")
    data["result"]["split"] = "holdout"
    data["result"]["period"] = plan.splits.holdout.model_dump(mode="json")
    holdout = ExecutionBundle.model_validate(data)
    with pytest.raises(InvalidResponse, match="holdout is locked"):
        validate_execution(plan, holdout)
    validate_execution(plan, holdout, allow_holdout=True)
    altered = bundle.model_copy(
        update={
            "result": bundle.result.model_copy(
                update={
                    "period": DateRange(start="2018-01-02", end="2021-12-01"),
                }
            )
        }
    )
    with pytest.raises(InvalidResponse, match="period"):
        validate_execution(plan, altered)


def test_decay_must_follow_holdout():
    import pytest
    from pydantic import ValidationError

    from research_layer.contracts import DateRange, TimeSplits

    with pytest.raises(ValidationError, match="decay"):
        TimeSplits(
            train=DateRange(start=date(2000, 1, 1), end=date(2017, 12, 1)),
            validation=DateRange(start=date(2018, 1, 1), end=date(2019, 12, 1)),
            holdout=DateRange(start=date(2020, 1, 1), end=date(2022, 12, 1)),
            decay=DateRange(start=date(2022, 6, 1), end=date(2024, 12, 1)),
        )


def test_horizon_tier_must_match_holding():
    import json
    from pathlib import Path

    import pytest
    from pydantic import ValidationError

    from research_layer.contracts import Hypothesis

    payload = json.loads(Path("examples/hypothesis.json").read_text())
    payload["horizon_tier"] = "long"
    payload["holding_period_days"] = 10
    with pytest.raises(ValidationError, match="horizon tier"):
        Hypothesis.model_validate(payload)
