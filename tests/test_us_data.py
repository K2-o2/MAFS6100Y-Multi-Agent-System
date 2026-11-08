"""Tests for the read-only US inventory: PIT membership counts, hashing and privacy boundaries."""

from datetime import date

from research_layer.us_data import (
    MEMBERSHIP_FILE,
    PRICE_DIR,
    REQUIRED_FILES,
    SPY_FILE,
    build_evidence,
)

HEADER = "TICKER,DATE,Adj_Open,Adj_High,Adj_Low,Adj_Close,Adj_Volume,Adj_MktCap\n"
MEMBERSHIP_HEADER = "permno,start_date,end_date\n"


def make_dataset(tmp_path):
    (tmp_path / PRICE_DIR).mkdir()
    for name in (MEMBERSHIP_FILE, SPY_FILE):
        (tmp_path / name).write_text(
            MEMBERSHIP_HEADER
            if name == MEMBERSHIP_FILE
            else "PERMNO,DlyCalDt,DlyClose\n84398,2000-01-03,145.4\n"
        )
    for name in REQUIRED_FILES:
        if not (tmp_path / name).exists():
            (tmp_path / name).write_text("placeholder\n")
    (tmp_path / PRICE_DIR / "s10001.csv").write_text(HEADER + "SECRET_ROW,1,2,3,4,5,6,7\n")
    (tmp_path / PRICE_DIR / "s10002.csv").write_text(HEADER + "SECRET_ROW,1,2,3,4,5,6,7\n")
    return tmp_path


def test_pit_membership_and_price_join(tmp_path):
    root = make_dataset(tmp_path)
    (root / MEMBERSHIP_FILE).write_text(
        MEMBERSHIP_HEADER
        + "10001,2019-01-01,2024-01-01\n"
        + "s10002,2020-01-01,2024-01-01\n"
        + "10003,2022-01-01,2024-01-01\n"
    )
    packet = build_evidence(root, date(2021, 12, 1))
    assert packet.snapshot_id.startswith("content-")
    assert "SECRET_ROW" not in packet.model_dump_json()
    item = next(i for i in packet.items if i.evidence_id == "us-membership-profile")
    assert "2 members as of 2021-12-01" in item.summary
    assert "2 have a price file" in item.summary
    assert "2021:2" in item.summary


def test_snapshot_changes_when_membership_content_changes(tmp_path):
    root = make_dataset(tmp_path)
    (root / MEMBERSHIP_FILE).write_text(MEMBERSHIP_HEADER + "10001,2019-01-01,2021-06-30\n")
    first = build_evidence(root, date(2021, 12, 1))
    (root / MEMBERSHIP_FILE).write_text(
        MEMBERSHIP_HEADER + "10001,2019-01-01,2021-06-30\n10002,2020-01-01,2024-01-01\n"
    )
    assert build_evidence(root, date(2021, 12, 1)).snapshot_id != first.snapshot_id


def test_missing_membership_file_still_yields_schema_evidence(tmp_path):
    root = make_dataset(tmp_path)
    (root / MEMBERSHIP_FILE).unlink()
    packet = build_evidence(root, date(2021, 12, 1))
    ids = {item.evidence_id for item in packet.items}
    assert "us-price-schema" in ids
    assert "us-membership-profile" not in ids
    assert "membership intervals" in " ".join(packet.limitations)


def test_missing_price_files_are_rejected(tmp_path):
    (tmp_path / PRICE_DIR).mkdir()
    try:
        build_evidence(tmp_path, date(2021, 12, 1))
    except ValueError as exc:
        assert "s<PERMNO>" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("empty price directory must be rejected")
