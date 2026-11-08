"""Parity tests for the optional Polars-backed sandbox evaluator.

The tests build a small synthetic US panel (price CSVs, PIT membership, SPY calendar and a
provisional security master) in a temporary directory, then compare the Polars engine with the
reference evaluator. Polars is an optional dependency, so the whole module skips without it.
"""

import math
import random
from datetime import date, timedelta

import pytest

from sandbox.engine import ExpressionError, evaluate_window, load_panel

PERMNOS = [f"1000{index}" for index in range(1, 11)]


@pytest.fixture(scope="module")
def pe():
    pytest.importorskip("polars")
    from sandbox import polars_engine

    return polars_engine


def _weekdays(count: int) -> list[date]:
    days: list[date] = []
    day = date(2020, 1, 2)
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


DATES = _weekdays(26)


def _write_dataset(root) -> None:
    (root / "OHLCVolumeMktCap").mkdir()
    (root / "SPY_OHLCVolume_upTo20260930.csv").write_text(
        "PERMNO,DlyCalDt,DlyClose\n" + "".join(f"84398,{day.isoformat()},100\n" for day in DATES)
    )
    (root / "MASTER_UNIVERSE_sp500_membership_extended_asOf20260930_v2.csv").write_text(
        "permno,start_date,end_date\n" + "".join(f"{permno},2019-01-01,\n" for permno in PERMNOS)
    )
    (root / "security_master_with_provisional_classifications.csv").write_text(
        "permno,indfrom,indthru,gsector,ggroup,gind\n"
        + "".join(
            f"{permno},2019-01-01,,{10 if index < 4 else 45},"
            f"{4010 if index < 4 else 4510},{401010 if index < 4 else 451020}\n"
            for index, permno in enumerate(PERMNOS)
        )
    )
    rng = random.Random(20200102)
    header = "TICKER,DATE,Adj_Open,Adj_High,Adj_Low,Adj_Close,Adj_Volume,Adj_MktCap\n"
    for asset_index, permno in enumerate(PERMNOS):
        level = 40.0 + asset_index * 7.0
        shares = 1.0 + asset_index * 0.15
        rows = []
        for day in DATES:
            level *= 1.0 + rng.gauss(0.0, 0.02)
            open_price = round(level, 6)
            close_price = round(level * (1.0 + rng.gauss(0.0, 0.01)), 6)
            high = round(max(open_price, close_price) * 1.01, 6)
            low = round(min(open_price, close_price) * 0.99, 6)
            volume = round(1_000_000 * (1.0 + asset_index * 0.2) * (1.0 + rng.random()), 3)
            market_cap = round(close_price * shares * 1_000_000, 3)
            rows.append(
                f"X,{day.strftime('%Y%m%d')},{open_price},{high},{low},{close_price},"
                f"{volume},{market_cap}\n"
            )
        (root / "OHLCVolumeMktCap" / f"s{permno}.csv").write_text(header + "".join(rows))


@pytest.fixture()
def panel(tmp_path):
    _write_dataset(tmp_path)
    return load_panel(
        tmp_path,
        DATES[0],
        DATES[-1],
        lookback=3,
        holding=2,
        lag=1,
    )


def _rank(values: list[float]) -> list[float]:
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


def _pearson(left: list[float], right: list[float]) -> float | None:
    mean_left = sum(left) / len(left)
    mean_right = sum(right) / len(right)
    cov = sum((x - mean_left) * (y - mean_right) for x, y in zip(left, right, strict=True))
    var_left = sum((x - mean_left) ** 2 for x in left)
    var_right = sum((y - mean_right) ** 2 for y in right)
    if var_left == 0 or var_right == 0:
        return None
    return cov / math.sqrt(var_left * var_right)


def _values_by_date(frame) -> dict[date, dict[str, float]]:
    output: dict[date, dict[str, float]] = {}
    for row in frame.iter_rows(named=True):
        if row["value"] is None:
            continue
        output.setdefault(row["date"], {})[row["asset"]] = row["value"]
    return output


def test_report_matches_reference_ic(panel, pe):
    kwargs = {
        "start": DATES[2],
        "end": DATES[-1],
        "lag": 1,
        "holding": 2,
        "cost_bps": 10.0,
    }
    reference = evaluate_window(panel, "rank(-return(close, 2))", **kwargs)
    result = pe.evaluate_window(panel, "rank(-return(close, 2))", **kwargs)
    assert set(result) == set(reference)
    assert set(result["metrics"]) == set(reference["metrics"])
    assert result["n_signal_dates"] == reference["n_signal_dates"] > 0
    assert result["n_assets"] == reference["n_assets"] == len(PERMNOS)
    assert result["metrics"]["rank_ic"] == pytest.approx(reference["metrics"]["rank_ic"], abs=1e-12)
    assert result["metrics"]["ic_ir"] == pytest.approx(reference["metrics"]["ic_ir"], abs=1e-12)
    assert result["mean_coverage"] == pytest.approx(reference["mean_coverage"], abs=1e-12)
    assert result["yearly_rank_ic"] == pytest.approx(reference["yearly_rank_ic"], abs=1e-12)


def test_strict_label_exit_boundary(panel, pe):
    end = DATES[18]
    kwargs = {"start": DATES[0], "end": end, "lag": 1, "holding": 2, "cost_bps": 0.0}
    reference = evaluate_window(panel, "close", **kwargs)
    result = pe.evaluate_window(panel, "close", **kwargs)
    end_index = DATES.index(end)
    expected = sum(
        1
        for index, day in enumerate(DATES)
        if DATES[0] <= day <= end and index + 1 + 2 <= end_index
    )
    # A label entered at t+1 and exited at t+3 must end on or before `end`.
    assert result["n_signal_dates"] == reference["n_signal_dates"] == expected
    assert (
        result["n_signal_dates"]
        < pe.evaluate_window(panel, "close", start=DATES[0], end=DATES[-1], lag=1, holding=2)[
            "n_signal_dates"
        ]
    )
    # The first excluded signal date would exit on the open after `end`.
    first_excluded = DATES[expected]
    assert DATES.index(first_excluded) + 1 + 2 > end_index


def test_direction_applied_once(panel, pe):
    kwargs = {"start": DATES[2], "end": DATES[-1], "lag": 1, "holding": 2, "cost_bps": 0.0}
    positive = pe.evaluate_window(panel, "rank(-return(close, 2))", direction="positive", **kwargs)
    negative = pe.evaluate_window(panel, "rank(-return(close, 2))", direction="negative", **kwargs)
    reference = evaluate_window(panel, "rank(-return(close, 2))", direction="negative", **kwargs)
    assert negative["n_signal_dates"] == positive["n_signal_dates"]
    assert negative["metrics"]["rank_ic"] == pytest.approx(
        -positive["metrics"]["rank_ic"], abs=1e-12
    )
    assert negative["metrics"]["rank_ic"] == pytest.approx(
        reference["metrics"]["rank_ic"], abs=1e-12
    )
    assert negative["metrics"]["quantile_spread"] == pytest.approx(
        -positive["metrics"]["quantile_spread"], abs=1e-12
    )
    assert negative["quantile_mean_returns"] == pytest.approx(
        list(reversed(positive["quantile_mean_returns"])), abs=1e-12
    )


def test_neutralize_removes_market_cap_relation(panel, pe):
    # A factor that is only a monotone function of market cap is exactly removed.
    pure = _values_by_date(
        pe.evaluate_frame(panel, "neutralize(market_cap * 2.0 + 1.0, market_cap)")
    )
    assert pure
    assert max(abs(value) for per_date in pure.values() for value in per_date.values()) < 1e-9

    # A non-trivial factor's regression residual is orthogonal to rank(market_cap).
    neutral = _values_by_date(pe.evaluate_frame(panel, "neutralize(rank(close), market_cap)"))
    raw = _values_by_date(pe.evaluate_frame(panel, "rank(close)"))
    neutral_correlations = []
    raw_correlations = []
    for index, day in enumerate(DATES):
        caps = {
            asset: panel.fields["market_cap"][asset][index]
            for asset in panel.fields["close"]
            if panel.fields["market_cap"][asset][index] is not None
        }
        control_ranks = _rank([caps[asset] for asset in sorted(caps)])
        control = dict(zip(sorted(caps), control_ranks, strict=True))
        if day in neutral and len(neutral[day]) >= 3:
            assets = sorted(neutral[day])
            corr = _pearson(
                [neutral[day][asset] for asset in assets],
                [control[asset] for asset in assets],
            )
            if corr is not None:
                neutral_correlations.append(abs(corr))
        if day in raw and len(raw[day]) >= 3:
            assets = sorted(raw[day])
            corr = _pearson(
                [raw[day][asset] for asset in assets],
                [control[asset] for asset in assets],
            )
            if corr is not None:
                raw_correlations.append(abs(corr))
    assert neutral_correlations
    assert max(neutral_correlations) < 1e-9
    assert raw_correlations
    assert max(raw_correlations) > 0.1


def test_quantile_outputs(panel, pe):
    kwargs = {"start": DATES[2], "end": DATES[-1], "lag": 1, "holding": 2, "cost_bps": 7.5}
    expression = "rank(-return(close, 2))"
    result = pe.evaluate_window(panel, expression, **kwargs)
    reference = evaluate_window(panel, expression, **kwargs)
    means = result["quantile_mean_returns"]
    assert len(means) == 5
    assert means == pytest.approx(reference["quantile_mean_returns"], abs=1e-12)
    assert result["metrics"]["quantile_spread"] == pytest.approx(means[-1] - means[0], abs=1e-12)
    assert result["metrics"]["net_quantile_spread"] == pytest.approx(
        result["metrics"]["quantile_spread"] - 2 * 7.5 / 10000, abs=1e-12
    )
    assert result["metrics"]["monotonicity"] == pytest.approx(
        reference["metrics"]["monotonicity"], abs=1e-12
    )


def test_classification_neutralize_matches_reference(panel, pe):
    assert "industry" in panel.fields
    assert "sector" in panel.fields
    kwargs = {"start": DATES[2], "end": DATES[-1], "lag": 1, "holding": 2, "cost_bps": 0.0}
    for control in ("industry", "sector"):
        expression = f"neutralize(rank(-return(close, 2)), {control})"
        result = pe.evaluate_window(panel, expression, **kwargs)
        reference = evaluate_window(panel, expression, **kwargs)
        assert result["n_signal_dates"] == reference["n_signal_dates"] > 0
        assert result["metrics"]["rank_ic"] == pytest.approx(
            reference["metrics"]["rank_ic"], abs=1e-12
        )
    with pytest.raises(ExpressionError):
        pe.parse("neutralize(close, eps)")


def test_expression_windows_sqrt_and_computed_control(panel, pe):
    kwargs = {"start": DATES[2], "end": DATES[-1], "lag": 1, "holding": 2, "cost_bps": 0.0}
    expression = "rank(mean((high-low)/close, 3)) + 0.5 * sqrt(rank(-std(close, 2)/mean(close, 2)))"
    result = pe.evaluate_window(panel, expression, **kwargs)
    assert result["n_signal_dates"] > 0
    assert math.isfinite(result["metrics"]["rank_ic"])

    controlled = "neutralize(rank(-return(close, 2)), rank(market_cap))"
    result = pe.evaluate_window(panel, controlled, **kwargs)
    assert result["n_signal_dates"] > 0
    assert math.isfinite(result["metrics"]["rank_ic"])


def test_reference_indicators_and_conditional_ops(panel, pe):
    kwargs = {"start": DATES[2], "end": DATES[-1], "lag": 1, "holding": 2, "cost_bps": 0.0}
    expressions = (
        "rank(-ts_rank(close, 3))",
        "rank(-rsi(close, 2))",
        "rank(-boll_pctb(close, 3, 2))",
        "rank(kdj(high, low, close, 3, 'j'))",
        "rank(-ts_rank(macd(close, 2, 3, 2, 'dea'), 3))",
        "where(rank(-close) > 0.5, rank(-close), 0)",
        "clip(rank(-close), 0.1, 0.9)",
    )
    for expression in expressions:
        result = pe.evaluate_window(panel, expression, **kwargs)
        assert result["n_signal_dates"] > 0
        assert math.isfinite(result["metrics"]["rank_ic"])
