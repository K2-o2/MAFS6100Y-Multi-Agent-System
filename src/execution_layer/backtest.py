"""Scheduled net-delta portfolio accounting, independent of statistical acceptance."""

from __future__ import annotations

import bisect
import math
import statistics
from dataclasses import dataclass, field

from research_layer.contracts import BacktestResult, ExperimentPlan, FactorSpec, MetricValue
from research_layer.orchestrator import plan_digest

from .data import MarketPanel, asset_key
from .dsl import CompiledFormula, spearman
from .protocol import C6Protocol, digest


@dataclass
class BacktestReport:
    split: str
    cost_bps: float
    daily: list[dict] = field(default_factory=list)
    trades: list[dict] = field(default_factory=list)
    positions: list[dict] = field(default_factory=list)
    ic: list[dict] = field(default_factory=list)
    metrics: dict[str, float | None] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        return {
            "split": self.split,
            "cost_bps": self.cost_bps,
            "metrics": self.metrics,
            "daily_rows": len(self.daily),
            "trade_rows": len(self.trades),
            "position_rows": len(self.positions),
            "ic_rows": len(self.ic),
            "warnings": self.warnings,
        }


class BacktestError(ValueError):
    def __init__(self, code: str, detail: str, report: BacktestReport):
        super().__init__(detail)
        self.code = code
        self.report = report


def run_backtest(
    plan: ExperimentPlan,
    protocol: C6Protocol,
    panel: MarketPanel,
    formula: CompiledFormula,
    factors: dict[str, list[float | None]],
    *,
    split: str,
    cost_bps: float,
) -> BacktestReport:
    report = BacktestReport(split, cost_bps)

    def fail(code, detail):
        raise BacktestError(code, detail, report)

    def finite_sum(values):
        try:
            value = math.fsum(values)
            if not math.isfinite(value):
                fail("INSUFFICIENT_CAPITAL", "non-finite accounting arithmetic")
            return value
        except (ValueError, OverflowError):
            fail("INSUFFICIENT_CAPITAL", "accounting arithmetic exceeds finite precision")

    if split not in {"train", "validation"}:
        fail("HOLDOUT_LOCKED", "C6 does not release holdout")
    protocol.check_plan(plan)
    if cost_bps not in plan.costs_bps:
        fail("CONTRACT_MISMATCH", "unregistered transaction-cost scenario")
    period = getattr(plan.splits, split)
    if panel.requested_start is not None and (
        panel.requested_start != period.start or panel.requested_end != period.end
    ):
        fail("CONTRACT_MISMATCH", "prepared panel does not cover the registered sample")
    dates, fields = panel.dates, panel.fields
    begin = bisect.bisect_left(dates, period.start)
    end = bisect.bisect_right(dates, period.end) - 1
    horizon, lag = plan.holding_period_days, plan.signal_lag_days
    signal0 = max(begin, formula.lookback)
    if signal0 > begin:
        report.warnings.append(
            "Pre-sample causal history is insufficient; the first signal waits for warmup."
        )
    first = signal0 + lag
    entries = list(range(first, end - horizon + 1, horizon))
    if not entries:
        fail("INSUFFICIENT_DATA", "no complete registered holding cycle fits inside the sample")
    schedule = {i: i - lag for i in entries}
    final_exit = entries[-1] + horizon
    cash = protocol.initial_nav
    quantities = {}
    proceeds = {}
    previous_nav = cash
    peak = cash
    drawdown = 0.0
    direction = 1 if plan.factor.direction == "positive" else -1

    def price(asset, index, kind):
        series = fields[kind].get(asset)
        value = series[index] if series is not None else None
        if value is None or not math.isfinite(value) or value <= 0:
            fail("DATA_QUALITY_FAILED", f"missing or invalid {kind}: {asset} on {dates[index]}")
        return value

    def money_state(qs, locked, balance, prices):
        long_value = finite_sum(max(q, 0) * prices[a] for a, q in qs.items())
        short_value = finite_sum(max(-q, 0) * prices[a] for a, q in qs.items())
        restricted = finite_sum(locked.values())
        nav = balance + long_value - short_value
        available = balance - restricted - short_value
        if not all(math.isfinite(v) for v in (nav, available, balance)) or nav <= 0:
            fail("INSUFFICIENT_CAPITAL", "non-positive or non-finite portfolio net assets")
        if available < -max(1e-8, abs(nav) * 1e-12):
            fail("INSUFFICIENT_CAPITAL", "cash cannot cover restricted proceeds and collateral")
        return {
            "cash": balance,
            "restricted_proceeds": restricted,
            "collateral": short_value,
            "available_cash": available,
            "long_value": long_value,
            "short_value": short_value,
            "nav": nav,
            "gross_exposure": (long_value + short_value) / nav,
            "net_exposure": (long_value - short_value) / nav,
        }

    for index in range(begin, end + 1):
        day = dates[index].isoformat()
        traded_notional, fees, turnover = 0.0, 0.0, 0.0
        if index in schedule or index == final_exit:
            target_scores = {}
            if index in schedule:
                signal = schedule[index]
                for asset in panel.membership[dates[signal]]:
                    series = factors.get(asset)
                    value = series[signal] if series is not None else None
                    if value is not None and math.isfinite(value):
                        target_scores[asset] = direction * value
                count = math.floor(len(target_scores) * protocol.long_selection_fraction)
                if count < 1 or 2 * count > len(target_scores):
                    fail(
                        "INSUFFICIENT_DATA",
                        f"cannot form both 10% legs on signal date {dates[signal]}",
                    )
                ordered = sorted(target_scores, key=lambda a: (-target_scores[a], asset_key(a)))
                longs, shorts = ordered[:count], ordered[-count:]
                if len(set(target_scores.values())) == 1:
                    warning = "Some rebalance signals have no cross-sectional dispersion."
                    if warning not in report.warnings:
                        report.warnings.append(warning)
            else:
                longs, shorts = [], []
            assets = set(quantities) | set(longs) | set(shorts)
            opens = {a: price(a, index, "open") for a in assets}
            nav_before = cash + finite_sum(q * opens[a] for a, q in quantities.items())
            if not math.isfinite(nav_before) or nav_before <= 0:
                fail("INSUFFICIENT_CAPITAL", "non-positive net assets before scheduled trading")
            targets = {
                a: nav_before * protocol.long_exposure / len(longs) / opens[a] for a in longs
            }
            targets.update(
                {a: -nav_before * protocol.short_exposure / len(shorts) / opens[a] for a in shorts}
            )
            new_proceeds = dict(proceeds)
            pending = []
            for asset in sorted(assets, key=asset_key):
                old, new = quantities.get(asset, 0.0), targets.get(asset, 0.0)
                delta = new - old
                if delta == 0:
                    continue
                notional = delta * opens[asset]
                fee = abs(notional) * cost_bps / 10000
                if new >= 0:
                    new_proceeds.pop(asset, None)
                elif old >= 0:
                    new_proceeds[asset] = -new * opens[asset]
                elif new < old:
                    new_proceeds[asset] = proceeds[asset] + (old - new) * opens[asset]
                else:
                    new_proceeds[asset] = proceeds[asset] * (new / old)
                pending.append(
                    {
                        "date": day,
                        "asset": asset,
                        "units_before": old,
                        "units_after": new,
                        "delta_units": delta,
                        "price": opens[asset],
                        "signed_notional": notional,
                        "fee": fee,
                        "reason": "final_exit" if index == final_exit else "rebalance",
                        "signal_date": dates[schedule[index]].isoformat()
                        if index in schedule
                        else "",
                        "nav_before": nav_before,
                    }
                )
            fees = finite_sum(t["fee"] for t in pending)
            traded_notional = finite_sum(abs(t["signed_notional"]) for t in pending)
            next_cash = cash - finite_sum(t["signed_notional"] for t in pending) - fees
            money_state(targets, new_proceeds, next_cash, opens)
            cash, quantities, proceeds = next_cash, targets, new_proceeds
            turnover = traded_notional / nav_before
            report.trades.extend(pending)
        closes = {a: price(a, index, "close") for a in quantities}
        state = money_state(quantities, proceeds, cash, closes)
        daily_return = state["nav"] / previous_nav - 1
        if not math.isfinite(daily_return):
            fail("INSUFFICIENT_CAPITAL", "daily return exceeds finite precision")
        peak = max(peak, state["nav"])
        drawdown = max(drawdown, 1 - state["nav"] / peak)
        report.daily.append(
            {
                "date": day,
                **state,
                "return": daily_return,
                "fee": fees,
                "traded_notional": traded_notional,
                "turnover": turnover,
            }
        )
        for asset in sorted(quantities, key=asset_key):
            report.positions.append(
                {
                    "date": day,
                    "asset": asset,
                    "units": quantities[asset],
                    "close": closes[asset],
                    "signed_market_value": quantities[asset] * closes[asset],
                    "restricted_proceeds": proceeds.get(asset, 0.0),
                    "collateral": max(-quantities[asset], 0) * closes[asset],
                }
            )
        previous_nav = state["nav"]

    # Forward observations are used only for diagnostics, never to select or replace holdings.
    for signal in range(max(begin, formula.lookback), end + 1):
        entry, exit_ = signal + lag, signal + lag + horizon
        if exit_ > end:
            break
        scores, labels = [], []
        eligible = 0
        for asset in sorted(panel.membership[dates[signal]], key=asset_key):
            series = factors.get(asset)
            factor = series[signal] if series is not None else None
            if factor is None:
                continue
            eligible += 1
            first_price, last_price = fields["open"][asset][entry], fields["open"][asset][exit_]
            if first_price is None or last_price is None or first_price <= 0 or last_price <= 0:
                continue
            scores.append(direction * factor)
            labels.append(last_price / first_price - 1)
        report.ic.append(
            {
                "date": dates[signal].isoformat(),
                "rank_ic": spearman(scores, labels),
                "eligible": eligible,
                "paired": len(scores),
                "label_coverage": len(scores) / eligible if eligible else 0.0,
            }
        )
    ics = [row["rank_ic"] for row in report.ic if row["rank_ic"] is not None]
    returns = [row["return"] for row in report.daily]
    ic_std = statistics.stdev(ics) if len(ics) > 1 else 0
    ret_std = statistics.stdev(returns) if len(returns) > 1 else 0
    report.metrics = {
        "rank_ic": statistics.mean(ics) if ics else None,
        "ic_ir": statistics.mean(ics) / ic_std if ic_std > 0 else None,
        "sharpe": statistics.mean(returns) / ret_std * math.sqrt(protocol.annualization_days)
        if ret_std > 0
        else None,
        "max_drawdown": drawdown,
        "turnover": statistics.mean(row["turnover"] for row in report.daily),
        "net_return": previous_nav / protocol.initial_nav - 1,
        "total_fees": math.fsum(row["fee"] for row in report.daily),
        "mean_label_coverage": statistics.mean(row["label_coverage"] for row in report.ic)
        if report.ic
        else None,
    }
    if not ics:
        report.warnings.append(
            "No valid daily RankIC observations; required metric evidence is insufficient."
        )
    return report


def result_from_report(
    plan: ExperimentPlan, factor: FactorSpec, report: BacktestReport, *, is_mock: bool
) -> BacktestResult:
    units = {
        "rank_ic": "correlation",
        "ic_ir": "ratio",
        "sharpe": "ratio",
        "max_drawdown": "fraction",
        "turnover": "daily_one_way_notional_per_nav",
        "net_return": "fraction",
        "total_fees": "initial_nav_currency_units",
        "mean_label_coverage": "fraction",
    }
    metrics = tuple(
        MetricValue(name=name, value=value, unit=units[name])
        for name, value in report.metrics.items()
    )
    return BacktestResult(
        result_id="result-"
        + digest({"factor": factor.model_dump(mode="json"), "summary": report.summary()})[:32],
        plan_id=plan.plan_id,
        factor_id=factor.factor_id,
        factor_version=factor.factor_version,
        data_version=factor.data_version,
        split=report.split,
        period=getattr(plan.splits, report.split),
        status="succeeded",
        metrics=metrics,
        failure_reason=None,
        is_mock=is_mock,
        warnings=tuple(report.warnings)
        + (
            "Adjusted-price simulation units, zero borrow/interest, provisional data audits.",
            "Sharpe uses sample daily volatility, 252 trading days and a zero reference rate.",
            "ICIR is daily mean RankIC divided by sample standard deviation, not annualized.",
            "C6 accounting completed; this raw result precedes separate C7 metrics assessment.",
        ),
    )


class C6Evaluator:
    """One immutable prepared sample reused across its independent cost scenarios."""

    def __init__(self, protocol, panel, formula, factors):
        self.protocol, self.panel, self.formula, self.factors = protocol, panel, formula, factors

    def evaluate_report(self, plan, factor, *, split, cost_bps):
        expected_version = (
            "c6-"
            + digest(
                {
                    "plan": plan_digest(plan),
                    "protocol": self.protocol.model_dump(mode="json"),
                    "snapshot": self.panel.manifest.snapshot_id,
                }
            )[:32]
        )
        if (
            factor.plan_id != plan.plan_id
            or factor.data_version != self.panel.manifest.snapshot_id
            or factor.expression != self.formula.expression
            or factor.expression != plan.factor.conceptual_expression
            or factor.dsl_version != self.protocol.dsl_version
            or factor.signal_lag_days != plan.signal_lag_days
            or factor.factor_version != expected_version
        ):
            raise ValueError("prepared evaluator does not match registered factor/plan")
        return run_backtest(
            plan,
            self.protocol,
            self.panel,
            self.formula,
            self.factors,
            split=split,
            cost_bps=cost_bps,
        )

    async def evaluate(self, plan, factor, *, split, cost_bps):
        report = self.evaluate_report(plan, factor, split=split, cost_bps=cost_bps)
        return result_from_report(
            plan, factor, report, is_mock=self.panel.manifest.source_kind == "synthetic"
        )
