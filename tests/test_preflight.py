"""Data readiness is a deterministic summary of known evidence gaps."""

from datetime import date

from research_layer.contracts import EvidenceItem, EvidencePacket
from research_layer.preflight import data_readiness
from research_layer.us_data import LIMITATIONS


def packet(limitations: tuple[str, ...]) -> EvidencePacket:
    return EvidencePacket(
        snapshot_id="test-snapshot",
        available_fields=("open", "high", "low", "close", "volume", "market_cap"),
        items=(
            EvidenceItem(
                evidence_id="e1",
                source="test",
                summary="metadata",
                available_at=date(2020, 1, 1),
                kind="metadata",
            ),
        ),
        limitations=limitations,
    )


def test_us_limitations_produce_named_flags():
    readiness = data_readiness(packet(LIMITATIONS))
    flags = set(readiness["flags"])
    assert "adjusted_prices_unverified" in flags
    assert "membership_endpoint_unverified" in flags
    assert "delisting_returns_absent" in flags
    assert "cost_fields_absent" in flags
    assert "benchmark_schema_mismatch" in flags
    assert "post_cutoff_rows_present" in flags
    assert readiness["notes"]["cost_fields_absent"]


def test_clean_packet_has_no_flags():
    readiness = data_readiness(packet(("Synthetic schema-only evidence.",)))
    assert readiness["flags"] == []
