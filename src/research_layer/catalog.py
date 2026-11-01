"""Cheap local inventory, not member B's data service. Reads file headers, never price rows."""

from __future__ import annotations

import csv
import hashlib
import json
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
REQUIRED_FILES = (
    "MASTER_UNIVERSE_sp500_membership_extended_asOf20260930_v2.csv",
    "SPY_OHLCVolume_upTo20260930.csv",
    "permno_to_ticker_mapping.csv",
    "security_master_with_provisional_classifications.csv",
    "sp500_stocks_universe_20000101_20260930.csv",
)
LIMITATIONS = (
    "Metadata only: no predictive effect, return statistic or backtest has been observed.",
    "The snapshot contains data after research_as_of; execution must filter dates before use.",
    "Historical membership intervals need point-in-time filtering; a static list is insufficient.",
    "Sector classifications are provisional; availability dates and mappings need auditing by B.",
    "Adjusted price/volume conventions, market-cap units and corporate actions are unverified.",
    "SPY is raw CRSP-style data with a different schema; B must validate returns and adjustments.",
)


def inventory(root: Path, research_as_of: date) -> EvidencePacket:
    root = root.resolve(strict=True)
    price_dir = root / "OHLCVolumeMktCap"
    prices = sorted(price_dir.glob("s[0-9]*.csv"))
    if not prices:
        raise ValueError("OHLCVolumeMktCap contains no s<PERMNO>.csv files")
    all_paths = [root / name for name in REQUIRED_FILES] + prices
    metadata = []
    for p in all_paths:
        stat = p.stat()
        metadata.append((p.relative_to(root).as_posix(), stat.st_size, stat.st_mtime_ns))
    # Metadata fingerprint is inexpensive and intentionally not a cryptographic content checksum.
    snapshot = "metadata-" + hashlib.sha256(json.dumps(metadata).encode()).hexdigest()[:24]
    with prices[0].open(newline="", encoding="utf-8-sig") as handle:
        columns = next(csv.reader(handle))
    if not {"TICKER", "DATE", *COLUMN_MAP} <= set(columns):
        raise ValueError("unexpected sample price CSV schema")
    return EvidencePacket(
        snapshot_id=snapshot,
        available_fields=tuple(COLUMN_MAP.values()),
        items=(
            EvidenceItem(
                evidence_id="local-price-schema",
                source="OHLCVolumeMktCap/s*.csv",
                summary=f"Inventory: {len(prices)} files. One sampled header: {columns}.",
                available_at=research_as_of,
                kind="metadata",
            ),
            EvidenceItem(
                evidence_id="local-reference-files",
                source="data/",
                summary="Reference files present: " + ", ".join(REQUIRED_FILES),
                available_at=research_as_of,
                kind="metadata",
            ),
        ),
        limitations=LIMITATIONS,
    )
