"""Expose repository-local development packages when pytest runs as a uv console script."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import json
from dataclasses import replace

import pytest

from research_layer.mock import MockProvider
from research_layer.runtime import AgentRuntime, AuditLog, RunLimits


class RecordingProvider:
    name = "recording-mock"

    def __init__(self, scenario="pass", mutate=None):
        self.mock = MockProvider(scenario)
        self.mutate = mutate
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        response = await self.mock.generate(request)
        if self.mutate:
            obj = json.loads(response.content)
            self.mutate(request.operation, obj)
            return replace(response, content=json.dumps(obj))
        return response


@pytest.fixture
def runtime_factory(tmp_path):
    logs = []

    def make(provider=None, **limits):
        directory = tmp_path / f"run-{len(logs)}"
        audit = AuditLog(directory / "events.jsonl")
        logs.append(audit)
        return AgentRuntime(provider or RecordingProvider(), RunLimits(**limits), audit)

    yield make
    for log in logs:
        log.close()
