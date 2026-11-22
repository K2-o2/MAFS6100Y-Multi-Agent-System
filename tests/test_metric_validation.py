import csv
import io
import json
import os
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from execution_layer.contracts import ArtifactRef, ExecutionSuccess, FinalResearchDecision
from execution_layer.data import CsvDataService
from execution_layer.demo import demo_plan, write_demo_data
from execution_layer.gateway import LocalExecutionGateway
from execution_layer.metric_validation import (
    TEST_PROCEDURES,
    MetricsValidationService,
    _gate_flags,
    _verdict,
)
from execution_layer.packages import export_package, import_package
from execution_layer.protocol import C6Protocol, MetricsProtocol, canonical
from execution_layer.store import LocalKnowledgeStore
from research_layer.contracts import ExperimentPlan
from research_layer.runtime import InvalidResponse
from research_layer.us_data import PRICE_DIR

ROOT = Path(__file__).resolve().parents[1]


def prepare(
    tmp_path, *, kind="market", negative=False, unknown=False, undefined=False, alter_cached=False
):
    data = tmp_path / "data"
    write_demo_data(data)
    # Explicitly constructed test fixture, not empirical market evidence. Linear cross-sections
    # exercise pass/fail branches without trying to find profitable factors in real observations.
    for path in sorted((data / PRICE_DIR).glob("*.csv")):
        asset = int(path.stem[1:]) - 10000
        rows = list(csv.DictReader(io.StringIO(path.read_text())))
        for n, row in enumerate(rows):
            price = (100 + asset) * (1 + asset * n / 10000)
            for field in ("Adj_Open", "Adj_Close"):
                row[field] = str(price)
            row["Adj_High"], row["Adj_Low"] = str(price + 1), str(price - 1)
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    store = LocalKnowledgeStore(tmp_path / "store")
    source = CsvDataService(data, store.root / "snapshots")
    manifest = source.freeze(research_as_of=date(2020, 5, 15), source_kind=kind)
    plan = demo_plan(manifest.snapshot_id, metrics_only=True)
    fields = plan.model_dump(mode="json")
    fields["factor"].update(
        conceptual_expression="close * 0 + 1" if undefined else "rank(close)",
        lookback_days=1,
        direction="negative" if negative else "positive",
    )
    if unknown:
        fields["tests"][0]["procedure"] += " Also run a significance test."
        fields["rejection_criteria"].append("Reject unless a confidence interval excludes zero.")
    plan = ExperimentPlan.model_validate(fields)
    reg = store.register(plan, MetricsProtocol(), code_commit="a" * 40, code_dirty=True)
    if alter_cached:
        append = store.record_outcome

        def buggy_producer(registration_id, outcome, **kwargs):
            if outcome.kind == "completed" and outcome.run_id == "train":
                values = outcome.model_dump(mode="json")
                for metric in values["scenarios"][0]["bundle"]["result"]["metrics"]:
                    if metric["name"] == "rank_ic":
                        metric["value"] = 0.5
                outcome = ExecutionSuccess.model_validate(values)
            return append(registration_id, outcome, **kwargs)

        store.record_outcome = buggy_producer
    gateway = LocalExecutionGateway(store, data)
    for split in ("train", "validation"):
        result = gateway.execute_registered(reg.registration_id, split=split, run_id=split)
        assert result.kind == "completed"
    return store, reg


def assess(store, reg, **kwargs):
    return MetricsValidationService(store).assess_registered(
        reg.registration_id,
        train_run_id="train",
        validation_run_id="validation",
        run_id="assessment",
        **kwargs,
    )


def report_body(store, reg):
    artifacts = [
        r
        for r in store.records(reg.registration_id)
        if r.kind == "artifact" and r.logical_key.startswith("c7-")
    ]
    assert len(artifacts) == 1
    return json.loads(store.read_ref(ArtifactRef.model_validate(artifacts[0].payload["ref"])))


def test_fixed_one_bps_supported_and_duplicate_or_empty_costs_rejected():
    plan = demo_plan("synthetic-v1", metrics_only=True)
    assert plan.costs_bps == (1.0,)
    MetricsProtocol().check_plan(plan)
    for costs in ([], [1, 1]):
        values = plan.model_dump(mode="json")
        values["costs_bps"] = costs
        with pytest.raises(ValidationError):
            ExperimentPlan.model_validate(values)
    multi = demo_plan("synthetic-v1")
    C6Protocol().check_plan(multi)
    with pytest.raises(ValueError, match="1 bps"):
        MetricsProtocol().check_plan(multi)


def test_metric_gates_pass_without_significance_and_preserve_raw_c6(tmp_path):
    store, reg = prepare(tmp_path)
    original = [r for r in store.records(reg.registration_id) if r.kind == "outcome"]
    outcome = assess(store, reg)
    assert outcome.kind == "completed" and outcome.evidence_decision.verdict == "support"
    assert outcome.scenarios[0].bundle.validation.decision == "pass"
    assert outcome.scenarios[0].bundle.knowledge.disposition == "inconclusive"
    assert outcome.scenarios[0].cost_bps == 1.0
    body = report_body(store, reg)
    assert body["mode"] == "metrics-only"
    assert body["metrics"]["train"]["rank_ic"] == pytest.approx(1)
    assert body["metrics"]["validation"]["rank_ic"] == pytest.approx(1)
    assert body["metrics"]["validation"]["net_return"] > 0
    assert body["metrics"]["validation"]["ic_ir"] is None  # zero variance is descriptive only
    assert not {"p_value", "t_stat", "confidence_interval", "ci_low"} & set(body)
    assert body["unexecuted_requirements"] == []
    assert all(r in store.records(reg.registration_id) for r in original)
    before = store.records(reg.registration_id)
    assert assess(store, reg) == outcome
    assert store.records(reg.registration_id) == before


def test_metric_gate_failure_routes_against_without_rewriting_c6(tmp_path):
    store, reg = prepare(tmp_path, negative=True)
    outcome = assess(store, reg)
    assert outcome.kind == "completed" and outcome.evidence_decision.verdict == "against"
    assert outcome.evidence_decision.next_action == "revise_hypothesis"
    assert outcome.scenarios[0].bundle.validation.decision == "fail"
    assert report_body(store, reg)["metrics"]["validation"]["net_return"] < 0


def test_synthetic_success_is_still_insufficient(tmp_path):
    store, reg = prepare(tmp_path, kind="synthetic")
    outcome = assess(store, reg)
    assert outcome.kind == "completed"
    assert outcome.evidence_decision.verdict == "insufficient"
    assert outcome.scenarios[0].bundle.result.is_mock is True
    assert outcome.scenarios[0].bundle.validation.decision == "inconclusive"


def test_unimplemented_requirements_are_reported_not_passed(tmp_path):
    store, reg = prepare(tmp_path, unknown=True)
    outcome = assess(store, reg)
    assert outcome.evidence_decision.verdict == "insufficient"
    body = report_body(store, reg)
    assert "test:c7-metrics" in body["unexecuted_requirements"]
    assert any(r.startswith("criterion:") for r in body["unexecuted_requirements"])
    assert body["metrics"]["validation"]["net_return"] > 0


def test_undefined_required_rank_ic_does_not_pass_or_become_zero(tmp_path):
    store, reg = prepare(tmp_path, undefined=True)
    outcome = assess(store, reg)
    assert outcome.evidence_decision.verdict == "insufficient"
    assert report_body(store, reg)["metrics"]["validation"]["rank_ic"] is None


def test_cached_metrics_are_not_trusted_over_bound_ledgers(tmp_path):
    store, reg = prepare(tmp_path, alter_cached=True)
    outcome = assess(store, reg)
    assert outcome.kind == "failed" and outcome.stage == "validate"
    assert "cached rank_ic" in outcome.detail
    assert report_body(store, reg)["verdict"] == "invalid"


def test_wrong_fee_in_artifact_is_detected_even_with_matching_hashes(tmp_path, monkeypatch):
    from execution_layer import gateway

    original = gateway.csv_bytes

    def broken_writer(rows):
        if rows and "delta_units" in rows[0]:
            rows = [{**r, "fee": r["fee"] * 2} for r in rows]
        return original(rows)

    monkeypatch.setattr(gateway, "csv_bytes", broken_writer)
    store, reg = prepare(tmp_path)
    result = assess(store, reg)
    assert result.kind == "failed" and "fee is not 1 bps" in result.detail


def test_mixed_samples_and_missing_source_fail_explicitly(tmp_path):
    store, reg = prepare(tmp_path)
    service = MetricsValidationService(store)
    result = service.assess_registered(
        reg.registration_id, train_run_id="validation", validation_run_id="train", run_id="swapped"
    )
    assert result.kind == "failed" and "specified raw C6 sample" in result.detail
    missing = service.assess_registered(
        reg.registration_id,
        train_run_id="does-not-exist",
        validation_run_id="validation",
        run_id="missing",
    )
    assert missing.kind == "failed" and "missing" in missing.detail


def test_metrics_package_roundtrip_and_final_review_guard(tmp_path):
    store, reg = prepare(tmp_path)
    result = assess(store, reg)
    package = export_package(store, reg.registration_id, tmp_path / "research.zip")
    receiver = LocalKnowledgeStore(tmp_path / "receiver")
    import_package(receiver, package)
    assert receiver.records(reg.registration_id) == store.records(reg.registration_id)
    assert assess(receiver, reg) == result
    decision = FinalResearchDecision(
        decision_id="review",
        run_id=result.run_id,
        research_id=reg.plan.research_id,
        plan_id=reg.plan.plan_id,
        action="accept_candidate",
        rationale="Review required.",
        review_record=None,
    )
    record = next(
        r
        for r in store.records(reg.registration_id)
        if r.kind == "outcome" and r.payload["run_id"] == result.run_id
    )
    with pytest.raises(InvalidResponse, match="review"):
        store.record_decision(
            reg.registration_id,
            decision,
            outcome_record_id=record.record_id,
            idempotency_key="review",
        )


def test_c5_instructions_match_metric_registry():
    prompt = (ROOT / "src/research_layer/prompts/design.md").read_text()
    assert all(procedure in prompt for procedure in TEST_PROCEDURES.values())
    assert "costs_bps to [1.0]" in prompt


def test_cli_metrics_demo_and_assessment_are_offline(tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    base = [sys.executable, "-m", "research_layer"]
    out = tmp_path / "demo"
    demo = subprocess.run(
        base
        + ["c7-demo", "--output", str(out), "--code-commit", "a" * 40, "--code-state", "dirty"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert demo.returncode == 0, demo.stderr
    result = json.loads(demo.stdout)
    assert result["c7"] == "metrics-only" and result["metric_verdict"] == "insufficient"
    rerun = subprocess.run(
        base
        + [
            "validate-local",
            "--store",
            str(out / "store"),
            "--registration",
            result["registration_id"],
            "--train-run",
            "c6-demo-train",
            "--validation-run",
            "c6-demo-validation",
            "--run-id",
            "another-assessment",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert rerun.returncode == 0, rerun.stderr
    assert json.loads(rerun.stdout)["evidence_decision"]["verdict"] == "insufficient"


@pytest.mark.parametrize(
    "train,validation,net,expected",
    [
        (0.05, 0.03, 0.000001, "support"),
        (0.05 - 1e-12, 0.03, 0.01, "against"),
        (0.05, 0.03 - 1e-12, 0.01, "against"),
        (0.05, 0.03, 0.0, "against"),
        (None, 0.03, 0.01, "insufficient"),
    ],
)
def test_metric_boundary_values_and_descriptive_risks(train, validation, net, expected):
    values = {
        "train": {"rank_ic": train},
        "validation": {
            "rank_ic": validation,
            "net_return": net,
            "sharpe": None,
            "max_drawdown": 0.9,
            "turnover": 5,
        },
    }
    assert _verdict(_gate_flags(values, MetricsProtocol(), True, [])) == expected


def test_forged_assessment_values_cannot_override_source_metrics(tmp_path):
    store, reg = prepare(tmp_path)
    original = assess(store, reg)
    body = report_body(store, reg)
    body["run_id"] = "forged"
    body["metrics"]["validation"]["rank_ic"] = 0.9
    ref = store.add_artifact_data(
        reg.registration_id, canonical(body), name="forged.json", media_type="application/json"
    )
    raw = original.model_dump(mode="json")
    raw["run_id"] = "forged"
    scenario = raw["scenarios"][0]
    original_report = scenario["bundle"]["knowledge"]["artifact_uri"]
    scenario["artifacts"] = [r for r in scenario["artifacts"] if r["uri"] != original_report]
    scenario["artifacts"].append(ref.model_dump(mode="json"))
    scenario["bundle"]["knowledge"]["artifact_uri"] = ref.uri
    with pytest.raises(ValueError, match="metrics differ"):
        store.record_outcome(
            reg.registration_id, ExecutionSuccess.model_validate(raw), idempotency_key="forged"
        )
    assert not any(
        r.kind == "outcome" and r.payload["run_id"] == "forged"
        for r in store.records(reg.registration_id)
    )


def test_missing_source_in_package_rolls_back_entire_import(tmp_path):
    store, reg = prepare(tmp_path)
    assess(store, reg)
    train_record = next(
        r
        for r in store.records(reg.registration_id)
        if r.kind == "outcome" and r.payload["run_id"] == "train"
    )
    package = export_package(store, reg.registration_id, tmp_path / "good.zip")
    with zipfile.ZipFile(package) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    removed = f"records/{train_record.record_id}.json"
    members.pop(removed)
    manifest = json.loads(members["manifest.json"])
    manifest["files"] = [f for f in manifest["files"] if f["path"] != removed]
    manifest["idempotency_keys"] = [
        k for k in manifest["idempotency_keys"] if k["record_id"] != train_record.record_id
    ]
    members["manifest.json"] = canonical(manifest)
    bad = tmp_path / "missing-source.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    receiver = LocalKnowledgeStore(tmp_path / "receiver")
    with pytest.raises(ValueError, match="source record is missing"):
        import_package(receiver, bad)
    assert receiver.list_registrations() == []
