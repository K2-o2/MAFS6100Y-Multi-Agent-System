"""Provider formatting must enforce the existing citation rule without filtering answers."""

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from research_layer.discovery.contracts import Knowledge
from research_layer.runtime import AgentRuntime, AuditLog, ModelResponse

spec = importlib.util.spec_from_file_location(
    "campaign_runner", Path(__file__).resolve().parents[1] / "tools/run_discovery_campaign.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_campaign_can_disable_overall_timeout_without_changing_call_timeout():
    limits = runner.CampaignLimits(run_timeout_seconds=None)
    assert limits.model_dump()["run_timeout_seconds"] is None
    assert limits.call_timeout_seconds == runner.RunLimits().call_timeout_seconds
    assert runner.CampaignLimits().run_timeout_seconds == 7200


async def test_unbounded_campaign_still_records_calls_and_tokens(tmp_path):
    class Provider:
        name = "test"

        async def generate(self, request):
            return ModelResponse(
                '{"reference_ids":[],"interpretation":"Test evidence.","limitations":[]}', 7, 3
            )

    limits = runner.CampaignLimits(max_calls=None, max_total_tokens=None)
    assert limits.model_dump(mode="json")["max_calls"] is None
    assert limits.model_dump(mode="json")["max_total_tokens"] is None
    audit = AuditLog(tmp_path / "events.jsonl")
    try:
        runtime = AgentRuntime(Provider(), limits, audit)
        runtime.calls = 500
        runtime.charged_tokens = 1200000
        await runtime.call("C2", "discovery_knowledge", "Use the supplied evidence.", {}, Knowledge)
        assert runtime.calls == 501
        assert runtime.charged_tokens == 1200010
    finally:
        audit.close()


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
