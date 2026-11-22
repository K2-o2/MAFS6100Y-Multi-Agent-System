"""Provider formatting must enforce the existing citation rule without filtering answers."""

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from research_layer.discovery.contracts import Knowledge

spec = importlib.util.spec_from_file_location(
    "campaign_runner", Path(__file__).resolve().parents[1] / "tools/run_discovery_campaign.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_knowledge_citations_are_restricted_to_retrieved_formula_ids():
    schema = runner.knowledge_reference_contract(Knowledge, ["alpha008", "alpha002", "alpha002"])
    assert schema.model_json_schema()["properties"]["reference_ids"]["items"]["enum"] == [
        "alpha002",
        "alpha008",
    ]
    response = dict(
        reference_ids=["alpha002"], interpretation="Mechanism evidence.", limitations=[]
    )
    parsed = schema.model_validate(response)
    assert Knowledge.model_validate(parsed.model_dump()).model_dump() == parsed.model_dump()
    with pytest.raises(ValidationError):
        schema.model_validate({**response, "reference_ids": ["b1-c2-r1-control"]})
    with pytest.raises(ValidationError):
        schema.model_validate({**response, "reference_ids": ["benchmark-not-a-formula"]})


def test_empty_retrieval_only_allows_empty_citations_and_preserves_other_validation():
    schema = runner.knowledge_reference_contract(Knowledge, [])
    response = dict(reference_ids=[], interpretation="No formula references.", limitations=[])
    assert schema.model_validate(response).reference_ids == ()
    with pytest.raises(ValidationError):
        schema.model_validate({**response, "reference_ids": ["alpha001"]})
    with pytest.raises(ValidationError):
        schema.model_validate({**response, "interpretation": ""})
