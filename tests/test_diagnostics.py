"""Rich factor diagnostics keep the daily/quantile evidence used by the report UI."""

import math
from datetime import date, timedelta

import pytest

from sandbox.diagnostics import build_report
from sandbox.engine import Panel, evaluate_window


def panel() -> Panel:
    dates = [date(2020, 1, 1) + timedelta(days=index) for index in range(60)]
    assets = [f"a{index}" for index in range(20)]
    fields = {
        "open": {},
        "close": {},
    }
    for position, asset in enumerate(assets):
        fields["open"][asset] = [100 + position * 0.1 + index * 0.03 for index in range(60)]
        fields["close"][asset] = [
            100 + position * 0.1 + index * 0.02 + 4 * math.sin(index / 3 + position * 0.7)
            for index in range(60)
        ]
    membership = {day: frozenset(assets) for day in dates}
    return Panel(dates=dates, fields=fields, membership=membership)


def test_rich_report_contains_all_charts():
    sample = panel()
    report = build_report(
        sample,
        "close",
        start=sample.dates[0],
        end=sample.dates[-1],
        lag=1,
        holding=5,
        cost_bps=10,
    )
    assert report["quantiles"] == 10
    assert len(report["quantile_mean_returns"]) == 10
    assert len(report["quantile_summary"]) == 10
    assert report["n_signal_dates"] == len(report["daily_ic"])
    assert report["n_signal_dates"] > 0
    assert len(report["coverage_series"]) == report["n_signal_dates"]
    assert report["monthly_ic"]
    assert report["monthly_stability"]
    assert report["acf"]
    assert report["phases"]
    assert report["hac"]
    assert report["positive_ratio"] is not None
    assert report["yearly_rank_ic"]


def test_rich_report_ic_matches_engine():
    sample = panel()
    rich = build_report(
        sample,
        "close",
        start=sample.dates[0],
        end=sample.dates[-1],
        lag=1,
        holding=5,
        cost_bps=10,
    )
    engine = evaluate_window(
        sample,
        "close",
        start=sample.dates[0],
        end=sample.dates[-1],
        lag=1,
        holding=5,
        cost_bps=10,
        quantiles=10,
    )
    assert rich["metrics"]["rank_ic"] == pytest.approx(engine["metrics"]["rank_ic"])
    assert rich["metrics"]["ic_ir"] == pytest.approx(engine["metrics"]["ic_ir"])
