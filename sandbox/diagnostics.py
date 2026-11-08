"""Rich factor-report diagnostics adapted from the Factor Lab report page.

The reference evaluator returns headline metrics. This module additionally keeps the daily IC
series, ten quantile summaries (including excess and return percentiles), monthly IC, IC
autocorrelation, non-overlap phase means, Newey-West intervals and coverage. It is intentionally
slower than the Polars metric path; generate it when a factor report is actually needed.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

from .engine import Panel, evaluate, forward_returns, spearman

DEFAULT_QUANTILES = 10


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _average_ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = (position + end) / 2 + 1
        for offset in range(position, end + 1):
            ranks[order[offset]] = average
        position = end + 1
    return ranks


def _percentile_map(values: list[float]) -> dict[float, float]:
    if not values:
        return {}
    ranks = _average_ranks(values)
    count = len(values)
    if count == 1:
        return {values[0]: 0.5}
    return {value: (rank - 1) / (count - 1) for value, rank in zip(values, ranks, strict=True)}


def _acf(values: list[float], max_lag: int) -> list[dict]:
    if len(values) < 3:
        return []
    mean = _mean(values) or 0.0
    total = sum((value - mean) ** 2 for value in values)
    if total <= 0:
        return []
    rows = []
    for lag in range(1, min(max_lag, len(values) - 1) + 1):
        numerator = sum(
            (values[index] - mean) * (values[index - lag] - mean)
            for index in range(lag, len(values))
        )
        rows.append(
            {
                "lag": lag,
                "correlation": numerator / total,
                "ci": 1.96 / math.sqrt(len(values)),
            }
        )
    return rows


def _hac(values: list[float], lag: int) -> dict:
    count = len(values)
    mean = _mean(values)
    if mean is None or count == 0:
        return {"lag": lag, "se": None, "t": None, "ci_low": None, "ci_high": None}
    centered = [value - mean for value in values]
    gamma0 = sum(value * value for value in centered) / count
    long_run = gamma0
    bandwidth = max(lag, 0)
    for offset in range(1, bandwidth + 1):
        gamma = (
            sum(centered[index] * centered[index - offset] for index in range(offset, count))
            / count
        )
        long_run += 2 * (1 - offset / (bandwidth + 1)) * gamma
    if long_run <= 0:
        return {"lag": lag, "se": None, "t": None, "ci_low": None, "ci_high": None}
    standard_error = math.sqrt(long_run / count)
    return {
        "lag": lag,
        "se": standard_error,
        "t": mean / standard_error if standard_error > 0 else None,
        "ci_low": mean - 1.96 * standard_error,
        "ci_high": mean + 1.96 * standard_error,
    }


def build_report(
    panel: Panel,
    expression: str,
    *,
    start: date,
    end: date,
    direction: str = "positive",
    lag: int = 1,
    holding: int = 5,
    cost_bps: float | None = 10.0,
    quantiles: int = DEFAULT_QUANTILES,
) -> dict:
    if quantiles < 2:
        raise ValueError("quantiles must be at least 2")
    values = evaluate(expression, panel.fields, panel.length)
    labels = forward_returns(panel, lag, holding)
    sign = -1.0 if direction == "negative" else 1.0
    daily: list[dict] = []
    quantile_rows: defaultdict[int, list[dict]] = defaultdict(list)
    date_spreads: list[float] = []
    coverage_series: list[dict] = []

    for index, day in enumerate(panel.dates):
        if not start <= day <= end:
            continue
        exit_index = index + lag + holding
        if exit_index >= len(panel.dates) or panel.dates[exit_index] > end:
            continue
        day_labels = labels.get(day)
        if not day_labels:
            continue
        members = panel.membership.get(day) or frozenset(day_labels)
        paired: list[tuple[str, float, float]] = []
        factor_count = 0
        for asset, label in day_labels.items():
            if asset not in members:
                continue
            series = values.get(asset)
            if series is None or series[index] is None:
                continue
            factor_count += 1
            value = series[index] * sign
            if not math.isfinite(value) or not math.isfinite(label):
                continue
            paired.append((asset, float(value), float(label)))
        if len(paired) < max(5, quantiles):
            continue
        universe = [
            float(label)
            for asset, label in day_labels.items()
            if asset in members and math.isfinite(label)
        ]
        universe_mean = _mean(universe)
        percentiles = _percentile_map(universe)
        factors = [item[1] for item in paired]
        targets = [item[2] for item in paired]
        ic = spearman(factors, targets)
        if ic is None:
            continue
        daily.append(
            {
                "date": day.isoformat(),
                "rank_ic": ic,
                "n_pairs": len(paired),
                "n_universe": len(universe),
                "n_factor": factor_count,
            }
        )
        coverage_series.append(
            {
                "date": day.isoformat(),
                "n_universe": len(universe),
                "n_factor": factor_count,
                "n_pairs": len(paired),
            }
        )

        order = sorted(range(len(paired)), key=lambda position: paired[position][1])
        buckets: list[list[tuple[str, float, float]]] = [[] for _ in range(quantiles)]
        for position, item_index in enumerate(order):
            bucket = min(quantiles - 1, position * quantiles // len(paired))
            buckets[bucket].append(paired[item_index])
        day_means: list[float] = []
        for bucket, items in enumerate(buckets, start=1):
            bucket_returns = [item[2] for item in items]
            bucket_mean = _mean(bucket_returns)
            if bucket_mean is None:
                continue
            bucket_percentiles = sorted(
                percentiles[item[2]] for item in items if item[2] in percentiles
            )
            median_percentile = (
                bucket_percentiles[len(bucket_percentiles) // 2] if bucket_percentiles else None
            )
            day_means.append(bucket_mean)
            quantile_rows[bucket].append(
                {
                    "date": day.isoformat(),
                    "quantile": bucket,
                    "n": len(items),
                    "mean_forward_return": bucket_mean,
                    "mean_excess_return": (
                        bucket_mean - universe_mean if universe_mean is not None else None
                    ),
                    "mean_return_percentile": _mean(bucket_percentiles),
                    "median_return_percentile": median_percentile,
                }
            )
        if len(day_means) == quantiles:
            date_spreads.append(day_means[-1] - day_means[0])

    ics = [row["rank_ic"] for row in daily]
    mean_ic = _mean(ics)
    ic_ir = None
    if len(ics) > 1 and mean_ic is not None:
        standard_deviation = math.sqrt(
            sum((value - mean_ic) ** 2 for value in ics) / (len(ics) - 1)
        )
        ic_ir = mean_ic / standard_deviation if standard_deviation > 0 else None

    yearly: defaultdict[int, list[float]] = defaultdict(list)
    monthly: defaultdict[str, list[float]] = defaultdict(list)
    for row in daily:
        year = int(row["date"][:4])
        yearly[year].append(row["rank_ic"])
        monthly[row["date"][:7]].append(row["rank_ic"])

    quantile_summary = []
    for bucket in range(1, quantiles + 1):
        rows = quantile_rows.get(bucket, [])
        if not rows:
            continue
        quantile_summary.append(
            {
                "quantile": bucket,
                "n": sum(row["n"] for row in rows),
                "dates": len(rows),
                "mean_forward_return": _mean([row["mean_forward_return"] for row in rows]),
                "mean_excess_return": _mean(
                    [
                        row["mean_excess_return"]
                        for row in rows
                        if row["mean_excess_return"] is not None
                    ]
                ),
                "mean_return_percentile": _mean(
                    [
                        row["mean_return_percentile"]
                        for row in rows
                        if row["mean_return_percentile"] is not None
                    ]
                ),
                "median_return_percentile": _mean(
                    [
                        row["median_return_percentile"]
                        for row in rows
                        if row["median_return_percentile"] is not None
                    ]
                ),
            }
        )
    means = [row["mean_forward_return"] for row in quantile_summary]
    raw_spread = _mean(date_spreads)
    net_spread = raw_spread - 2 * (cost_bps or 0) / 10000 if raw_spread is not None else None
    monotonicity = spearman([float(index) for index in range(len(means))], means) if means else None
    monthly_quantiles: defaultdict[str, defaultdict[int, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for bucket, rows in quantile_rows.items():
        for row in rows:
            monthly_quantiles[row["date"][:7]][bucket].append(row["mean_forward_return"])
    monthly_stability = []
    for month, buckets in sorted(monthly_quantiles.items()):
        bucket_means = [_mean(buckets[bucket]) for bucket in range(1, quantiles + 1)]
        if all(value is not None for value in bucket_means):
            monthly_stability.append(
                {
                    "month": month,
                    "monotonicity": spearman(
                        [float(index) for index in range(quantiles)],
                        bucket_means,  # type: ignore[arg-type]
                    ),
                    "n_days": len(
                        {row["date"] for row in quantile_rows[1] if row["date"][:7] == month}
                    ),
                }
            )
    phases = []
    for phase in range(max(holding, 1)):
        phase_ics = ics[phase::holding]
        if phase_ics:
            phases.append({"phase": phase, "mean": _mean(phase_ics), "n_days": len(phase_ics)})
    hac_lags = sorted({0, max(holding - 1, 1), max(2 * holding - 1, 1)})
    return {
        "expression": expression,
        "direction": direction,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "lag": lag,
        "holding": holding,
        "quantiles": quantiles,
        "n_signal_dates": len(daily),
        "n_assets": len(panel.fields["close"]),
        "mean_coverage": _mean([row["n_pairs"] / row["n_universe"] for row in coverage_series])
        if coverage_series
        else None,
        "positive_ratio": (sum(1 for value in ics if value > 0) / len(ics) if ics else None),
        "metrics": {
            "rank_ic": mean_ic,
            "ic_ir": ic_ir,
            "quantile_spread": raw_spread,
            "net_quantile_spread": net_spread,
            "monotonicity": monotonicity,
        },
        "cost_bps": cost_bps,
        "yearly_rank_ic": {str(year): _mean(values) for year, values in sorted(yearly.items())},
        "monthly_stability": monthly_stability,
        "monthly_ic": [
            {
                "month": month,
                "rank_ic": _mean(values),
                "n_days": len(values),
                "positive_ratio": sum(1 for value in values if value > 0) / len(values),
            }
            for month, values in sorted(monthly.items())
        ],
        "daily_ic": daily,
        "coverage_series": coverage_series,
        "quantile_summary": quantile_summary,
        "quantile_mean_returns": means,
        "quantile_mean_excess": [row["mean_excess_return"] for row in quantile_summary],
        "quantile_mean_return_percentile": [
            row["mean_return_percentile"] for row in quantile_summary
        ],
        "quantile_median_return_percentile": [
            row["median_return_percentile"] for row in quantile_summary
        ],
        "acf": _acf(ics, max(5, min(20, holding * 2))),
        "phases": phases,
        "hac": [_hac(ics, lag) for lag in hac_lags],
        "notes": (
            "Sandbox reference diagnostics; daily overlapping labels, simplified round-trip cost, "
            "not member B's engine and not a holdout test."
        ),
    }
