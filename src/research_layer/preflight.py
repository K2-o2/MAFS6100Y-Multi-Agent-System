"""Deterministic data-readiness flags shared by C4 and C1.

The challenger should not rediscover the same evidence gaps for every candidate. A small,
deterministic preflight turns the packet's limitations into named flags that both roles receive.
It is not a data audit and does not claim any observation.
"""

from __future__ import annotations

from .contracts import EvidencePacket

FLAG_NOTES = {
    "adjusted_prices_unverified": (
        "Only adjusted prices are inventoried; the adjustment method and corporate actions are "
        "unverified, so a raw-price comparison is unavailable."
    ),
    "membership_endpoint_unverified": (
        "Historical membership intervals have unverified endpoint and revision conventions."
    ),
    "delisting_returns_absent": (
        "Delisting returns and delisted-name handling are not available or audited."
    ),
    "cost_fields_absent": (
        "No spread, commission, borrow or capacity fields are supplied; cost models must be "
        "externally assumed."
    ),
    "benchmark_schema_mismatch": (
        "The benchmark file is raw CRSP-style data whose schema differs from the asset panel."
    ),
    "post_cutoff_rows_present": (
        "The snapshot contains rows after research_as_of; execution must filter them."
    ),
    "sector_classification_provisional": (
        "Sector classifications are provisional and their availability dates are unaudited."
    ),
}


def data_readiness(evidence: EvidencePacket) -> dict:
    fields = set(evidence.available_fields)
    text = " ".join(evidence.limitations).lower()
    flags: list[str] = []

    def add(flag: str, condition: bool) -> None:
        if condition and flag not in flags:
            flags.append(flag)

    add("adjusted_prices_unverified", "adjusted" in text or "adjust" in text)
    add(
        "membership_endpoint_unverified",
        "membership" in text and ("unverified" in text or "endpoint" in text),
    )
    add("delisting_returns_absent", "delisting" in text)
    add(
        "cost_fields_absent",
        "cost" in text and not ({"spread", "commission", "borrow", "capacity"} & fields),
    )
    add("benchmark_schema_mismatch", "spy" in text or "benchmark" in text)
    add("post_cutoff_rows_present", "research_as_of" in text or "after research" in text)
    add("sector_classification_provisional", "sector" in text)
    return {
        "flags": flags,
        "notes": {flag: FLAG_NOTES[flag] for flag in flags},
        "available_fields": sorted(fields),
    }
