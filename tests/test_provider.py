import json

import pytest

openai = pytest.importorskip("openai")
httpx = pytest.importorskip("httpx")

from research_layer.contracts import ResearchBrief  # noqa: E402
from research_layer.mock import MockProvider  # noqa: E402
from research_layer.providers import OpenAIProvider  # noqa: E402
from research_layer.runtime import ModelRequest, ProviderError, TransientProviderError  # noqa: E402
from research_layer.sample import sample_request  # noqa: E402


def request():
    return ModelRequest(
        "C1",
        "chair_brief",
        "system",
        json.dumps(
            {
                "request": sample_request().model_dump(mode="json"),
            }
        ),
        ResearchBrief,
        4096,
    )


async def test_sdk_wire_format_and_parse_without_network():
    fixture = await MockProvider().generate(request())
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "id": "resp_fixture",
                "object": "response",
                "created_at": 0,
                "model": "test-model",
                "status": "completed",
                "output": [
                    {
                        "id": "msg_fixture",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": fixture.content, "annotations": []}
                        ],
                    }
                ],
                "usage": {"input_tokens": 100, "output_tokens": 200, "total_tokens": 300},
            },
        )

    client = openai.AsyncOpenAI(
        api_key="fake-test-key",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    provider = OpenAIProvider("test-model", client=client)
    try:
        response = await provider.generate(request())
    finally:
        await provider.aclose()
    assert response.input_tokens + response.output_tokens == 300
    assert sent[0]["store"] is False
    assert sent[0]["max_output_tokens"] == 4096
    schema = sent[0]["text"]["format"]
    assert schema["type"] == "json_schema" and schema["strict"] is True
    assert schema["schema"]["additionalProperties"] is False
    assert sent[0]["input"][0]["role"] == "system"


@pytest.mark.parametrize(
    "status,expected",
    [(401, ProviderError), (429, TransientProviderError), (500, TransientProviderError)],
)
async def test_provider_http_failure_classification(status, expected):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(status, json={"error": {"message": "sensitive provider body"}})

    client = openai.AsyncOpenAI(
        api_key="fake-test-key",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    provider = OpenAIProvider("test-model", client=client)
    try:
        with pytest.raises(expected) as exc:
            await provider.generate(request())
    finally:
        await provider.aclose()
    assert "sensitive provider body" not in str(exc.value)
    assert len(calls) == 1  # SDK must not perform hidden, unbudgeted retries.


async def test_all_five_roles_through_real_sdk_with_mock_transport(runtime_factory):
    from research_layer.contracts import (
        ChallengeReport,
        DefenseReport,
        EvidenceAssessment,
        ExperimentPlan,
        HypothesisBatch,
        RoundDecision,
    )
    from research_layer.orchestrator import ResearchOrchestrator
    from research_layer.sample import sample_evidence

    mapping = {
        "ResearchBrief": ("chair_brief", "C1", ResearchBrief),
        "EvidenceAssessment": ("evidence", "C2", EvidenceAssessment),
        "HypothesisBatch": ("hypotheses", "C3", HypothesisBatch),
        "DefenseReport": ("defense", "C3", DefenseReport),
        "ChallengeReport": ("challenge", "C4", ChallengeReport),
        "RoundDecision": ("chair_decision", "C1", RoundDecision),
        "ExperimentPlan": ("design", "C5", ExperimentPlan),
    }

    async def handler(req):
        payload = json.loads(req.content)
        schema = payload["text"]["format"]
        op, role, response_type = mapping[schema["name"]]
        raw = await MockProvider("revise_once").generate(
            ModelRequest(
                role,
                op,
                payload["input"][0]["content"],
                payload["input"][1]["content"],
                response_type,
                payload["max_output_tokens"],
            )
        )
        return httpx.Response(
            200,
            json={
                "id": f"resp_{op}",
                "object": "response",
                "created_at": 0,
                "model": "test-model",
                "status": "completed",
                "output": [
                    {
                        "id": "msg_fixture",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": raw.content, "annotations": []}
                        ],
                    }
                ],
                "usage": {"input_tokens": 100, "output_tokens": 200, "total_tokens": 300},
            },
        )

    client = openai.AsyncOpenAI(
        api_key="fake-test-key",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    provider = OpenAIProvider("test-model", client=client)
    try:
        runtime = runtime_factory(provider)
        result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    finally:
        await provider.aclose()
    assert len(result.plans) == 2
    assert result.calls == 16
    assert result.model == "test-model"
