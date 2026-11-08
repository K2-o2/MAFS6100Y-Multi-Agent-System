"""Read-only US equity evidence builder for development.

This is not member B's data service. It reads file metadata, one CSV header and the point-in-time
membership intervals, and never loads a price panel or computes a return. The resulting
EvidencePacket supports research design; it never claims an empirical result.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .contracts import EvidenceItem, EvidencePacket

COLUMN_MAP = {
    "Adj_Open": "open",
    "Adj_High": "high",
    "Adj_Low": "low",
    "Adj_Close": "close",
    "Adj_Volume": "volume",
    "Adj_MktCap": "market_cap",
}
PRICE_DIR = "OHLCVolumeMktCap"
MEMBERSHIP_FILE = "MASTER_UNIVERSE_sp500_membership_extended_asOf20260930_v2.csv"
SPY_FILE = "SPY_OHLCVolume_upTo20260930.csv"
MAPPING_FILE = "permno_to_ticker_mapping.csv"
SECURITY_FILE = "security_master_with_provisional_classifications.csv"
UNIVERSE_FILE = "sp500_stocks_universe_20000101_20260930.csv"
REQUIRED_FILES = (
    MEMBERSHIP_FILE,
    SPY_FILE,
    MAPPING_FILE,
    SECURITY_FILE,
    UNIVERSE_FILE,
)
METADATA_PREFIX = "metadata-"
CONTENT_PREFIX = "content-"
EARLIEST_MEMBERSHIP_YEAR = 2000

LIMITATIONS = (
    "Metadata only: no predictive effect, return statistic or backtest has been observed.",
    "The snapshot contains data after research_as_of; execution must filter dates before use.",
    "Historical membership intervals need point-in-time filtering; a static list is insufficient.",
    "Sector classifications are provisional; availability dates and mappings need auditing by B.",
    "Adjusted price/volume conventions, market-cap units and corporate actions are unverified.",
    "SPY is raw CRSP-style data with a different schema; B must validate returns and adjustments.",
    "No spread, commission, borrow or capacity fields are supplied; cost assumptions are "
    "external and unaudited.",
    "Membership intervals are matched inclusively on start_date and end_date; the exact endpoint "
    "convention and revision history are unverified.",
    "File identity is content-hashed for the reference files only; price files are fingerprinted "
    "by path and size, so B must publish the audited snapshot identifier.",
    "Delisting returns, missing prices and share-count changes are not audited here.",
)


@dataclass(frozen=True)
class MembershipProfile:
    intervals: int
    assets: int
    active_on_as_of: int
    active_with_price_file: int
    first_start: date | None
    last_end: date | None
    per_year: tuple[tuple[int, int], ...]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_header(path: Path) -> list[str]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return next(csv.reader(handle))


def _parse_date(value: str | None) -> date | None:
    if value is None:
        return None
    text = value.strip()
    if not text or text.upper() in {"NA", "N/A", "NULL"}:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _price_file_for(permno: str) -> str:
    """Price files use an s-prefixed PERMNO (s10078.csv); membership rows use the bare number."""
    bare = permno[1:] if permno[:1] in {"s", "S"} and permno[1:].isdigit() else permno
    return f"s{bare}.csv" if bare.isdigit() else f"{bare}.csv"


def _membership_profile(path: Path, as_of: date, price_names: set[str]) -> MembershipProfile | None:
    if not path.is_file():
        return None
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"permno", "start_date", "end_date"} <= set(
            reader.fieldnames
        ):
            return None
        rows: list[tuple[str, date | None, date | None]] = []
        for row in reader:
            permno = (row.get("permno") or "").strip()
            start = _parse_date(row.get("start_date"))
            if not permno or start is None:
                continue
            rows.append((permno, start, _parse_date(row.get("end_date"))))
    if not rows:
        return None
    active = [
        permno for permno, start, end in rows if start <= as_of and (end is None or as_of <= end)
    ]
    starts = [start for _, start, _ in rows]
    ends = [end for _, _, end in rows if end is not None]
    first_year = max(EARLIEST_MEMBERSHIP_YEAR, min(starts).year)
    per_year = []
    for year in range(first_year, as_of.year + 1):
        point = as_of if year == as_of.year else date(year, 12, 31)
        count = sum(1 for _, start, end in rows if start <= point and (end is None or point <= end))
        per_year.append((year, count))
    return MembershipProfile(
        intervals=len(rows),
        assets=len({permno for permno, _, _ in rows}),
        active_on_as_of=len(set(active)),
        active_with_price_file=sum(
            1 for permno in set(active) if _price_file_for(permno) in price_names
        ),
        first_start=min(starts),
        last_end=max(ends) if ends else None,
        per_year=tuple(per_year),
    )


def _snapshot_id(root: Path, prices: list[Path]) -> str:
    """Content-bound for reference files; path+size for price files, which are never read."""
    records: list[list[object]] = []
    for name in REQUIRED_FILES:
        path = root / name
        if path.is_file():
            records.append(["reference", name, path.stat().st_size, _sha256_file(path)])
        else:
            records.append(["missing", name])
    for path in prices:
        records.append(["price", path.relative_to(root).as_posix(), path.stat().st_size])
    digest = hashlib.sha256(json.dumps(records, separators=(",", ":")).encode()).hexdigest()
    return f"{CONTENT_PREFIX}{digest[:24]}"


def build_evidence(root: Path, research_as_of: date) -> EvidencePacket:
    root = root.resolve(strict=True)
    price_dir = root / PRICE_DIR
    prices = sorted(price_dir.glob("s[0-9]*.csv"))
    if not prices:
        raise ValueError(f"{PRICE_DIR} contains no s<PERMNO>.csv files")
    columns = _read_header(prices[0])
    if not {"TICKER", "DATE", *COLUMN_MAP} <= set(columns):
        raise ValueError("unexpected sample price CSV schema")
    price_names = {path.name for path in prices}
    total_mib = sum(path.stat().st_size for path in prices) / 2**20
    membership = _membership_profile(root / MEMBERSHIP_FILE, research_as_of, price_names)
    items: list[EvidenceItem] = [
        EvidenceItem(
            evidence_id="us-price-schema",
            source=f"{PRICE_DIR}/s*.csv",
            summary=(
                f"Inventory: {len(prices)} PERMNO files, {total_mib:.1f} MiB. "
                f"Sample header: {columns}. Available normalised fields: "
                f"{sorted(COLUMN_MAP.values())}."
            ),
            available_at=research_as_of,
            kind="metadata",
        ),
        EvidenceItem(
            evidence_id="us-reference-files",
            source="data/",
            summary="Content-hashed reference files: " + ", ".join(REQUIRED_FILES),
            available_at=research_as_of,
            kind="metadata",
        ),
    ]
    if membership is not None:
        yearly = ", ".join(f"{year}:{count}" for year, count in membership.per_year)
        items.append(
            EvidenceItem(
                evidence_id="us-membership-profile",
                source=MEMBERSHIP_FILE,
                summary=(
                    f"Point-in-time membership intervals: {membership.intervals} rows, "
                    f"{membership.assets} distinct PERMNOs, {membership.active_on_as_of} members "
                    f"as of {research_as_of.isoformat()}, of which "
                    f"{membership.active_with_price_file} have a price file. "
                    f"Interval range {membership.first_start} to {membership.last_end}. "
                    f"Membership counts by year end: {yearly}."
                ),
                available_at=research_as_of,
                kind="metadata",
            )
        )
    spy = root / SPY_FILE
    if spy.is_file():
        spy_columns = _read_header(spy)
        items.append(
            EvidenceItem(
                evidence_id="us-benchmark-schema",
                source=SPY_FILE,
                summary=(
                    f"SPY reference file, {spy.stat().st_size / 2**20:.1f} MiB, "
                    f"{len(spy_columns)} raw CRSP columns; schema differs from the PERMNO panel."
                ),
                available_at=research_as_of,
                kind="metadata",
            )
        )
    return EvidencePacket(
        snapshot_id=_snapshot_id(root, prices),
        available_fields=tuple(COLUMN_MAP.values()) + ("industry", "sector"),
        items=tuple(items),
        limitations=LIMITATIONS,
    )
