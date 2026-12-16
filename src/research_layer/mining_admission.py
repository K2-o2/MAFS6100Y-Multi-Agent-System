"""Promote measured discovery candidates into the Factor Library."""

from __future__ import annotations

import json
import zipfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from execution_layer.protocol import digest

from . import factors
from .discovery.evaluation import file_sha256, percentile, quality, write_json
from .discovery.policy import DiscoveryPolicy
from .discovery.study_records import IDENTIFIER, read_record, reviewed_candidates, window_metrics
from .factor_admission import (
    ALPHA101_ADMISSION_RULE,
    ALPHA101_MAX_SIMILARITY,
    ALPHA101_MIN_PERCENTILE,
    alpha101_checks,
    decay_reason,
    finite_number,
    full_alpha101,
    maximum_training_similarity,
)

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


def _entry(
    study: Path, release: dict, row: dict, later: dict, report: dict, *, alpha101=None
) -> dict:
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
        if not metrics:
            continue
        windows[label] = {
            "window": policy[phase],
            "rank_ic": metrics.get("rank_ic"),
            "ic_ir": metrics.get("ic_ir"),
            "net_return": metrics.get("net_return"),
            "signal_dates": metrics.get("ic_observations"),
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
        "validation": "benchmark-qualified" if alpha101 else "reviewed",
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
            "signal_dates": validation.get("ic_observations"),
        },
        "yearly_rank_ic": validation.get("annual_rank_ic", {}),
        "yearly_history": yearly,
        "quantile_mean_returns": None,
        **({"diagnostics": _diagnostics(validation_ledger)} if validation_ledger.is_file() else {}),
        "provenance": {
            "engine": "discovery-c6-c7",
            "validation": policy["validation"],
            "freeze_id": release["freeze_id"],
            "benchmark_id": release["benchmark_id"],
            "market_cap_min_rank": policy.get("market_cap_min_rank"),
            "reviewed_rank_ic_floor": release.get("study_context", {}).get(
                "reviewed_rank_ic_floor"
            ),
            **(
                {"later_window": report["test_period"], "later_snapshot_id": later["snapshot_id"]}
                if later
                else {}
            ),
            **({"alpha101_admission": alpha101} if alpha101 else {}),
            "independent_final_test": report.get("study_context", {}).get(
                "independent_final_test", False
            ),
            "cost_bps": policy["cost_bps"],
            "signal_lag": policy["signal_lag"],
            "control_expression": row.get("control_expression"),
            "control_validation_rank_ic": window_metrics(row.get("ablation", {}), "validation").get(
                "rank_ic"
            ),
        },
    }


def _admit_alpha101(study, library, release, benchmark, reviews, report):
    if (
        file_sha256(study / "benchmark.json") != release.get("benchmark_sha256")
        or benchmark["benchmark_id"] != release["benchmark_id"]
    ):
        raise ValueError("benchmark does not match the frozen release")

    # The evidence archive also covers measured versions that the chair did not retain.
    with zipfile.ZipFile(study / "research-evidence.zip") as archive:
        hashes = json.loads(archive.read("manifest.json"))
    baselines = [
        window_metrics(row, "validation").get("rank_ic")
        for row in benchmark["rows"]
        if row["status"] == "included"
    ]
    admitted, withheld = [], []
    for path in sorted((study / "results").glob("*.json")):
        if path.is_symlink() or file_sha256(path) != hashes.get(f"results/{path.name}"):
            raise ValueError(f"measured candidate evidence changed: {path.name}")
        row = json.loads(path.read_bytes())
        key = row["candidate_id"]
        if key != path.stem or not IDENTIFIER.fullmatch(key):
            raise ValueError("invalid candidate identifier")
        score = finite_number(window_metrics(row, "validation").get("rank_ic"))
        if score is None:
            continue
        if (
            row.get("snapshot_id") != release["snapshot_id"]
            or row.get("benchmark_id") != release["benchmark_id"]
            or row.get("direction") not in (-1, 1)
        ):
            raise ValueError("candidate data or direction does not match the frozen study")
        position = percentile(score, baselines)
        maximum = maximum_training_similarity(row.get("similarity", {}))
        gate = alpha101_checks(position, maximum)
        if not gate["passed"]:
            reason = (
                f"Validation RankIC percentile must reach {ALPHA101_MIN_PERCENTILE:g}."
                if not gate["checks"]["percentile"]
                else (
                    f"Maximum comparable training similarity must be below "
                    f"{ALPHA101_MAX_SIMILARITY:.2f}."
                )
            )
            withheld.append({"candidate_id": key, "reason": reason})
            continue
        evidence = {
            "validation_percentile": position,
            "maximum_training_similarity": maximum,
            "baseline_count": len(baselines),
            "baselines_beaten": sum(score > baseline for baseline in baselines),
        }
        later = reviews.get(key, {})
        if later and (
            later["expression"] != row["expression"] or later["direction"] != row["direction"]
        ):
            raise ValueError("later review does not match the measured factor")
        entry = _entry(study, release, row, later, report, alpha101=evidence)
        factors.compile_entry(entry)
        saved, _ = factors.add(library, entry, keep_existing=True)
        admitted.append({"candidate_id": key, "factor_id": saved["factor_id"]})
    result = {
        "freeze_id": release["freeze_id"],
        "rule": ALPHA101_ADMISSION_RULE,
        "admitted": admitted,
        "withheld": withheld,
    }
    write_json(study / "admission.json", result)
    return result


def admit(study: Path, library: Path) -> dict:
    study = study.resolve(strict=True)
    release = json.loads((study / "release.json").read_bytes())
    freeze_id = release["freeze_id"]
    if freeze_id != "release-" + digest({k: v for k, v in release.items() if k != "freeze_id"}):
        raise ValueError("release integrity check failed")
    report, reviews = reviewed_candidates(study, release)
    benchmark = read_record(study, "benchmark.json")
    if full_alpha101(benchmark):
        return _admit_alpha101(study, library, release, benchmark, reviews, report)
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
