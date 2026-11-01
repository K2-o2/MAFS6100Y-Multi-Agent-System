"""Optional OpenAI Responses adapter; inject any ModelProvider for other vendors."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .runtime import (
    InvalidResponse,
    ModelRequest,
    ModelResponse,
    ProviderError,
    TransientProviderError,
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
