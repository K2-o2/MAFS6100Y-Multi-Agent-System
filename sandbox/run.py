"""CLI for the sandbox reference evaluator.

Examples:
    python -m sandbox.run --data-root data --plan runs/live/plans/plan-h-1-r2.json
    python -m sandbox.run --data-root data --expression "-return(close,5)" \
        --start 2018-01-01 --end 2021-12-01

The sandbox is not member B's engine. It exists so the research layer can be demonstrated with a
real rank-IC number on the US panel. It refuses to evaluate the locked holdout.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from research_layer.contracts import ExperimentPlan

from .engine import load_panel, max_window, parse
from .evaluator import evaluate_window


def _format(value: float | None, percent: bool = False) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.2f}%" if percent else f"{value:.4f}"


def render(report: dict, plan_id: str | None) -> str:
    metrics = report["metrics"]
    lines = [
        f"# Sandbox factor evaluation{f' — {plan_id}' if plan_id else ''}",
        "",
        "Development-only reference evaluator. Not member B's engine, not a tradable portfolio, "
        "and not a holdout test.",
        "",
        "## Input",
        "",
        f"- Expression: `{report['expression']}`",
        f"- Direction: {report['direction']} (applied once)",
        f"- Window: {report['window']['start']} to {report['window']['end']}",
        f"- Signal lag: {report['lag']} trading day(s); holding: {report['holding']} day(s)",
        f"- Assets loaded: {report['n_assets']}; signal dates: {report['n_signal_dates']}",
        f"- Mean coverage: {_format(report['mean_coverage'], percent=True)}",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Rank IC (mean) | {_format(metrics['rank_ic'])} |",
        f"| ICIR (not annualised) | {_format(metrics['ic_ir'])} |",
        f"| Top-minus-bottom spread | {_format(metrics['quantile_spread'], percent=True)} |",
        f"| Net spread at {report['cost_bps']} bps | "
        f"{_format(metrics['net_quantile_spread'], percent=True)} |",
        f"| Quantile monotonicity | {_format(metrics['monotonicity'])} |",
        "",
        "## Yearly rank IC",
        "",
        "| Year | Rank IC |",
        "| --- | --- |",
    ]
    lines += [f"| {year} | {_format(value)} |" for year, value in report["yearly_rank_ic"].items()]
    lines += ["", "## Quantile mean forward returns", "", "| Quantile | Mean |", "| --- | --- |"]
    lines += [
        f"| {index + 1} | {_format(value, percent=True)} |"
        for index, value in enumerate(report["quantile_mean_returns"])
    ]
    lines += ["", report["notes"], ""]
    return "\n".join(lines)


def call_factory(args: argparse.Namespace) -> tuple[dict, str | None]:
    start = args.start
    end = args.end
    expression = args.expression
    direction = args.direction
    lag = args.lag
    holding = args.holding
    cost = args.cost_bps
    plan_id = None
    if args.plan:
        plan = ExperimentPlan.model_validate_json(args.plan.read_text(encoding="utf-8"))
        if end is None:
            start, end = plan.splits.validation.start, plan.splits.validation.end
        expression = expression or plan.factor.conceptual_expression
        direction = args.direction if args.direction else plan.factor.direction
        lag = args.lag if args.lag is not None else plan.signal_lag_days
        holding = args.holding if args.holding is not None else plan.holding_period_days
        cost = args.cost_bps if args.cost_bps is not None else max(plan.costs_bps)
        plan_id = plan.plan_id
        if end > plan.splits.validation.end:
            raise ValueError("sandbox refuses to evaluate beyond the plan's validation split")
    if expression is None or start is None or end is None:
        raise ValueError("pass --plan, or --expression with --start and --end")
    assert end >= start
    return {
        "expression": expression,
        "start": start,
        "end": end,
        "direction": direction or "positive",
        "lag": lag or 1,
        "holding": holding or 5,
        "cost": cost,
    }, plan_id


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Sandbox US factor evaluator (development only)")
    p.add_argument("--data-root", type=Path, default=Path("data"))
    p.add_argument("--plan", type=Path, help="ExperimentPlan JSON; uses the validation split")
    p.add_argument("--expression")
    p.add_argument("--start", type=date.fromisoformat)
    p.add_argument("--end", type=date.fromisoformat)
    p.add_argument("--direction", choices=("positive", "negative"))
    p.add_argument("--lag", type=int)
    p.add_argument("--holding", type=int)
    p.add_argument("--cost-bps", type=float)
    p.add_argument("--max-assets", type=int, default=150, help="Deterministic PERMNO subset")
    p.add_argument("--output", type=Path, help="New output directory")
    p.add_argument(
        "--evidence-out",
        type=Path,
        help="Write an EvidencePacket with these validation observations for a later run",
    )
    return p


def evidence_packet(report: dict, data_root: Path, max_assets: int):
    """Wrap validation observations in an EvidencePacket usable by `research run --evidence`."""
    from research_layer.contracts import EvidenceItem
    from research_layer.us_data import build_evidence

    as_of = date.fromisoformat(report["window"]["end"])
    base = build_evidence(data_root, as_of)
    metrics = report["metrics"]
    yearly = ", ".join(f"{year}:{value:.4f}" for year, value in report["yearly_rank_ic"].items())
    items = tuple(base.items) + (
        EvidenceItem(
            evidence_id="sandbox-rank-ic",
            source="sandbox reference evaluator",
            summary=(
                f"Validation-only observation for {report['expression']} "
                f"(direction={report['direction']}, lag={report['lag']}, "
                f"holding={report['holding']}, "
                f"window {report['window']['start']} to {report['window']['end']}): "
                f"mean rank IC {metrics['rank_ic']}, ICIR {metrics['ic_ir']}, "
                f"{report['n_signal_dates']} signal dates, {report['n_assets']} assets, "
                f"mean coverage {report['mean_coverage']}. Yearly IC: {yearly}."
            ),
            available_at=as_of,
            kind="observation",
        ),
        EvidenceItem(
            evidence_id="sandbox-quantiles",
            source="sandbox reference evaluator",
            summary=(
                f"Five-quantile mean forward returns {report['quantile_mean_returns']}; "
                f"top-minus-bottom spread {metrics['quantile_spread']}; "
                f"net at {report['cost_bps']} bps {metrics['net_quantile_spread']}; "
                f"monotonicity {metrics['monotonicity']}."
            ),
            available_at=as_of,
            kind="observation",
        ),
    )
    limitations = tuple(base.limitations) + (
        "Sandbox observations come from A's development evaluator, not B's audited C7 metrics.",
        f"Sample restricted to {max_assets} PERMNOs selected by sort order, so cross-sectional "
        "statistics are biased and not representative of the S&P 500 universe.",
        "Feeding validation observations back into hypothesis revision risks validation snooping; "
        "the locked holdout remains inaccessible.",
    )
    return base.model_copy(update={"items": items, "limitations": limitations})


def main() -> int:
    args = parser().parse_args()
    try:
        config, plan_id = call_factory(args)
        expression = config["expression"]
        parse(expression)
        lookback = max_window(parse(expression))
        panel = load_panel(
            args.data_root,
            config["start"],
            config["end"],
            lookback=lookback,
            holding=config["holding"],
            lag=config["lag"],
            max_assets=args.max_assets,
        )
        report = evaluate_window(
            panel,
            expression,
            start=config["start"],
            end=config["end"],
            direction=config["direction"],
            lag=config["lag"],
            holding=config["holding"],
            cost_bps=config["cost"],
        )
        output = args.output or Path("runs") / f"sandbox-{datetime.now():%Y%m%d-%H%M%S}"
        output.mkdir(parents=True, exist_ok=False)
        (output / "sandbox_report.json").write_text(
            json.dumps({"plan_id": plan_id, **report}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (output / "report.md").write_text(render(report, plan_id), encoding="utf-8")
        if args.evidence_out:
            packet = evidence_packet(report, args.data_root, args.max_assets)
            args.evidence_out.write_text(packet.model_dump_json(indent=2) + "\n", encoding="utf-8")
            print(f"Evidence: {args.evidence_out.resolve()}")
        metrics = report["metrics"]
        print(
            f"rank_ic={metrics['rank_ic']:.4f} "
            f"ic_ir={metrics['ic_ir'] if metrics['ic_ir'] is None else round(metrics['ic_ir'], 3)} "
            f"dates={report['n_signal_dates']} assets={report['n_assets']}"
            if metrics["rank_ic"] is not None
            else f"no valid signal dates; assets={report['n_assets']}"
        )
        print(f"Report: {(output / 'report.md').resolve()}")
        return 0
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        print(f"Sandbox error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
