"""Rerun a fixed engineering plan; never constitutes C1-C5 research qualification."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from execution_layer.data import CsvDataService
from execution_layer.gateway import LocalExecutionGateway
from execution_layer.metric_validation import MetricsValidationService
from execution_layer.packages import export_package
from execution_layer.protocol import MetricsProtocol, canonical, digest
from execution_layer.readiness import check_readiness
from execution_layer.repair_request import file_hash
from execution_layer.store import LocalKnowledgeStore
from research_layer.contracts import ExperimentPlan, ResearchRequest
from research_layer.history import HistoryIndex


def recheck(args):
    output = args.output.resolve()
    if output.is_relative_to(args.data_root.resolve()):
        raise ValueError("output must be outside source data")
    # Only a fresh evidence directory is permitted; previous runs remain immutable.
    output.mkdir(parents=True, exist_ok=False)
    original = ExperimentPlan.model_validate_json(args.plan.read_bytes())
    store = LocalKnowledgeStore(output / "store")
    service = CsvDataService(args.data_root, store.root / "snapshots")
    manifest = service.freeze(
        research_as_of=original.splits.validation.end, source_kind=args.source_kind
    )
    processing = service.processing_policy(manifest.snapshot_id)
    plan = original.model_copy(update={"snapshot_id": manifest.snapshot_id})
    request = ResearchRequest(
        research_id=plan.research_id,
        question="Recheck the fixed engineering plan without retuning",
        universe=plan.universe,
        research_as_of=manifest.research_as_of,
        splits=plan.splits,
    )
    (output / "plan.json").write_bytes(canonical(plan))
    scope = {
        "kind": "fixed-factor-engineering-recheck",
        "research_candidate": False,
        "c1_c5_qualification": "not performed",
        "holdout_used": False,
        "baseline_plan_sha256": digest(original),
        "baseline_snapshot_id": original.snapshot_id,
        "source_snapshot_id": manifest.snapshot_id,
        "source_content_changed": manifest.snapshot_id != original.snapshot_id,
        "factor_or_parameters_changed": False,
        "diagnose_blocked_data": args.diagnose_blocked_data,
        "model_calls": 0,
    }
    if processing is not None:
        scope["source_processing"] = processing.model_dump(mode="json")
    provenance_path = args.data_root / ".repair-provenance.json"
    provenance = None
    if provenance_path.is_file():
        provenance = json.loads(provenance_path.read_bytes())
        if provenance.get("repaired_snapshot_id") != manifest.snapshot_id:
            raise ValueError("repair provenance does not bind the selected data snapshot")
        scope["data_repair"] = {
            "sha256": file_hash(provenance_path),
            "policy": provenance["policy"]["version"],
            "status": provenance["status"],
            "source": provenance["source"],
            "remaining_original_gap_items": provenance["remaining_original_gap_items"],
            "source_kind_authenticated": False,
        }
    (output / "scope.json").write_bytes(canonical(scope))
    event_audit_path = getattr(args, "event_audit", None)
    event_audit = None
    if event_audit_path is not None:
        event_audit = json.loads(event_audit_path.read_bytes())
        if event_audit.get("price_rows_added") != 0:
            raise ValueError("event evidence must not masquerade as price data")
        scope["event_audit"] = {
            "sha256": file_hash(event_audit_path),
            "event_handling_supported": False,
            "events": len(event_audit.get("events", [])),
        }
        (output / "scope.json").write_bytes(canonical(scope))
    print("Checking unchanged fixed plan against the selected data snapshot...", flush=True)
    report = check_readiness(service, manifest.snapshot_id, request, output / "readiness")
    result = {"scope": scope, "readiness": report["status"], "execution": {}}
    if not report["technical_ready"] and not args.diagnose_blocked_data:
        result["status"] = "data_not_ready"
    else:
        protocol = MetricsProtocol()
        registration = store.register(
            plan, protocol, code_commit=args.code_commit, code_dirty=args.code_state == "dirty"
        )
        store.add_artifact_data(
            registration.registration_id,
            canonical(scope),
            name="engineering-scope.json",
            media_type="application/json",
        )
        if provenance is not None:
            store.add_artifact_data(
                registration.registration_id,
                provenance_path.read_bytes(),
                name="source-repair-provenance.json",
                media_type="application/json",
            )
        if event_audit is not None:
            store.add_artifact_data(
                registration.registration_id,
                canonical(event_audit),
                name="market-event-audit.json",
                media_type="application/json",
            )
        gateway = LocalExecutionGateway(store, args.data_root)
        for split in ("train", "validation"):
            print(f"Executing C6 {split}; incomplete execution cannot qualify...", flush=True)
            outcome = gateway.execute_registered(
                registration.registration_id, split=split, run_id=f"fixed-recheck-{split}"
            )
            (output / f"{split}.json").write_bytes(canonical(outcome))
            result["execution"][split] = outcome.kind
        print("Validating C6 evidence with C7...", flush=True)
        outcome = MetricsValidationService(store).assess_registered(
            registration.registration_id,
            train_run_id="fixed-recheck-train",
            validation_run_id="fixed-recheck-validation",
            run_id="fixed-recheck-c7",
        )
        (output / "c7.json").write_bytes(canonical(outcome))
        result["execution"]["c7"] = outcome.kind
        result["status"] = (
            "engineering_completed"
            if all(value == "completed" for value in result["execution"].values())
            else "invalid_evidence"
        )
        result["registration_id"] = registration.registration_id
        result["package"] = str(
            export_package(store, registration.registration_id, output / "engineering-package.zip")
        )
        result["history_index"] = HistoryIndex(args.history_index).refresh([output])
    (output / "verification.json").write_bytes(canonical(result))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-kind", choices=("market", "synthetic"), required=True)
    parser.add_argument("--code-commit", required=True)
    parser.add_argument("--code-state", choices=("clean", "dirty"), required=True)
    parser.add_argument("--history-index", type=Path, default=Path(".local/history/index.sqlite3"))
    parser.add_argument("--event-audit", type=Path)
    parser.add_argument(
        "--diagnose-blocked-data",
        action="store_true",
        help="Explicit failure probe only; does not relax any C6/C7 checks",
    )
    result = recheck(parser.parse_args())
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["status"] == "engineering_completed" else 1)
