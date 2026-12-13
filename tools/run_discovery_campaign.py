"""Run/resume one bounded campaign with exact response replay and cumulative budget accounting."""

import argparse
import asyncio
import hashlib
import json
import sys
from contextlib import nullcontext
from dataclasses import replace
from math import inf
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AllowInfNan, Field, create_model, field_serializer, field_validator

from execution_layer.protocol import canonical
from research_layer import campaign_storage
from research_layer.discovery.memory import Memory
from research_layer.discovery.policy import DEFAULT_DISCOVERY_MODEL, glm_discovery_limits
from research_layer.discovery.study import run_study
from research_layer.factor_archive import export_knowledge
from research_layer.history import HistoryIndex
from research_layer.hkust import DEFAULT_HKUST_MODEL, hkust_from_env
from research_layer.runtime import (
    InvalidResponse,
    ModelResponse,
    ProviderUsage,
    RunLimits,
    TransientProviderError,
    TruncatedResponse,
)

REPLAYABLE_FAILURES = {
    "InvalidResponse": InvalidResponse,
    "TransientProviderError": TransientProviderError,
    "TruncatedResponse": TruncatedResponse,
    "TimeoutError": TimeoutError,
}


class CampaignLimits(RunLimits):
    max_calls: int | Annotated[float, AllowInfNan()] = Field(default=500, ge=1)
    max_total_tokens: int | Annotated[float, AllowInfNan()] = Field(default=250000, ge=1)
    run_timeout_seconds: float | None = Field(default=7200, gt=0, le=7200)

    @field_validator("max_calls", "max_total_tokens", mode="before")
    @classmethod
    def parse_budget_cap(cls, value):
        if value is None:
            return inf
        if isinstance(value, float) and value != inf:
            raise ValueError("a bounded campaign budget must be an integer")
        return value

    @field_serializer("max_calls", "max_total_tokens")
    def serialize_budget_cap(self, value):
        # The numeric runtime can compare against infinity. Records use standard JSON null.
        return None if value == inf else value


def replay_failure(event):
    error = REPLAYABLE_FAILURES[event["error_type"]]
    detail = (event.get("error_diagnostics") or [{}])[0].get("detail", "")
    if error is TimeoutError:
        return TimeoutError(detail)
    usage = (
        ProviderUsage(
            event["input_tokens"],
            event["output_tokens"],
            event.get("request_id"),
            event.get("model"),
        )
        if "input_tokens" in event and "output_tokens" in event
        else None
    )
    return error(detail, usage=usage)


def knowledge_reference_contract(schema, reference_ids):
    """Encode the existing citation subset rule in the provider's response schema."""
    allowed = tuple(sorted(set(reference_ids)))
    annotation = tuple[Literal[allowed], ...] if allowed else tuple[str, ...]
    field = ... if allowed else Field(max_length=0)
    return create_model(schema.__name__, __base__=schema, reference_ids=(annotation, field))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--benchmark", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--history-index", type=Path)
    parser.add_argument("--memory", type=Path, action="append", default=[])
    parser.add_argument(
        "--initial-history-file", type=Path, help="Reuse the exact initial history of another study"
    )
    parser.add_argument("--resume-source", type=Path)
    parser.add_argument("--model", default=DEFAULT_DISCOVERY_MODEL)
    parser.add_argument("--challenge-reasoning", choices=("none", "low", "medium", "high"))
    parser.add_argument("--constrain-knowledge-references", action="store_true")
    parser.add_argument(
        "--max-input-bytes", type=int, help="Override the per-request input size limit"
    )
    parser.add_argument("--max-output-tokens", type=int, help="Override the per-call output cap")
    parser.add_argument("--max-calls", type=int, help="Set the cumulative campaign call cap")
    parser.add_argument(
        "--max-total-tokens", type=int, help="Set the cumulative campaign token cap"
    )
    parser.add_argument(
        "--no-model-budget", action="store_true", help="Disable the campaign call and token caps"
    )
    parser.add_argument(
        "--no-run-timeout", action="store_true", help="Disable the campaign deadline"
    )
    parser.add_argument("--evidence-cache-source", type=Path)
    parser.add_argument(
        "--storage",
        choices=("factors", "full"),
        default="factors",
        help="Keep factor metrics, knowledge and restart records (default), or full ledgers",
    )
    args = parser.parse_args()
    if args.no_model_budget and (args.max_calls is not None or args.max_total_tokens is not None):
        parser.error("--no-model-budget cannot be combined with explicit call or token caps")
    if args.initial_history_file and (args.history_index or args.memory or args.resume_source):
        parser.error("--initial-history-file supplies the complete history for a new study")
    output = args.output
    storage = campaign_storage.FactorStorage(output) if args.storage == "factors" else None
    if args.evidence_cache_source and (
        not args.resume_source
        or args.evidence_cache_source.resolve() != args.resume_source.resolve()
    ):
        raise ValueError("deterministic evidence reuse requires the exact interrupted source study")
    if output.exists():
        raise ValueError("use a new output directory")
    logs = Path("artifacts/discovery/logs")
    logs.mkdir(parents=True, exist_ok=True)
    context = {
        "final_window_kind": "historical_review",
        "independent_final_test": False,
        "reason": "The prior study opened 2023+ data; development uses train/validation only.",
    }
    prefix, debited_calls, debited_tokens = [], 0, 0
    input_limit = args.max_input_bytes
    output_limit = args.max_output_tokens
    call_cap = inf if args.no_model_budget else args.max_calls
    token_cap = inf if args.no_model_budget else args.max_total_tokens
    no_run_timeout = args.no_run_timeout
    if args.resume_source:
        source = args.resume_source
        state = json.loads(source.joinpath("study.json").read_bytes())
        if state["status"] in {"running", "development_complete"}:
            raise ValueError(
                "resume only an interrupted/stopped campaign, never a completed search"
            )
        frozen = json.loads(source.joinpath("implementation.json").read_bytes())
        for name, expected in frozen["files"].items():
            if hashlib.sha256(Path("src", name).read_bytes()).hexdigest() != expected:
                raise ValueError("restore the campaign's frozen source before replay")
        previous = json.loads(logs.joinpath(f"{source.name}-resume.json").read_bytes())
        previous_limits = CampaignLimits.model_validate(previous["limits"])
        if call_cap is None:
            call_cap = previous_limits.max_calls + previous["prior_failed_calls"]
        if token_cap is None:
            token_cap = previous_limits.max_total_tokens + previous["prior_failed_charged_tokens"]
        if input_limit is None:
            input_limit = previous["limits"].get("max_input_bytes")
        if output_limit is None:
            output_limit = previous["limits"].get("max_output_tokens")
        no_run_timeout = no_run_timeout or previous["limits"]["run_timeout_seconds"] is None
        history_file = Path(previous["history_file"])
        if (
            hashlib.sha256(history_file.read_bytes()).hexdigest()
            != previous["initial_history_sha256"]
        ):
            raise ValueError("initial history changed")
        history = json.loads(history_file.read_bytes())
        context = previous["study_context"]
        if previous["model"] != args.model:
            raise ValueError("model changed across recovery")
        for key, actual in (("benchmark_root", args.benchmark), ("data_root", args.data_root)):
            if Path(previous[key]).resolve() != actual.resolve():
                raise ValueError("campaign data or benchmark path changed")
        events = [
            json.loads(line) for line in source.joinpath("events.jsonl").read_text().splitlines()
        ]
        starts = {e["call_id"]: e for e in events if e["event"] == "call_started"}
        done = [e for e in events if e["event"] == "call_finished"]
        failures = [e for e in done if e["status"] != "succeeded"]
        # A terminal semantic rejection is preserved and charged, but not replayed as accepted.
        dropped = []
        terminal = [
            e for e in events if e["event"] == "discovery_contract_rejected" and e["attempt"] == 2
        ]
        if state.get("error_type") == "InvalidResponse" and terminal:
            last = terminal[-1]
            candidates = [
                e
                for e in done
                if e["status"] == "succeeded"
                and e["operation"] == last["operation"]
                and e["sequence"] < last["sequence"]
            ]
            if candidates and done[-1]["call_id"] == candidates[-1]["call_id"]:
                dropped = [candidates[-1]]
        last_success = max((e["sequence"] for e in done if e["status"] == "succeeded"), default=0)
        # Recover the skipped slots and retries exactly. Retry trailing interruptions live.
        unreplayed_failures = [
            e
            for e in failures
            if e["sequence"] >= last_success or e["error_type"] not in REPLAYABLE_FAILURES
        ]
        ignored = {e["call_id"] for e in [*unreplayed_failures, *dropped]}
        for event in done:
            if event["call_id"] in ignored:
                continue
            call = event["call_id"]
            response_path = source / "calls" / f"{call:04d}-response.json"
            succeeded = event["status"] == "succeeded"
            prefix.append(
                {
                    "input": json.loads(
                        source.joinpath("calls", f"{call:04d}-input.json").read_bytes()
                    ),
                    "response": json.loads(response_path.read_bytes()) if succeeded else None,
                    "failure": None if succeeded else event,
                    "settings": starts[call].get("provider_settings") or {},
                }
            )
        debited_calls = previous["prior_failed_calls"] + len(unreplayed_failures) + len(dropped)
        debited_tokens = previous["prior_failed_charged_tokens"] + sum(
            e["charged_tokens"] for e in [*unreplayed_failures, *dropped]
        )
    else:
        context["study_id"] = output.name
        history_file = logs / f"{output.name}-initial-history.json"
        if args.initial_history_file:
            body = args.initial_history_file.read_bytes()
            history = json.loads(body)
            if not isinstance(history, list) or any(not isinstance(row, dict) for row in history):
                raise ValueError("initial history must be a JSON array of development records")
            with history_file.open("xb") as stream:
                stream.write(body)
        else:
            history = (
                HistoryIndex(args.history_index).query(limit=1000) if args.history_index else []
            )
            for path in args.memory:
                if not path.joinpath("discovery.sqlite3").is_file():
                    raise ValueError("prior memory does not exist")
                history.extend(Memory(path).records())
            with history_file.open("x", encoding="utf-8") as stream:
                json.dump(history, stream, ensure_ascii=False, indent=2)
    is_glm = args.model == DEFAULT_DISCOVERY_MODEL
    limits = (
        glm_discovery_limits()
        if is_glm
        else RunLimits(
            max_calls=500,
            max_total_tokens=6000000,
            max_output_tokens=32000,
            run_timeout_seconds=7200,
            call_timeout_seconds=300,
        )
    )
    call_cap = limits.max_calls if call_cap is None else call_cap
    token_cap = limits.max_total_tokens if token_cap is None else token_cap
    limits = CampaignLimits.model_validate(
        {
            **limits.model_dump(),
            "max_calls": call_cap - debited_calls,
            "max_total_tokens": token_cap - debited_tokens,
            "max_input_bytes": limits.max_input_bytes if input_limit is None else input_limit,
            "max_output_tokens": limits.max_output_tokens if output_limit is None else output_limit,
            "run_timeout_seconds": None if no_run_timeout else limits.run_timeout_seconds,
        }
    )
    operation_modes = {"discovery_design": "schema"} if args.model == DEFAULT_HKUST_MODEL else {}
    if args.constrain_knowledge_references:
        operation_modes["discovery_knowledge"] = "schema"
    provider = hkust_from_env(
        args.model, timeout_seconds=75 if is_glm else 285, operation_json_modes=operation_modes
    )
    constraint_path = logs / f"{output.name}-provider-constraints.jsonl"
    if args.constrain_knowledge_references:
        provider.audit_settings["knowledge_reference_constraint"] = (
            "retrieved.references[].factor_id"
        )
        provider.audit_settings["provider_constraints_file"] = constraint_path.name

    if args.challenge_reasoning:
        provider.audit_settings["reasoning_effort_overrides"] = {
            "discovery_challenge": args.challenge_reasoning
        }

    class Replay:
        name = "hkust"
        model = provider.model

        def __init__(self):
            self.cursor = 0

        @property
        def audit_settings(self):
            replay = self.cursor < len(prefix)
            original = prefix[self.cursor]["settings"] if replay else provider.audit_settings
            return {
                **original,
                "response_mode": "checkpoint_replay" if replay else "live",
                "resume_source": args.resume_source.name if args.resume_source else None,
            }

        async def generate(self, request):
            if self.cursor >= len(prefix):
                original = provider.reasoning_effort
                try:
                    if request.operation == "discovery_challenge" and args.challenge_reasoning:
                        provider.reasoning_effort = args.challenge_reasoning
                    if (
                        request.operation == "discovery_knowledge"
                        and args.constrain_knowledge_references
                    ):
                        payload = json.loads(request.payload_json)
                        allowed = [r["factor_id"] for r in payload["retrieved"]["references"]]
                        contract = knowledge_reference_contract(request.response_type, allowed)
                        with constraint_path.open("a", encoding="utf-8") as stream:
                            stream.write(
                                json.dumps(
                                    {
                                        "operation": request.operation,
                                        "payload_sha256": hashlib.sha256(
                                            request.payload_json.encode()
                                        ).hexdigest(),
                                        "allowed_reference_ids": sorted(set(allowed)),
                                        "response_schema": contract.model_json_schema(),
                                    },
                                    ensure_ascii=False,
                                )
                                + "\n"
                            )
                        request = replace(request, response_type=contract)
                    return await provider.generate(request)
                finally:
                    provider.reasoning_effort = original
            record = prefix[self.cursor]
            actual = {
                "role": request.role,
                "operation": request.operation,
                "system": request.system,
                "payload": json.loads(request.payload_json),
                "response_schema": request.response_type.model_json_schema(),
            }
            if canonical(actual) != canonical(record["input"]):
                raise ValueError("checkpoint context changed; replay refused")
            self.cursor += 1
            if record["failure"] is not None:
                raise replay_failure(record["failure"])
            response = record["response"]
            return ModelResponse(
                response["content"],
                response["input_tokens"],
                response["output_tokens"],
                response["request_id"],
                response["model"],
            )

    provenance = {
        "source_study": str(args.resume_source) if args.resume_source else None,
        "output_study": str(output),
        "benchmark_root": str(args.benchmark),
        "data_root": str(args.data_root),
        "model": args.model,
        "history_file": str(history_file),
        "study_context": context,
        "initial_history_sha256": hashlib.sha256(history_file.read_bytes()).hexdigest(),
        "replayed_validated_responses": sum(r["failure"] is None for r in prefix),
        "replayed_failures": sum(r["failure"] is not None for r in prefix),
        "prior_failed_calls": debited_calls,
        "prior_failed_charged_tokens": debited_tokens,
        "limits": limits.model_dump(mode="json"),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "storage": args.storage,
        "storage_helper_sha256": hashlib.sha256(
            Path(campaign_storage.__file__).read_bytes()
        ).hexdigest(),
        "challenge_reasoning_override": args.challenge_reasoning,
        "knowledge_reference_constraint": args.constrain_knowledge_references,
        "evidence_cache_source": str(args.evidence_cache_source)
        if args.evidence_cache_source
        else None,
        "evidence_cache_helper_sha256": hashlib.sha256(
            Path(__file__).with_name("discovery_replay_cache.py").read_bytes()
        ).hexdigest()
        if args.evidence_cache_source
        else None,
    }
    logs.joinpath(f"{output.name}-resume.json").write_text(
        json.dumps(provenance, indent=2) + "\n", encoding="utf-8"
    )
    logs.joinpath(f"{output.name}-runner.py").write_bytes(Path(__file__).read_bytes())
    if args.evidence_cache_source:
        logs.joinpath(f"{output.name}-evidence-cache.py").write_bytes(
            Path(__file__).with_name("discovery_replay_cache.py").read_bytes()
        )

    async def run():
        try:
            await provider.prepare()
            replay_context = nullcontext()
            if args.evidence_cache_source:
                from discovery_replay_cache import EvidenceReplayCache

                from research_layer.discovery import study as study_module

                cache = EvidenceReplayCache(
                    args.evidence_cache_source,
                    args.benchmark,
                    history,
                    logs / f"{output.name}-evidence-cache.jsonl",
                    factor_storage=storage is not None,
                )
                replay_context = cache.install(study_module)
            with replay_context, storage.recording() if storage else nullcontext():
                try:
                    result = await run_study(
                        args.data_root,
                        args.benchmark,
                        output,
                        Replay(),
                        model_limits=limits,
                        initial_history=history,
                        study_context=context,
                    )
                finally:
                    if storage and (output / "research-evidence.zip").exists():
                        cause = sys.exception()
                        try:
                            storage.finish()
                            export_knowledge(output, output / "factor-knowledge.zip")
                        except Exception as archive_error:
                            if cause is None:
                                raise
                            cause.add_note(f"Factor archive finalization failed: {archive_error}")
            print(
                json.dumps(
                    {
                        "freeze_id": result["freeze_id"],
                        "candidates": [r["candidate_id"] for r in result["candidates"]],
                    }
                )
            )
        finally:
            await provider.aclose()

    asyncio.run(run())


if __name__ == "__main__":
    main()
