import math
from datetime import date, timedelta

import pytest

from execution_layer.backtest import BacktestError, run_backtest
from execution_layer.data import DataManifest, MarketPanel
from execution_layer.demo import demo_plan
from execution_layer.dsl import compile_formula, evaluate
from execution_layer.protocol import C6Protocol, digest
from research_layer.contracts import DateRange
from research_layer.us_data import MEMBERSHIP_FILE, SPY_FILE


def make_case(n=7, horizon=5, *, expression="rank(close)"):
    metadata = {
        "schema_version": "0.1.0",
        "source_kind": "synthetic",
        "research_as_of": "2020-05-15",
        "adjustment_status": "unverified",
        "files": [
            {"schema_version": "0.1.0", "path": name, "sha256": "0" * 64, "size": 0}
            for name in sorted((MEMBERSHIP_FILE, SPY_FILE))
        ],
    }
    manifest = DataManifest.model_validate({"snapshot_id": "data-" + digest(metadata), **metadata})
    dates = [date(2020, 1, 1) + timedelta(days=i) for i in range(n)]
    assets = [f"s{10001 + i}" for i in range(20)]
    fields = {
        field: {a: [100.0] * n for a in assets}
        for field in ("open", "high", "low", "close", "volume", "market_cap")
    }
    panel = MarketPanel(
        dates,
        fields,
        {d: frozenset(assets) for d in dates},
        {name: {a: ["group"] * n for a in assets} for name in ("industry", "sector")},
        manifest,
    )
    base = demo_plan(manifest.snapshot_id)
    plan = base.model_copy(
        update={
            "holding_period_days": horizon,
            "rebalance_every_days": horizon,
            "splits": base.splits.model_copy(
                update={"train": DateRange(start=dates[0], end=dates[-1])}
            ),
            "factor": base.factor.model_copy(
                update={"conceptual_expression": expression, "lookback_days": 20}
            ),
        }
    )
    return plan, C6Protocol(initial_nav=1000), panel


def run(plan, protocol, panel, cost=10):
    compiled = compile_formula(plan.factor.conceptual_expression)
    return run_backtest(
        plan, protocol, panel, compiled, evaluate(compiled, panel), split="train", cost_bps=cost
    )


def test_one_cycle_gold_accounting_includes_open_close_fees_and_collateral():
    plan, protocol, panel = make_case()
    report = run(plan, protocol, panel)
    assert len(report.trades) == 8
    assert {t["asset"] for t in report.trades[:2]} == {"s10001", "s10002"}
    opened = report.daily[1]
    assert opened["long_value"] == pytest.approx(100)
    assert opened["short_value"] == pytest.approx(100)
    assert opened["restricted_proceeds"] == pytest.approx(100)
    assert opened["collateral"] == pytest.approx(100)
    assert opened["available_cash"] == pytest.approx(799.8)
    assert opened["nav"] == pytest.approx(999.8)
    assert report.daily[-1]["nav"] == pytest.approx(999.6)
    assert report.daily[-1]["collateral"] == report.daily[-1]["restricted_proceeds"] == 0
    assert report.metrics["total_fees"] == pytest.approx(0.4)
    assert report.metrics["net_return"] == pytest.approx(-0.0004)
    assert report.metrics["max_drawdown"] == pytest.approx(0.0004)
    for row in report.daily:
        assert row["nav"] == pytest.approx(row["cash"] + row["long_value"] - row["short_value"])
        assert row["available_cash"] == pytest.approx(
            row["cash"] - row["restricted_proceeds"] - row["collateral"]
        )


def test_long_short_profit_is_scaled_to_capital_not_raw_spread():
    plan, protocol, panel = make_case()
    for asset in ("s10001", "s10002"):
        for i in range(1, 7):
            panel.fields["open"][asset][i] = panel.fields["close"][asset][i] = 100 + 2 * (i - 1)
    for asset in ("s10019", "s10020"):
        for i in range(1, 7):
            panel.fields["open"][asset][i] = panel.fields["close"][asset][i] = 100 - 2 * (i - 1)
    report = run(plan, protocol, panel)
    assert report.daily[-1]["nav"] == pytest.approx(1019.6)
    assert report.metrics["net_return"] == pytest.approx(0.0196)
    assert report.metrics["total_fees"] == pytest.approx(0.4)
    assert report.daily[5]["long_value"] != pytest.approx(0.1 * report.daily[5]["nav"])


def test_net_delta_rebalance_does_not_roundtrip_continuing_holdings():
    plan, protocol, panel = make_case(n=12)
    report = run(plan, protocol, panel)
    second_day = panel.dates[6].isoformat()
    second = [t for t in report.trades if t["date"] == second_day]
    assert len(second) == 4
    assert math.fsum(abs(t["signed_notional"]) for t in second) == pytest.approx(0.04)
    assert math.fsum(t["fee"] for t in second) == pytest.approx(0.00004)
    zero = run(plan, protocol, panel, cost=0)
    assert not [t for t in zero.trades if t["date"] == second_day]


def test_no_partial_tail_cycle_and_cash_after_final_exit():
    plan, protocol, panel = make_case(n=10)
    report = run(plan, protocol, panel)
    assert {t["date"] for t in report.trades} == {
        panel.dates[1].isoformat(),
        panel.dates[6].isoformat(),
    }
    assert all(row["long_value"] == row["short_value"] == 0 for row in report.daily[6:])
    assert all(row["return"] == 0 for row in report.daily[7:])
    assert not [p for p in report.positions if p["date"] >= panel.dates[6].isoformat()]


def test_short_margin_is_revalued_without_forced_rebalance():
    plan, protocol, panel = make_case()
    for a in ("s10019", "s10020"):
        panel.fields["close"][a][2] = 150
    report = run(plan, protocol, panel)
    assert report.daily[2]["restricted_proceeds"] == pytest.approx(100)
    assert report.daily[2]["collateral"] == pytest.approx(150)
    assert report.daily[2]["available_cash"] == pytest.approx(749.8)
    assert not [t for t in report.trades if t["date"] == panel.dates[2].isoformat()]


def test_collateral_failure_retains_partial_trace_without_fabricated_completion():
    plan, protocol, panel = make_case()
    for a in ("s10019", "s10020"):
        panel.fields["close"][a][2] = 1000
    with pytest.raises(BacktestError) as caught:
        run(plan, protocol, panel)
    assert caught.value.code == "INSUFFICIENT_CAPITAL"
    assert len(caught.value.report.trades) == 4
    assert len(caught.value.report.daily) == 2
    assert caught.value.report.metrics == {}


def test_missing_selected_future_open_does_not_trigger_replacement():
    plan, protocol, panel = make_case()
    panel.fields["open"]["s10001"][1] = None
    with pytest.raises(BacktestError, match="s10001") as caught:
        run(plan, protocol, panel)
    assert caught.value.code == "DATA_QUALITY_FAILED"
    assert caught.value.report.trades == []


def test_missing_held_close_fails_but_unheld_future_close_does_not_change_selection():
    plan, protocol, panel = make_case()
    panel.fields["close"]["s10010"][2] = None
    report = run(plan, protocol, panel)
    assert {t["asset"] for t in report.trades} == {"s10001", "s10002", "s10019", "s10020"}
    panel.fields["close"]["s10001"][2] = None
    with pytest.raises(BacktestError, match="close"):
        run(plan, protocol, panel)


def test_no_complete_cycle_is_an_explicit_failure():
    plan, protocol, panel = make_case(n=5)
    with pytest.raises(BacktestError) as caught:
        run(plan, protocol, panel)
    assert caught.value.code == "INSUFFICIENT_DATA"


def test_direction_changes_legs_and_membership_is_taken_on_signal_date():
    plan, protocol, panel = make_case()
    for asset in panel.assets:
        value = 100 + int(asset[1:]) - 10000
        panel.fields["close"][asset] = [value] * len(panel.dates)
        panel.fields["open"][asset] = [value] * len(panel.dates)
    plan = plan.model_copy(
        update={"factor": plan.factor.model_copy(update={"direction": "negative"})}
    )
    panel.membership[panel.dates[0]] = frozenset(set(panel.assets) - {"s10001"})
    report = run(plan, protocol, panel, cost=0)
    opening = [t for t in report.trades if t["date"] == panel.dates[1].isoformat()]
    assert len(opening) == 2  # floor(19 * .1) = 1 on each side
    assert next(t for t in opening if t["delta_units"] > 0)["asset"] == "s10002"
    assert all(t["asset"] != "s10001" for t in opening)
