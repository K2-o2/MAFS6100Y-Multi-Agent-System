"""Local factor library: curated factors with metrics and provenance.

The library is a small JSON file at the repository root. It is deliberately independent of
`runs/`: a factor entry keeps the numbers and provenance, so it survives run cleanup. Metrics are
copied from the sandbox reference evaluator or an ExecutionBundle; they are not an audited C7
claim and the entry records the engine that produced them.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime
from pathlib import Path

from .factor_admission import alpha101_checks, decay_reason

DEFAULT_PATH = Path(os.environ.get("RESEARCH_FACTOR_LIBRARY", "factor_library.json"))
STATUSES = ("promising", "candidate", "archived")
MIN_TRAIN_IC = 0.03
MIN_VALIDATION_IC = 0.02
SCREEN_WINDOWS = {
    "train": (date(2000, 1, 1), date(2019, 12, 1)),
    "validation": (date(2020, 1, 1), date(2022, 12, 1)),
    "decay": (date(2023, 1, 1), date(2024, 12, 1)),
}


class ScreenRejected(ValueError):
    """The train-first screen did not clear both required thresholds."""


class AdmissionRejected(ValueError):
    """A factor with known severe decay cannot be saved to the library."""


def compile_entry(entry: dict):
    """Use the formula semantics of the engine recorded in the report."""
    if (entry.get("provenance") or {}).get("engine") == "discovery-c6-c7":
        from .discovery.engine import compile_expression

        return compile_expression(entry["expression"])

    from execution_layer.dsl import compile_formula

    return compile_formula(entry["expression"])


def screen_passes(
    train_ic: float | None,
    validation_ic: float | None,
    min_train_ic: float = MIN_TRAIN_IC,
    min_validation_ic: float = MIN_VALIDATION_IC,
) -> bool:
    return (
        train_ic is not None
        and validation_ic is not None
        and train_ic >= min_train_ic
        and validation_ic >= min_validation_ic
    )


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def load(path: Path = DEFAULT_PATH) -> dict:
    data = _read_json(path, None)
    if not isinstance(data, dict) or not isinstance(data.get("factors"), list):
        return {"version": 1, "factors": []}
    return data


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def factor_id(
    expression: str, direction: str, horizon: int, *, market_cap_min_rank: float | None = None
) -> str:
    key = f"{expression.strip()}|{direction}|{horizon}"
    if market_cap_min_rank is not None:
        key += f"|market_cap_min_rank={market_cap_min_rank!r}"
    return "f-" + hashlib.sha256(key.encode()).hexdigest()[:12]


def _metrics_from_run(run_dir: Path, plan_id: str) -> tuple[dict, dict, str, dict]:
    report = _read_json(run_dir / "sandbox" / f"{plan_id}.json", {}) or {}
    bundle = _read_json(run_dir / "execution" / f"{plan_id}.json", {}) or {}
    values = {}
    for metric in (bundle.get("result") or {}).get("metrics", []):
        if metric.get("value") is not None:
            values[metric["name"]] = metric["value"]
    metrics = {
        "rank_ic": (report.get("metrics") or {}).get("rank_ic", values.get("rank_ic")),
        "ic_ir": (report.get("metrics") or {}).get("ic_ir", values.get("ic_ir")),
        "quantile_spread": (report.get("metrics") or {}).get(
            "quantile_spread", values.get("quantile_spread")
        ),
        "net_quantile_spread": (report.get("metrics") or {}).get(
            "net_quantile_spread", values.get("net_quantile_spread")
        ),
        "monotonicity": (report.get("metrics") or {}).get("monotonicity"),
        "coverage": report.get("mean_coverage", values.get("mean_coverage")),
        "signal_dates": report.get("n_signal_dates", values.get("signal_dates")),
    }
    provenance = {
        "engine": "sandbox-reference" if report else "execution-bundle",
        "validation": report.get("window")
        if report
        else ((bundle.get("result") or {}).get("period") or {}),
        "yearly_rank_ic": report.get("yearly_rank_ic"),
    }
    return metrics, provenance, bundle.get("validation", {}).get("decision"), report


def _diagnostics(report: dict) -> dict:
    return {
        "daily_ic": report.get("daily_ic") or [],
        "monthly_ic": report.get("monthly_ic") or [],
        "monthly_stability": report.get("monthly_stability") or [],
        "quantile_summary": report.get("quantile_summary") or [],
        "acf": report.get("acf") or [],
        "phases": report.get("phases") or [],
        "hac": report.get("hac") or [],
        "coverage_series": report.get("coverage_series") or [],
        "positive_ratio": report.get("positive_ratio"),
    }


def _window_summary(report: dict) -> dict:
    metrics = report.get("metrics") or {}
    return {
        "window": report.get("window"),
        "rank_ic": metrics.get("rank_ic"),
        "ic_ir": metrics.get("ic_ir"),
        "net_quantile_spread": metrics.get("net_quantile_spread"),
        "quantile_spread": metrics.get("quantile_spread"),
        "signal_dates": report.get("n_signal_dates"),
    }


def _yearly_history(report: dict, run_dir: Path, plan_id: str) -> list[dict]:
    windows = {"validation": report}
    for name in ("train", "holdout", "decay"):
        extra = _read_json(run_dir / "sandbox" / f"{plan_id}.{name}.json", {})
        if extra:
            windows[name] = extra
    rows = []
    for name, window_report in windows.items():
        for year, value in (window_report.get("yearly_rank_ic") or {}).items():
            rows.append({"year": int(year), "ic": value, "window": name})
    return sorted(rows, key=lambda row: row["year"])


def from_run(
    run_dir: Path,
    plan_id: str,
    *,
    name: str | None = None,
    status: str = "candidate",
    notes: str = "",
) -> dict:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    run_dir = run_dir.resolve(strict=True)
    plan = _read_json(run_dir / "plans" / f"{plan_id}.json", None)
    if plan is None:
        result = _read_json(run_dir / "result.json", {}) or {}
        plan = next(
            (item for item in result.get("plans", []) if item.get("plan_id") == plan_id), None
        )
    if plan is None:
        raise KeyError(f"plan {plan_id} not found in {run_dir.name}")
    factor = plan.get("factor") or {}
    expression = factor.get("conceptual_expression", "")
    direction = factor.get("direction", "positive")
    horizon = int(plan.get("holding_period_days") or 0)
    tier = {5: "short", 10: "medium", 20: "long"}.get(horizon)
    metrics, provenance, validation, report = _metrics_from_run(run_dir, plan_id)
    return {
        "factor_id": factor_id(expression, direction, horizon),
        "name": name or plan_id,
        "expression": expression,
        "direction": direction,
        "horizon_days": horizon,
        "horizon_tier": tier,
        "lookback_days": (plan.get("factor") or {}).get("lookback_days"),
        "universe": plan.get("universe"),
        "research_id": plan.get("research_id"),
        "run_id": run_dir.name,
        "plan_id": plan_id,
        "snapshot_id": plan.get("snapshot_id"),
        "status": status,
        "notes": notes,
        "created": datetime.now(UTC).isoformat(),
        "validation": validation,
        "metrics": metrics,
        "quantiles": report.get("quantiles") or len(report.get("quantile_mean_returns") or []),
        "quantile_mean_returns": report.get("quantile_mean_returns"),
        "quantile_mean_excess": report.get("quantile_mean_excess"),
        "quantile_mean_return_percentile": report.get("quantile_mean_return_percentile"),
        "quantile_median_return_percentile": report.get("quantile_median_return_percentile"),
        "yearly_rank_ic": report.get("yearly_rank_ic"),
        "yearly_history": _yearly_history(report, run_dir, plan_id),
        "diagnostics": _diagnostics(report),
        "windows": {
            "validation": _window_summary(report),
            **{
                name: _window_summary(extra)
                for name in ("train", "holdout", "decay")
                if (extra := _read_json(run_dir / "sandbox" / f"{plan_id}.{name}.json", {}))
            },
        },
        "provenance": provenance,
    }


def screen(
    expression: str,
    *,
    name: str,
    holding: int,
    status: str = "candidate",
    notes: str = "",
    max_assets: int = 500,
    quantiles: int = 10,
    min_train_ic: float = MIN_TRAIN_IC,
    min_validation_ic: float = MIN_VALIDATION_IC,
    library: Path = DEFAULT_PATH,
) -> dict:
    """Evaluate a pre-declared expression on train/validation/holdout/decay.

    This is a deterministic screen, not a debate artifact. The entry is labeled
    ``run_id=sandbox-screen`` and never pretends to be a C6/C7 result.
    """
    from sandbox.diagnostics import build_report
    from sandbox.engine import load_panel, max_window, parse

    from .sample import sample_request

    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    if holding not in (5, 10, 20):
        raise ValueError("holding must be one of the short/medium/long tiers")
    request = sample_request()
    lookback = max(252, max_window(parse(expression)))
    panel = load_panel(
        Path("data"),
        SCREEN_WINDOWS["train"][0],
        SCREEN_WINDOWS["decay"][1],
        lookback=lookback,
        holding=holding,
        lag=1,
        max_assets=max_assets,
    )
    reports = {}
    for window, (window_start, window_end) in SCREEN_WINDOWS.items():
        reports[window] = build_report(
            panel,
            expression,
            start=window_start,
            end=window_end,
            direction="positive",
            lag=1,
            holding=holding,
            cost_bps=30,
            quantiles=quantiles,
        )
    report = reports["validation"]
    train_ic = reports["train"]["metrics"]["rank_ic"]
    validation_ic = report["metrics"]["rank_ic"]
    if not screen_passes(train_ic, validation_ic, min_train_ic, min_validation_ic):
        raise ScreenRejected(
            f"train-first screen failed: train RankIC {train_ic!r} "
            f"< required {min_train_ic}; validation RankIC {validation_ic!r} "
            f"< required {min_validation_ic}"
        )
    fid = factor_id(expression, "positive", holding)
    yearly_history = sorted(
        [
            {"year": int(year), "ic": value, "window": window}
            for window, window_report in reports.items()
            for year, value in (window_report.get("yearly_rank_ic") or {}).items()
        ],
        key=lambda row: row["year"],
    )
    return {
        "factor_id": fid,
        "name": name,
        "expression": expression,
        "direction": "positive",
        "horizon_days": holding,
        "horizon_tier": {5: "short", 10: "medium", 20: "long"}[holding],
        "lookback_days": lookback,
        "universe": request.universe,
        "research_id": "sandbox-screen",
        "run_id": "sandbox-screen",
        "plan_id": f"screen-{fid}",
        "snapshot_id": "sandbox-screen",
        "status": status,
        "notes": notes,
        "created": datetime.now(UTC).isoformat(),
        "validation": "screened",
        "metrics": {
            **report["metrics"],
            "coverage": report.get("mean_coverage"),
            "signal_dates": report.get("n_signal_dates"),
        },
        "quantiles": quantiles,
        "quantile_mean_returns": report.get("quantile_mean_returns"),
        "quantile_mean_excess": report.get("quantile_mean_excess"),
        "quantile_mean_return_percentile": report.get("quantile_mean_return_percentile"),
        "quantile_median_return_percentile": report.get("quantile_median_return_percentile"),
        "yearly_rank_ic": report.get("yearly_rank_ic"),
        "yearly_history": yearly_history,
        "diagnostics": _diagnostics(report),
        "windows": {name: _window_summary(item) for name, item in reports.items()},
        "provenance": {
            "engine": "sandbox-screen",
            "validation": report.get("window"),
            "screening": {
                "max_assets": max_assets,
                "cost_bps": 30,
                "windows": list(reports),
                "min_train_ic": min_train_ic,
                "min_validation_ic": min_validation_ic,
            },
        },
    }


@contextmanager
def _library_write(path: Path):
    # Separate processes may promote candidates into the same JSON library.
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(f".{path.name}.lock.sqlite3")
    with closing(sqlite3.connect(lock, timeout=30)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        yield


def add(path: Path, entry: dict, *, keep_existing: bool = False) -> tuple[dict, bool]:
    from .discovery.study_records import STUDIES_ROOT, archived_decay_reason

    evidence = (entry.get("provenance") or {}).get("alpha101_admission")
    if evidence is not None:
        flags = alpha101_checks(
            evidence.get("validation_percentile"), evidence.get("maximum_training_similarity")
        )
        if not flags["passed"]:
            raise AdmissionRejected(
                "The Alpha101 validation percentile or training similarity failed."
            )
        with _library_write(path):
            return _save_entry(path, entry, None, None, keep_existing, check_decay=False)
    incoming = entry.get("windows") or {}
    validation = (incoming.get("validation") or {}).get("rank_ic")
    later = (incoming.get("decay") or {}).get("rank_ic")
    reason = decay_reason(validation, later) or archived_decay_reason(STUDIES_ROOT, entry)
    if reason:
        raise AdmissionRejected(reason)
    with _library_write(path):
        return _save_entry(path, entry, validation, later, keep_existing)


def _save_entry(path, entry, validation, later, keep_existing, *, check_decay=True):
    data = load(path)
    for index, existing in enumerate(data["factors"]):
        if existing.get("factor_id") == entry.get("factor_id"):
            if check_decay and (existing.get("provenance") or {}).get("alpha101_admission"):
                return existing, False
            previous_windows = existing.get("windows") or {}
            reason = check_decay and decay_reason(
                validation
                if validation is not None
                else (previous_windows.get("validation") or {}).get("rank_ic"),
                later
                if later is not None
                else (previous_windows.get("decay") or {}).get("rank_ic"),
            )
            if reason:
                raise AdmissionRejected(reason)
            if keep_existing:
                return existing, False
            entry["created"] = existing.get("created", entry["created"])
            data["factors"][index] = entry
            save(path, data)
            return entry, False
    data["factors"].append(entry)
    save(path, data)
    return entry, True


def remove(path: Path, factor: str) -> bool:
    with _library_write(path):
        data = load(path)
        remaining = [item for item in data["factors"] if item.get("factor_id") != factor]
        if len(remaining) == len(data["factors"]):
            return False
        data["factors"] = remaining
        save(path, data)
        return True
