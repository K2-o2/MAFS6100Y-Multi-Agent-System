import csv
from datetime import date

from execution_layer.data import CsvDataService
from execution_layer.demo import demo_plan, write_demo_data
from execution_layer.readiness import check_readiness
from research_layer.contracts import ResearchRequest


def inputs(tmp_path):
    data = tmp_path / "data"
    write_demo_data(data)
    plan = demo_plan("placeholder", metrics_only=True)
    request = ResearchRequest(
        research_id="readiness-test",
        question="Test readiness",
        universe=plan.universe,
        research_as_of=date(2020, 5, 15),
        splits=plan.splits,
    )
    return data, request


def run(tmp_path, data, request, name="check"):
    service = CsvDataService(data, tmp_path / "cache")
    manifest = service.freeze(research_as_of=request.research_as_of, source_kind="synthetic")
    return check_readiness(service, manifest.snapshot_id, request, tmp_path / name)


def test_complete_coverage_is_not_economic_acceptance(tmp_path):
    data, request = inputs(tmp_path)
    report = run(tmp_path, data, request)
    assert report["status"] == "ready" and report["technical_ready"]
    assert not report["holdout_evaluated"] and report["source_kind"] == "synthetic"


def test_missing_open_and_row_block_without_repair(tmp_path):
    data, request = inputs(tmp_path)
    path = data / "OHLCVolumeMktCap/s10001.csv"
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        header, rows = reader.fieldnames, list(reader)
    rows = [r for r in rows if r["DATE"] != "20200103"]
    next(r for r in rows if r["DATE"] == "20200102")["Adj_Open"] = ""
    # Missing prices in locked dates do not influence this readiness decision.
    next(r for r in rows if r["DATE"] == "20200602")["Adj_Close"] = "invalid-holdout"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)
    before = path.read_bytes()
    report = run(tmp_path, data, request)
    assert report["status"] == "blocked" and report["affected_assets"] == 1
    assert report["gap_counts"] == {"missing_open": 1, "missing_row": 1}
    assert path.read_bytes() == before


def test_changed_source_is_invalid_even_if_gap_free(tmp_path):
    data, request = inputs(tmp_path)
    service = CsvDataService(data, tmp_path / "cache")
    manifest = service.freeze(research_as_of=request.research_as_of, source_kind="synthetic")
    path = data / "OHLCVolumeMktCap/s10001.csv"
    path.write_bytes(path.read_bytes() + b"\n")
    report = check_readiness(service, manifest.snapshot_id, request, tmp_path / "check")
    assert report["status"] == "invalid" and not report["technical_ready"]


async def test_workflow_stops_before_model_generation_on_gaps(tmp_path):
    from research_layer.mock import MockProvider
    from research_layer.runtime import RunLimits
    from research_layer.workflow import execute_workflow

    data, request = inputs(tmp_path)
    path = data / "OHLCVolumeMktCap/s10001.csv"
    text = path.read_text()
    # A member price file is absent: preserve membership and let the gate report missing rows.
    path.rename(path.with_suffix(".backup"))
    assert text
    result = await execute_workflow(
        request,
        MockProvider(metrics_only=True),
        RunLimits(),
        tmp_path / "workflow",
        data,
        code_commit="a" * 40,
        code_dirty=True,
        source_kind="synthetic",
        history_index=tmp_path / "index.sqlite3",
    )
    assert result.stop_reason == "data_not_ready" and result.calls == 0
    assert result.execution_attempts == 0
    from research_layer.history import HistoryIndex

    assert HistoryIndex(tmp_path / "index.sqlite3").summary() == {"data_blocked": 1}
