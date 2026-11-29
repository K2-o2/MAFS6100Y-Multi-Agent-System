"""Run/resume one bounded campaign with exact response replay and cumulative budget accounting."""

import argparse
import asyncio
import hashlib
import json
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Literal

from pydantic import Field, create_model

from execution_layer.protocol import canonical
from research_layer.discovery.memory import Memory
from research_layer.discovery.policy import DEFAULT_DISCOVERY_MODEL, glm_discovery_limits
from research_layer.discovery.study import run_study
from research_layer.history import HistoryIndex
from research_layer.hkust import DEFAULT_HKUST_MODEL, hkust_from_env
from research_layer.runtime import ModelResponse, RunLimits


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
    parser.add_argument("--resume-source", type=Path)
    parser.add_argument("--model", default=DEFAULT_DISCOVERY_MODEL)
    parser.add_argument("--challenge-reasoning", choices=("none", "low", "medium", "high"))
    parser.add_argument("--constrain-knowledge-references", action="store_true")
    parser.add_argument("--evidence-cache-source", type=Path)
    args = parser.parse_args()
    output = args.output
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
        ignored = {e["call_id"] for e in [*failures, *dropped]}
        for event in done:
            if event["call_id"] in ignored:
                continue
            call = event["call_id"]
            prefix.append(
                {
                    "input": json.loads(
                        source.joinpath("calls", f"{call:04d}-input.json").read_bytes()
                    ),
                    "response": json.loads(
                        source.joinpath("calls", f"{call:04d}-response.json").read_bytes()
                    ),
                    "settings": starts[call].get("provider_settings") or {},
                }
            )
        debited_calls = previous["prior_failed_calls"] + len(failures) + len(dropped)
        debited_tokens = previous["prior_failed_charged_tokens"] + sum(
            e["charged_tokens"] for e in [*failures, *dropped]
        )
    else:
        history = HistoryIndex(args.history_index).query(limit=1000) if args.history_index else []
        for path in args.memory:
            if not path.joinpath("discovery.sqlite3").is_file():
                raise ValueError("prior memory does not exist")
            history.extend(Memory(path).records())
        history_file = logs / f"{output.name}-initial-history.json"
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
    limits = RunLimits.model_validate(
        {
            **limits.model_dump(),
            "max_calls": limits.max_calls - debited_calls,
            "max_total_tokens": limits.max_total_tokens - debited_tokens,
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
        "replayed_validated_responses": len(prefix),
        "prior_failed_calls": debited_calls,
        "prior_failed_charged_tokens": debited_tokens,
        "limits": limits.model_dump(mode="json"),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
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
                )
                replay_context = cache.install(study_module)
            with replay_context:
                result = await run_study(
                    args.data_root,
                    args.benchmark,
                    output,
                    Replay(),
                    model_limits=limits,
                    initial_history=history,
                    study_context=context,
                )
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
