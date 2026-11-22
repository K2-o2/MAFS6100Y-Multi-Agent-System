"""C7 descriptive metrics and frozen gates. No significance tests or inference statistics."""

from __future__ import annotations

import csv
import io
import json
import math
import statistics
from datetime import date
from typing import Literal

from pydantic import TypeAdapter

from research_layer.contracts import (
    Contract,
    ExecutionBundle,
    Identifier,
    KnowledgeRecord,
    PlannedTest,
    ValidationCheck,
    ValidationReport,
)
from research_layer.orchestrator import plan_digest
from research_layer.runtime import InvalidResponse

from .contracts import (
    OUTCOME_ADAPTER,
    ArtifactRef,
    EvidenceDecision,
    ExecutionFailure,
    ExecutionSuccess,
    ScenarioResult,
)
from .data import DataManifest
from .handoff import validate_handoff
from .protocol import MetricsProtocol, canonical, digest

TEST_PROCEDURES = {
    "c7-metrics": "Compute train and validation RankIC and compare with the frozen metric gates.",
    "c7-cost": "Compute validation net return after the registered 1 bps one-way transaction cost.",
    "c7-integrity": (
        "Check source identities, ledger identities, metric summaries and transaction fees."
    ),
    "c7-boundaries": (
        "Check sample dates and label overlap boundaries without statistical inference."
    ),
}
REJECTION_CRITERIA = (
    "Reject if train RankIC < 0.05.",
    "Reject if validation RankIC < 0.03.",
    "Reject if validation net return <= 0 at 1 bps one-way cost.",
    "Do not accept invalid, incomplete or synthetic evidence.",
)


def metric_tests() -> tuple[PlannedTest, ...]:
    return tuple(
        PlannedTest(
            test_id=key,
            purpose="Execute the registered metrics-only check.",
            procedure=procedure,
            addresses_issue_ids=(),
        )
        for key, procedure in TEST_PROCEDURES.items()
    )


class MetricAssessment(Contract):
    assessment_version: Literal["metric-assessment-v1"] = "metric-assessment-v1"
    mode: Literal["metrics-only"] = "metrics-only"
    registration_id: Identifier
    run_id: Identifier
    sources: tuple[ArtifactRef, ...]
    metrics: dict[str, dict[str, float | None]]
    checks: tuple[ValidationCheck, ...]
    verdict: Literal["support", "against", "insufficient", "invalid"]
    unexecuted_requirements: tuple[str, ...]
    limitations: tuple[str, ...]


class ValidationInputError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise ValidationInputError(message)


def _number(value, *, nullable=False):
    if nullable and value in (None, ""):
        return None
    _require(not isinstance(value, bool), "boolean is not a numeric observation")
    try:
        number = float(value)
    except (ValueError, TypeError) as exc:
        raise ValidationInputError("invalid numeric observation") from exc
    _require(math.isfinite(number), "non-finite numeric observation")
    return number


def _close(left, right):
    if left is None or right is None:
        return left is right
    return math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-10)


def _check(condition, name, detail):
    return ValidationCheck(name=name, passed=condition, detail=detail)


def _unexecuted(plan):
    return [
        f"test:{t.test_id}" for t in plan.tests if TEST_PROCEDURES.get(t.test_id) != t.procedure
    ] + [f"criterion:{item}" for item in plan.rejection_criteria if item not in REJECTION_CRITERIA]


def _gate_flags(metrics, protocol, real, unsupported):
    train, validation = metrics["train"], metrics["validation"]
    return {
        "non_mock_source": real,
        "registered_requirements": not unsupported,
        "required_metrics_available": all(
            v is not None
            for v in (train["rank_ic"], validation["rank_ic"], validation["net_return"])
        ),
        "train_rank_ic": train["rank_ic"] is not None
        and train["rank_ic"] >= protocol.min_train_rank_ic,
        "validation_rank_ic": validation["rank_ic"] is not None
        and validation["rank_ic"] >= protocol.min_validation_rank_ic,
        "validation_net_return": validation["net_return"] is not None
        and validation["net_return"] > 0,
    }


def _verdict(flags):
    if not all(
        flags[k]
        for k in ("non_mock_source", "registered_requirements", "required_metrics_available")
    ):
        return "insufficient"
    return "support" if all(flags.values()) else "against"


def _metric_rows(store, scenario, source, period):
    """Use the C6 summary's explicit references, never glob a directory or select the best file."""
    allowed = {canonical(ref) for ref in scenario.artifacts}
    summaries, manifests, calendars = [], [], []
    for ref in scenario.artifacts:
        if ref.media_type != "application/json":
            continue
        body = json.loads(store.read_ref(ref))
        if "snapshot_id" in body and "source_kind" in body:
            manifests.append(DataManifest.model_validate(body))
        if body.get("kind") == "c6-calendar-v1":
            calendars.append(body)
        if (
            body.get("run_id") == source.run_id
            and body.get("split") == source.split
            and "complete" in body
        ):
            summaries.append(body)
    _require(
        len(summaries) == len(manifests) == len(calendars) == 1,
        "missing or ambiguous source summary/manifest/calendar",
    )
    manifest, calendar = manifests[0], calendars[0]
    _require(
        calendar["snapshot_id"] == manifest.snapshot_id
        and calendar["split"] == source.split
        and calendar["period"] == period.model_dump(mode="json"),
        "calendar binding mismatch",
    )
    dates = calendar["dates"]
    _require(dates == sorted(set(dates)), "calendar dates must be sorted and unique")
    _require(
        all(period.start <= date.fromisoformat(d) <= period.end for d in dates),
        "calendar exceeds sample",
    )
    summary = summaries[0]
    _require(summary["complete"] is True, "partial ledger cannot support assessment")
    _require(summary["cost_bps"] == 1.0, "source summary does not use 1 bps")
    datasets = {key: [] for key in ("daily", "trades", "positions", "ic")}
    seen = set()
    for raw in summary["files"]:
        ref = ArtifactRef.model_validate(raw)
        _require(
            canonical(ref) in allowed and ref.uri not in seen, "unbound or duplicate summary file"
        )
        seen.add(ref.uri)
        reader = csv.DictReader(io.StringIO(store.read_ref(ref).decode("utf-8")))
        names = set(reader.fieldnames or [])
        if {"nav", "cash", "available_cash"} <= names:
            kind = "daily"
        elif {"delta_units", "signed_notional", "reason"} <= names:
            kind = "trades"
        elif {"units", "signed_market_value", "close"} <= names:
            kind = "positions"
        elif {"rank_ic", "eligible", "paired", "label_coverage"} <= names:
            kind = "ic"
        else:
            raise ValidationInputError("unknown required ledger file")
        for row in reader:
            day = date.fromisoformat(row["date"])
            _require(period.start <= day <= period.end, "ledger row is outside registered split")
            datasets[kind].append(row)
    for kind, rows in datasets.items():
        count_key = {"trades": "trade_rows", "positions": "position_rows"}.get(kind, kind + "_rows")
        _require(
            len(rows) == summary[count_key],
            "summary row count differs from artifacts",
        )
        rows.sort(key=lambda r: (r["date"], r.get("asset", "")))
    _require(all(datasets[k] for k in datasets), "missing required ledger rows")
    for kind in ("daily", "ic"):
        _require(
            len({r["date"] for r in datasets[kind]}) == len(datasets[kind]),
            "duplicate observation dates",
        )
    for kind in ("trades", "positions"):
        _require(
            len({(r["date"], r["asset"]) for r in datasets[kind]}) == len(datasets[kind]),
            "duplicate asset observations",
        )
    _require(
        [r["date"] for r in datasets["daily"]] == dates, "daily ledger does not cover its calendar"
    )
    return datasets, summary, manifest, calendar


def recompute_metrics(store, registration, source, scenario):
    plan, protocol = registration.plan, registration.protocol
    period = getattr(plan.splits, source.split)
    rows, summary, manifest, calendar = _metric_rows(store, scenario, source, period)
    _require(manifest.snapshot_id == plan.snapshot_id, "source manifest uses another snapshot")
    _require(
        scenario.bundle.result.is_mock == (manifest.source_kind == "synthetic"),
        "mock flag contradicts the source declaration",
    )
    previous, peak, drawdown = protocol.initial_nav, protocol.initial_nav, 0.0
    previous_cash, held = protocol.initial_nav, {}
    returns, turnovers, fees = [], [], []
    daily_map = {r["date"]: r for r in rows["daily"]}
    trades_by_day, positions_by_day = {}, {}
    dates = calendar["dates"]
    _require(
        calendar["signal_lag_days"] == plan.signal_lag_days
        and calendar["holding_period_days"] == plan.holding_period_days,
        "calendar timing mismatch",
    )
    history, prehistory = (
        _number(calendar["formula_lookback"]),
        _number(calendar["pre_sample_observations"]),
    )
    _require(
        history >= 0 and prehistory >= 0 and history.is_integer() and prehistory.is_integer(),
        "invalid calendar history",
    )
    first_signal = max(0, int(history - prehistory))
    first_entry = first_signal + plan.signal_lag_days
    entries = list(
        range(first_entry, len(dates) - plan.holding_period_days, plan.holding_period_days)
    )
    _require(bool(entries), "no complete source cycle")
    exit_index = entries[-1] + plan.holding_period_days
    entry_signals = {dates[i]: dates[i - plan.signal_lag_days] for i in entries}
    valid_trade_dates = {*entry_signals, dates[exit_index]}
    expected_ic_dates = dates[
        first_signal : len(dates) - plan.signal_lag_days - plan.holding_period_days
    ]
    _require(
        [r["date"] for r in rows["ic"]] == expected_ic_dates,
        "IC labels are missing or cross sample boundaries",
    )
    for row in rows["trades"]:
        price, delta = _number(row["price"]), _number(row["delta_units"])
        notional, fee = _number(row["signed_notional"]), _number(row["fee"])
        _require(price > 0 and _close(delta * price, notional), "trade notional mismatch")
        _require(
            _close(_number(row["units_after"]) - _number(row["units_before"]), delta),
            "trade quantity mismatch",
        )
        _require(_close(fee, abs(notional) / 10000), "transaction fee is not 1 bps")
        _require(row["date"] in daily_map, "trade has no corresponding daily ledger")
        _require(row["date"] in valid_trade_dates, "unscheduled trade date")
        if row["date"] in entry_signals:
            _require(
                row["signal_date"] == entry_signals[row["date"]] and row["reason"] == "rebalance",
                "incorrect rebalance signal date",
            )
        else:
            _require(
                not row["signal_date"] and row["reason"] == "final_exit",
                "incorrect final liquidation",
            )
        _require(date.fromisoformat(row["date"]) <= period.end, "trade exceeds split")
        if row["signal_date"]:
            _require(
                date.fromisoformat(row["signal_date"]) < date.fromisoformat(row["date"]),
                "non-positive signal delay",
            )
        trades_by_day.setdefault(row["date"], []).append(row)
    for row in rows["positions"]:
        _require(
            _close(
                _number(row["units"]) * _number(row["close"]), _number(row["signed_market_value"])
            ),
            "position valuation mismatch",
        )
        _require(row["date"] in daily_map, "position has no corresponding daily ledger")
        positions_by_day.setdefault(row["date"], []).append(row)
    for row in rows["daily"]:
        n = {
            key: _number(row[key])
            for key in (
                "nav",
                "cash",
                "long_value",
                "short_value",
                "restricted_proceeds",
                "collateral",
                "available_cash",
                "return",
                "turnover",
                "fee",
                "traded_notional",
                "gross_exposure",
                "net_exposure",
            )
        }
        _require(n["nav"] > 0, "non-positive daily net assets")
        _require(
            _close(n["nav"], n["cash"] + n["long_value"] - n["short_value"]),
            "net assets do not reconcile",
        )
        _require(
            _close(n["available_cash"], n["cash"] - n["restricted_proceeds"] - n["collateral"]),
            "available cash does not reconcile",
        )
        _require(
            n["available_cash"] >= -max(1e-8, n["nav"] * 1e-12),
            "collateral funding is insufficient",
        )
        _require(
            _close(n["collateral"], n["short_value"]), "collateral differs from short market value"
        )
        _require(_close(n["return"], n["nav"] / previous - 1), "daily return mismatch")
        _require(
            _close(n["gross_exposure"], (n["long_value"] + n["short_value"]) / n["nav"]),
            "gross exposure mismatch",
        )
        _require(
            _close(n["net_exposure"], (n["long_value"] - n["short_value"]) / n["nav"]),
            "net exposure mismatch",
        )
        trades, positions = (
            trades_by_day.get(row["date"], []),
            positions_by_day.get(row["date"], []),
        )
        for trade in trades:
            asset = trade["asset"]
            _require(
                _close(held.get(asset, 0.0), _number(trade["units_before"])),
                "position continuity mismatch",
            )
            units = _number(trade["units_after"])
            if units == 0:
                held.pop(asset, None)
            else:
                held[asset] = units
        _require(set(held) == {p["asset"] for p in positions}, "missing or extra position rows")
        _require(
            all(_close(held[p["asset"]], _number(p["units"])) for p in positions),
            "position units differ from trades",
        )
        _require(
            _close(
                n["cash"],
                previous_cash - math.fsum(_number(t["signed_notional"]) for t in trades) - n["fee"],
            ),
            "cash flow continuity mismatch",
        )
        previous_cash = n["cash"]
        _require(
            _close(n["fee"], math.fsum(_number(t["fee"]) for t in trades)),
            "daily fees differ from trades",
        )
        _require(
            _close(
                n["traded_notional"], math.fsum(abs(_number(t["signed_notional"])) for t in trades)
            ),
            "daily turnover notional mismatch",
        )
        expected_turnover = 0.0
        if trades:
            before = _number(trades[0]["nav_before"])
            _require(
                before > 0 and all(_close(_number(t["nav_before"]), before) for t in trades),
                "trade NAV denominators differ",
            )
            expected_turnover = n["traded_notional"] / before
        _require(_close(n["turnover"], expected_turnover), "daily turnover denominator mismatch")
        _require(
            _close(
                n["long_value"],
                math.fsum(max(_number(p["signed_market_value"]), 0) for p in positions),
            ),
            "long positions do not reconcile",
        )
        _require(
            _close(
                n["short_value"],
                math.fsum(max(-_number(p["signed_market_value"]), 0) for p in positions),
            ),
            "short positions do not reconcile",
        )
        _require(
            _close(
                n["restricted_proceeds"],
                math.fsum(_number(p["restricted_proceeds"]) for p in positions),
            ),
            "restricted proceeds do not reconcile",
        )
        peak = max(peak, n["nav"])
        drawdown = max(drawdown, 1 - n["nav"] / peak)
        returns.append(n["return"])
        turnovers.append(n["turnover"])
        fees.append(n["fee"])
        previous = n["nav"]
    _require(
        _number(rows["daily"][-1]["long_value"]) == _number(rows["daily"][-1]["short_value"]) == 0,
        "sample is not liquidated",
    )
    ics, coverage = [], []
    for row in rows["ic"]:
        ic = _number(row["rank_ic"], nullable=True)
        paired, eligible = _number(row["paired"]), _number(row["eligible"])
        _require(
            0 <= paired <= eligible and paired.is_integer() and eligible.is_integer(),
            "invalid label counts",
        )
        cov = _number(row["label_coverage"])
        _require(_close(cov, paired / eligible if eligible else 0), "label coverage mismatch")
        _require(ic is None or -1 - 1e-12 <= ic <= 1 + 1e-12, "RankIC outside correlation bounds")
        if ic is not None:
            ics.append(ic)
        coverage.append(cov)
    ic_std = statistics.stdev(ics) if len(ics) > 1 else 0
    ret_std = statistics.stdev(returns) if len(returns) > 1 else 0
    metrics = {
        "rank_ic": statistics.mean(ics) if ics else None,
        "ic_ir": statistics.mean(ics) / ic_std if ic_std > 0 else None,
        "sharpe": statistics.mean(returns) / ret_std * math.sqrt(protocol.annualization_days)
        if ret_std > 0
        else None,
        "max_drawdown": drawdown,
        "turnover": statistics.mean(turnovers),
        "net_return": previous / protocol.initial_nav - 1,
        "total_fees": math.fsum(fees),
        "mean_label_coverage": statistics.mean(coverage) if coverage else None,
    }
    cached = {m.name: m.value for m in scenario.bundle.result.metrics}
    _require(len(cached) == len(scenario.bundle.result.metrics), "duplicate cached metric names")
    for name, value in metrics.items():
        _require(
            name in cached
            and name in summary["metrics"]
            and _close(value, cached[name])
            and _close(value, summary["metrics"][name]),
            f"cached {name} differs from ledger",
        )
    metrics.update(
        daily_observations=len(rows["daily"]),
        ic_observations=len(ics),
        scheduled_trade_days=len(trades_by_day),
    )
    return metrics, manifest


class MetricsValidationService:
    """Assess a specific train/validation pair and archive an additional evidence event."""

    def __init__(self, store):
        self.store = store

    def assess_registered(self, registration_id, *, train_run_id, validation_run_id, run_id):
        TypeAdapter(Identifier).validate_python(run_id)
        registration = self.store.get_registration(registration_id)
        plan, protocol = registration.plan, registration.protocol
        if not isinstance(protocol, MetricsProtocol):
            raise ValueError(
                "metrics-only C7 requires a v3 registration; legacy evidence is preserved"
            )
        sources, source_refs, metrics, checks, manifests = [], [], {}, [], []
        unsupported = _unexecuted(plan)
        limitations = (
            "Metrics-only: no significance tests, inference or multiple-trial correction.",
            "Adjusted-price simulation, zero borrow/interest, simplified collateral.",
            "Source kind is caller-declared; adjustments, classifications and borrowing unaudited.",
            "Risk metrics are descriptive, without additional risk acceptance thresholds.",
            "This evidence does not establish trading feasibility; C1 review remains separate.",
        )
        invalid = None
        try:
            records = self.store.records(registration_id)
            for split, source_run in (("train", train_run_id), ("validation", validation_run_id)):
                matches = [
                    r for r in records if r.kind == "outcome" and r.payload["run_id"] == source_run
                ]
                _require(len(matches) == 1, f"missing or ambiguous {split} source outcome")
                record = matches[0]
                source_refs.append(self.store.record_ref(record))
                source = OUTCOME_ADAPTER.validate_python(record.payload)
                _require(isinstance(source, ExecutionSuccess), "source execution did not complete")
                _require(
                    source.proposal_version == "b-c6-v1" and source.split == split,
                    "source is not the specified raw C6 sample",
                )
                _require(
                    source.protocol_version == protocol.protocol_version, "source protocol mismatch"
                )
                validate_handoff(plan, source)
                _require(
                    len(source.scenarios) == 1 and source.scenarios[0].cost_bps == 1.0,
                    "C7 source must contain exactly the registered 1 bps scenario",
                )
                scenario = source.scenarios[0]
                _require(scenario.bundle.result.status == "succeeded", "source backtest failed")
                values, manifest = recompute_metrics(self.store, registration, source, scenario)
                metrics[split] = values
                manifests.append(manifest)
                sources.append(source)
            _require(
                sources[0].scenarios[0].bundle.factor == sources[1].scenarios[0].bundle.factor,
                "train and validation do not use the same frozen factor",
            )
            _require(manifests[0] == manifests[1], "train and validation manifests differ")
            checks.append(
                _check(
                    True,
                    "execution_integrity",
                    "Both C6 samples reconcile to their bound artifacts.",
                )
            )
        except (ValueError, KeyError, TypeError, OverflowError, OSError, InvalidResponse) as exc:
            invalid = str(exc)
            checks.append(
                _check(False, "execution_integrity", invalid[:12000] or "Invalid assessment input.")
            )
        if invalid is not None:
            verdict = "invalid"
        else:
            flags = _gate_flags(
                metrics, protocol, manifests[0].source_kind == "market", unsupported
            )
            details = {
                "non_mock_source": "Synthetic inputs cannot support a real research conclusion.",
                "registered_requirements": "Unsupported requirements are listed in the assessment.",
                "required_metrics_available": "Required RankIC and net return must be defined.",
                "train_rank_ic": f"Required >= {protocol.min_train_rank_ic}.",
                "validation_rank_ic": f"Required >= {protocol.min_validation_rank_ic}.",
                "validation_net_return": "Required > 0 after 1 bps one-way cost.",
            }
            checks += [_check(value, name, details[name]) for name, value in flags.items()]
            verdict = _verdict(flags)
        assessment = MetricAssessment(
            registration_id=registration_id,
            run_id=run_id,
            sources=tuple(source_refs),
            metrics=metrics,
            checks=tuple(checks),
            verdict=verdict,
            unexecuted_requirements=tuple(unsupported),
            limitations=limitations,
        )
        ref = self.store.add_artifact_data(
            registration_id,
            canonical(assessment),
            name="c7-"
            + digest({"registration": registration_id, "run": run_id})[:24]
            + "-metrics.json",
            media_type="application/json",
        )
        envelope = {
            "proposal_version": "b-c7-metrics-v1",
            "protocol_version": protocol.protocol_version,
            "run_id": run_id,
            "research_id": plan.research_id,
            "plan_id": plan.plan_id,
            "plan_sha256": plan_digest(plan),
        }
        if invalid is not None:
            outcome = ExecutionFailure(
                **envelope,
                stage="validate",
                code="DATA_QUALITY_FAILED",
                retryable=False,
                detail=f"Metrics assessment invalid: {invalid}; report: {ref.uri}"[:12000],
            )
        else:
            original = sources[1].scenarios[0]
            result = original.bundle.result
            validation_id = "validation-" + ref.sha256[:32]
            report = ValidationReport(
                validation_id=validation_id,
                result_id=result.result_id,
                decision={"support": "pass", "against": "fail", "insufficient": "inconclusive"}[
                    verdict
                ],
                checks=tuple(checks),
                limitations=limitations,
                is_mock=result.is_mock,
            )
            bundle = ExecutionBundle(
                factor=original.bundle.factor,
                result=result,
                validation=report,
                knowledge=KnowledgeRecord(
                    record_id="knowledge-" + ref.sha256[:32],
                    research_id=plan.research_id,
                    plan_id=plan.plan_id,
                    result_id=result.result_id,
                    validation_id=validation_id,
                    disposition="inconclusive",
                    artifact_uri=ref.uri,
                ),
            )
            references = {}
            for source in sources:
                for artifact in source.scenarios[0].artifacts:
                    references[artifact.uri] = artifact
            references[ref.uri] = ref
            outcome = ExecutionSuccess(
                **envelope,
                split="validation",
                scenarios=(
                    ScenarioResult(
                        cost_bps=1.0,
                        bundle=bundle,
                        artifacts=tuple(references.values()),
                    ),
                ),
                evidence_decision=EvidenceDecision(
                    verdict=verdict,
                    next_action={
                        "support": "review_candidate",
                        "against": "revise_hypothesis",
                        "insufficient": "more_evidence",
                    }[verdict],
                    rationale=(
                        "Metrics-only gates under registered assumptions; see the bound report. "
                        "No statistical significance is asserted."
                    ),
                ),
            )
        self.store.record_outcome(
            registration_id, outcome, idempotency_key=f"{registration_id}:{run_id}:c7-metrics"
        )
        return outcome


def verify_assessment_sources(store, con, registration, outcome):
    """C8 import verifies the evidence graph using the same transaction's source records."""
    from .store import ArchivedRecord

    _require(
        isinstance(registration.protocol, MetricsProtocol), "C7 assessment requires the v3 profile"
    )
    _require(
        len(outcome.scenarios) == 1 and outcome.scenarios[0].cost_bps == 1.0,
        "C7 assessment requires the fixed 1 bps scenario",
    )

    reports = []
    for scenario in outcome.scenarios:
        for ref in scenario.artifacts:
            if ref.media_type == "application/json":
                body = json.loads(store.read_ref(ref))
                if body.get("assessment_version") == "metric-assessment-v1":
                    reports.append(MetricAssessment.model_validate(body))
    _require(len(reports) == 1, "C7 outcome requires exactly one metrics report")
    report = reports[0]
    _require(
        report.registration_id == registration.registration_id and report.run_id == outcome.run_id,
        "assessment identity mismatch",
    )
    _require(report.verdict == outcome.evidence_decision.verdict, "assessment verdict mismatch")
    _require(
        report.checks == outcome.scenarios[0].bundle.validation.checks, "assessment checks mismatch"
    )
    _require(len(report.sources) == 2, "assessment requires both source samples")
    metrics, manifests, sources = {}, [], []
    for split, ref in zip(("train", "validation"), report.sources, strict=True):
        _require(ref.uri.startswith("record:"), "assessment source must be an archived record")
        row = con.execute(
            "SELECT payload FROM records WHERE record_id=? AND registration_id=? "
            "AND kind='outcome'",
            (ref.uri[7:], registration.registration_id),
        ).fetchone()
        _require(row is not None, "assessment source record is missing")
        record = ArchivedRecord.model_validate_json(row[0])
        _require(digest(record) == ref.sha256, "assessment source hash mismatch")
        source = OUTCOME_ADAPTER.validate_python(record.payload)
        _require(
            isinstance(source, ExecutionSuccess)
            and source.proposal_version == "b-c6-v1"
            and source.split == split,
            "assessment source sample mismatch",
        )
        validate_handoff(registration.plan, source)
        _require(
            source.protocol_version == registration.protocol.protocol_version
            and len(source.scenarios) == 1
            and source.scenarios[0].cost_bps == 1.0,
            "assessment source protocol/cost mismatch",
        )
        values, manifest = recompute_metrics(store, registration, source, source.scenarios[0])
        _require(
            split in report.metrics
            and set(values) == set(report.metrics[split])
            and all(_close(value, report.metrics[split][key]) for key, value in values.items()),
            "assessment metrics differ from source artifacts",
        )
        metrics[split] = values
        manifests.append(manifest)
        sources.append(source)
        if split == "validation":
            _require(
                source.scenarios[0].bundle.result == outcome.scenarios[0].bundle.result,
                "assessment changed the raw validation backtest",
            )
    _require(
        manifests[0] == manifests[1]
        and sources[0].scenarios[0].bundle.factor == sources[1].scenarios[0].bundle.factor,
        "assessment sources do not share one manifest and factor",
    )
    unsupported = _unexecuted(registration.plan)
    _require(
        report.unexecuted_requirements == tuple(unsupported), "unexecuted requirements mismatch"
    )
    flags = _gate_flags(
        metrics, registration.protocol, manifests[0].source_kind == "market", unsupported
    )
    expected_checks = {"execution_integrity": True, **flags}
    _require(
        len(report.checks) == len(expected_checks)
        and {c.name: c.passed for c in report.checks} == expected_checks,
        "assessment gate flags mismatch",
    )
    _require(
        report.verdict == _verdict(flags), "assessment verdict differs from frozen metric gates"
    )
