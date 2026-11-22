"""Local C8 operations exposed under ``research store``; no model calls or market data."""

import argparse
import asyncio
import json
from datetime import date
from pathlib import Path

from pydantic import TypeAdapter

from research_layer.contracts import ExperimentPlan

from .contracts import OUTCOME_ADAPTER, FinalResearchDecision
from .data import DataManifest, ImputationPolicy
from .metric_validation import REJECTION_CRITERIA, MetricAssessment, metric_tests
from .packages import PackageManifest, export_package, import_package
from .protocol import (
    C6Protocol,
    ExecutionProtocol,
    MetricsProtocol,
    RegisteredProtocol,
    Registration,
)
from .store import DEFAULT_STORE, ArchivedRecord, LocalKnowledgeStore


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser("store", help="Local registration and research package exchange")
    commands = parser.add_subparsers(dest="store_command", required=True)
    for name in (
        "init",
        "protocol",
        "schemas",
        "register",
        "list",
        "show",
        "artifact",
        "outcome",
        "decision",
        "export",
        "import",
        "search",
        "snapshot",
        "evidence",
        "metric-checks",
    ):
        command = commands.add_parser(name)
        command.add_argument("--store", type=Path, default=DEFAULT_STORE)
        if name in {"protocol", "schemas", "export", "evidence", "metric-checks"}:
            command.add_argument("--output", type=Path, required=name in {"schemas", "export"})
        if name in {"show", "artifact", "outcome", "decision", "export"}:
            command.add_argument("--registration", required=True)
        if name in {"artifact", "outcome", "decision", "import"}:
            command.add_argument("--file", type=Path, required=True)
        if name == "register":
            command.add_argument("--plan", type=Path, required=True)
            command.add_argument("--protocol", type=Path)
            command.add_argument("--code-commit", required=True)
            command.add_argument("--code-state", choices=("clean", "dirty"), required=True)
        if name == "artifact":
            command.add_argument("--name", required=True)
            command.add_argument("--media-type", default="application/octet-stream")
        if name in {"outcome", "decision"}:
            command.add_argument("--idempotency-key", required=True)
        if name == "decision":
            command.add_argument("--outcome-record", required=True)
        if name == "search":
            command.add_argument("--query", required=True)
            command.add_argument("--limit", type=int, default=10)
        if name == "protocol":
            command.add_argument("--version", choices=("1", "2", "3"), default="1")
            command.add_argument("--initial-nav", type=float)
        if name in {"snapshot", "evidence"}:
            command.add_argument("--data-root", type=Path, required=True)
            command.add_argument("--as-of", type=date.fromisoformat, required=True)
        if name == "snapshot":
            command.add_argument("--source-kind", choices=("market", "synthetic"), required=True)
        if name == "evidence":
            command.add_argument("--snapshot", required=True)


def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def run(args: argparse.Namespace) -> int:
    command = args.store_command
    if command == "metric-checks":
        value = {
            "mode": "metrics-only",
            "tests": [t.model_dump(mode="json") for t in metric_tests()],
            "rejection_criteria": list(REJECTION_CRITERIA),
        }
        if args.output:
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
        else:
            _print(value)
        return 0
    if command == "protocol":
        if args.version == "1" and args.initial_nav is not None:
            raise ValueError("--initial-nav requires protocol --version 2 or 3")
        protocol = (
            (MetricsProtocol if args.version == "3" else C6Protocol)(
                **({"initial_nav": args.initial_nav} if args.initial_nav is not None else {})
            )
            if args.version in {"2", "3"}
            else ExecutionProtocol()
        )
        if args.output:
            with args.output.open("x", encoding="utf-8") as output:
                output.write(protocol.model_dump_json(indent=2) + "\n")
        else:
            _print(protocol.model_dump(mode="json"))
        return 0
    if command == "schemas":
        args.output.mkdir(parents=True, exist_ok=True)
        for model in (
            ExecutionProtocol,
            C6Protocol,
            MetricsProtocol,
            MetricAssessment,
            DataManifest,
            ImputationPolicy,
            Registration,
            ArchivedRecord,
            PackageManifest,
        ):
            path = args.output / f"{model.__name__}.schema.json"
            path.write_text(
                json.dumps(model.model_json_schema(), indent=2) + "\n", encoding="utf-8"
            )
        return 0
    store = LocalKnowledgeStore(args.store)
    if command == "snapshot":
        from .data import CsvDataService

        manifest = CsvDataService(args.data_root, store.root / "snapshots").freeze(
            research_as_of=args.as_of, source_kind=args.source_kind
        )
        _print(manifest.model_dump(mode="json"))
    elif command == "evidence":
        from .data import CsvDataService

        packet = CsvDataService(args.data_root, store.root / "snapshots").evidence(
            args.snapshot, args.as_of
        )
        if args.output:
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(packet.model_dump_json(indent=2) + "\n")
        else:
            _print(packet.model_dump(mode="json"))
    elif command == "init":
        _print({"store": str(store.root), "schema_version": 1})
    elif command == "register":
        protocol = (
            TypeAdapter(RegisteredProtocol).validate_json(
                args.protocol.read_text(encoding="utf-8-sig")
            )
            if args.protocol
            else ExecutionProtocol()
        )
        registration = store.register(
            ExperimentPlan.model_validate_json(args.plan.read_text(encoding="utf-8-sig")),
            protocol,
            code_commit=args.code_commit,
            code_dirty=args.code_state == "dirty",
        )
        _print(registration.model_dump(mode="json"))
    elif command == "list":
        _print(
            [
                {
                    "registration_id": r.registration_id,
                    "plan_id": r.plan.plan_id,
                    "code_commit": r.code_commit,
                    "code_dirty": r.code_dirty,
                    "records": len(store.records(r.registration_id)),
                }
                for r in store.list_registrations()
            ]
        )
    elif command == "show":
        _print(
            {
                "registration": store.get_registration(args.registration).model_dump(mode="json"),
                "records": [r.model_dump(mode="json") for r in store.records(args.registration)],
            }
        )
    elif command == "artifact":
        _print(
            store.add_artifact(
                args.registration, args.file, name=args.name, media_type=args.media_type
            ).model_dump(mode="json")
        )
    elif command == "outcome":
        outcome = OUTCOME_ADAPTER.validate_json(args.file.read_text(encoding="utf-8-sig"))
        _print(
            store.record_outcome(
                args.registration, outcome, idempotency_key=args.idempotency_key
            ).model_dump(mode="json")
        )
    elif command == "decision":
        decision = FinalResearchDecision.model_validate_json(
            args.file.read_text(encoding="utf-8-sig")
        )
        _print(
            store.record_decision(
                args.registration,
                decision,
                outcome_record_id=args.outcome_record,
                idempotency_key=args.idempotency_key,
            ).model_dump(mode="json")
        )
    elif command == "export":
        _print({"package": str(export_package(store, args.registration, args.output))})
    elif command == "import":
        _print(import_package(store, args.file).model_dump(mode="json"))
    elif command == "search":
        _print(
            [
                r.model_dump(mode="json")
                for r in asyncio.run(store.search_development(args.query, args.limit))
            ]
        )
    return 0
