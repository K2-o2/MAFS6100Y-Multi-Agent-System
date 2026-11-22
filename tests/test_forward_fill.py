import csv
import json
from datetime import timedelta

import pytest
from test_readiness import inputs

from execution_layer.data import PROCESSING_FILE, CsvDataService, DataError, parse_date
from execution_layer.demo import demo_plan
from execution_layer.forward_fill import build_forward_filled_dataset
from execution_layer.gateway import LocalExecutionGateway
from execution_layer.metric_validation import MetricsValidationService
from execution_layer.readiness import check_readiness
from execution_layer.store import LocalKnowledgeStore
from research_layer.contracts import DateRange, TimeSplits


def test_extended_cutoff_requires_a_manifest_binding_the_same_source_bytes(tmp_path):
    data, request = inputs(tmp_path)
    source = CsvDataService(data, tmp_path / "original-snapshot")
    manifest = source.freeze(research_as_of=request.research_as_of, source_kind="synthetic")
    (data / ".repair-provenance.json").write_text(
        json.dumps({"repaired_snapshot_id": manifest.snapshot_id})
    )
    cutoff = request.research_as_of + timedelta(days=20)
    later = request.model_copy(
        update={
            "research_as_of": cutoff,
            "splits": TimeSplits(
                train=request.splits.train,
                validation=DateRange(start=request.splits.validation.start, end=cutoff),
                holdout=DateRange(
                    start=cutoff + timedelta(days=31), end=cutoff + timedelta(days=60)
                ),
            ),
        }
    )
    with pytest.raises(ValueError, match="provenance differs"):
        build_forward_filled_dataset(
            data, later, tmp_path / "no-manifest", tmp_path / "audit-no", source_kind="synthetic"
        )
    manifest_path = tmp_path / "original-snapshot" / f"{manifest.snapshot_id}.json"
    result = build_forward_filled_dataset(
        data,
        later,
        tmp_path / "later",
        tmp_path / "audit-later",
        source_kind="synthetic",
        parent_manifest=manifest_path,
    )
    assert result["status"] == "forward_fill_completed"
    price = next((data / "OHLCVolumeMktCap").glob("*.csv"))
    price.write_bytes(price.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="same source bytes"):
        build_forward_filled_dataset(
            data,
            later,
            tmp_path / "tampered",
            tmp_path / "audit-tampered",
            source_kind="synthetic",
            parent_manifest=manifest_path,
        )


def test_ffill_uses_past_same_column_preserves_holdout_and_binds_policy(tmp_path):
    data, request = inputs(tmp_path)
    price = data / "OHLCVolumeMktCap/s10001.csv"
    with price.open(newline="") as stream:
        reader = csv.DictReader(stream)
        header, rows = reader.fieldnames, list(reader)
    original = {r["DATE"]: dict(r) for r in rows}
    rows = [
        r
        for r in rows
        if r["DATE"] != "20200103" and (r["DATE"] <= "20200430" or r["DATE"] > "20200515")
    ]
    next(r for r in rows if r["DATE"] == "20200102")["Adj_Open"] = ""
    next(r for r in rows if r["DATE"] == "20191202")["Adj_Open"] = ""
    next(r for r in rows if r["DATE"] == "20200602")["Adj_Close"] = "holdout-unread"
    with price.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)
    before = price.read_bytes()
    dataset = tmp_path / "filled"
    output = tmp_path / "audit"
    result = build_forward_filled_dataset(data, request, dataset, output, source_kind="synthetic")
    assert price.read_bytes() == before
    with (dataset / "OHLCVolumeMktCap/s10001.csv").open(encoding="utf-8-sig") as stream:
        filled = {r["DATE"]: r for r in csv.DictReader(stream)}
    assert filled["20200102"]["Adj_Open"] == original["20200101"]["Adj_Open"]
    assert filled["20200103"]["Adj_Close"] == original["20200102"]["Adj_Close"]
    assert filled["20200515"]["Adj_Close"] == original["20200430"]["Adj_Close"]
    assert filled["20200602"]["Adj_Close"] == "holdout-unread"
    assert filled["20191202"]["Adj_Open"] == ""  # No backward fill from a later observation.
    assert result["unfilled_leading_cells"]["open"] == 1
    service = CsvDataService(dataset, output / "snapshots")
    policy = service.processing_policy(result["repaired_snapshot_id"])
    assert policy.patches_sha256 and policy.execution_on_imputed_prices
    with (output / "fills.csv").open(encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            assert parse_date(row["previous_observation_date"]) < parse_date(row["date"])
    assert check_readiness(service, result["repaired_snapshot_id"], request, tmp_path / "ready")[
        "technical_ready"
    ]
    raw = json.loads((dataset / PROCESSING_FILE).read_bytes())
    raw["added_rows"] += 1
    (dataset / PROCESSING_FILE).write_text(json.dumps(raw))
    with pytest.raises(DataError, match="differs"):
        service.processing_policy(result["repaired_snapshot_id"])


def test_ffill_dataset_executes_both_samples_and_c7(tmp_path):
    data, request = inputs(tmp_path)
    dataset = tmp_path / "filled"
    result = build_forward_filled_dataset(
        data, request, dataset, tmp_path / "audit", source_kind="synthetic"
    )
    store = LocalKnowledgeStore(tmp_path / "store")
    service = CsvDataService(dataset, store.root / "snapshots")
    manifest = service.freeze(research_as_of=request.research_as_of, source_kind="synthetic")
    assert manifest.snapshot_id == result["repaired_snapshot_id"]
    from execution_layer.protocol import MetricsProtocol

    reg = store.register(
        demo_plan(manifest.snapshot_id, metrics_only=True),
        MetricsProtocol(),
        code_commit="a" * 40,
        code_dirty=True,
    )
    gateway = LocalExecutionGateway(store, dataset)
    for split in ("train", "validation"):
        outcome = gateway.execute_registered(
            reg.registration_id, split=split, run_id="ffill-" + split
        )
        assert outcome.kind == "completed"
    assessed = MetricsValidationService(store).assess_registered(
        reg.registration_id,
        train_run_id="ffill-train",
        validation_run_id="ffill-validation",
        run_id="ffill-c7",
    )
    assert assessed.kind == "completed"
    assert any(
        r.logical_key == "source-processing.json" for r in store.records(reg.registration_id)
    )
    from research_layer.history import HistoryIndex

    index = HistoryIndex(tmp_path / "history.sqlite3")
    assert not index.refresh([store.root])["errors"]
    assert all(
        r["source_processing"]["kind"] == "user-authorized-causal-forward-fill-v1"
        for r in index.query()
    )
    assert all(r["use_scope"] == "workflow_integration" for r in index.query())
