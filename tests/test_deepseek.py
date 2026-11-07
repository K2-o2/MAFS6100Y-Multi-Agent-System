"""DeepSeek transport tests using the real OpenAI SDK against an httpx MockTransport."""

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
    "convert the request into a focused ResearchBrief": (
        "chair_brief",
        "C1",
        "ResearchBrief",
        ResearchBrief,
    ),
    "C2 Evidence Analyst": ("evidence", "C2", "EvidenceAssessment", EvidenceAssessment),
    "C3 Hypothesis Proposer": ("hypotheses", "C3", "HypothesisBatch", HypothesisBatch),
    "C3 Hypothesis Defender": ("defense", "C3", "DefenseReport", DefenseReport),
    "C4 Independent Challenger": ("challenge", "C4", "ChallengeReport", ChallengeReport),
    "C1 Research Chair: adjudicate": (
        "chair_decision",
        "C1",
        "RoundDecision",
        RoundDecision,
    ),
    "C5 Experiment Designer": ("design", "C5", "ExperimentPlan", ExperimentPlan),
}


def completion(content: str, model: str = "deepseek-flash", finish: str = "stop") -> dict:
    return {
        "id": "chatcmpl-fixture",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
    }


def make_provider(handler, **kwargs):
    client = openai.AsyncOpenAI(
        api_key="fake-test-key",
        base_url="https://api.deepseek.com",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return DeepSeekProvider(client=client, **kwargs), client


async def test_payload_routing_thinking_and_usage():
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
    fixture = await MockProvider().generate(
        ModelRequest("C4", "challenge", "system", json.dumps(payload), ChallengeReport, 2048)
    )
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json=completion(fixture.content, "deepseek-v4-pro"))

    provider, _ = make_provider(
        handler,
        model="deepseek-flash",
        role_models={"C4": "deepseek-v4-pro"},
        role_effort={"C4": "high"},
    )
    response = await provider.generate(
        ModelRequest("C4", "challenge", "system", json.dumps(payload), ChallengeReport, 2048)
    )
    body = sent[0]
    assert body["model"] == "deepseek-v4-pro"
    assert body["response_format"] == {"type": "json_object"}
    assert body["max_tokens"] == 2048
    assert body["thinking"] == {"type": "enabled"}
    assert body["reasoning_effort"] == "high"
    assert "JSON Schema" in body["messages"][0]["content"]
    assert body["messages"][1]["content"] == json.dumps(payload)
    assert (response.input_tokens, response.output_tokens) == (100, 50)


async def test_default_role_disables_thinking_and_uses_default_model():
    from research_layer.sample import sample_evidence

    payload = {
        "brief": {"brief_id": "b-1"},
        "evidence": sample_evidence().model_dump(mode="json"),
        "max_hypotheses": 2,
    }
    fixture = await MockProvider().generate(
        ModelRequest("C3", "hypotheses", "system", json.dumps(payload), HypothesisBatch, 2048)
    )
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json=completion(fixture.content))

    provider, _ = make_provider(handler, model="deepseek-flash")
    await provider.generate(
        ModelRequest("C3", "hypotheses", "system", json.dumps(payload), HypothesisBatch, 2048)
    )
    body = sent[0]
    assert body["model"] == "deepseek-flash"
    assert body["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body


@pytest.mark.parametrize(
    "content,finish,expected",
    [
        ("   ", "stop", InvalidResponse),
        ("{}", "length", ProviderError),
    ],
)
async def test_degenerate_completion_is_rejected(content, finish, expected):
    def handler(req):
        return httpx.Response(200, json=completion(content, finish=finish))

    provider, _ = make_provider(handler)
    with pytest.raises(expected):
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


async def test_environment_configuration_routes_reasoning_roles(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    provider = deepseek_from_env()
    try:
        assert provider.model_for("C3") == "deepseek-flash"
        assert provider.model_for("C4") == "deepseek-v4-pro"
        assert provider.model_for("C1") == "deepseek-v4-pro"
        assert provider.role_effort == {"C1": "high", "C4": "high"}
    finally:
        await provider.aclose()


async def test_full_debate_through_deepseek_transport(runtime_factory):
    from research_layer.orchestrator import ResearchOrchestrator
    from research_layer.sample import sample_evidence, sample_request

    seen_models = []

    async def handler(req):
        payload = json.loads(req.content)
        system = payload["messages"][0]["content"]
        operation, role, _, response_type = next(
            route for marker, route in ROUTES.items() if marker in system
        )
        seen_models.append((role, payload["model"]))
        raw = await MockProvider("revise_once").generate(
            ModelRequest(
                role,
                operation,
                system,
                payload["messages"][1]["content"],
                response_type,
                payload["max_tokens"],
            )
        )
        return httpx.Response(200, json=completion(raw.content, payload["model"]))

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
    assert result.model == "deepseek-flash"
    assert ("C4", "deepseek-v4-pro") in seen_models
    assert ("C3", "deepseek-flash") in seen_models
