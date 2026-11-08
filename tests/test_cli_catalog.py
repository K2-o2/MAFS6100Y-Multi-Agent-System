import json
import subprocess
import sys
from datetime import date

import pytest

from research_layer.catalog import REQUIRED_FILES, inventory
from research_layer.cli import execute_run
from research_layer.mock import MockProvider
from research_layer.runtime import RunLimits
from research_layer.sample import sample_evidence, sample_request


def test_inventory_only_reads_header_and_fingerprints_metadata(tmp_path):
    (tmp_path / "OHLCVolumeMktCap").mkdir()
    for name in REQUIRED_FILES:
        (tmp_path / name).write_text("header\n")
    price = tmp_path / "OHLCVolumeMktCap" / "s10107.csv"
    price.write_text(
        "TICKER,DATE,Adj_Open,Adj_High,Adj_Low,Adj_Close,Adj_Volume,Adj_MktCap\n"
        "RAW_SECRET_PRICE_ROWS_MUST_NOT_APPEAR\n"
    )
    first = inventory(tmp_path, date(2021, 12, 1))
    second = inventory(tmp_path, date(2021, 12, 1))
    assert first.snapshot_id == second.snapshot_id
    assert "RAW_SECRET" not in first.model_dump_json()
    assert first.available_fields == (
        "open",
        "high",
        "low",
        "close",
        "volume",
        "market_cap",
        "industry",
        "sector",
    )
    price.write_text(price.read_text() + "another row\n")
    assert inventory(tmp_path, date(2021, 12, 1)).snapshot_id != first.snapshot_id


async def test_run_artifacts_failure_and_no_overwrite(tmp_path):
    destination = tmp_path / "success"
    await execute_run(sample_request(), sample_evidence(), MockProvider(), RunLimits(), destination)
    assert (destination / "report.md").is_file()
    assert len(list((destination / "plans").glob("*.json"))) == 2
    with pytest.raises(FileExistsError):
        await execute_run(
            sample_request(), sample_evidence(), MockProvider(), RunLimits(), destination
        )
    failed = tmp_path / "failed"
    with pytest.raises(Exception, match="call budget"):
        await execute_run(
            sample_request(), sample_evidence(), MockProvider(), RunLimits(max_calls=1), failed
        )
    assert json.loads((failed / "failure.json").read_text())["calls"] == 1
    assert (failed / "calls" / "0001-output.json").exists()


def test_cli_smoke(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "research_layer", "demo", "--output", str(tmp_path / "cli")],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "plans_ready" in result.stdout
