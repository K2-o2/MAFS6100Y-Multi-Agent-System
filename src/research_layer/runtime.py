"""Bounded async model calls with isolated messages, token reservations and JSONL auditing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, Field, ValidationError

from .contracts import Contract

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class ProviderUsage:
    input_tokens: int
    output_tokens: int
    request_id: str | None = None
    model: str | None = None


class ResearchError(Exception):
    """Expected, auditable failure of a research run."""

    def __init__(self, *args, usage: ProviderUsage | None = None):
        super().__init__(*args)
        self.usage = usage


class BudgetExceeded(ResearchError):
    pass


class InvalidResponse(ResearchError):
    pass


class TransientProviderError(ResearchError):
    pass


class ProviderError(ResearchError):
    pass


class TruncatedResponse(ProviderError):
    """The provider spent the text budget before completing the structured response."""


def error_diagnostics(error: BaseException) -> list[dict[str, Any]]:
    """Bounded diagnostics without inputs, provider bodies or arbitrary exception text."""
    if isinstance(error, BaseExceptionGroup):
        return [item for child in error.exceptions for item in error_diagnostics(child)][:8]
    details: dict[str, Any] = {"error_type": type(error).__name__}
    if isinstance(error, ResearchError):
        details["detail"] = str(error)[:512]
    if isinstance(error, ValidationError):
        details["validation_codes"] = sorted({item["type"] for item in error.errors()})[:16]
    result = [details]
    if error.__cause__ is not None and isinstance(
        error.__cause__, (ResearchError, ValidationError)
    ):
        result.extend(error_diagnostics(error.__cause__))
    return result[:8]


class RunLimits(Contract):
    max_rounds: int = Field(default=2, ge=1, le=5)
    max_hypotheses: int = Field(default=3, ge=1, le=8)
    max_calls: int = Field(default=40, ge=1, le=500)
    max_total_tokens: int = Field(default=250000, ge=1)
    max_output_tokens: int = Field(default=4096, ge=256, le=32000)
    max_input_bytes: int = Field(default=120000, ge=1024)
    max_concurrency: int = Field(default=3, ge=1, le=16)
    call_timeout_seconds: float = Field(default=90, gt=0, le=600)
    run_timeout_seconds: float = Field(default=900, gt=0, le=7200)
    max_retries: int = Field(default=1, ge=0, le=3)
    retry_backoff_seconds: float = Field(default=0.5, ge=0, le=30)
    # Debate bounds: per-challenger issue budget and a cumulative ledger ceiling per candidate.
    max_issues_per_candidate: int = Field(default=6, ge=1, le=12)
    max_total_issues: int = Field(default=16, ge=1, le=32)


@dataclass(frozen=True)
class ModelRequest:
    role: str
    operation: str
    system: str
    payload_json: str
    response_type: type[BaseModel]
    max_output_tokens: int


@dataclass(frozen=True)
class ModelResponse:
    content: str
    input_tokens: int
    output_tokens: int
    request_id: str | None = None
    model: str | None = None


class ModelProvider(Protocol):
    name: str

    async def generate(self, request: ModelRequest) -> ModelResponse: ...


class AuditLog:
    """One log per run. Save hashes and usage, never credentials, raw prompts or raw CSV rows."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents accidental overwrite or mixing two runs.
        self.directory = path.parent
        (self.directory / "calls").mkdir()
        self._file = path.open("x", encoding="utf-8", buffering=1)
        self.sequence = 0

    def emit(self, event: str, **fields: Any) -> None:
        self.sequence += 1
        record = {
            "sequence": self.sequence,
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "event": event,
            **fields,
        }
        self._file.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")

    def close(self) -> None:
        self._file.close()


class AgentRuntime:
    """Create one runtime per run; never share a conversation or unbounded message history."""

    def __init__(self, provider: ModelProvider, limits: RunLimits, audit: AuditLog):
        self.provider = provider
        self.limits = limits
        self.audit = audit
        self.calls = 0
        self.charged_tokens = 0
        self.observed_tokens = 0
        self._reserved_tokens = 0
        self._budget_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(limits.max_concurrency)

    async def call(
        self, role: str, operation: str, system: str, payload: dict[str, Any], schema: type[T]
    ) -> T:
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
        schema_json = json.dumps(schema.model_json_schema(), sort_keys=True)
        size = len((serialized + system + schema_json).encode("utf-8"))
        if size > self.limits.max_input_bytes:
            raise BudgetExceeded("request exceeds max_input_bytes; reduce evidence or candidates")
        # UTF-8 bytes + schema overhead is a deliberately conservative input token estimate.
        reservation = size + 4096 + self.limits.max_output_tokens
        request = ModelRequest(
            role, operation, system, serialized, schema, self.limits.max_output_tokens
        )
        digest = hashlib.sha256((system + serialized + schema_json).encode()).hexdigest()
        for attempt in range(self.limits.max_retries + 1):
            async with self._semaphore:
                async with self._budget_lock:
                    if self.calls >= self.limits.max_calls:
                        raise BudgetExceeded("model call budget exhausted")
                    if (
                        self.charged_tokens + self._reserved_tokens + reservation
                        > self.limits.max_total_tokens
                    ):
                        raise BudgetExceeded("token reservation exceeds remaining run budget")
                    self.calls += 1
                    call_id = self.calls
                    self._reserved_tokens += reservation
                self.audit.emit(
                    "call_started",
                    call_id=call_id,
                    role=role,
                    operation=operation,
                    attempt=attempt + 1,
                    prompt_sha256=digest,
                    reservation_tokens=reservation,
                    provider=self.provider.name,
                    model=self._model_for(role),
                    provider_settings=getattr(self.provider, "audit_settings", None),
                )
                call_dir = self.audit.directory / "calls"
                (call_dir / f"{call_id:04d}-input.json").write_text(
                    json.dumps(
                        {
                            "role": role,
                            "operation": operation,
                            "system": system,
                            "payload": payload,
                            "response_schema": schema.model_json_schema(),
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                start = time.monotonic()
                response: ModelResponse | None = None
                rejected_usage: ProviderUsage | None = None
                observed_usage: int | None = None
                retryable = False
                error: BaseException | None = None
                try:
                    async with asyncio.timeout(self.limits.call_timeout_seconds):
                        response = await self.provider.generate(request)
                    if (
                        type(response.input_tokens) is not int
                        or type(response.output_tokens) is not int
                        or response.input_tokens < 0
                        or response.output_tokens < 0
                    ):
                        raise ProviderError("provider returned invalid token accounting")
                    observed_usage = response.input_tokens + response.output_tokens
                    (call_dir / f"{call_id:04d}-response.json").write_text(
                        json.dumps(
                            {
                                "content": response.content,
                                "input_tokens": response.input_tokens,
                                "output_tokens": response.output_tokens,
                                "request_id": response.request_id,
                                "model": response.model,
                            },
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )
                    if response.output_tokens > self.limits.max_output_tokens:
                        raise ProviderError("provider exceeded max_output_tokens")
                    parsed = schema.model_validate_json(response.content)
                    (call_dir / f"{call_id:04d}-output.json").write_text(
                        parsed.model_dump_json(indent=2) + "\n", encoding="utf-8"
                    )
                except (ValidationError, InvalidResponse) as exc:
                    if isinstance(exc, InvalidResponse):
                        rejected_usage = exc.usage
                    error = InvalidResponse(f"invalid structured output for {operation}")
                    error.__cause__ = exc
                    retryable = True
                except (TimeoutError, TransientProviderError) as exc:
                    error = exc
                    retryable = True
                except BaseException as exc:
                    if isinstance(exc, ResearchError):
                        rejected_usage = exc.usage
                    error = exc
                finally:
                    if observed_usage is None and rejected_usage is not None:
                        observed_usage = rejected_usage.input_tokens + rejected_usage.output_tokens
                    accounting = response or rejected_usage
                    observed = observed_usage if observed_usage is not None else 0
                    # On timeout/transport/parsing failure with unknown usage, retain full reserve.
                    charged = observed if observed_usage is not None else reservation
                    async with self._budget_lock:
                        self._reserved_tokens -= reservation
                        self.charged_tokens += charged
                        self.observed_tokens += observed
                    self.audit.emit(
                        "call_finished",
                        call_id=call_id,
                        role=role,
                        operation=operation,
                        status="failed" if error else "succeeded",
                        error_type=type(error).__name__ if error else None,
                        error_diagnostics=error_diagnostics(error) if error else None,
                        elapsed_seconds=round(time.monotonic() - start, 6),
                        charged_tokens=charged,
                        observed_tokens=observed,
                        request_id=accounting.request_id if accounting else None,
                        model=accounting.model if accounting else self._model_for(role),
                        **(
                            {
                                "input_tokens": rejected_usage.input_tokens,
                                "output_tokens": rejected_usage.output_tokens,
                            }
                            if rejected_usage is not None
                            else {}
                        ),
                    )
                if self.charged_tokens > self.limits.max_total_tokens:
                    raise BudgetExceeded("reported usage exceeded reserved budget")
                if error is None:
                    return parsed
                if not retryable or attempt == self.limits.max_retries:
                    raise error
            # Release the semaphore before backing off so unrelated agents can progress.
            await asyncio.sleep(self.limits.retry_backoff_seconds * (2**attempt))
        raise AssertionError("unreachable")

    def _model_for(self, role: str) -> str | None:
        selector = getattr(self.provider, "model_for", None)
        if callable(selector):
            return selector(role)
        return getattr(self.provider, "model", None)
