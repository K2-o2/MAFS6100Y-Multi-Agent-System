"""Unit tests for the development-only sandbox evaluator (synthetic data, no market files)."""

import math
from datetime import date, timedelta

import pytest

from sandbox.engine import (
    ExpressionError,
    Panel,
    evaluate,
    evaluate_window,
    forward_returns,
    load_panel,
    max_window,
    parse,
    quantile_means,
    spearman,
)

DATES = [date(2020, 1, 1) + timedelta(days=offset) for offset in range(5)]
ASSETS = [f"s{index}" for index in range(1, 7)]


def growth_panel() -> Panel:
    opens = {
        asset: [100.0 * (1.01 ** (rank * (day + 1))) for day in range(5)]
        for rank, asset in enumerate(ASSETS, start=1)
    }
    closes = {asset: [float(rank)] * 5 for rank, asset in enumerate(ASSETS, start=1)}
    membership = {day: frozenset(ASSETS) for day in DATES}
    return Panel(
        dates=DATES,
        fields={"open": opens, "close": closes},
        membership=membership,
    )


def test_expression_language_and_window_depth():
    assert max_window(parse("rank(return(close, 5)) + mean(volume, 20)")) == 20
    assert max_window(parse("close")) == 1
    for bad in (
        "__import__('os')",
        "close.abs()",
        "unknown_field",
        "return(close, 0)",
        "return(close, 253)",
        "rank(close, 2)",
        "close if 1 else 2",
        "lambda: 1",
    ):
        with pytest.raises(ExpressionError):
            parse(bad)
    with pytest.raises(ExpressionError, match="too many nodes|too deep"):
        parse(" + ".join(["close"] * 70))


def test_elementwise_and_cross_sectional_evaluation():
    fields = {"close": {"a": [1.0, 4.0, 9.0], "b": [3.0, 2.0, 1.0]}}
    ranked = evaluate("rank(close)", fields, 3)
    assert ranked["a"] == [0.0, 1.0, 1.0]
    assert ranked["b"] == [1.0, 0.0, 0.0]
    averaged = evaluate("mean(close, 2)", {"close": {"a": [1.0, 3.0, 5.0]}}, 3)
    assert averaged["a"] == [None, 2.0, 4.0]
    std = evaluate("std(close, 2)", {"close": {"a": [1.0, 3.0]}}, 2)
    assert std["a"][1] == pytest.approx(1.0)
    returned = evaluate("return(close, 1)", {"close": {"a": [10.0, 11.0]}}, 2)
    assert returned["a"][0] is None
    assert returned["a"][1] == pytest.approx(0.1)
    divided = evaluate("close / delay(close, 1) - 1", {"close": {"a": [0.0, 1.0]}}, 2)
    assert divided["a"][0] is None  # zero denominator yields missing, not infinity


def test_forward_returns_respect_lag_and_holding():
    dates = [date(2020, 1, 1) + timedelta(days=index) for index in range(4)]
    panel = Panel(
        dates=dates,
        fields={"open": {"a": [100.0, 110.0, 121.0, 133.1]}},
        membership={},
    )
    labels = forward_returns(panel, lag=1, holding=1)
    assert labels[dates[0]]["a"] == pytest.approx(0.1)
    assert labels[dates[1]]["a"] == pytest.approx(0.1)
    assert dates[2] not in labels  # label would need a fifth trading day


def test_rank_ic_and_quantiles_on_synthetic_panel():
    panel = growth_panel()
    report = evaluate_window(
        panel,
        "close",
        start=DATES[0],
        end=DATES[4],
        lag=1,
        holding=1,
        cost_bps=10,
    )
    assert report["n_signal_dates"] == 3
    assert report["metrics"]["rank_ic"] == pytest.approx(1.0)
    assert report["metrics"]["monotonicity"] == pytest.approx(1.0)
    expected_spread = 1.01**6 - (1.01 + 1.01**2) / 2
    spread = report["metrics"]["quantile_spread"]
    assert spread == pytest.approx(expected_spread)
    assert report["metrics"]["net_quantile_spread"] == pytest.approx(expected_spread - 2 * 0.001)
    assert report["mean_coverage"] == pytest.approx(1.0)

    reversed_report = evaluate_window(
        panel,
        "close",
        start=DATES[0],
        end=DATES[2],
        direction="negative",
        lag=1,
        holding=1,
        cost_bps=0,
    )
    assert reversed_report["metrics"]["rank_ic"] == pytest.approx(-1.0)


def test_quantile_means_and_spearman_ties():
    factors = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    labels = [0.01, 0.02, 0.03, 0.04, 0.05, 0.06]
    means = quantile_means(factors, labels, 5)
    assert means == pytest.approx([0.015, 0.03, 0.04, 0.05, 0.06])
    assert spearman(factors, labels) == pytest.approx(1.0)
    assert spearman([1, 1, 1], [1, 2, 3]) is None
    assert math.isclose(spearman([1, 2, 3], [3, 2, 1]), -1.0)


def _write_fixture(root):
    (root / "OHLCVolumeMktCap").mkdir()
    (root / "SPY_OHLCVolume_upTo20260930.csv").write_text(
        "PERMNO,DlyCalDt,DlyClose\n" + "".join(f"84398,2020-01-0{i},100\n" for i in range(1, 7))
    )
    (root / "MASTER_UNIVERSE_sp500_membership_extended_asOf20260930_v2.csv").write_text(
        "permno,start_date,end_date\n10001,2019-01-01,2020-12-31\n10002,2019-01-01,2020-12-31\n"
    )
    header = "TICKER,DATE,Adj_Open,Adj_High,Adj_Low,Adj_Close,Adj_Volume,Adj_MktCap\n"
    for permno, scale in (("10001", 1.0), ("10002", 2.0)):
        rows = "".join(
            f"X,2020010{i},"
            f"{100 * scale},{101 * scale},{99 * scale},{100 * scale},"
            f"{1000 * scale},{50 * scale}\n"
            for i in range(1, 7)
        )
        (root / "OHLCVolumeMktCap" / f"s{permno}.csv").write_text(header + rows)


def test_load_panel_aligns_calendar_and_membership(tmp_path):
    _write_fixture(tmp_path)
    panel = load_panel(
        tmp_path,
        date(2020, 1, 2),
        date(2020, 1, 4),
        lookback=1,
        holding=1,
        lag=1,
    )
    assert panel.dates[0] == date(2020, 1, 1)
    assert set(panel.fields["close"]) == {"s10001", "s10002"}
    friday = panel.dates[-1]
    assert panel.membership[friday] == frozenset({"s10001", "s10002"})
    assert panel.fields["close"]["s10002"][0] == 200.0


def test_load_panel_requires_real_membership(tmp_path):
    (tmp_path / "OHLCVolumeMktCap").mkdir()
    with pytest.raises(ValueError, match="trading calendar"):
        load_panel(tmp_path, date(2020, 1, 1), date(2020, 1, 2), lookback=1, holding=1, lag=1)


def test_labels_must_exit_inside_the_evaluated_window():
    panel = growth_panel()
    truncated = evaluate_window(
        panel,
        "close",
        start=DATES[0],
        end=DATES[2],
        lag=1,
        holding=1,
    )
    assert truncated["n_signal_dates"] == 1
    assert truncated["window"]["end"] == "2020-01-03"


def test_neutralize_removes_market_cap_relation():
    fields = {
        "close": {"a": [1.0, 2.0, 3.0], "b": [2.0, 4.0, 6.0], "c": [3.0, 6.0, 9.0]},
        "market_cap": {"a": [1.0, 1.0, 1.0], "b": [2.0, 2.0, 2.0], "c": [3.0, 3.0, 3.0]},
    }
    raw = evaluate("close", fields, 3)
    neutral = evaluate("neutralize(close, market_cap)", fields, 3)
    for index in range(3):
        residual = [neutral[asset][index] for asset in neutral if neutral[asset][index] is not None]
        assert len(residual) == 3
        # perfectly collinear factor should have exactly zero residual
        assert max(abs(value) for value in residual) < 1e-9
    assert set(neutral) == set(raw)


def test_neutralize_requires_a_known_control_field():
    for bad in ("neutralize(close, eps)", "neutralize(close)", "neutralize(close, 1)"):
        with pytest.raises(ExpressionError):
            parse(bad)


def test_industry_neutralize_removes_group_means():
    fields = {
        "close": {"a": [1.0, 2.0], "b": [2.0, 4.0], "c": [10.0, 20.0], "d": [20.0, 40.0]},
        "industry": {"a": [0.0, 0.0], "b": [0.0, 0.0], "c": [1.0, 1.0], "d": [1.0, 1.0]},
    }
    neutral = evaluate("neutralize(close, industry)", fields, 2)
    for index in range(2):
        for group in (("a", "b"), ("c", "d")):
            values = [neutral[asset][index] for asset in group]
            assert abs(sum(values)) < 1e-9
    assert parse("neutralize(close, sector)") is not None
