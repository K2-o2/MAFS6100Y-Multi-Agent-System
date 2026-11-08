"""Evaluator selection: Polars when installed, otherwise the reference Python engine."""

from __future__ import annotations

import os

FORCE_PYTHON = os.environ.get("SANDBOX_ENGINE", "").lower() == "python"
if FORCE_PYTHON:
    from .engine import evaluate_window

    ENGINE_NAME = "python"
else:
    try:
        from .polars_engine import evaluate_window

        ENGINE_NAME = "polars"
    except ImportError:  # pragma: no cover - exercised only without the optional extra
        from .engine import evaluate_window

        ENGINE_NAME = "python"

__all__ = ["ENGINE_NAME", "evaluate_window"]
