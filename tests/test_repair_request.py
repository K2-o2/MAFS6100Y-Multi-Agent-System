import csv
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from test_readiness import inputs

from execution_layer.data import CsvDataService
from execution_layer.demo import demo_plan
from execution_layer.readiness import check_readiness
from execution_layer.repair_request import prepare_repair_request


def broken_source(tmp_path):
    data, request = inputs(tmp_path)
    price = data / "OHLCVolumeMktCap/s10001.csv"
    with price.open(newline="") as stream:
        reader = csv.DictReader(stream)
        header, rows = reader.fieldnames, list(reader)
    rows = [r for r in rows if r["DATE"] not in {"20200103", "20200515"}]
    next(r for r in rows if r["DATE"] == "20200102")["Adj_Open"] = ""
    next(r for r in rows if r["DATE"] == "20200317")["Adj_MktCap"] = ""
    with price.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)
    service = CsvDataService(data, tmp_path / "cache")
    frozen = service.freeze(research_as_of=request.research_as_of, source_kind="synthetic")
    check_readiness(
        service, frozen.snapshot_id, request, tmp_path / "report", required_fields=("market_cap",)
    )
    return data, price, tmp_path / "report/report.json"


def test_source_request_classifies_boundaries_without_changing_source(tmp_path):
    data, price, report = broken_source(tmp_path)
    archive = tmp_path / "original.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        for path in data.rglob("*.csv"):
            zipped.write(path, "data/" + path.relative_to(data).as_posix())
    before = price.read_bytes()
    result = prepare_repair_request(data, report, tmp_path / "request", archive=archive)
    assert result["repairs_applied"] == 0 and price.read_bytes() == before
    assert result["categories"] == {
        "missing_field": 2,
        "interior_missing_row": 1,
        "after_last_observation": 1,
    }
    assert not result["backup_comparison"]["has_different_backup_files"]
    assert result["backup_comparison"]["matching_files"] == 22
    assert (tmp_path / "request/permnos.txt").read_text().strip() == "10001"
    with (tmp_path / "request/gap-review.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert next(r for r in rows if r["date"] == "2020-05-15")["next_observation"] == ""


def test_source_and_gap_report_identity_must_match(tmp_path):
    data, price, report = broken_source(tmp_path)
    with price.open("a") as stream:
        stream.write("\n")
    with pytest.raises(ValueError, match="source changed"):
        prepare_repair_request(data, report, tmp_path / "changed")
    with report.with_name("gaps.csv").open("a") as stream:
        stream.write("tampered\n")
    with pytest.raises(ValueError, match="hash mismatch"):
        prepare_repair_request(data, report, tmp_path / "tampered")


def test_fixed_recheck_stops_before_execution_by_default(tmp_path):
    data, _, _ = broken_source(tmp_path)
    plan = tmp_path / "plan.json"
    plan.write_text(demo_plan("placeholder", metrics_only=True).model_dump_json())
    output = tmp_path / "recheck"
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve().parents[1] / "tools/recheck_fixed_factor.py"),
            "--plan",
            str(plan),
            "--data-root",
            str(data),
            "--output",
            str(output),
            "--source-kind",
            "synthetic",
            "--code-commit",
            "a" * 40,
            "--code-state",
            "dirty",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 1, result.stderr
    verification = json.loads((output / "verification.json").read_text())
    assert verification["status"] == "data_not_ready" and verification["execution"] == {}
    assert not verification["scope"]["research_candidate"]
    assert not (output / "engineering-package.zip").exists()
