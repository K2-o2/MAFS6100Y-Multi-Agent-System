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
        self._frontier: dict[str, dict] = {}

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

    def _measure(
        self, request: ResearchRequest, expression: str, holding: int, direction: str
    ) -> dict:
        from sandbox.polars_engine import evaluate_window

        panel = self._load(request)
        result = {"holding": holding, "windows": {}}
        for name, period in (
            ("train", request.splits.train),
            ("validation", request.splits.validation),
        ):
            report = evaluate_window(
                panel,
                expression,
                start=period.start,
                end=period.end,
                direction=direction,
                lag=1,
                holding=holding,
                cost_bps=30,
            )
            result["windows"][name] = {
                "rank_ic": report["metrics"]["rank_ic"],
                "ic_ir": report["metrics"]["ic_ir"],
                "signal_dates": report["n_signal_dates"],
            }
        return result

    @staticmethod
    def _variants(hypothesis: Hypothesis):
        expr = hypothesis.conceptual_expression
        direction = hypothesis.direction
        overlays = (
            "rank(-close)",
            "rank(-mean(close, 20) / mean(close, 60))",
            "rank(-std(close, 20) / mean(close, 20))",
            "rank(-volume / mean(volume, 20))",
            "rank(-return(close, 40))",
            "rank(1 / (volume * close))",
        )
        for holding in (5, 10, 20):
            yield expr, holding, direction, "horizon"
        for holding in (5, 10, 20):
            for overlay in overlays:
                yield (
                    f"0.5 * rank(({expr})) + 0.5 * {overlay}",
                    holding,
                    direction,
                    f"blend {overlay.split('(')[0]}",
                )
        # Indicator/complexity probes ported from the reference operator catalog.
        j = "kdj(high, low, close, 20, 'j')"
        kdj_core = (
            f"(0.5 + rank((({j}) - min({j}, 20)) / "
            f"(max({j}, 20) - min({j}, 20) + 1e-8))) * (1 - rank(mean(volume, 5)))"
        )
        indicators = (
            "rank(-rsi(close, 14))",
            "rank(-boll_pctb(close, 20, 2))",
            "rank(-ts_rank(macd(close, 12, 26, 9, 'dea'), 126))",
            "rank(-ts_rank(close, 120))",
            kdj_core,
        )
        for holding in (10, 20):
            for indicator in indicators:
                yield indicator, holding, "positive", "indicator"
                yield (
                    f"0.5 * rank(({expr})) + 0.5 * rank(({indicator}))",
                    holding,
                    direction,
                    "current + indicator",
                )
        # Reference-library motifs adapted to fields that actually exist here.
        for holding in (10, 20):
            yield (
                "rank(-close) * (0.5 + 0.5 * rank(-return(close, 40)))",
                holding,
                "positive",
                "low-price x 40d reversal",
            )
            yield (
                "0.5 * rank(-close) + 0.5 * rank(-mean(close, 20) / mean(close, 60))",
                holding,
                "positive",
                "low-price + trend",
            )
            yield (
                "(1 - rank(volume / mean(volume, 20))) * (0.5 + 0.5 * rank(-return(close, 5)))",
                holding,
                "positive",
                "quiet reversal",
            )
            yield (
                "neutralize(rank(-return(close, 20)), rank(market_cap))",
                holding,
                "positive",
                "reversal x size control",
            )

    def __call__(self, hypothesis: Hypothesis, request: ResearchRequest) -> dict:
        key = (
            hypothesis.conceptual_expression,
            hypothesis.holding_period_days,
            hypothesis.direction,
        )
        if key in self._cache:
            return self._cache[key]
        try:
            result = self._measure(
                request,
                hypothesis.conceptual_expression,
                hypothesis.holding_period_days,
                hypothesis.direction,
            )
            result["target"] = {
                "train_rank_ic": TARGET_TRAIN_IC,
                "validation_rank_ic": TARGET_VALIDATION_IC,
            }
            probes = []
            seen = {
                (
                    hypothesis.conceptual_expression,
                    hypothesis.holding_period_days,
                    hypothesis.direction,
                )
            }
            for expression, holding, direction, motif in self._variants(hypothesis):
                probe_key = (expression, holding, direction)
                if probe_key in seen:
                    continue
                seen.add(probe_key)
                try:
                    report = self._measure(request, expression, holding, direction)
                except Exception:  # noqa: BLE001 - a broken probe must not break the round
                    continue
                probes.append(
                    {
                        "expression": expression,
                        "holding": holding,
                        "direction": direction,
                        "motif": motif,
                        **report["windows"],
                    }
                )
            for probe in probes:
                self._frontier[probe["expression"]] = probe
            probes.sort(
                key=lambda row: (
                    row["train"]["rank_ic"] >= TARGET_TRAIN_IC
                    and row["validation"]["rank_ic"] >= TARGET_VALIDATION_IC,
                    row["validation"]["rank_ic"] >= TARGET_VALIDATION_IC,
                    row["train"]["rank_ic"],
                ),
                reverse=True,
            )
            result["search_probes"] = probes[:6]
            result["frontier"] = sorted(
                self._frontier.values(),
                key=lambda row: (
                    row["train"]["rank_ic"] >= TARGET_TRAIN_IC
                    and row["validation"]["rank_ic"] >= TARGET_VALIDATION_IC,
                    row["train"]["rank_ic"],
                ),
                reverse=True,
            )[:8]
            result["incumbent"] = result["frontier"][0] if result["frontier"] else None
        except Exception as exc:  # noqa: BLE001 - invalid formulas must not crash the debate
            result = {"error": f"{type(exc).__name__}: {exc}"}
        self._cache[key] = result
        return result
