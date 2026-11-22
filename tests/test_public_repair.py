import csv
import json
import math
from datetime import UTC, datetime

import pytest
from test_readiness import inputs

from execution_layer.data import CsvDataService, parse_date
from execution_layer.public_repair import (
    POLICY_V1,
    PublicSourceError,
    apply_repairs,
    archived_csv_quotes,
    check_overlap,
    corroborated_open,
    repair_open,
    repair_row,
    yahoo_quotes,
)
from execution_layer.readiness import check_readiness
from execution_layer.repair_request import file_hash


def source_rows(data):
    path = data / "OHLCVolumeMktCap/s10001.csv"
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        header, rows = reader.fieldnames, list(reader)
    local = {parse_date(row["DATE"]): row for row in rows}
    quotes = {
        day: {
            **{
                field: float(row["Adj_" + field.title()]) * 4
                for field in ("open", "high", "low", "close")
            },
            "adjclose": float(row["Adj_Close"]) * 2,
            "volume": float(row["Adj_Volume"]),
        }
        for day, row in local.items()
    }
    return path, header, rows, local, quotes


def test_price_scale_conversion_and_wrong_history_rejection(tmp_path):
    data, _ = inputs(tmp_path)
    _, _, _, local, quotes = source_rows(data)
    assert check_overlap(local, quotes)["return_correlation"] == pytest.approx(1)
    day = sorted(local)[35]
    expected = float(local[day]["Adj_Open"])
    local[day]["Adj_Open"] = ""
    patch, evidence = repair_open(local[day], quotes[day])
    assert patch["Adj_Open"] == pytest.approx(expected)
    assert evidence["scale"] == pytest.approx(0.25)
    quotes[day]["high"] *= 1.05
    with pytest.raises(PublicSourceError, match="ratios_conflict"):
        repair_open(local[day], quotes[day])
    for i, row in enumerate(quotes.values()):
        row["adjclose"] *= math.exp(0.02 * math.sin(i))
    with pytest.raises(PublicSourceError, match="does_not_match"):
        check_overlap(local, quotes)


def test_corroboration_requires_two_observed_opens_and_preserves_bar(tmp_path):
    data, _ = inputs(tmp_path)
    _, _, _, local, quotes = source_rows(data)
    day = sorted(local)[35]
    expected = float(local[day]["Adj_Open"])
    first, second = dict(quotes[day]), dict(quotes[day])
    first["high"] *= 1.05
    with pytest.raises(PublicSourceError, match="ratios_conflict"):
        repair_open(local[day], first)
    values, evidence = corroborated_open(local[day], first, second)
    assert values["Adj_Open"] == pytest.approx(expected)
    assert not evidence["original_nonmissing_fields_overwritten"]
    second["open"] *= 1.001
    with pytest.raises(PublicSourceError, match="opens_disagree"):
        corroborated_open(local[day], first, second)


def test_archive_formats_preserve_actual_open_and_cutoff():
    raw = (
        b"Date,Open,High,Low,Close,Volume,Adj Close\n"
        b"2020-01-02,10,11,9,10.5,100,9.5\n2023-01-02,50,51,49,50,100,50\n"
    )
    quotes = archived_csv_quotes(
        raw, symbol="TST", cutoff=parse_date("2022-12-01"), source_format="yahoo_archived_csv"
    )
    assert len(quotes) == 1
    assert quotes[parse_date("2020-01-02")]["open"] == 10
    assert quotes[parse_date("2020-01-02")]["adjclose"] == 9.5
    with pytest.raises(PublicSourceError, match="ticker_mismatch"):
        archived_csv_quotes(
            b"ticker,date,open,high,low,close,volume,adj_close\nWRONG,2020-01-02,10,11,9,10,100,10\n",
            symbol="TST",
            cutoff=parse_date("2022-12-01"),
            source_format="quandl_wiki_csv",
        )


def test_row_reconstruction_requires_two_consistent_anchors(tmp_path):
    data, _ = inputs(tmp_path)
    _, _, _, local, quotes = source_rows(data)
    day = sorted(local)[40]
    original = local.pop(day)
    patch, _ = repair_row(day, local, quotes)
    assert patch["Adj_Close"] == pytest.approx(float(original["Adj_Close"]))
    assert patch["Adj_MktCap"] is None
    quotes[day]["adjclose"] *= 1.1
    with pytest.raises(PublicSourceError, match="factor_outlier"):
        repair_row(day, local, quotes)
    quotes[day]["adjclose"] /= 1.1
    with pytest.raises(PublicSourceError, match="two_sided"):
        repair_row(max(quotes), {d: r for d, r in local.items() if d < max(quotes)}, quotes)
    after = min(d for d in local if d > day)
    quotes[after]["adjclose"] *= 1.01
    with pytest.raises(PublicSourceError, match="scales_disagree"):
        repair_row(day, local, quotes)


def test_open_definition_difference_is_reported_but_hlc_must_match(tmp_path):
    data, _ = inputs(tmp_path)
    _, _, _, local, quotes = source_rows(data)
    for row in quotes.values():
        row["open"] *= 1.01
    with pytest.raises(PublicSourceError, match="does_not_match"):
        check_overlap(local, quotes, policy=POLICY_V1)
    result = check_overlap(local, quotes)
    assert result["hlc_agreement_fraction"] == 1
    assert result["complete_bar_agreement_fraction"] == 0
    assert not result["open_anchor_gates_enforced"]
    for row in quotes.values():
        row["high"] *= 1.03
    with pytest.raises(PublicSourceError, match="does_not_match"):
        check_overlap(local, quotes)


def test_cached_repair_preserves_originals_cutoff_and_traceability(tmp_path):
    data, request = inputs(tmp_path)
    path, header, rows, local, quotes = source_rows(data)
    target = parse_date("20200116")
    local[target]["Adj_Open"] = ""
    missing = parse_date("20200117")
    rows = [r for r in rows if parse_date(r["DATE"]) != missing]
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)
    mapping = data / "permno_to_ticker_mapping.csv"
    mapping.write_text("PERMNO,Ticker\ns10001,TST\n")
    frozen = CsvDataService(data, tmp_path / "cache").freeze(
        research_as_of=request.research_as_of, source_kind="synthetic"
    )
    service = CsvDataService(data, tmp_path / "cache")
    check_readiness(service, frozen.snapshot_id, request, tmp_path / "readiness")
    days = sorted(quotes)
    raw = {
        "chart": {
            "result": [
                {
                    "meta": {"symbol": "TST", "currency": "USD", "instrumentType": "EQUITY"},
                    "timestamp": [
                        int(datetime.combine(d, datetime.min.time(), UTC).timestamp()) for d in days
                    ],
                    "indicators": {
                        "quote": [
                            {
                                k: [quotes[d][k] for d in days]
                                for k in ("open", "high", "low", "close", "volume")
                            }
                        ],
                        "adjclose": [{"adjclose": [quotes[d]["adjclose"] for d in days]}],
                    },
                }
            ]
        }
    }
    cache = tmp_path / "online"
    cache.mkdir()
    source = cache / "s10001.json"
    source.write_text(json.dumps(raw))
    (cache / "fetch-summary.json").write_text(
        json.dumps(
            [
                {
                    "asset": "s10001",
                    "symbol": "TST",
                    "status": "downloaded",
                    "url": "https://example.test/history",
                    "sha256": file_hash(source),
                    "mapping_source_sha256": file_hash(mapping),
                    "research_as_of": request.research_as_of.isoformat(),
                }
            ]
        )
    )
    assert (
        max(yahoo_quotes(source.read_bytes(), symbol="TST", cutoff=request.research_as_of))
        <= request.research_as_of
    )
    before = path.read_bytes()
    repaired = tmp_path / "repaired"
    result = apply_repairs(
        data, tmp_path / "readiness/report.json", cache, repaired, tmp_path / "audit"
    )
    assert path.read_bytes() == before and result["original_data_unchanged"]
    assert result["resolved_original_gap_items"] == 2
    assert result["repaired_snapshot_id"] != result["original_snapshot_id"]
    assert (repaired / ".repair-provenance.json").is_file()
    revised = CsvDataService(repaired, tmp_path / "newcache")
    manifest = revised.freeze(research_as_of=request.research_as_of, source_kind="synthetic")
    assert check_readiness(revised, manifest.snapshot_id, request, tmp_path / "newcheck")[
        "technical_ready"
    ]
