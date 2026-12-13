"""Development-window diagnostics for a registered candidate."""

import ast
import re

import numpy as np

from .engine import PAIR, ROLLING, compile_expression, pearson_rows, ranks
from .evaluation import number

SIMPLE_BASELINES = {
    "reversal-1d": "-ret(close, 1)",
    "reversal-5d": "-ret(close, 5)",
    "momentum-20d": "ret(close, 20)",
    "relative-volume-20d": "volume / mean(volume, 20)",
}


def simple_baseline_for(seed, horizon):
    terms = set(re.findall(r"[a-z]+", seed.lower()))
    if terms & {"momentum", "trend", "continuation", "breakout"}:
        return "momentum-20d"
    if not terms & {"reversal", "revert", "meanreversion"} and terms & {
        "volume",
        "turnover",
        "liquidity",
        "activity",
    }:
        return "relative-volume-20d"
    return "reversal-1d" if horizon <= 1 else "reversal-5d"


def parameter_neighbors(expression, warmup):
    """Vary one occurrence of the longest adjustable window, with AST order breaking ties."""
    tree = compile_expression(expression).tree
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and node.func.id in ROLLING | PAIR | {"style_premium", "market_move_scaled"}
        and node.args[-1].value > 1
    ]
    for call in sorted(calls, key=lambda node: -node.args[-1].value):
        argument = call.args[-1]
        window = argument.value
        step = max(1, round(window / 4))
        variants = []
        try:
            for value in (window - step, window + step):
                argument.value = value
                variant = ast.unparse(tree)
                if compile_expression(variant).lookback > warmup:
                    break
                variants.append({"window": value, "expression": variant})
        except ValueError:
            continue
        finally:
            argument.value = window
        if len(variants) == 2:
            return {
                "operator": call.func.id,
                "original_window": window,
                "variants": [
                    variants[0],
                    {"window": window, "expression": expression},
                    variants[1],
                ],
            }
    return None


def _group_numbers(values, count):
    # Equal scores always stay together, including at a quantile boundary.
    relative = ranks(values)
    group = np.minimum(np.floor(relative * count), count - 1)
    return np.where(np.isfinite(group), group, -1).astype(int)


def _means(matrix, mask):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(mask, matrix, 0).sum(axis=1) / mask.sum(axis=1)


def _mean_finite(values):
    good = values[np.isfinite(values)]
    return number(good.mean()) if good.size else None


def _quintiles(scores, labels, eligible):
    groups = _group_numbers(scores, 5)
    available = eligible & np.isfinite(labels)
    pool_return = _means(labels, available)
    occupied = np.zeros(len(scores), dtype=int)
    reports = []
    for group in range(5):
        members = (groups == group) & available
        daily = _means(labels, members)
        observed = members.any(axis=1)
        occupied += observed
        reports.append(
            {
                "group": group + 1,
                "mean_return": _mean_finite(daily),
                "mean_excess": _mean_finite(daily - pool_return),
                "days": int(observed.sum()),
                "stock_days": int(members.sum()),
            }
        )
    return {
        "groups": reports,
        "dates_by_group_count": {str(n): int((occupied == n).sum()) for n in range(6)},
    }


def _ic_on_intersection(signals, labels, mask, direction):
    """Compute each IC on the same assets, averaging only dates defined for all columns."""
    source = [ranks(np.where(mask, signal, np.nan)) for signal in signals]
    target = [ranks(np.where(mask, label, np.nan)) for label in labels]
    if len(source) == 1:
        source *= len(target)
    elif len(target) == 1:
        target *= len(source)
    results = [direction * pearson_rows(x, y) for x, y in zip(source, target, strict=True)]
    common_dates = np.logical_and.reduce([np.isfinite(series) for series in results])
    return {
        "dates": int(common_dates.sum()),
        "stock_days": int(mask[common_dates].sum()),
    }, [_mean_finite(series[common_dates]) for series in results]


def _holding_periods(evaluator, values, direction):
    horizons = sorted({1, 3, 5, 10, evaluator.policy.horizon})
    sessions = evaluator.labeled_sessions("validation", horizon=horizons[-1])
    indices = np.fromiter((i for i, _ in sessions), dtype=int)
    scores = values[indices]
    labels = [evaluator.forward_returns(indices, horizon) for horizon in horizons]
    intersection = evaluator.common[indices] & np.isfinite(scores)
    for outcomes in labels:
        intersection &= np.isfinite(outcomes)
    sample, means = _ic_on_intersection([scores], labels, intersection, direction)
    return {"sample": sample, "periods": dict(zip(map(str, horizons), means, strict=True))}


def _capitalization(scores, labels, caps, eligible):
    groups = _group_numbers(np.where(eligible, caps, np.nan), 3)
    observed = np.isfinite(scores) & np.isfinite(labels)
    result = []
    for group, name in enumerate(("small", "mid", "large")):
        sample, means = _ic_on_intersection([scores], [labels], (groups == group) & observed, 1)
        result.append({"group": name, "rank_ic": means[0], **sample})
    return result


def candidate_diagnostics(
    evaluator, values, *, direction, baseline_id, parameters, baseline_signals
):
    """Use training-frozen orientation and the registered validation sample."""
    sessions = list(evaluator.labeled_sessions("validation"))
    if not sessions:
        return {"status": "unavailable", "reason": "No labeled validation dates."}
    indices, labels = zip(*sessions, strict=True)
    indices, labels = np.array(indices), np.array(labels)
    eligible = evaluator.common[indices]
    universe = eligible & np.isfinite(labels)
    scores = np.where(eligible, values[indices] * direction, np.nan)
    report = {
        "status": "measured",
        "direction": direction,
        "horizon": evaluator.policy.horizon,
        "quintiles": _quintiles(scores, labels, eligible),
        "holding_periods": _holding_periods(evaluator, values, direction),
        "market_cap": _capitalization(
            scores, labels, evaluator.fields["market_cap"][indices], eligible
        ),
    }

    expression = SIMPLE_BASELINES[baseline_id]
    if baseline_id not in baseline_signals:
        baseline_signals[baseline_id] = evaluator.signal(expression)
    baseline = evaluator.paired_rank_ic(
        values * direction, baseline_signals[baseline_id], direction=1, phase="validation"
    )
    report["simple_baseline"] = {"id": baseline_id, "expression": expression, **baseline}
    report["parameter_sensitivity"] = None
    if parameters:
        signals = [
            scores
            if variant["window"] == parameters["original_window"]
            else evaluator.signal(variant["expression"])[indices] * direction
            for variant in parameters["variants"]
        ]
        shared = universe & np.logical_and.reduce([np.isfinite(signal) for signal in signals])
        sample, means = _ic_on_intersection(signals, [labels], shared, 1)
        report["parameter_sensitivity"] = {
            **parameters,
            "sample": sample,
            "variants": [
                {**variant, "rank_ic": mean}
                for variant, mean in zip(parameters["variants"], means, strict=True)
            ],
        }
    return report
