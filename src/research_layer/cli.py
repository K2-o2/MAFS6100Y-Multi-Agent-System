"""Offline-first CLI. Data inventory and model use are explicit opt-in operations."""

from __future__ import annotations

import argparse
import asyncio
import getpass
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
    from .workflow import ExecutionReview, WorkflowLimits, WorkflowState

    for model in (ExecutionReview, WorkflowLimits, WorkflowState):
        (output / f"{model.__name__}.schema.json").write_text(
            json.dumps(model.model_json_schema(), indent=2) + "\n", encoding="utf-8"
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
    metric_feedback: object | None = None,
) -> None:
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=False)
    audit = AuditLog(output / "events.jsonl")
    runtime = AgentRuntime(provider, limits, audit)
    try:
        save_json(output / "request.json", request)
        save_json(output / "evidence.json", evidence)
        save_json(output / "limits.json", limits)
        result = await ResearchOrchestrator(runtime, metric_feedback=metric_feedback).run(
            request, evidence
        )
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
    from .discovery.cli import add_parser as add_discovery_parser

    add_discovery_parser(sub)
    from execution_layer.cli import add_parser

    add_parser(sub)
    readiness = sub.add_parser("data-check", help="Audit train/validation data readiness offline")
    readiness.add_argument("--data-root", type=Path, required=True)
    readiness.add_argument("--request", type=Path)
    readiness.add_argument("--output", type=Path, required=True)
    readiness.add_argument("--source-kind", choices=("market", "synthetic"), default="market")
    readiness.add_argument("--required-field", action="append", default=[])
    history = sub.add_parser("history", help="Read-only source indexing and cross-run queries")
    actions = history.add_subparsers(dest="history_command", required=True)
    for name in ("refresh", "list", "summary"):
        action = actions.add_parser(name)
        action.add_argument(
            "--index",
            type=Path,
            default=Path(os.environ.get("MAFS_HISTORY_INDEX", ".local/history/index.sqlite3")),
        )
        if name == "refresh":
            action.add_argument("--root", type=Path, action="append", required=True)
            action.add_argument("--library", type=Path)
        if name == "list":
            action.add_argument("--status")
            action.add_argument("--expression")
            action.add_argument("--limit", type=int, default=50)
    local = sub.add_parser("execute-local", help="Execute a registered v2 plan through C6 and C8")
    local.add_argument("--registration", required=True)
    local.add_argument("--store", type=Path, default=Path(".local/research-store"))
    local.add_argument("--data-root", type=Path, required=True)
    local.add_argument("--split", choices=("train", "validation"), default="validation")
    local.add_argument("--run-id", required=True)
    demo = sub.add_parser("c6-demo", help="Offline synthetic C6/C8 demonstration (no C7 verdict)")
    demo.add_argument("--output", type=Path, required=True)
    demo.add_argument("--code-commit", required=True)
    demo.add_argument("--code-state", choices=("clean", "dirty"), required=True)
    validate = sub.add_parser(
        "validate-local", help="C7 metrics-only assessment of two archived C6 runs"
    )
    validate.add_argument("--registration", required=True)
    validate.add_argument("--store", type=Path, default=Path(".local/research-store"))
    validate.add_argument("--train-run", required=True)
    validate.add_argument("--validation-run", required=True)
    validate.add_argument("--run-id", required=True)
    metrics_demo = sub.add_parser(
        "c7-demo", help="Offline C6/C7 metrics/C8 demo; synthetic evidence stays mock"
    )
    metrics_demo.add_argument("--output", type=Path, required=True)
    metrics_demo.add_argument("--code-commit", required=True)
    metrics_demo.add_argument("--code-state", choices=("clean", "dirty"), required=True)
    for name in ("workflow", "workflow-demo"):
        workflow = sub.add_parser(name, help="Bounded C1--C8 formal research workflow")
        workflow.add_argument("--output", type=Path, required=True)
        workflow.add_argument("--code-commit", required=True)
        workflow.add_argument("--code-state", choices=("clean", "dirty"), required=True)
        workflow.add_argument("--limits", type=Path)
        workflow.add_argument("--workflow-limits", type=Path)
        workflow.add_argument(
            "--history-index",
            type=Path,
            default=Path(os.environ.get("MAFS_HISTORY_INDEX", ".local/history/index.sqlite3")),
        )
        if name == "workflow":
            workflow.add_argument("--request", type=Path, required=True)
            workflow.add_argument("--data-root", type=Path, required=True)
            workflow.add_argument("--source-kind", choices=("market", "synthetic"), required=True)
            workflow.add_argument(
                "--provider", choices=("mock", "openai", "deepseek", "hkust"), default="mock"
            )
            workflow.add_argument("--model", help="HKUST model ID; defaults to HKUST_MODEL")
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
    serve.add_argument("--factor-library", type=Path, default=Path("factor_library.json"))
    factor = sub.add_parser("factor")
    factor_sub = factor.add_subparsers(dest="factor_command", required=True)
    factor_list = factor_sub.add_parser("list")
    factor_list.add_argument("--library", type=Path, default=Path("factor_library.json"))
    factor_add = factor_sub.add_parser("add")
    factor_add.add_argument("--run", type=Path, required=True)
    factor_add.add_argument("--plan-id", required=True)
    factor_add.add_argument("--name")
    factor_add.add_argument(
        "--status", choices=("promising", "candidate", "archived"), default="candidate"
    )
    factor_add.add_argument("--notes", default="")
    factor_add.add_argument("--library", type=Path, default=Path("factor_library.json"))
    factor_screen = factor_sub.add_parser("screen")
    factor_screen.add_argument("--expression", required=True)
    factor_screen.add_argument("--name", required=True)
    factor_screen.add_argument("--holding", type=int, choices=(5, 10, 20), default=20)
    factor_screen.add_argument("--max-assets", type=int, default=500)
    factor_screen.add_argument("--min-train-ic", type=float, default=0.03)
    factor_screen.add_argument("--min-validation-ic", type=float, default=0.02)
    factor_screen.add_argument(
        "--status", choices=("promising", "candidate", "archived"), default="candidate"
    )
    factor_screen.add_argument("--notes", default="")
    factor_screen.add_argument("--library", type=Path, default=Path("factor_library.json"))
    factor_remove = factor_sub.add_parser("remove")
    factor_remove.add_argument("--id", required=True)
    factor_remove.add_argument("--library", type=Path, default=Path("factor_library.json"))
    config = sub.add_parser("config")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    config_set = config_sub.add_parser("set-key")
    config_set.add_argument("--from-env", action="store_true")
    config_show = config_sub.add_parser("show")
    config_clear = config_sub.add_parser("clear")
    for config_command in (config_set, config_show, config_clear):
        config_command.add_argument("--provider", choices=("deepseek", "hkust"), default="deepseek")
    hkust = sub.add_parser("hkust", help="School gateway configuration and connection checks")
    hkust_commands = hkust.add_subparsers(dest="hkust_command", required=True)
    hkust_commands.add_parser("status")
    for name in ("models", "check"):
        check = hkust_commands.add_parser(name)
        check.add_argument("--model")
        check.add_argument(
            "--timeout",
            type=float,
            default=90,
            help="Total school check timeout in seconds (1--180)",
        )
        if name == "check":
            check.add_argument(
                "--probe",
                action="store_true",
                help="Make one small structured generation; consumes school credit",
            )
    from .mining import add_parser as add_mining_parser

    add_mining_parser(sub)
    export = sub.add_parser("export-schemas")
    export.add_argument("--output", type=Path, default=Path("schemas"))
    return p


def main() -> int:
    from . import local_config

    local_config.load_local_env()
    args = parser().parse_args()
    provider = None
    try:
        if args.command == "discovery":
            from .discovery.cli import execute

            return execute(args)
        if args.command == "mining":
            from .mining import execute

            return execute(args)
        if args.command == "data-check":
            from execution_layer.data import CsvDataService
            from execution_layer.readiness import check_readiness

            from .launcher import build_request

            if args.output.exists() or args.output.resolve().is_relative_to(
                args.data_root.resolve()
            ):
                raise ValueError("use a new output directory outside the source dataset")
            request = (
                contracts.ResearchRequest.model_validate_json(args.request.read_bytes())
                if args.request
                else build_request()
            )
            service = CsvDataService(args.data_root, args.output / "snapshots")
            manifest = service.freeze(
                research_as_of=request.research_as_of, source_kind=args.source_kind
            )
            report = check_readiness(
                service,
                manifest.snapshot_id,
                request,
                args.output / "coverage",
                required_fields=tuple(args.required_field),
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["technical_ready"] else 1
        if args.command == "history":
            from .history import HistoryIndex

            index = HistoryIndex(args.index)
            if args.history_command == "refresh":
                result = index.refresh(args.root, library=args.library)
            elif args.history_command == "list":
                result = index.query(
                    status=args.status, expression=args.expression, limit=args.limit
                )
            else:
                result = index.summary()
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1 if isinstance(result, dict) and result.get("errors") else 0
        if args.command == "hkust":
            from .hkust import check_connection, configuration

            value = (
                configuration()
                if args.hkust_command == "status"
                else asyncio.run(
                    check_connection(
                        args.model,
                        probe=getattr(args, "probe", False),
                        timeout_seconds=args.timeout,
                        progress=lambda message: print(message, file=sys.stderr, flush=True),
                    )
                )
            )
            print(json.dumps(value, ensure_ascii=False, indent=2))
            return 0
        if args.command in {"workflow", "workflow-demo"}:
            from .workflow import WorkflowLimits, execute_workflow

            limits = (
                RunLimits.model_validate_json(args.limits.read_text())
                if args.limits
                else RunLimits(
                    max_hypotheses=1,
                    max_calls=60,
                    max_total_tokens=1000000,
                )
            )
            workflow_limits = (
                WorkflowLimits.model_validate_json(args.workflow_limits.read_text())
                if args.workflow_limits
                else WorkflowLimits()
            )
            if args.command == "workflow-demo":
                from execution_layer.demo import demo_plan, write_demo_data

                from .mock import WalkthroughProvider

                args.output.mkdir(parents=True, exist_ok=False)
                data_root = args.output / "data"
                write_demo_data(data_root)
                plan = demo_plan("demo-placeholder", metrics_only=True)
                request = contracts.ResearchRequest(
                    research_id="workflow-synthetic-demo",
                    question="Demonstrate the complete research workflow for five-day reversal. "
                    "Synthetic data is used only for an engineering walkthrough.",
                    universe=plan.universe,
                    research_as_of=plan.splits.validation.end,
                    splits=plan.splits,
                    constraints=("Metrics-only; keep holdout locked.",),
                )
                output, source_kind = args.output / "run", "synthetic"
                provider = WalkthroughProvider()
            else:
                request = contracts.ResearchRequest.model_validate_json(args.request.read_text())
                data_root, output, source_kind = args.data_root, args.output, args.source_kind
                if args.model and args.provider != "hkust":
                    raise ValueError("--model currently applies to --provider hkust")
                if args.provider == "hkust":
                    from .hkust import hkust_from_env

                    provider = hkust_from_env(args.model)
                elif args.provider == "deepseek":
                    from .providers import deepseek_from_env

                    provider = deepseek_from_env()
                elif args.provider == "openai":
                    from .providers import OpenAIProvider

                    if not os.environ.get("OPENAI_API_KEY") or not os.environ.get("OPENAI_MODEL"):
                        raise ValueError(
                            "export OPENAI_API_KEY and OPENAI_MODEL before using OpenAI"
                        )
                    provider = OpenAIProvider(os.environ["OPENAI_MODEL"])
                else:
                    provider = MockProvider(metrics_only=True)

            async def run_workflow_and_close():
                try:
                    return await execute_workflow(
                        request,
                        provider,
                        limits,
                        output,
                        data_root,
                        code_commit=args.code_commit,
                        code_dirty=args.code_state == "dirty",
                        source_kind=source_kind,
                        workflow_limits=workflow_limits,
                        history_index=args.history_index,
                    )
                finally:
                    close = getattr(provider, "aclose", None)
                    if close is not None:
                        await close()

            state = asyncio.run(run_workflow_and_close())
            print(state.model_dump_json(indent=2))
            print(f"Workflow state: {(output / 'workflow.json').resolve()}")
            return 0 if state.status in {"completed", "stopped"} else 1
        if args.command == "validate-local":
            from execution_layer.metric_validation import MetricsValidationService
            from execution_layer.store import LocalKnowledgeStore

            outcome = MetricsValidationService(LocalKnowledgeStore(args.store)).assess_registered(
                args.registration,
                train_run_id=args.train_run,
                validation_run_id=args.validation_run,
                run_id=args.run_id,
            )
            print(outcome.model_dump_json(indent=2))
            return 0 if outcome.kind == "completed" else 1
        if args.command == "execute-local":
            from execution_layer.gateway import LocalExecutionGateway
            from execution_layer.store import LocalKnowledgeStore

            result = LocalExecutionGateway(
                LocalKnowledgeStore(args.store), args.data_root
            ).execute_registered(args.registration, split=args.split, run_id=args.run_id)
            print(result.model_dump_json(indent=2))
            return 0 if result.kind == "completed" else 1
        if args.command in {"c6-demo", "c7-demo"}:
            from execution_layer.demo import run_demo

            result = run_demo(
                args.output,
                code_commit=args.code_commit,
                code_dirty=args.code_state == "dirty",
                metrics_only=args.command == "c7-demo",
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0 if all(v == "completed" for v in result["results"].values()) else 1
        if args.command == "store":
            from execution_layer.cli import run

            return run(args)
        if args.command == "config":
            key_provider = args.provider
            name = local_config.key_name(key_provider)
            if args.config_command == "set-key":
                key = (
                    os.environ.get(name, "")
                    if args.from_env
                    else getpass.getpass(f"{key_provider.upper()} API key: ")
                )
                if not key.strip():
                    print("no key provided")
                    return 1
                path = local_config.set_key(key, provider=key_provider)
                print(f"saved local key: {path}")
            elif args.config_command == "show":
                print(
                    "local key set"
                    if local_config.has_local_key(provider=key_provider)
                    else "no local key"
                )
            else:
                removed = local_config.clear_key(provider=key_provider)
                print("removed" if removed else "no local key")
            return 0
        if args.command == "factor":
            from . import factors

            if args.factor_command == "list":
                print(json.dumps(factors.load(args.library), ensure_ascii=False, indent=2))
            elif args.factor_command == "add":
                entry = factors.from_run(
                    args.run,
                    args.plan_id,
                    name=args.name,
                    status=args.status,
                    notes=args.notes,
                )
                saved, created = factors.add(args.library, entry)
                print("added" if created else "updated", saved["factor_id"], saved["name"])
            elif args.factor_command == "screen":
                try:
                    entry = factors.screen(
                        args.expression,
                        name=args.name,
                        holding=args.holding,
                        status=args.status,
                        notes=args.notes,
                        max_assets=args.max_assets,
                        min_train_ic=args.min_train_ic,
                        min_validation_ic=args.min_validation_ic,
                        library=args.library,
                    )
                except factors.ScreenRejected as exc:
                    print(f"rejected: {exc}")
                    return 1
                saved, created = factors.add(args.library, entry)
                print("added" if created else "updated", saved["factor_id"], saved["name"])
            else:
                removed = factors.remove(args.library, args.id)
                print("removed" if removed else "not found")
                if not removed:
                    return 1
            return 0
        if args.command == "serve":
            from .web import serve

            serve(
                args.runs,
                args.data_root,
                args.host,
                args.port,
                args.web_dist,
                args.factor_library,
            )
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
        metric_feedback = None
        if args.command == "run" and args.data_root and args.provider != "mock":
            from .feedback import SandboxMetricFeedback

            metric_feedback = SandboxMetricFeedback(args.data_root)
        asyncio.run(
            _run_and_close(
                request,
                evidence,
                provider,
                limits,
                args.output,
                gateway=gateway,
                metric_feedback=metric_feedback,
            )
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
    metric_feedback: object | None = None,
) -> None:
    try:
        await execute_run(
            request,
            evidence,
            provider,
            limits,
            output,
            gateway=gateway,
            metric_feedback=metric_feedback,
        )
    finally:
        close = getattr(provider, "aclose", None)
        if close:
            await close()
