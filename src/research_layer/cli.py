"""Offline-first CLI. Data inventory and model use are explicit opt-in operations."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from . import contracts
from .catalog import inventory
from .mock import MockProvider
from .orchestrator import ResearchOrchestrator, save_json
from .report import render_report
from .runtime import AgentRuntime, AuditLog, ModelProvider, ResearchError, RunLimits
from .sample import sample_evidence, sample_request


def export_schemas(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    for name in (
        "ResearchRequest",
        "EvidencePacket",
        "ResearchBrief",
        "EvidenceAssessment",
        "Hypothesis",
        "ChallengeReport",
        "DefenseReport",
        "RoundDecision",
        "HypothesisLedger",
        "ExperimentPlan",
        "FactorSpec",
        "BacktestResult",
        "ValidationReport",
        "KnowledgeRecord",
        "ExecutionBundle",
    ):
        schema = getattr(contracts, name).model_json_schema()
        (output / f"{name}.schema.json").write_text(
            json.dumps(schema, indent=2) + "\n", encoding="utf-8"
        )


def error_description(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup):
        return "; ".join(error_description(e) for e in exc.exceptions)
    if isinstance(exc, ResearchError):
        return f"{type(exc).__name__}: {exc}"
    return type(exc).__name__  # Do not leak provider bodies, credentials or raw rejected input.


async def execute_run(
    request: contracts.ResearchRequest,
    evidence: contracts.EvidencePacket,
    provider: ModelProvider,
    limits: RunLimits,
    output: Path,
    gateway: object | None = None,
) -> None:
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=False)
    audit = AuditLog(output / "events.jsonl")
    runtime = AgentRuntime(provider, limits, audit)
    try:
        save_json(output / "request.json", request)
        save_json(output / "evidence.json", evidence)
        save_json(output / "limits.json", limits)
        result = await ResearchOrchestrator(runtime).run(request, evidence)
        save_json(output / "result.json", result)
        plans_dir = output / "plans"
        plans_dir.mkdir()
        for plan in result.plans:
            save_json(plans_dir / f"{plan.plan_id}.json", plan)
        if gateway is not None and result.plans:
            execution_dir = output / "execution"
            execution_dir.mkdir()
            for plan in result.plans:
                bundle = await gateway.execute(plan)  # type: ignore[attr-defined]
                save_json(execution_dir / f"{plan.plan_id}.json", bundle)
                runtime.audit.emit(
                    "plan_executed",
                    plan_id=plan.plan_id,
                    gateway=getattr(gateway, "name", "gateway"),
                    status=bundle.result.status,
                    validation=bundle.validation.decision,
                    is_mock=bundle.result.is_mock,
                )
            print(f"Executed {len(result.plans)} plan(s) via {getattr(gateway, 'name', 'gateway')}")
        (output / "report.md").write_text(render_report(result), encoding="utf-8")
        print(f"{result.status}: {len(result.plans)} plan(s), {result.calls} model attempts")
        print(f"Report: {(output / 'report.md').resolve()}")
    except BaseException as exc:
        save_json(
            output / "failure.json",
            {
                "error": error_description(exc),
                "calls": runtime.calls,
                "charged_tokens": runtime.charged_tokens,
            },
        )
        raise
    finally:
        audit.close()


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="MAFS6100Y member A research layer")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("demo", "run"):
        run = sub.add_parser(name)
        run.add_argument(
            "--output", type=Path, required=True, help="New directory; never overwritten"
        )
        run.add_argument("--limits", type=Path, help="RunLimits JSON override")
        run.add_argument(
            "--data-root", type=Path, help="Inventory local headers; never send price rows"
        )
        if name == "run":
            run.add_argument("--request", type=Path, required=True)
            run.add_argument(
                "--evidence", type=Path, help="EvidencePacket JSON instead of local inventory"
            )
            run.add_argument("--provider", choices=("mock", "openai", "deepseek"), default="mock")
            run.add_argument(
                "--execute",
                choices=("none", "sandbox"),
                default="none",
                help="Run the sandbox reference ExecutionGateway on each plan",
            )
        else:
            run.add_argument(
                "--scenario",
                choices=(
                    "pass",
                    "revise_once",
                    "reject",
                    "always_revise",
                    "stable",
                    "defense_wins",
                ),
                default="pass",
            )
    inspect = sub.add_parser("inspect-data")
    inspect.add_argument("--data-root", type=Path, default=Path("data"))
    inspect.add_argument("--as-of", type=date.fromisoformat, required=True)
    inspect.add_argument("--output", type=Path)
    execute = sub.add_parser("execute")
    execute.add_argument("--plan", type=Path, required=True)
    execute.add_argument("--data-root", type=Path, default=Path("data"))
    execute.add_argument("--output", type=Path, required=True)
    execute.add_argument("--max-assets", type=int, default=150)
    serve = sub.add_parser("serve")
    serve.add_argument("--runs", type=Path, default=Path("runs"))
    serve.add_argument("--data-root", type=Path, default=Path("data"))
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--web-dist", type=Path, default=Path("web/dist"))
    export = sub.add_parser("export-schemas")
    export.add_argument("--output", type=Path, default=Path("schemas"))
    return p


def main() -> int:
    args = parser().parse_args()
    provider = None
    try:
        if args.command == "serve":
            from .web import serve

            serve(args.runs, args.data_root, args.host, args.port, args.web_dist)
            return 0
        if args.command == "execute":
            from sandbox.gateway import SandboxGateway

            from .execution import execution_summary

            plan = contracts.ExperimentPlan.model_validate_json(args.plan.read_text())
            gateway = SandboxGateway(args.data_root, max_assets=args.max_assets)
            bundle = asyncio.run(gateway.execute(plan))
            args.output.mkdir(parents=True, exist_ok=False)
            save_json(args.output / "bundle.json", bundle)
            print(execution_summary(plan, bundle))
            return 0
        if args.command == "export-schemas":
            export_schemas(args.output)
            return 0
        if args.command == "inspect-data":
            packet = inventory(args.data_root, args.as_of)
            if args.output:
                save_json(args.output, packet)
            else:
                print(packet.model_dump_json(indent=2))
            return 0
        request = (
            sample_request()
            if args.command == "demo"
            else contracts.ResearchRequest.model_validate_json(args.request.read_text())
        )
        limits = (
            RunLimits.model_validate_json(args.limits.read_text()) if args.limits else RunLimits()
        )
        if args.command == "run" and args.evidence and args.data_root:
            raise ValueError("choose either --evidence or --data-root")
        if args.data_root:
            evidence = inventory(args.data_root, request.research_as_of)
        elif args.command == "run" and args.evidence:
            evidence = contracts.EvidencePacket.model_validate_json(args.evidence.read_text())
        elif args.command == "demo":
            evidence = sample_evidence()
        else:
            raise ValueError("run requires --evidence or --data-root")
        if args.command == "run" and args.provider == "openai":
            from .providers import OpenAIProvider

            if not os.environ.get("OPENAI_API_KEY") or not os.environ.get("OPENAI_MODEL"):
                raise ValueError("export OPENAI_API_KEY and OPENAI_MODEL before using OpenAI")
            provider = OpenAIProvider(os.environ["OPENAI_MODEL"])
        elif args.command == "run" and args.provider == "deepseek":
            from .providers import deepseek_from_env

            provider = deepseek_from_env()
        else:
            provider = MockProvider(getattr(args, "scenario", "pass"))
        gateway = None
        if args.command == "run" and getattr(args, "execute", "none") == "sandbox":
            from sandbox.gateway import SandboxGateway

            root = args.data_root or Path("data")
            gateway = SandboxGateway(root)
        asyncio.run(
            _run_and_close(request, evidence, provider, limits, args.output, gateway=gateway)
        )
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        if isinstance(exc, (ValueError, FileNotFoundError, FileExistsError, ValidationError)):
            print(f"Input error: {exc}", file=sys.stderr)
        else:
            print(error_description(exc), file=sys.stderr)
        return 1


async def _run_and_close(
    request: contracts.ResearchRequest,
    evidence: contracts.EvidencePacket,
    provider: ModelProvider,
    limits: RunLimits,
    output: Path,
    gateway: object | None = None,
) -> None:
    try:
        await execute_run(request, evidence, provider, limits, output, gateway=gateway)
    finally:
        close = getattr(provider, "aclose", None)
        if close:
            await close()
