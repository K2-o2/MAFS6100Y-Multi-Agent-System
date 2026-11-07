"""Model adapters. A is provider-agnostic; these are the concrete transports used for live runs.

DeepSeek exposes an OpenAI-compatible Chat Completions endpoint. Its JSON mode guarantees valid
JSON but does not enforce a schema, so the schema is sent in the system prompt and the runtime's
bounded retry repairs an invalid object. Thinking mode is explicit per role: the challenger and
chair reason, the extraction roles run without it.
"""

from __future__ import annotations

import json
import os
from typing import Any

from pydantic import ValidationError

from .runtime import (
    InvalidResponse,
    ModelRequest,
    ModelResponse,
    ProviderError,
    TransientProviderError,
)

DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"
DEFAULT_DEEPSEEK_REASONING_MODEL = "deepseek-v4-pro"


def _schema_instruction(request: ModelRequest) -> str:
    schema = json.dumps(request.response_type.model_json_schema(), ensure_ascii=False)
    return (
        f"{request.system}\n\n"
        "Return exactly one JSON object and nothing else: no markdown fences, no commentary, "
        "no trailing text. The object must validate against this JSON Schema:\n"
        f"{schema}"
    )


class OpenAIProvider:
    name = "openai-responses"

    def __init__(self, model: str, *, client: Any = None):
        if not model.strip():
            raise ValueError("an explicit OPENAI_MODEL is required")
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise ProviderError("install the openai extra: uv sync --extra openai") from exc
        self.model = model
        # Runtime owns retries/timeouts and their budgets; avoid SDK retries multiplying calls.
        self.client = client if client is not None else AsyncOpenAI(max_retries=0)

    async def generate(self, request: ModelRequest) -> ModelResponse:
        from openai import APIConnectionError, APIStatusError

        try:
            response = await self.client.responses.parse(
                model=self.model,
                input=[
                    {"role": "system", "content": request.system},
                    {"role": "user", "content": request.payload_json},
                ],
                text_format=request.response_type,
                max_output_tokens=request.max_output_tokens,
                store=False,
            )
        except APIConnectionError as exc:
            raise TransientProviderError("model connection failed") from exc
        except APIStatusError as exc:
            if exc.status_code in (408, 409, 429) or exc.status_code >= 500:
                raise TransientProviderError(f"transient HTTP {exc.status_code}") from exc
            raise ProviderError(f"model request failed with HTTP {exc.status_code}") from exc
        except ValidationError as exc:
            raise InvalidResponse("model structured output failed validation") from exc
        if response.status != "completed" or response.output_parsed is None:
            raise ProviderError("model refused or returned an incomplete response")
        if response.usage is None:
            raise ProviderError("provider omitted usage; cannot account for run budget")
        return ModelResponse(
            content=response.output_parsed.model_dump_json(),
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            request_id=response.id,
        )

    async def aclose(self) -> None:
        await self.client.close()


class DeepSeekProvider:
    """Chat Completions adapter with per-role model and thinking-mode routing."""

    name = "deepseek"

    def __init__(
        self,
        model: str = DEFAULT_DEEPSEEK_MODEL,
        *,
        api_key: str | None = None,
        base_url: str = DEFAULT_DEEPSEEK_BASE_URL,
        role_models: dict[str, str] | None = None,
        role_effort: dict[str, str] | None = None,
        client: Any = None,
    ):
        if client is None:
            try:
                from openai import AsyncOpenAI
            except ImportError as exc:
                raise ProviderError("install the openai extra: uv sync --extra openai") from exc
            key = api_key or os.environ.get("DEEPSEEK_API_KEY")
            if not key:
                raise ProviderError("export DEEPSEEK_API_KEY before using the DeepSeek provider")
            client = AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0)
        self.model = model
        self.client = client
        self.role_models = dict(role_models or {})
        self.role_effort = dict(role_effort or {})

    def model_for(self, role: str) -> str:
        return self.role_models.get(role, self.model)

    async def generate(self, request: ModelRequest) -> ModelResponse:
        from openai import APIConnectionError, APIStatusError

        effort = self.role_effort.get(request.role)
        extra_body: dict[str, Any] = {"thinking": {"type": "enabled" if effort else "disabled"}}
        parameters: dict[str, Any] = {
            "model": self.model_for(request.role),
            "messages": [
                {"role": "system", "content": _schema_instruction(request)},
                {"role": "user", "content": request.payload_json},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": request.max_output_tokens,
            "extra_body": extra_body,
        }
        if effort:
            parameters["reasoning_effort"] = effort
        try:
            response = await self.client.chat.completions.create(**parameters)
        except APIConnectionError as exc:
            raise TransientProviderError("model connection failed") from exc
        except APIStatusError as exc:
            if exc.status_code in (408, 409, 429) or exc.status_code >= 500:
                raise TransientProviderError(f"transient HTTP {exc.status_code}") from exc
            raise ProviderError(f"model request failed with HTTP {exc.status_code}") from exc
        except ValidationError as exc:
            raise InvalidResponse("model structured output failed validation") from exc
        if not response.choices:
            raise ProviderError("model returned no completion choice")
        choice = response.choices[0]
        content = choice.message.content
        # DeepSeek documents that unparseable JSON mode output can arrive as blank content.
        if content is None or not content.strip():
            raise InvalidResponse("model returned empty JSON content")
        if choice.finish_reason == "length":
            raise ProviderError("model output was truncated; raise max_output_tokens")
        if response.usage is None:
            raise ProviderError("provider omitted usage; cannot account for run budget")
        return ModelResponse(
            content=content,
            input_tokens=response.usage.prompt_tokens,
            output_tokens=response.usage.completion_tokens,
            request_id=response.id,
        )

    async def aclose(self) -> None:
        await self.client.close()


def deepseek_from_env() -> DeepSeekProvider:
    """Build the lab configuration: cheap model by default, reasoning model for C4/C1."""
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise ProviderError("export DEEPSEEK_API_KEY before using the DeepSeek provider")
    model = os.environ.get("DEEPSEEK_MODEL", DEFAULT_DEEPSEEK_MODEL)
    reasoning = os.environ.get("DEEPSEEK_REASONING_MODEL", DEFAULT_DEEPSEEK_REASONING_MODEL)
    base_url = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_DEEPSEEK_BASE_URL)
    return DeepSeekProvider(
        model,
        api_key=key,
        base_url=base_url,
        role_models={"C1": reasoning, "C4": reasoning},
        role_effort={"C1": "high", "C4": "high"},
    )
