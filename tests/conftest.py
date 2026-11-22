"""Expose repository-local development packages when pytest runs as a uv console script."""

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from research_layer.mock import MockProvider
from research_layer.runtime import AgentRuntime, AuditLog, RunLimits

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated_history_index(tmp_path, monkeypatch):
    monkeypatch.setenv("MAFS_HISTORY_INDEX", str(tmp_path / "history/index.sqlite3"))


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
