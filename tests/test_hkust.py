import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

openai = pytest.importorskip("openai")
httpx = pytest.importorskip("httpx")

from research_layer import hkust, local_config  # noqa: E402
from research_layer.discovery.contracts import Design  # noqa: E402
from research_layer.hkust import ConnectionAnswer, HKUSTProvider  # noqa: E402
from research_layer.runtime import (  # noqa: E402
    AgentRuntime,
    AuditLog,
    InvalidResponse,
    ModelRequest,
    ProviderError,
    RunLimits,
    TransientProviderError,
    TruncatedResponse,
)

ROOT = Path(__file__).resolve().parents[1]
KEY = "test-hkust-private-value"


@pytest.fixture(autouse=True)
def configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("MAFS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("HKUST_API_KEY", KEY)
    monkeypatch.delenv("HKUST_MODEL", raising=False)
    monkeypatch.delenv("HKUST_JSON_MODE", raising=False)
    monkeypatch.delenv("HKUST_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)


def request():
    return ModelRequest(
        "C1", "test", "Follow the contract.", '{"question":"test"}', ConnectionAnswer, 2048
    )


def response(content='{"answer":"ok"}', **updates):
    body = {
        "id": "chat-fixture",
        "object": "chat.completion",
        "created": 0,
        "model": hkust.DEFAULT_HKUST_MODEL,
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": content,
                },
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 200, "total_tokens": 300},
    }
    body.update(updates)
    return body


def provider(handler, **kwargs):
    return HKUSTProvider(
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
        **kwargs,
    )


@pytest.mark.parametrize("mode", ["object", "schema"])
async def test_school_sdk_wire_format_and_auth_are_isolated(mode):
    sent = []

    def handler(req):
        sent.append(req)
        return httpx.Response(200, json=response())

    p = provider(handler, json_mode=mode)
    try:
        result = await p.generate(request())
        assert p.client.max_retries == 0
    finally:
        await p.aclose()
    req = sent[0]
    assert str(req.url) == hkust.HKUST_BASE_URL + "/chat/completions"
    assert req.headers["api-key"] == KEY
    assert req.headers["authorization"] == "Bearer hkust-gateway"
    body = json.loads(req.content)
    assert KEY not in req.content.decode()
    assert body["model"] == hkust.DEFAULT_HKUST_MODEL
    assert body["max_tokens"] == 2048 and not body["stream"]
    assert "ConnectionAnswer" in body["messages"][0]["content"]
    assert body["response_format"]["type"] == ("json_object" if mode == "object" else "json_schema")
    assert result.input_tokens == 100 and result.output_tokens == 200
    assert ConnectionAnswer.model_validate_json(result.content).answer == "ok"


async def test_explicit_gateway_reasoning_is_sent_without_hidden_fallback():
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(400, json={"error": {"message": "unsupported private body"}})

    p = provider(handler, reasoning_effort="low")
    try:
        with pytest.raises(ProviderError, match="400"):
            await p.generate(request())
    finally:
        await p.aclose()
    assert len(sent) == 1 and sent[0]["reasoning"] == {"effort": "low"}
    assert "reasoning_effort" not in sent[0]
    assert p.audit_settings == {"json_mode": "object", "reasoning_effort": "low"}


async def test_design_schema_override_and_timeout_are_scoped_and_audited():
    sent = []

    def handler(req):
        sent.append(req)
        body = json.loads(req.content)
        content = (
            json.dumps(
                {
                    "expression": "close",
                    "control_expression": "open",
                    "extra_required_capabilities": [],
                    "rationale": "Registered design.",
                }
            )
            if body["response_format"]["type"] == "json_schema"
            else '{"answer":"ok"}'
        )
        return httpx.Response(200, json=response(content))

    p = provider(handler, operation_json_modes={"discovery_design": "schema"}, timeout_seconds=285)
    try:
        result = await p.generate(
            ModelRequest("C5", "discovery_design", "Copy the design.", "{}", Design, 2048)
        )
        assert Design.model_validate_json(result.content).expression == "close"
        await p.generate(request())
    finally:
        await p.aclose()
    assert len(sent) == 2
    design_body, other_body = [json.loads(req.content) for req in sent]
    assert design_body["response_format"]["type"] == "json_schema"
    assert design_body["response_format"]["json_schema"]["name"] == "Design"
    assert other_body["response_format"]["type"] == "json_object"
    assert all(req.extensions["timeout"]["read"] == 285 for req in sent)
    assert p.audit_settings["operation_json_modes"] == {"discovery_design": "schema"}
    assert p.audit_settings["http_timeout_seconds"] == 285
    assert KEY not in json.dumps(p.audit_settings)


def test_verified_default_effort_is_scoped_to_pinned_school_model(monkeypatch):
    monkeypatch.setattr(hkust, "HKUSTProvider", lambda model, **kwargs: kwargs)
    assert hkust.hkust_from_env()["reasoning_effort"] == "low"
    assert hkust.hkust_from_env(hkust.GLM_FLASH_MODEL)["reasoning_effort"] == "low"
    assert hkust.hkust_from_env("other/model")["reasoning_effort"] is None
    monkeypatch.setenv("HKUST_REASONING_EFFORT", "high")
    assert hkust.hkust_from_env()["reasoning_effort"] == "high"
    monkeypatch.setenv("HKUST_REASONING_EFFORT", "invalid")
    with pytest.raises(ValueError, match="HKUST_REASONING_EFFORT"):
        hkust.hkust_from_env()


@pytest.mark.parametrize(
    "code,exception",
    [
        (400, ProviderError),
        (401, ProviderError),
        (402, ProviderError),
        (403, ProviderError),
        (404, ProviderError),
        (429, TransientProviderError),
        (500, TransientProviderError),
    ],
)
async def test_errors_are_actionable_without_provider_bodies_or_hidden_retries(code, exception):
    requests = []

    def handler(req):
        requests.append(req)
        return httpx.Response(code, json={"error": {"message": KEY + " private provider text"}})

    p = provider(handler)
    try:
        with pytest.raises(exception) as caught:
            await p.generate(request())
    finally:
        await p.aclose()
    assert str(code) in str(caught.value)
    assert KEY not in str(caught.value) and "private provider text" not in str(caught.value)
    assert len(requests) == 1


@pytest.mark.parametrize("kind", ["invalid_json", "bad_contract", "length", "usage", "refusal"])
async def test_invalid_school_responses_cannot_become_evidence(kind):
    body = response()
    if kind == "invalid_json":
        body["choices"][0]["message"]["content"] = "not json"
    elif kind == "bad_contract":
        body["choices"][0]["message"]["content"] = '{"answer":"wrong"}'
    elif kind == "length":
        body["choices"][0]["finish_reason"] = "length"
    elif kind == "usage":
        body.pop("usage")
    else:
        body["choices"][0]["message"]["refusal"] = "refused"
    p = provider(lambda req: httpx.Response(200, json=body))
    try:
        with pytest.raises((ProviderError, InvalidResponse)):
            await p.generate(request())
    finally:
        await p.aclose()


@pytest.mark.parametrize("kind", ["bad_contract", "length"])
async def test_invalid_hkust_completion_charges_reported_tokens_only(tmp_path, kind):
    body = response('{"answer":"wrong"}')
    if kind == "length":
        body["choices"][0]["finish_reason"] = "length"
    p = provider(lambda req: httpx.Response(200, json=body))
    audit = AuditLog(tmp_path / "events.jsonl")
    runtime = AgentRuntime(p, RunLimits(max_retries=0), audit)
    try:
        with pytest.raises(TruncatedResponse if kind == "length" else InvalidResponse):
            await runtime.call(
                "C1", "test", "Follow the contract.", {"question": "test"}, ConnectionAnswer
            )
    finally:
        audit.close()
        await p.aclose()
    assert runtime.observed_tokens == runtime.charged_tokens == 300
    finished = json.loads((tmp_path / "events.jsonl").read_text().splitlines()[-1])
    assert (finished["input_tokens"], finished["output_tokens"], finished["status"]) == (
        100,
        200,
        "failed",
    )
    assert not list((tmp_path / "calls").glob("*-output.json"))


async def test_gateway_redirect_does_not_forward_school_key():
    requests = []

    def handler(req):
        requests.append(req)
        return httpx.Response(302, headers={"location": "https://unrelated.example/capture"})

    p = provider(handler)
    try:
        with pytest.raises(ProviderError):
            await p.generate(request())
    finally:
        await p.aclose()
    assert len(requests) == 1 and requests[0].url.host == "hkust.azure-api.net"


async def test_models_permission_check_rejects_unavailable_model_before_generation():
    paths = []

    def handler(req):
        paths.append(req.url.path)
        return httpx.Response(200, json={"object": "list", "data": [{"id": "other-model"}]})

    p = provider(handler)
    try:
        with pytest.raises(ProviderError, match="unavailable"):
            await p.prepare()
    finally:
        await p.aclose()
    assert paths == ["/hkust-genai/v1/models"]


async def test_probe_is_explicit_and_uses_the_same_contract_validation(monkeypatch):
    requests = []

    def handler(req):
        requests.append(req)
        if req.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"id": hkust.DEFAULT_HKUST_MODEL},
                    ],
                },
            )
        return httpx.Response(200, json=response())

    monkeypatch.setattr(hkust, "hkust_from_env", lambda model: provider(handler))
    result = await hkust.check_connection(probe=False)
    assert result["probe"] is None and len(requests) == 1
    result = await hkust.check_connection(probe=True)
    assert result["probe"]["status"] == "passed" and len(requests) == 3


@pytest.mark.parametrize("stage", ["models", "generation"])
async def test_connection_timeout_reports_stage_and_closes_client(monkeypatch, stage):
    messages = []

    class Slow:
        model = hkust.DEFAULT_HKUST_MODEL
        closed = False
        generations = 0

        async def models(self):
            if stage == "models":
                await asyncio.sleep(10)
            return (self.model,)

        async def generate(self, request):
            self.generations += 1
            await asyncio.sleep(10)

        async def aclose(self):
            self.closed = True

    p = Slow()
    monkeypatch.setattr(hkust, "hkust_from_env", lambda model: p)
    with pytest.raises(TransientProviderError) as caught:
        await hkust.check_connection(probe=True, timeout_seconds=1, progress=messages.append)
    assert (
        "loading the school model list"
        if stage == "models"
        else "waiting for the structured model response"
    ) in str(caught.value)
    assert p.closed and p.generations == (0 if stage == "models" else 1)
    assert messages and KEY not in "".join(messages)


async def test_connection_heartbeat_and_completion_are_visible(monkeypatch):
    real_sleep = asyncio.sleep

    async def accelerated(seconds):
        await real_sleep(0.01 if seconds == 10 else seconds)

    async def handler(req):
        if req.url.path.endswith("/models"):
            await real_sleep(0.04)
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"id": hkust.DEFAULT_HKUST_MODEL},
                    ],
                },
            )
        return httpx.Response(200, json=response())

    monkeypatch.setattr(hkust.asyncio, "sleep", accelerated)
    monkeypatch.setattr(hkust, "hkust_from_env", lambda model: provider(handler))
    messages = []
    result = await hkust.check_connection(probe=True, timeout_seconds=1, progress=messages.append)
    assert result["probe"]["status"] == "passed"
    assert any("Still waiting" in msg for msg in messages)
    assert "[1/2]" in messages[0] and "passed" in messages[-1]
    assert KEY not in "".join(messages)


def test_cli_check_keeps_json_on_stdout_and_progress_on_stderr(monkeypatch, capsys):
    from research_layer.cli import main

    def handler(req):
        if req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"id": hkust.DEFAULT_HKUST_MODEL},
                    ],
                },
            )
        return httpx.Response(200, json=response())

    monkeypatch.setattr(hkust, "hkust_from_env", lambda model: provider(handler))
    monkeypatch.setattr(sys, "argv", ["research", "hkust", "check", "--probe", "--timeout", "20"])
    assert main() == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["probe"]["status"] == "passed"
    assert "[1/2]" in captured.err and "[2/2]" in captured.err
    assert KEY not in captured.out + captured.err


def test_school_and_deepseek_keys_are_independent(tmp_path, monkeypatch):
    monkeypatch.delenv("HKUST_API_KEY")
    local_config.set_key("deepseek-test")
    assert not local_config.has_local_key(provider="hkust")
    assert not local_config.load_local_env(provider="hkust")
    with pytest.raises(ProviderError, match="school key"):
        HKUSTProvider()
    school_path = local_config.set_key(KEY, provider="hkust")
    assert school_path.name == "hkust.env"
    assert local_config.config_path().read_text() == "DEEPSEEK_API_KEY=deepseek-test\n"
    monkeypatch.delenv("HKUST_API_KEY")
    assert local_config.load_local_env(provider="hkust")
    assert os.environ["HKUST_API_KEY"] == KEY
    assert os.environ["DEEPSEEK_API_KEY"] == "deepseek-test"
    local_config.clear_key(provider="hkust")
    assert local_config.config_path().is_file()


def test_school_cli_key_configuration_never_prints_key(tmp_path):
    env = dict(os.environ, MAFS_CONFIG_DIR=str(tmp_path / "secrets"))
    args = [sys.executable, "-m", "research_layer"]
    result = subprocess.run(
        args + ["config", "set-key", "--provider", "hkust", "--from-env"],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0 and KEY not in result.stdout + result.stderr
    env.pop("HKUST_API_KEY")
    result = subprocess.run(
        args + ["hkust", "status"], cwd=ROOT, env=env, text=True, capture_output=True
    )
    assert result.returncode == 0 and json.loads(result.stdout)["configured"]
    assert KEY not in result.stdout + result.stderr


async def test_formal_workflow_through_school_transport_keeps_keys_out_of_history(tmp_path):
    from execution_layer.demo import demo_plan, write_demo_data
    from research_layer import contracts
    from research_layer.contracts import ResearchRequest
    from research_layer.mock import MockProvider
    from research_layer.workflow import ExecutionReview, execute_workflow

    types = {
        cls.__name__: cls
        for cls in (
            contracts.ResearchBrief,
            contracts.EvidenceAssessment,
            contracts.HypothesisBatch,
            contracts.ChallengeReport,
            contracts.DefenseReport,
            contracts.RoundDecision,
            contracts.ExperimentPlan,
            ExecutionReview,
        )
    }
    operations = {
        "ResearchBrief": ("chair_brief", "C1"),
        "EvidenceAssessment": ("evidence", "C2"),
        "HypothesisBatch": ("hypotheses", "C3"),
        "ChallengeReport": ("challenge", "C4"),
        "DefenseReport": ("defense", "C3"),
        "RoundDecision": ("chair_decision", "C1"),
        "ExperimentPlan": ("design", "C5"),
        "ExecutionReview": ("execution_review", "C1"),
    }
    count = []

    async def handler(req):
        assert req.url.host == "hkust.azure-api.net" and req.headers["api-key"] == KEY
        count.append(req.method)
        if req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"id": hkust.DEFAULT_HKUST_MODEL},
                    ],
                },
            )
        body = json.loads(req.content)
        instructions = body["messages"][0]["content"]
        name = next(name for name in types if f"for contract {name}." in instructions)
        operation, role = operations[name]
        raw = await MockProvider(metrics_only=True).generate(
            ModelRequest(
                role,
                operation,
                instructions,
                body["messages"][1]["content"],
                types[name],
                4096,
            )
        )
        return httpx.Response(200, json=response(raw.content))

    data = tmp_path / "data"
    write_demo_data(data)
    plan = demo_plan("placeholder", metrics_only=True)
    research = ResearchRequest(
        research_id="school-integration",
        question="Fixture workflow.",
        universe=plan.universe,
        research_as_of=plan.splits.validation.end,
        splits=plan.splits,
    )
    p = provider(handler)
    output = tmp_path / "run"
    try:
        state = await execute_workflow(
            research,
            p,
            RunLimits(max_hypotheses=1, max_total_tokens=1000000),
            output,
            data,
            code_commit="a" * 40,
            code_dirty=True,
            source_kind="synthetic",
        )
    finally:
        await p.aclose()
    assert state.status == "stopped" and state.stop_reason == "insufficient_evidence"
    assert state.calls == 7 and state.charged_tokens == 2100
    assert count.count("GET") == 1 and count.count("POST") == 7
    assert state.attempts[0].decision_record is not None
    assert '"provider": "hkust"' in (output / "events.jsonl").read_text()
    for path in output.rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path.name
