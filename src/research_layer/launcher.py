"""Launch a research run from the local workbench.

The server only starts a subprocess; it never stores the model key. The key must be in the
server's environment. The form may be entirely blank: defaults give the chair a free research
question and the current 20y/3y/2y windows.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .contracts import DateRange, ResearchRequest, TimeSplits

DEFAULTS = {
    "train_start": date(2000, 1, 1),
    "validation_start": date(2018, 1, 1),
    "validation_end": date(2019, 12, 1),
}
DEFAULT_QUESTION = (
    "Find a robust cross-sectional price/volume factor in historical S&P 500 constituents. "
    "The factor must have a clear economic mechanism, be computable from OHLCV and market-cap "
    "fields available at the signal date, and survive explicit transaction costs."
)
UNIVERSE = (
    "Historical S&P 500 members selected by point-in-time membership intervals on each signal "
    "date; CRSP PERMNO identifiers"
)


def _subtract_years(value: date, years: int) -> date:
    return value.replace(year=value.year - years) - timedelta(days=1)


def _add_years(value: date, years: int) -> date:
    return value.replace(year=value.year + years) - timedelta(days=1)


def build_request(
    *,
    idea: str = "",
    question: str = "",
    train_start: str | None = None,
    validation_start: str | None = None,
    validation_end: str | None = None,
) -> ResearchRequest:
    train_start_date = date.fromisoformat(train_start) if train_start else DEFAULTS["train_start"]
    validation_start_date = (
        date.fromisoformat(validation_start) if validation_start else DEFAULTS["validation_start"]
    )
    validation_end_date = (
        date.fromisoformat(validation_end) if validation_end else DEFAULTS["validation_end"]
    )
    if not train_start_date < validation_start_date < validation_end_date:
        raise ValueError("dates must satisfy train start < validation start < validation end")
    train_end = validation_start_date - timedelta(days=31)
    holdout_start = validation_end_date + timedelta(days=31)
    holdout_end = _add_years(holdout_start, 3)
    decay_start = holdout_end + timedelta(days=31)
    decay_end = _add_years(decay_start, 2)
    if decay_end > date(2026, 9, 30):
        raise ValueError("derived holdout/decay extends beyond the data snapshot (2026-09-30)")
    prompt = question.strip()
    if idea.strip():
        prompt = (prompt + "\n\n" if prompt else "") + f"Economic idea: {idea.strip()}"
    if not prompt:
        prompt = DEFAULT_QUESTION
    constraints = [
        "Use only OHLCV and market-cap fields available at the signal date.",
        "Require point-in-time membership and explicit transaction costs.",
        "Do not inspect or tune against holdout or decay data.",
        "State a falsifiable mechanism before proposing the expression.",
    ]
    request = ResearchRequest(
        research_id=f"ui-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}",
        question=prompt,
        universe=UNIVERSE,
        research_as_of=validation_end_date,
        splits=TimeSplits(
            train=DateRange(start=train_start_date, end=train_end),
            validation=DateRange(start=validation_start_date, end=validation_end_date),
            holdout=DateRange(start=holdout_start, end=holdout_end),
            decay=DateRange(start=decay_start, end=decay_end),
        ),
        constraints=tuple(constraints),
    )
    return request


def launch(
    *,
    idea: str = "",
    question: str = "",
    train_start: str | None = None,
    validation_start: str | None = None,
    validation_end: str | None = None,
    max_candidates: int = 2,
    max_rounds: int = 2,
    runs_root: Path = Path("runs"),
    data_root: Path = Path("data"),
    repo_root: Path = Path("."),
) -> dict:
    if not os.environ.get("DEEPSEEK_API_KEY"):
        raise RuntimeError("DEEPSEEK_API_KEY is not set in the server environment")
    if not 1 <= max_candidates <= 4:
        raise ValueError("max_candidates must be between 1 and 4")
    if not 1 <= max_rounds <= 3:
        raise ValueError("max_rounds must be between 1 and 3")
    request = build_request(
        idea=idea,
        question=question,
        train_start=train_start,
        validation_start=validation_start,
        validation_end=validation_end,
    )
    run_id = request.research_id
    runs_root = runs_root.resolve()
    output = runs_root / run_id
    if output.exists():
        raise FileExistsError(f"run {run_id} already exists")
    launch_dir = runs_root / ".launch"
    launch_dir.mkdir(parents=True, exist_ok=True)
    request_path = launch_dir / f"{run_id}-request.json"
    limits_path = launch_dir / f"{run_id}-limits.json"
    log_path = launch_dir / f"{run_id}.log"
    request_path.write_text(request.model_dump_json(indent=2) + "\n", encoding="utf-8")
    limits = {
        "max_rounds": max_rounds,
        "max_hypotheses": max_candidates,
        "max_calls": 50,
        "max_total_tokens": 600000,
        "max_output_tokens": 32000,
        "max_input_bytes": 200000,
        "max_concurrency": 3,
        "call_timeout_seconds": 300.0,
        "run_timeout_seconds": 5400.0,
        "max_retries": 1,
        "retry_backoff_seconds": 1.0,
        "max_issues_per_candidate": 6,
        "max_total_issues": 16,
    }
    limits_path.write_text(json.dumps(limits, indent=2) + "\n", encoding="utf-8")
    command = [
        sys.executable,
        "-m",
        "research_layer",
        "run",
        "--request",
        str(request_path),
        "--data-root",
        str(data_root.resolve()),
        "--provider",
        "deepseek",
        "--limits",
        str(limits_path),
        "--output",
        str(output),
    ]
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            cwd=repo_root.resolve(),
            stdout=log,
            stderr=subprocess.STDOUT,
            env=os.environ.copy(),
            start_new_session=True,
        )
    return {
        "run_id": run_id,
        "pid": process.pid,
        "request": request.model_dump(mode="json"),
        "log": str(log_path),
    }
