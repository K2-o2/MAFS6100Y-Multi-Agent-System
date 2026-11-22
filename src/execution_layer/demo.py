"""Deterministic synthetic inputs for two-sample C6/C8 demonstrations; never live evidence."""

import csv
import math
from datetime import date, timedelta
from pathlib import Path

from research_layer.contracts import (
    DateRange,
    ExperimentPlan,
    FactorProposal,
    PlannedTest,
    TimeSplits,
)
from research_layer.us_data import MEMBERSHIP_FILE, PRICE_DIR, SPY_FILE

from .data import CsvDataService
from .gateway import LocalExecutionGateway
from .packages import export_package
from .protocol import C6Protocol
from .store import LocalKnowledgeStore


def write_demo_data(root: Path) -> None:
    (root / PRICE_DIR).mkdir(parents=True, exist_ok=False)
    dates = []
    day = date(2019, 12, 2)
    while day <= date(2020, 6, 30):
        if day.weekday() < 5:
            dates.append(day)
        day += timedelta(days=1)
    with (root / SPY_FILE).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["DlyCalDt"])
        writer.writerows([[day.isoformat()] for day in dates])
    with (root / MEMBERSHIP_FILE).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["permno", "start_date", "end_date"])
        writer.writerows([[10001 + i, "2000-01-01", "2021-12-31"] for i in range(20)])
    for i in range(20):
        with (root / PRICE_DIR / f"s{10001 + i}.csv").open(
            "w", newline="", encoding="utf-8"
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(
                ["DATE", "Adj_Open", "Adj_High", "Adj_Low", "Adj_Close", "Adj_Volume", "Adj_MktCap"]
            )
            for n, day in enumerate(dates):
                open_ = (20 + i) * math.exp(0.0001 * (i - 10) * n + 0.035 * math.sin(n / 9 + i / 3))
                close = open_ * (1 + 0.001 * math.sin(n + i))
                writer.writerow(
                    [
                        day.strftime("%Y%m%d"),
                        open_,
                        max(open_, close) * 1.01,
                        min(open_, close) * 0.99,
                        close,
                        10000 + i * 100,
                        close * (1000000 + i * 10000),
                    ]
                )


def demo_plan(snapshot_id: str, *, metrics_only: bool = False) -> ExperimentPlan:
    plan = ExperimentPlan(
        plan_id="c6-demo-plan",
        research_id="c6-synthetic-demo",
        hypothesis_id="c6-demo-h1",
        revision=1,
        snapshot_id=snapshot_id,
        universe="Synthetic 20-stock point-in-time universe",
        factor=FactorProposal(
            conceptual_expression="rank(-return(close,5))",
            required_fields=("close",),
            lookback_days=5,
            direction="positive",
        ),
        splits=TimeSplits(
            train=DateRange(start=date(2020, 1, 1), end=date(2020, 2, 28)),
            validation=DateRange(start=date(2020, 3, 16), end=date(2020, 5, 15)),
            holdout=DateRange(start=date(2020, 6, 1), end=date(2020, 6, 30)),
        ),
        holding_period_days=5,
        signal_lag_days=1,
        rebalance_every_days=5,
        purge_calendar_days=10,
        costs_bps=(0, 10, 30),
        metrics=("rank_ic", "ic_ir", "sharpe", "max_drawdown", "turnover"),
        tests=(
            PlannedTest(
                test_id="c7-pending",
                purpose="Validate before research acceptance.",
                procedure="Audit temporal integrity, serial dependence and registered risks in C7.",
                addresses_issue_ids=(),
            ),
        ),
        point_in_time_membership=True,
        holdout_policy="locked_until_spec_and_parameters_frozen",
        rejection_criteria=(
            "Do not accept synthetic evidence or a result without formal C7 validation.",
        ),
    )
    if metrics_only:
        from .metric_validation import REJECTION_CRITERIA, metric_tests

        fields = plan.model_dump(mode="json")
        fields.update(
            plan_id="c7-metrics-demo-plan",
            costs_bps=[1.0],
            tests=[t.model_dump(mode="json") for t in metric_tests()],
            rejection_criteria=list(REJECTION_CRITERIA),
        )
        plan = ExperimentPlan.model_validate(fields)
    return plan


def run_demo(
    output: Path, *, code_commit: str, code_dirty: bool, metrics_only: bool = False
) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    write_demo_data(output / "data")
    store = LocalKnowledgeStore(output / "store")
    source = CsvDataService(output / "data", store.root / "snapshots")
    manifest = source.freeze(research_as_of=date(2020, 5, 15), source_kind="synthetic")
    from .protocol import MetricsProtocol

    plan = demo_plan(manifest.snapshot_id, metrics_only=metrics_only)
    protocol = MetricsProtocol() if metrics_only else C6Protocol()
    (output / "plan.json").write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (output / "protocol.json").write_text(
        protocol.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    reg = store.register(plan, protocol, code_commit=code_commit, code_dirty=code_dirty)
    gateway = LocalExecutionGateway(store, output / "data")
    results = {}
    for split in ("train", "validation"):
        result = gateway.execute_registered(
            reg.registration_id, split=split, run_id=f"c6-demo-{split}"
        )
        (output / f"{split}.json").write_text(
            result.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        results[split] = result.kind
    verdict = None
    if metrics_only:
        from .metric_validation import MetricsValidationService

        assessment = MetricsValidationService(store).assess_registered(
            reg.registration_id,
            train_run_id="c6-demo-train",
            validation_run_id="c6-demo-validation",
            run_id="c7-demo-assessment",
        )
        (output / "c7.json").write_text(
            assessment.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        results["c7"] = assessment.kind
        verdict = (
            assessment.evidence_decision.verdict if assessment.kind == "completed" else "invalid"
        )
    package = export_package(store, reg.registration_id, output / "research.zip")
    return {
        "registration_id": reg.registration_id,
        "snapshot_id": manifest.snapshot_id,
        "source_kind": "synthetic",
        "is_mock": True,
        "results": results,
        "c7": "metrics-only" if metrics_only else "pending",
        "metric_verdict": verdict,
        "package": str(package.resolve()),
    }
