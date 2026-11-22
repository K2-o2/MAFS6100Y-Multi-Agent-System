import asyncio
import json
from dataclasses import replace

import pytest

from research_layer.contracts import ResearchBrief
from research_layer.mock import MockProvider
from research_layer.orchestrator import ResearchOrchestrator, parallel
from research_layer.runtime import (
    BudgetExceeded,
    InvalidResponse,
    ProviderError,
    TransientProviderError,
    error_diagnostics,
)
from research_layer.sample import sample_evidence, sample_request


async def brief(runtime):
    return await runtime.call(
        "C1",
        "chair_brief",
        "Return a brief",
        {
            "request": sample_request().model_dump(mode="json"),
        },
        ResearchBrief,
    )


class FaultProvider:
    name = "fault-injection"

    def __init__(self, faults):
        self.faults = list(faults)
        self.calls = 0

    async def generate(self, request):
        self.calls += 1
        response = await MockProvider().generate(request)
        fault = self.faults.pop(0) if self.faults else None
        if isinstance(fault, Exception):
            raise fault
        if fault == "invalid_json":
            return replace(response, content="not JSON")
        if fault == "missing_field":
            return replace(response, content='{"brief_id": "only-one-field"}')
        if fault == "slow":
            await asyncio.sleep(1)
        return response


@pytest.mark.parametrize("fault", ["invalid_json", "missing_field", TransientProviderError("429")])
async def test_bounded_retries(runtime_factory, fault):
    provider = FaultProvider([fault])
    runtime = runtime_factory(provider, retry_backoff_seconds=0)
    result = await brief(runtime)
    assert result.research_id == "demo-reversal"
    assert provider.calls == runtime.calls == 2
    assert runtime.charged_tokens >= runtime.observed_tokens


async def test_timeout_is_charged_and_retried(runtime_factory):
    runtime = runtime_factory(
        FaultProvider(["slow"]), call_timeout_seconds=0.01, retry_backoff_seconds=0
    )
    await brief(runtime)
    assert runtime.calls == 2
    assert runtime.charged_tokens > runtime.observed_tokens


async def test_permanent_failure_does_not_retry(runtime_factory):
    provider = FaultProvider([ProviderError("unauthorized")])
    runtime = runtime_factory(provider)
    with pytest.raises(ProviderError):
        await brief(runtime)
    assert runtime.calls == 1


async def test_invalid_output_stops_after_retry_limit(runtime_factory):
    runtime = runtime_factory(FaultProvider(["invalid_json"] * 3), retry_backoff_seconds=0)
    with pytest.raises(InvalidResponse):
        await brief(runtime)
    assert runtime.calls == 2


async def test_failed_call_archives_safe_validation_diagnostics(runtime_factory):
    runtime = runtime_factory(FaultProvider(["missing_field"]), max_retries=0)
    with pytest.raises(InvalidResponse) as caught:
        await brief(runtime)
    nested = ExceptionGroup("task failed", [caught.value, ValueError("private provider text")])
    details = json.dumps(error_diagnostics(nested))
    assert "missing" in details and "private provider text" not in details
    assert "only-one-field" not in details
    rows = [
        json.loads(line)
        for line in (runtime.audit.directory / "events.jsonl").read_text().splitlines()
    ]
    assert rows[-1]["error_diagnostics"][1]["validation_codes"] == ["missing"]


async def test_call_budget_stops_pipeline(runtime_factory):
    runtime = runtime_factory(max_calls=2)
    with pytest.raises(BudgetExceeded):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert runtime.calls == 2


async def test_token_reservation_rejects_before_dispatch(runtime_factory):
    runtime = runtime_factory(max_total_tokens=1)
    with pytest.raises(BudgetExceeded):
        await brief(runtime)
    assert runtime.calls == 0


async def test_input_size_limit(runtime_factory):
    runtime = runtime_factory(max_input_bytes=1024)
    with pytest.raises(BudgetExceeded, match="max_input_bytes"):
        await brief(runtime)
    assert runtime.calls == 0


async def test_concurrent_requests_respect_limits_and_audit(runtime_factory):
    class SlowProvider(MockProvider):
        running = 0
        peak = 0

        async def generate(self, request):
            self.running += 1
            self.peak = max(self.peak, self.running)
            try:
                await asyncio.sleep(0.005)
                return await super().generate(request)
            finally:
                self.running -= 1

    provider = SlowProvider()
    runtime = runtime_factory(provider, max_concurrency=2, max_calls=5)
    await asyncio.gather(*(brief(runtime) for _ in range(5)))
    assert provider.peak == 2 and runtime.calls == 5
    events = [
        json.loads(line)
        for line in (runtime.audit.directory / "events.jsonl").read_text().splitlines()
    ]
    assert len(events) == 10
    assert [e["sequence"] for e in events] == list(range(1, 11))
    assert all("payload" not in event and "system" not in event for event in events)
    assert len(list((runtime.audit.directory / "calls").glob("*-output.json"))) == 5


async def test_task_group_cancels_and_awaits_sibling():
    sibling_stopped = asyncio.Event()

    async def fail():
        await asyncio.sleep(0)
        raise ProviderError("failed")

    async def sibling():
        try:
            await asyncio.sleep(10)
        finally:
            sibling_stopped.set()

    with pytest.raises(ExceptionGroup):
        await parallel([fail(), sibling()])
    assert sibling_stopped.is_set()


@pytest.mark.parametrize(
    "input_tokens,output_tokens", [(-100, 1), (1, -100), (True, 1), (1, 99999)]
)
async def test_invalid_provider_accounting_cannot_refund_budget(
    runtime_factory, input_tokens, output_tokens
):
    class InvalidAccounting(MockProvider):
        async def generate(self, request):
            response = await super().generate(request)
            return replace(response, input_tokens=input_tokens, output_tokens=output_tokens)

    runtime = runtime_factory(InvalidAccounting())
    with pytest.raises(ProviderError):
        await brief(runtime)
    assert runtime.charged_tokens > 0
    assert runtime.calls == 1
