"""Sandbox metrics fed back into the C3/C4 debate loop.

This is a research diagnostic, not a C7 verdict: train/validation are the only windows exposed,
and the target is explicit. The evaluator is optional so offline Mock runs need no data.
"""

from __future__ import annotations

from pathlib import Path

from .contracts import Hypothesis, ResearchRequest

TARGET_TRAIN_IC = 0.05
TARGET_VALIDATION_IC = 0.03


class SandboxMetricFeedback:
    def __init__(self, data_root: Path, *, max_assets: int = 500):
        self.data_root = data_root
        self.max_assets = max_assets
        self._panel = None
        self._cache: dict[tuple[str, int, str], dict] = {}

    def _load(self, request: ResearchRequest):
        if self._panel is None:
            from sandbox.engine import load_panel

            self._panel = load_panel(
                self.data_root,
                request.splits.train.start,
                request.splits.validation.end,
                lookback=252,
                holding=20,
                lag=1,
                max_assets=self.max_assets,
            )
        return self._panel

    def __call__(self, hypothesis: Hypothesis, request: ResearchRequest) -> dict:
        key = (
            hypothesis.conceptual_expression,
            hypothesis.holding_period_days,
            hypothesis.direction,
        )
        if key in self._cache:
            return self._cache[key]
        try:
            from sandbox.polars_engine import evaluate_window

            panel = self._load(request)
            result = {"holding": hypothesis.holding_period_days, "windows": {}}
            for name, period in (
                ("train", request.splits.train),
                ("validation", request.splits.validation),
            ):
                report = evaluate_window(
                    panel,
                    hypothesis.conceptual_expression,
                    start=period.start,
                    end=period.end,
                    direction=hypothesis.direction,
                    lag=1,
                    holding=hypothesis.holding_period_days,
                    cost_bps=30,
                )
                result["windows"][name] = {
                    "rank_ic": report["metrics"]["rank_ic"],
                    "ic_ir": report["metrics"]["ic_ir"],
                    "signal_dates": report["n_signal_dates"],
                }
            result["target"] = {
                "train_rank_ic": TARGET_TRAIN_IC,
                "validation_rank_ic": TARGET_VALIDATION_IC,
            }
        except Exception as exc:  # noqa: BLE001 - invalid formulas must not crash the debate
            result = {"error": f"{type(exc).__name__}: {exc}"}
        self._cache[key] = result
        return result
