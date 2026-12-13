"""Five roles with explicit structured inputs; role prompts are versioned package resources."""

from importlib.resources import files
from typing import Any, TypeVar

from pydantic import BaseModel

from . import __version__
from .runtime import AgentRuntime

T = TypeVar("T", bound=BaseModel)
OPERATIONS = {
    "discovery_scope": "C1",
    "discovery_seed": "C3",
    "discovery_knowledge": "C2",
    "discovery_propose": "C3",
    "discovery_challenge": "C4",
    "discovery_defense": "C3",
    "discovery_design": "C5",
    "discovery_review": "C1",
    "chair_brief": "C1",
    "evidence": "C2",
    "hypotheses": "C3",
    "defense": "C3",
    "challenge": "C4",
    "chair_decision": "C1",
    "design": "C5",
    "execution_review": "C1",
}


def prompt_for(operation: str) -> str:
    root = files("research_layer").joinpath("prompts")
    common_name = "discovery_common.md" if operation.startswith("discovery_") else "common.md"
    common = root.joinpath(common_name).read_text(encoding="utf-8")
    role = root.joinpath(f"{operation}.md").read_text(encoding="utf-8")
    return f"Prompt version {__version__}\n{common}\n{role}"


class ResearchAgents:
    def __init__(self, runtime: AgentRuntime):
        self.runtime = runtime

    async def invoke(self, operation: str, payload: dict[str, Any], schema: type[T]) -> T:
        return await self.runtime.call(
            OPERATIONS[operation], operation, prompt_for(operation), payload, schema
        )
