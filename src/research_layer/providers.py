"""Model adapters. A is provider-agnostic; these are the concrete transports used for live runs.

Both adapters use the Responses API with schema-enforced JSON output. DeepSeek also supports
`reasoning.effort`, so the challenger and chair can think while extraction roles run without
thinking. A schema-invalid or incomplete response is a failure, never a partial object.
"""

from __future__ import annotations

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
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"  # serves DeepSeek-V4.1-Flash-1017

# DeepSeek's strict JSON schema accepts only these `format` values (no "date"/"date-time") and
# requires every object property to be listed in `required`. Normalise Pydantic's schema before
# sending it; the local Pydantic model still performs the authoritative validation.
_ALLOWED_FORMATS = {"email", "hostname", "ipv4", "ipv6", "uuid"}


def _normalize_schema(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {
            key: _normalize_schema(item)
            for key, item in value.items()
            if not (key == "format" and item not in _ALLOWED_FORMATS)
        }
        properties = cleaned.get("properties")
        if isinstance(properties, dict):
            cleaned["required"] = list(properties)
            cleaned["additionalProperties"] = False
        return cleaned
    if isinstance(value, list):
        return [_normalize_schema(item) for item in value]
    return value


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
            model=getattr(response, "model", None),
        )

    async def aclose(self) -> None:
        await self.client.close()


class DeepSeekProvider:
    """Responses API adapter with per-role model and thinking-effort routing."""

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
            from .local_config import load_local_env

            load_local_env()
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

    @property
    def model_summary(self) -> str:
        return " + ".join(sorted({self.model, *self.role_models.values()}))

    async def generate(self, request: ModelRequest) -> ModelResponse:
        from openai import APIConnectionError, APIStatusError

        effort = self.role_effort.get(request.role, "none")
        schema = {
            "type": "json_schema",
            "name": request.response_type.__name__,
            "schema": _normalize_schema(request.response_type.model_json_schema()),
            "strict": True,
        }
        try:
            response = await self.client.responses.create(
                model=self.model_for(request.role),
                input=[
                    {"role": "system", "content": request.system},
                    {"role": "user", "content": request.payload_json},
                ],
                text={"format": schema},
                max_output_tokens=request.max_output_tokens,
                reasoning={"effort": effort},
                store=False,
            )
        except APIConnectionError as exc:
            raise TransientProviderError("model connection failed") from exc
        except APIStatusError as exc:
            if exc.status_code in (408, 409, 429) or exc.status_code >= 500:
                raise TransientProviderError(f"transient HTTP {exc.status_code}") from exc
            raise ProviderError(f"model request failed with HTTP {exc.status_code}") from exc
        if response.status != "completed":
            raise ProviderError(
                f"model returned an incomplete response ({response.status}); "
                "raise max_output_tokens or shorten the task"
            )
        if response.usage is None:
            raise ProviderError("provider omitted usage; cannot account for run budget")
        try:
            parsed = request.response_type.model_validate_json(response.output_text)
        except ValidationError as exc:
            raise InvalidResponse("model structured output failed validation") from exc
        return ModelResponse(
            content=parsed.model_dump_json(),
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            request_id=response.id,
            model=getattr(response, "model", None),
        )

    async def aclose(self) -> None:
        await self.client.close()


def deepseek_from_env() -> DeepSeekProvider:
    """All discussion roles run DeepSeek-V4.1-Flash-1017 unless a role model is opted in."""
    from .local_config import load_local_env

    load_local_env()
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise ProviderError("export DEEPSEEK_API_KEY before using the DeepSeek provider")
    model = os.environ.get("DEEPSEEK_MODEL", DEFAULT_DEEPSEEK_MODEL)
    reasoning = os.environ.get("DEEPSEEK_REASONING_MODEL", "").strip()
    base_url = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_DEEPSEEK_BASE_URL)
    return DeepSeekProvider(
        model,
        api_key=key,
        base_url=base_url,
        role_models={"C1": reasoning, "C4": reasoning} if reasoning else {},
        role_effort={"C1": "high", "C4": "high"},
    )
