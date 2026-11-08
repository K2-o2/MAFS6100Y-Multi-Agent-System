"""Small synthetic inputs for independent development, with a locked future holdout."""

from datetime import date

from .contracts import DateRange, EvidenceItem, EvidencePacket, ResearchRequest, TimeSplits


def sample_request() -> ResearchRequest:
    return ResearchRequest(
        research_id="demo-reversal",
        question="Can price-based reversal or continuation justify "
        "a preregistered experiment after independent criticism?",
        universe="Historical S&P 500 members selected by membership intervals on each signal date",
        research_as_of=date(2019, 12, 1),
        splits=TimeSplits(
            train=DateRange(start=date(2000, 1, 1), end=date(2017, 12, 1)),
            validation=DateRange(start=date(2018, 1, 1), end=date(2019, 12, 1)),
            holdout=DateRange(start=date(2020, 1, 1), end=date(2022, 12, 1)),
            decay=DateRange(start=date(2023, 1, 1), end=date(2024, 12, 1)),
        ),
        constraints=(
            "Use only OHLCV and market-cap fields available at the signal date.",
            "Do not inspect or tune against holdout data.",
            "Require point-in-time membership and explicit transaction costs.",
        ),
    )


def sample_evidence() -> EvidencePacket:
    return EvidencePacket(
        snapshot_id="synthetic-v1",
        available_fields=("open", "high", "low", "close", "volume", "market_cap"),
        items=(
            EvidenceItem(
                evidence_id="synthetic-schema",
                source="synthetic fixture",
                summary="Synthetic catalog lists daily price and volume fields only.",
                available_at=date(2019, 12, 1),
                kind="metadata",
            ),
        ),
        limitations=(
            "Synthetic schema-only evidence; no market observations or performance results.",
        ),
    )
