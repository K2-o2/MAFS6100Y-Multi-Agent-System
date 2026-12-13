"""HKUST-only gateway transport. Credentials never use the DeepSeek/OpenAI configuration."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, ValidationError

from . import local_config
from .contracts import Contract
from .providers import _normalize_schema
from .runtime import (
    InvalidResponse,
    ModelRequest,
    ModelResponse,
    ProviderError,
    ProviderUsage,
    TransientProviderError,
    TruncatedResponse,
)

HKUST_BASE_URL = "https://hkust.azure-api.net/hkust-genai/v1"
DEFAULT_HKUST_MODEL = "deepseek/deepseek-v4-flash-0731"
GLM_FLASH_MODEL = "z-ai/glm-5.3-flash"
ModelName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")]


def selected_model(model: str | None = None) -> str:
    return TypeAdapter(ModelName).validate_python(
        model if model is not None else os.environ.get("HKUST_MODEL", DEFAULT_HKUST_MODEL)
    )


def configuration() -> dict:
    return {
        "provider": "hkust",
        "configured": local_config.has_local_key(provider="hkust"),
        "base_url": HKUST_BASE_URL,
        "default_model": selected_model(),
    }


def _http_error(exc):
    code = exc.status_code
    if code in (408, 409, 429) or code >= 500:
        return TransientProviderError(f"HKUST gateway temporary HTTP {code}; retry within budget.")
    descriptions = {
        401: "School API key was rejected; check the HKUST key and subscription.",
        403: "School API access was denied; check the subscription's permissions.",
        402: "School API credit is unavailable; check your remaining balance.",
        400: "School API rejected the model or output format; run the connection check.",
        404: "School API model or endpoint was not found; refresh the model list.",
    }
    return ProviderError(f"HKUST HTTP {code}. " + descriptions.get(code, "Gateway request failed."))


class HKUSTProvider:
    name = "hkust"

    def __init__(
        self,
        model: str | None = None,
        *,
        client: Any = None,
        http_client: Any = None,
        json_mode: Literal["object", "schema"] = "object",
        reasoning_effort: Literal["none", "low", "medium", "high"] | None = None,
        operation_json_modes: dict[str, Literal["object", "schema"]] | None = None,
        timeout_seconds: float = 180,
    ):
        if json_mode not in {"object", "schema"}:
            raise ValueError("HKUST_JSON_MODE must be object or schema")
        if reasoning_effort not in {None, "none", "low", "medium", "high"}:
            raise ValueError("HKUST_REASONING_EFFORT must be none, low, medium or high")
        if any(mode not in {"object", "schema"} for mode in (operation_json_modes or {}).values()):
            raise ValueError("invalid operation JSON mode")
        if type(timeout_seconds) not in (int, float) or not 1 <= timeout_seconds <= 300:
            raise ValueError("HKUST timeout must be between 1 and 300 seconds")
        self.model = selected_model(model)
        self.json_mode = json_mode
        self.reasoning_effort = reasoning_effort
        self.operation_json_modes = dict(operation_json_modes or {})
        self.audit_settings = {"json_mode": json_mode, "reasoning_effort": reasoning_effort}
        if self.operation_json_modes:
            self.audit_settings["operation_json_modes"] = dict(self.operation_json_modes)
        if timeout_seconds != 180:
            self.audit_settings["http_timeout_seconds"] = timeout_seconds
        if client is None:
            local_config.load_local_env(provider="hkust")
            key = os.environ.get("HKUST_API_KEY")
            if not key:
                raise ProviderError("Configure the school key with config set-key --provider hkust")
            try:
                import httpx
                from openai import AsyncOpenAI
            except ImportError as exc:
                raise ProviderError("Install the openai extra before using HKUST") from exc
            # Fixed destination, no redirects, no SDK retries. The actual key is only in api-key.
            client = AsyncOpenAI(
                api_key="hkust-gateway",
                base_url=HKUST_BASE_URL,
                default_headers={"api-key": key},
                max_retries=0,
                timeout=timeout_seconds,
                http_client=http_client
                or httpx.AsyncClient(follow_redirects=False, timeout=timeout_seconds),
            )
        self.client = client

    async def models(self) -> tuple[str, ...]:
        from openai import APIConnectionError, APIStatusError

        try:
            page = await self.client.models.list()
        except APIConnectionError as exc:
            raise TransientProviderError("Cannot connect to the HKUST gateway") from exc
        except APIStatusError as exc:
            raise _http_error(exc) from exc
        try:
            models = tuple(
                sorted({TypeAdapter(ModelName).validate_python(item.id) for item in page.data})
            )
        except (ValidationError, AttributeError, TypeError) as exc:
            raise ProviderError("School model list has an unexpected format") from exc
        if not models:
            raise ProviderError("School account returned no available models")
        return models

    async def prepare(self):
        if self.model not in await self.models():
            raise ProviderError(
                "Selected HKUST model is unavailable; refresh the school's model list"
            )

    async def generate(self, request: ModelRequest) -> ModelResponse:
        from openai import APIConnectionError, APIStatusError

        schema = request.response_type.model_json_schema()
        mode = self.operation_json_modes.get(request.operation, self.json_mode)
        if mode == "schema":
            response_format = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.response_type.__name__,
                    "schema": _normalize_schema(schema),
                    "strict": True,
                },
            }
        else:
            response_format = {"type": "json_object"}
        instructions = (
            request.system
            + "\nReturn exactly one JSON object for contract "
            + request.response_type.__name__
            + ". Match this JSON schema; no markdown or tool calls:\n"
            + json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
        )
        try:
            options = (
                {"extra_body": {"reasoning": {"effort": self.reasoning_effort}}}
                if self.reasoning_effort is not None
                else {}
            )
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": request.payload_json},
                ],
                response_format=response_format,
                max_tokens=request.max_output_tokens,
                stream=False,
                **options,
            )
        except APIConnectionError as exc:
            raise TransientProviderError("HKUST model connection failed") from exc
        except APIStatusError as exc:
            raise _http_error(exc) from exc
        usage = response.usage
        observed = None
        if usage is not None and all(
            type(value) is int and value >= 0
            for value in (usage.prompt_tokens, usage.completion_tokens)
        ):
            observed = ProviderUsage(
                usage.prompt_tokens, usage.completion_tokens, response.id, response.model
            )
        if len(response.choices) != 1 or response.choices[0].finish_reason != "stop":
            reason = response.choices[0].finish_reason if len(response.choices) == 1 else "choices"
            allowed = {"length", "content_filter", "tool_calls", "function_call", "choices"}
            reason = reason if reason in allowed else "unknown"
            error = TruncatedResponse if reason == "length" else ProviderError
            raise error(
                f"HKUST response was incomplete or refused (finish_reason={reason}); "
                "check the model output limit and reasoning settings.",
                usage=observed,
            )
        message = response.choices[0].message
        if getattr(message, "refusal", None) or getattr(message, "tool_calls", None):
            raise ProviderError(
                "HKUST response was refused or contained unexpected tool calls", usage=observed
            )
        if observed is None:
            raise ProviderError(
                "HKUST omitted valid token usage; cannot account for research budget"
            )
        try:
            parsed = request.response_type.model_validate_json(message.content)
        except (ValidationError, TypeError) as exc:
            codes = (
                sorted({item["type"] for item in exc.errors()})
                if isinstance(exc, ValidationError)
                else ["invalid_content_type"]
            )
            raise InvalidResponse(
                "HKUST structured output failed local contract validation: " + ", ".join(codes),
                usage=observed,
            ) from exc
        return ModelResponse(
            parsed.model_dump_json(),
            observed.input_tokens,
            observed.output_tokens,
            request_id=response.id,
            model=response.model,
        )

    async def aclose(self):
        await self.client.close()


def hkust_from_env(
    model: str | None = None,
    *,
    operation_json_modes: dict[str, Literal["object", "schema"]] | None = None,
    timeout_seconds: float = 180,
) -> HKUSTProvider:
    model = selected_model(model)
    # Low effort was verified for these HKUST model IDs; GLM Flash requires reasoning.
    effort = os.environ.get(
        "HKUST_REASONING_EFFORT",
        "low" if model in {DEFAULT_HKUST_MODEL, GLM_FLASH_MODEL} else None,
    )
    if effort is not None and effort not in {"none", "low", "medium", "high"}:
        raise ValueError("HKUST_REASONING_EFFORT must be none, low, medium or high")
    return HKUSTProvider(
        model,
        json_mode=os.environ.get("HKUST_JSON_MODE", "object"),
        reasoning_effort=effort,
        operation_json_modes=operation_json_modes,
        timeout_seconds=timeout_seconds,
    )


class ConnectionAnswer(Contract):
    answer: Literal["ok"]


class ConnectionCheck(Contract):
    model: ModelName | None = None
    probe: bool = False
    timeout_seconds: float = Field(default=90, ge=1, le=180)


async def check_connection(
    model: str | None = None,
    *,
    probe=False,
    timeout_seconds=90,
    progress: Callable[[str], None] | None = None,
) -> dict:
    timeout_seconds = ConnectionCheck(timeout_seconds=timeout_seconds).timeout_seconds
    provider = hkust_from_env(model)
    started = time.monotonic()
    stage = "loading the school model list"

    def announce(message):
        if progress is not None:
            progress(message)

    async def heartbeat():
        while True:
            await asyncio.sleep(10)
            announce(f"Still waiting: {stage}; elapsed {time.monotonic() - started:.0f} s.")

    monitor = asyncio.create_task(heartbeat()) if progress is not None else None
    try:
        announce(
            f"[1/{2 if probe else 1}] Loading the school model list; "
            f"total timeout {timeout_seconds:g} s."
        )
        async with asyncio.timeout(timeout_seconds):
            models = await provider.models()
            announce(
                f"School API responded: {len(models)} models in {time.monotonic() - started:.1f} s."
            )
            result = {
                "provider": "hkust",
                "base_url": HKUST_BASE_URL,
                "models": models,
                "selected_model": provider.model,
                "model_available": provider.model in models,
                "probe": None,
            }
            if probe:
                if provider.model not in models:
                    raise ProviderError(
                        "Selected HKUST model is unavailable; choose an ID from models"
                    )
                stage = "waiting for the structured model response"
                announce(
                    f"[2/2] Testing {provider.model}; waiting for a complete response. "
                    "This uses school credit."
                )
                response = await provider.generate(
                    ModelRequest(
                        "connection-check",
                        "connection_check",
                        "This is an API connection check.",
                        '{"instruction":"Return JSON with answer equal to ok."}',
                        ConnectionAnswer,
                        2048,
                    )
                )
                result["probe"] = {
                    "status": "passed",
                    "model": response.model,
                    "input_tokens": response.input_tokens,
                    "output_tokens": response.output_tokens,
                    "request_id": response.request_id,
                }
                announce(f"Structured response passed in {time.monotonic() - started:.1f} s.")
        return result
    except TimeoutError as exc:
        raise TransientProviderError(
            f"HKUST connection check exceeded {timeout_seconds:g} s while {stage}. "
            "Run hkust models --timeout 20 to check model access separately. "
            "The model may be delayed or queued; this check will not retry automatically."
        ) from exc
    finally:
        if monitor is not None:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        await provider.aclose()
