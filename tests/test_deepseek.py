"""DeepSeek Responses API tests using the real OpenAI SDK against an httpx MockTransport."""

import json

import pytest

openai = pytest.importorskip("openai")
httpx = pytest.importorskip("httpx")

from research_layer.contracts import (  # noqa: E402
    ChallengeReport,
    DefenseReport,
    EvidenceAssessment,
    ExperimentPlan,
    HypothesisBatch,
    ResearchBrief,
    RoundDecision,
)
from research_layer.mock import MockProvider  # noqa: E402
from research_layer.providers import DeepSeekProvider, deepseek_from_env  # noqa: E402
from research_layer.runtime import (  # noqa: E402
    InvalidResponse,
    ModelRequest,
    ProviderError,
    TransientProviderError,
)

ROUTES = {
    "ResearchBrief": ("chair_brief", "C1", ResearchBrief),
    "EvidenceAssessment": ("evidence", "C2", EvidenceAssessment),
    "HypothesisBatch": ("hypotheses", "C3", HypothesisBatch),
    "DefenseReport": ("defense", "C3", DefenseReport),
    "ChallengeReport": ("challenge", "C4", ChallengeReport),
    "RoundDecision": ("chair_decision", "C1", RoundDecision),
    "ExperimentPlan": ("design", "C5", ExperimentPlan),
}


def response(content: str, model: str = "deepseek-flash", status: str = "completed") -> dict:
    return {
        "id": "resp_fixture",
        "object": "response",
        "created_at": 0,
        "model": model,
        "status": status,
        "output": [
            {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": content, "annotations": []}],
            }
        ],
        "usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
    }


def make_provider(handler, **kwargs):
    client = openai.AsyncOpenAI(
        api_key="fake-test-key",
        base_url="https://api.deepseek.com",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return DeepSeekProvider(client=client, **kwargs), client


async def test_responses_payload_routing_thinking_and_usage():
    from research_layer.sample import sample_evidence

    payload = {
        "hypothesis": {
            "hypothesis_id": "h-1",
            "brief_id": "b-1",
            "revision": 1,
            "title": "Reversal",
            "mechanism": "Liquidity.",
            "prediction": "Positive IC.",
            "conceptual_expression": "-return(close, 5)",
            "required_fields": ["close"],
            "lookback_days": 5,
            "holding_period_days": 5,
            "direction": "positive",
            "evidence_ids": ["synthetic-schema"],
            "assumptions": ["Untested."],
            "falsification": "Reject on zero IC.",
        },
        "evidence": sample_evidence().model_dump(mode="json"),
        "round": 1,
    }
    payload_json = json.dumps(payload)
    fixture = await MockProvider().generate(
        ModelRequest("C4", "challenge", "system", payload_json, ChallengeReport, 2048)
    )
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json=response(fixture.content, "deepseek-v4-pro"))

    provider, _ = make_provider(
        handler,
        model="deepseek-flash",
        role_models={"C4": "deepseek-v4-pro"},
        role_effort={"C4": "high"},
    )
    result = await provider.generate(
        ModelRequest("C4", "challenge", "system", payload_json, ChallengeReport, 2048)
    )
    body = sent[0]
    assert body["model"] == "deepseek-v4-pro"
    assert body["reasoning"]["effort"] == "high"
    assert body["max_output_tokens"] == 2048
    assert body["store"] is False
    schema = body["text"]["format"]
    assert schema["type"] == "json_schema"
    assert schema["name"] == "ChallengeReport"
    assert schema["strict"] is True
    assert body["input"][0]["role"] == "system"
    assert body["input"][1]["content"] == payload_json
    assert (result.input_tokens, result.output_tokens) == (100, 50)
    assert result.model == "deepseek-v4-pro"


async def test_default_role_uses_no_thinking():
    from research_layer.sample import sample_evidence

    payload = {
        "brief": {"brief_id": "b-1"},
        "evidence": sample_evidence().model_dump(mode="json"),
        "max_hypotheses": 2,
    }
    payload_json = json.dumps(payload)
    fixture = await MockProvider().generate(
        ModelRequest("C3", "hypotheses", "system", payload_json, HypothesisBatch, 2048)
    )
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json=response(fixture.content))

    provider, _ = make_provider(handler, model="deepseek-flash")
    await provider.generate(
        ModelRequest("C3", "hypotheses", "system", payload_json, HypothesisBatch, 2048)
    )
    body = sent[0]
    assert body["model"] == "deepseek-flash"
    assert body["reasoning"]["effort"] == "none"


async def test_invalid_structured_output_is_rejected():
    def handler(req):
        return httpx.Response(200, json=response("not json at all"))

    provider, _ = make_provider(handler)
    with pytest.raises(InvalidResponse):
        await provider.generate(
            ModelRequest("C4", "challenge", "system", "{}", ChallengeReport, 2048)
        )


@pytest.mark.parametrize(
    "status,expected",
    [(401, ProviderError), (429, TransientProviderError), (503, TransientProviderError)],
)
async def test_http_failures_are_classified_without_leaking_bodies(status, expected):
    def handler(req):
        return httpx.Response(status, json={"error": {"message": "sensitive provider body"}})

    provider, _ = make_provider(handler)
    with pytest.raises(expected) as exc:
        await provider.generate(
            ModelRequest("C4", "challenge", "system", "{}", ChallengeReport, 2048)
        )
    assert "sensitive provider body" not in str(exc.value)


async def test_environment_configuration_uses_flash_for_every_role(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_REASONING_MODEL", raising=False)
    provider = deepseek_from_env()
    try:
        for role in ("C1", "C2", "C3", "C4", "C5"):
            assert provider.model_for(role) == "deepseek-flash"
        assert provider.role_effort == {"C1": "high", "C4": "high"}
        assert provider.model_summary == "deepseek-flash"
    finally:
        await provider.aclose()


async def test_reasoning_model_can_still_be_opted_in(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    monkeypatch.setenv("DEEPSEEK_REASONING_MODEL", "deepseek-v4-pro")
    provider = deepseek_from_env()
    try:
        assert provider.model_for("C4") == "deepseek-v4-pro"
        assert provider.model_for("C3") == "deepseek-flash"
    finally:
        await provider.aclose()


async def test_full_debate_through_deepseek_transport(runtime_factory):
    from research_layer.orchestrator import ResearchOrchestrator
    from research_layer.sample import sample_evidence, sample_request

    seen_models = []

    async def handler(req):
        payload = json.loads(req.content)
        name = payload["text"]["format"]["name"]
        operation, role, response_type = ROUTES[name]
        seen_models.append((role, payload["model"]))
        raw = await MockProvider("revise_once").generate(
            ModelRequest(
                role,
                operation,
                payload["input"][0]["content"],
                payload["input"][1]["content"],
                response_type,
                payload["max_output_tokens"],
            )
        )
        return httpx.Response(200, json=response(raw.content, payload["model"]))

    provider, _ = make_provider(
        handler,
        model="deepseek-flash",
        role_models={"C1": "deepseek-v4-pro", "C4": "deepseek-v4-pro"},
        role_effort={"C1": "high", "C4": "high"},
    )
    runtime = runtime_factory(provider)
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "plans_ready"
    assert result.calls == 16
    assert result.model == "deepseek-flash + deepseek-v4-pro"
    assert ("C4", "deepseek-v4-pro") in seen_models
    assert ("C3", "deepseek-flash") in seen_models


def test_schema_normalization_for_deepseek_strict_mode():
    from research_layer.contracts import ResearchBrief
    from research_layer.providers import _normalize_schema

    schema = _normalize_schema(ResearchBrief.model_json_schema())
    assert '"format": "date"' not in json.dumps(schema)
    assert schema["required"] == list(schema["properties"])
    assert schema["additionalProperties"] is False
