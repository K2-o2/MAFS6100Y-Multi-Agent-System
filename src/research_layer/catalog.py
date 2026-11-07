"""Compatibility entry point for the read-only US inventory.

The implementation lives in :mod:`research_layer.us_data`: metadata, one sampled CSV header and
point-in-time membership counts, never price rows. It is not member B's audited data service.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from .contracts import EvidencePacket
from .us_data import COLUMN_MAP, LIMITATIONS, REQUIRED_FILES, build_evidence

__all__ = ["COLUMN_MAP", "LIMITATIONS", "REQUIRED_FILES", "inventory"]


def inventory(root: Path, research_as_of: date) -> EvidencePacket:
    """Build a development-only EvidencePacket from local file metadata."""
    return build_evidence(root, research_as_of)
