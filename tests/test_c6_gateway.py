import csv
import io
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from execution_layer.data import CsvDataService
from execution_layer.demo import demo_plan, write_demo_data
from execution_layer.dsl import ExpressionError
from execution_layer.gateway import LocalExecutionGateway
from execution_layer.packages import export_package, import_package
from execution_layer.protocol import C6Protocol, ExecutionProtocol
from execution_layer.store import LocalKnowledgeStore
from research_layer.factors import compile_entry
from research_layer.us_data import PRICE_DIR

ROOT = Path(__file__).resolve().parents[1]


def prepare(tmp_path, *, kind="synthetic"):
    data = tmp_path / "data"
    write_demo_data(data)
    store = LocalKnowledgeStore(tmp_path / "store")
    service = CsvDataService(data, store.root / "snapshots")
    manifest = service.freeze(research_as_of=date(2020, 5, 15), source_kind=kind)
    reg = store.register(
        demo_plan(manifest.snapshot_id), C6Protocol(), code_commit="a" * 40, code_dirty=True
    )
    return data, store, service, reg


def test_all_costs_are_archived_and_synthetic_evidence_stays_inconclusive(tmp_path):
    data, store, _, reg = prepare(tmp_path)
    gateway = LocalExecutionGateway(store, data)
    result = gateway.execute_registered(
        reg.registration_id, split="validation", run_id="validation-1"
    )
    assert result.kind == "completed"
    assert {s.cost_bps for s in result.scenarios} == set(reg.plan.costs_bps)
    for scenario in result.scenarios:
        bundle = scenario.bundle
        assert bundle.result.is_mock is bundle.validation.is_mock is True
        assert bundle.validation.decision == "inconclusive"
        assert bundle.knowledge.disposition == "inconclusive"
        metrics = {m.name: m.value for m in bundle.result.metrics}
        assert set(reg.plan.metrics) <= set(metrics)
        assert metrics["sharpe"] is not None
        assert metrics["rank_ic"] is not None
        assert scenario.artifacts
        for ref in scenario.artifacts:
            assert store.read_ref(ref)
    assert result.evidence_decision.verdict == "insufficient"
    records_before = store.records(reg.registration_id)
    assert (
        gateway.execute_registered(reg.registration_id, split="validation", run_id="validation-1")
        == result
    )
    assert store.records(reg.registration_id) == records_before
    imported = LocalKnowledgeStore(tmp_path / "teammate")
    package = export_package(store, reg.registration_id, tmp_path / "exchange.zip")
    import_package(imported, package)
    assert imported.records(reg.registration_id) == records_before
    # Restore the imported manifest from its verified artifact, using the recipient's data root.
    replay = LocalExecutionGateway(imported, data).execute_registered(
        reg.registration_id, split="validation", run_id="validation-1"
    )
    assert replay == result


def test_declared_market_source_is_not_mock_but_still_not_c7_accepted(tmp_path):
    data, store, _, reg = prepare(tmp_path, kind="market")
    result = LocalExecutionGateway(store, data).execute_registered(
        reg.registration_id, split="train", run_id="market-plumbing-test"
    )
    assert result.kind == "completed"
    assert all(not s.bundle.result.is_mock for s in result.scenarios)
    assert all(s.bundle.validation.decision == "inconclusive" for s in result.scenarios)
    assert result.evidence_decision.verdict == "insufficient"


def test_unexecuted_v2_package_carries_the_frozen_input_manifest(tmp_path):
    data, store, _, reg = prepare(tmp_path)
    package = export_package(store, reg.registration_id, tmp_path / "registered.zip")
    receiver = LocalKnowledgeStore(tmp_path / "receiver")
    import_package(receiver, package)
    assert not (receiver.root / "snapshots" / f"{reg.plan.snapshot_id}.json").exists()
    outcome = LocalExecutionGateway(receiver, data).execute_registered(
        reg.registration_id, split="validation", run_id="recipient-first-run"
    )
    assert outcome.kind == "completed"


def test_source_mismatch_and_holdout_are_archived_as_failures(tmp_path):
    data, store, _, reg = prepare(tmp_path)
    gateway = LocalExecutionGateway(store, data)
    holdout = gateway.execute_registered(reg.registration_id, split="holdout", run_id="holdout-1")
    assert holdout.kind == "failed" and holdout.code == "HOLDOUT_LOCKED"
    path = data / PRICE_DIR / "s10001.csv"
    path.write_text(path.read_text() + "\n")
    result = gateway.execute_registered(reg.registration_id, split="train", run_id="changed-source")
    assert result.kind == "failed" and result.code == "DATA_QUALITY_FAILED"
    assert len([r for r in store.records(reg.registration_id) if r.kind == "outcome"]) == 2


def test_dsl_failure_is_distinct_from_numeric_backtest_failure(tmp_path):
    data, store, _, reg = prepare(tmp_path)
    bad = reg.plan.model_copy(
        update={
            "plan_id": "unsupported-operator",
            "factor": reg.plan.factor.model_copy(update={"conceptual_expression": "rsi(close,14)"}),
        }
    )
    other = store.register(bad, C6Protocol(), code_commit="a" * 40, code_dirty=True)
    result = LocalExecutionGateway(store, data).execute_registered(
        other.registration_id, split="train", run_id="bad-formula"
    )
    assert result.kind == "failed" and result.code == "DSL_INVALID" and result.stage == "compile"
    v1 = store.register(reg.plan, ExecutionProtocol(), code_commit="a" * 40, code_dirty=True)
    with pytest.raises(ValueError, match="v2 registration"):
        LocalExecutionGateway(store, data).execute_registered(
            v1.registration_id, split="train", run_id="old-settings"
        )


def test_backtest_failure_keeps_partial_ledger_artifacts(tmp_path):
    data, store, service, reg = prepare(tmp_path)
    # Every asset has a missing close on the second execution day, after opening trades.
    for path in (data / PRICE_DIR).glob("*.csv"):
        rows = list(csv.DictReader(io.StringIO(path.read_text())))
        for row in rows:
            if row["DATE"] == "20200103":
                row["Adj_Close"] = ""
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    snapshot = service.freeze(research_as_of=date(2020, 5, 15), source_kind="synthetic")
    plan = reg.plan.model_copy(
        update={"plan_id": "missing-held-close", "snapshot_id": snapshot.snapshot_id}
    )
    changed = store.register(plan, C6Protocol(), code_commit="a" * 40, code_dirty=True)
    result = LocalExecutionGateway(store, data).execute_registered(
        changed.registration_id, split="train", run_id="partial-ledger"
    )
    assert result.kind == "failed" and result.code == "DATA_QUALITY_FAILED"
    artifacts = [r for r in store.records(changed.registration_id) if r.kind == "artifact"]
    assert any("trades" in r.logical_key for r in artifacts)
    summary = next(r for r in artifacts if r.logical_key.endswith("summary.json"))
    from execution_layer.contracts import ArtifactRef

    body = json.loads(store.read_ref(ArtifactRef.model_validate(summary.payload["ref"])))
    assert body["complete"] is False and body["trade_rows"] > 0
    export_package(store, changed.registration_id, tmp_path / "failure.zip")


def test_existing_library_expressions_compile_with_their_recorded_engine():
    library = json.loads((ROOT / "factor_library.json").read_text(encoding="utf-8"))
    assert all(compile_entry(entry) for entry in library["factors"])


def test_discovery_operators_require_discovery_provenance():
    expression = "ic_weight(rank(close),20,30)"
    assert (
        compile_entry(
            {"expression": expression, "provenance": {"engine": "discovery-c6-c7"}}
        ).lookback
        == 50
    )
    with pytest.raises(ExpressionError):
        compile_entry({"expression": expression})


def test_packaged_cli_demo_is_offline_and_exchangeable(tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    command = [
        sys.executable,
        "-m",
        "research_layer",
        "c6-demo",
        "--output",
        str(tmp_path / "demo"),
        "--code-commit",
        "a" * 40,
        "--code-state",
        "dirty",
    ]
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["is_mock"] is True and report["c7"] == "pending"
    assert report["results"] == {"train": "completed", "validation": "completed"}
    receiver = LocalKnowledgeStore(tmp_path / "receiver")
    reg = import_package(receiver, Path(report["package"]))
    assert len([r for r in receiver.records(reg.registration_id) if r.kind == "outcome"]) == 2
    # Each split starts with its own initial capital; no train holdings flow into validation.
    for filename in ("train.json", "validation.json"):
        outcome = json.loads((tmp_path / "demo" / filename).read_text())
        assert all(s["bundle"]["result"]["is_mock"] for s in outcome["scenarios"])
    duplicate = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
    assert duplicate.returncode == 1
    execute = subprocess.run(
        [
            sys.executable,
            "-m",
            "research_layer",
            "execute-local",
            "--store",
            str(tmp_path / "demo" / "store"),
            "--registration",
            reg.registration_id,
            "--data-root",
            str(tmp_path / "demo" / "data"),
            "--split",
            "validation",
            "--run-id",
            "cli-explicit-run",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert execute.returncode == 0, execute.stderr
    assert json.loads(execute.stdout)["kind"] == "completed"
