"""Promote reviewed discovery candidates into the existing Factor Report template."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from execution_layer.protocol import digest

from . import factors
from .discovery.evaluation import quality, write_json
from .discovery.policy import DiscoveryPolicy
from .discovery.study_records import IDENTIFIER, reviewed_candidates, window_metrics
from .factor_admission import decay_reason, finite_number

MAX_EXPRESSION_CHARS = 429
MIN_VALIDATION_RANK_IC = 0.05
MIN_REVIEWED_RANK_IC = 0.025


def _eligible(release: dict, candidate: dict, review: dict) -> str | None:
    expression, control = candidate["expression"], candidate["control_expression"]
    limit = min(
        MAX_EXPRESSION_CHARS,
        release.get("study_context", {}).get("max_expression_chars", MAX_EXPRESSION_CHARS),
    )
    if max(len(expression.strip()), len(control.strip())) > limit:
        return f"The primary and control must each fit {limit} characters."
    validation, later = window_metrics(candidate, "validation"), window_metrics(review, "test")
    before, after = finite_number(validation.get("rank_ic")), finite_number(later.get("rank_ic"))
    policy = DiscoveryPolicy.model_validate(release["policy"])
    floor = MIN_VALIDATION_RANK_IC
    if "reviewed_rank_ic_floor" in release.get("study_context", {}):
        reviewed = finite_number(release["study_context"]["reviewed_rank_ic_floor"])
        if (
            reviewed is None
            or not MIN_REVIEWED_RANK_IC <= reviewed < MIN_VALIDATION_RANK_IC
            or reviewed != policy.min_rank_ic
            or policy.min_percentile < 50
            or not candidate.get("novelty_passed")
        ):
            return "The frozen discretionary review standard is incomplete."
        floor = reviewed
    if before is None or before < floor or not validation.get("comparable"):
        return "Validation RankIC or coverage did not meet admission requirements."
    if reason := decay_reason(before, after):
        return reason
    if review.get("test_mark") != "qualified" or not later.get("comparable") or after is None:
        return "A complete later review must pass the frozen policy."
    for metrics, position in (
        (validation, finite_number(candidate.get("benchmark_percentile"))),
        (later, finite_number(review.get("percentile"))),
    ):
        if not quality(metrics, position, policy)["passed"]:
            return "Measured metrics do not clear the frozen study gates."
    if any((finite_number(metrics.get("net_return")) or 0) <= 0 for metrics in (validation, later)):
        return "Net return must be positive in validation and later review."
    return None


def _diagnostics(path: Path) -> dict:
    """Map C7 observations into fields the existing report can render."""
    rows = json.loads(path.read_bytes())
    daily, coverage = [], []
    months = defaultdict(list)
    for row in rows:
        date = row["date"]
        n_universe, n_pairs = row["eligible"], row["paired"]
        common = {"date": date, "n_universe": n_universe, "n_pairs": n_pairs}
        rank_ic = finite_number(row.get("rank_ic"))
        if rank_ic is not None:
            daily.append({**common, "rank_ic": rank_ic})
            months[date[:7]].append(rank_ic)
        coverage.append(common)
    monthly = [
        {
            "month": month,
            "rank_ic": mean(values),
            "n_days": len(values),
            "positive_ratio": mean(value > 0 for value in values),
        }
        for month, values in sorted(months.items())
    ]
    return {
        "daily_ic": daily,
        "monthly_ic": monthly,
        "positive_ratio": mean(row["rank_ic"] > 0 for row in daily) if daily else None,
        "monthly_stability": [],
        "quantile_summary": [],
        "acf": [],
        "phases": [],
        "hac": [],
        "coverage_series": coverage,
    }


def _entry(study: Path, release: dict, row: dict, later: dict, report: dict) -> dict:
    policy = release["policy"]
    candidate = row["candidate_id"]
    horizon = policy["horizon"]
    direction = "positive" if row["direction"] == 1 else "negative"
    windows, yearly = {}, []
    for label, source, phase in (
        ("train", row, "train"),
        ("validation", row, "validation"),
        ("decay", later, "test"),
    ):
        metrics = window_metrics(source, phase)
        windows[label] = {
            "window": policy[phase],
            "rank_ic": metrics["rank_ic"],
            "ic_ir": metrics["ic_ir"],
            "net_return": metrics["net_return"],
            "signal_dates": metrics["ic_observations"],
        }
        yearly.extend(
            {"year": int(year), "ic": value, "window": label}
            for year, value in metrics.get("annual_rank_ic", {}).items()
        )
    validation = window_metrics(row, "validation")
    validation_ledger = study / "execution/ledgers" / candidate / "validation/ic.json"
    iid = factors.factor_id(
        row["expression"], direction, horizon, market_cap_min_rank=policy.get("market_cap_min_rank")
    )
    return {
        "factor_id": iid,
        "name": (row.get("theme") or candidate).strip(),
        "expression": row["expression"],
        "direction": direction,
        "horizon_days": horizon,
        "horizon_tier": {5: "short", 10: "medium", 20: "long"}.get(horizon),
        "lookback_days": policy["warmup_sessions"],
        "universe": (
            f"Point-in-time S&P 500 with market-cap rank ≥ {policy['market_cap_min_rank']:g}"
            if policy.get("market_cap_min_rank") is not None
            else "Point-in-time S&P 500"
        ),
        "research_id": "discovery",
        "run_id": study.name,
        "plan_id": candidate,
        "snapshot_id": release["snapshot_id"],
        "status": "promising",
        "notes": row.get("mechanism", ""),
        "created": datetime.now(UTC).isoformat(),
        "validation": "reviewed",
        "windows": windows,
        "metrics": {
            **{
                name: validation.get(name)
                for name in (
                    "rank_ic",
                    "ic_ir",
                    "coverage",
                    "net_return",
                    "sharpe",
                    "max_drawdown",
                    "turnover",
                )
            },
            "signal_dates": validation["ic_observations"],
        },
        "yearly_rank_ic": validation.get("annual_rank_ic", {}),
        "yearly_history": yearly,
        "quantile_mean_returns": None,
        "diagnostics": _diagnostics(validation_ledger),
        "provenance": {
            "engine": "discovery-c6-c7",
            "validation": policy["validation"],
            "freeze_id": release["freeze_id"],
            "benchmark_id": release["benchmark_id"],
            "market_cap_min_rank": policy.get("market_cap_min_rank"),
            "reviewed_rank_ic_floor": release.get("study_context", {}).get(
                "reviewed_rank_ic_floor"
            ),
            "later_window": report["test_period"],
            "later_snapshot_id": later["snapshot_id"],
            "independent_final_test": report.get("study_context", {}).get(
                "independent_final_test", False
            ),
            "cost_bps": policy["cost_bps"],
            "signal_lag": policy["signal_lag"],
            "control_expression": row["control_expression"],
            "control_validation_rank_ic": window_metrics(row.get("ablation", {}), "validation").get(
                "rank_ic"
            ),
        },
    }


def admit(study: Path, library: Path) -> dict:
    study = study.resolve(strict=True)
    release = json.loads((study / "release.json").read_bytes())
    freeze_id = release["freeze_id"]
    if freeze_id != "release-" + digest({k: v for k, v in release.items() if k != "freeze_id"}):
        raise ValueError("release integrity check failed")
    report, reviews = reviewed_candidates(study, release)
    if release["candidates"] and not report:
        raise ValueError("complete the frozen later-window review before admission")
    if report and report.get("test_period") != release["policy"]["test"]:
        raise ValueError("later review window does not match the frozen policy")
    admitted, withheld = [], []
    for candidate in release["candidates"]:
        key = candidate["candidate_id"]
        if not IDENTIFIER.fullmatch(key):
            raise ValueError("invalid candidate identifier")
        review = reviews.get(key, {})
        if reason := _eligible(release, candidate, review):
            withheld.append({"candidate_id": key, "reason": reason})
            continue
        if (
            review["expression"] != candidate["expression"]
            or review["direction"] != candidate["direction"]
        ):
            raise ValueError("later review does not match the frozen formula and direction")
        entry = _entry(study, release, candidate, review, report)
        factors.compile_entry(entry)
        try:
            saved, _ = factors.add(library, entry, keep_existing=True)
        except factors.AdmissionRejected as exc:
            withheld.append({"candidate_id": key, "reason": str(exc)})
        else:
            if saved.get("provenance", {}).get("freeze_id") == freeze_id:
                admitted.append({"candidate_id": key, "factor_id": saved["factor_id"]})
            else:
                withheld.append(
                    {"candidate_id": key, "reason": "The formula already exists in the library."}
                )
    result = {"freeze_id": freeze_id, "admitted": admitted, "withheld": withheld}
    write_json(study / "admission.json", result)
    return result
