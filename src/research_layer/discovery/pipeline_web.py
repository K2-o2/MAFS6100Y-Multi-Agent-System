"""Read-only projections of discovery artifacts for the workbench."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from .. import factors
from ..factor_admission import (
    ALPHA101_ADMISSION_RULE,
    ALPHA101_MAX_SIMILARITY,
    ALPHA101_MIN_PERCENTILE,
    MIN_RANK_IC_RETENTION,
    alpha101_checks,
    decay_reason,
    finite_number,
    full_alpha101,
    maximum_training_similarity,
)
from .leaderboard import comparison
from .study_records import (
    IDENTIFIER,
    as_object,
    object_rows,
    read_record,
    reviewed_candidates,
    study_directories,
    window_metrics,
)

CREDENTIAL = re.compile(r"\b(?:[0-9a-f]{32,}|sk-[A-Za-z0-9_-]{16,})\b", re.IGNORECASE)
ACTIVE = {"running", "in_progress"}
MONITORED = {*ACTIVE, "queued", "reviewing"}
OPERATIONS = {
    "discovery_scope": ("brief", "C1", "Set the research brief"),
    "discovery_seed": ("brief", "C3", "Seed a hypothesis"),
    "discovery_knowledge": ("brief", "C2", "Retrieve reference factors"),
    "discovery_propose": ("debate", "C3", "Propose factor and control"),
    "discovery_challenge": ("debate", "C4", "Challenge the proposal"),
    "discovery_defense": ("debate", "C3", "Answer the challenge"),
    "discovery_review": ("debate", "C1", "Rule on the design"),
    "discovery_design": ("registration", "C5", "Register the plan"),
}


def _label(value: object, limit: int = 360) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(CREDENTIAL.sub("[redacted]", value).split())
    return (cleaned[: limit - 1] + "…" if len(cleaned) > limit else cleaned) or None


def _date(period: dict, key: str) -> str | None:
    value = period.get(key)
    return value if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None


def _period(period: object) -> dict:
    return {key: _date(as_object(period), key) for key in ("start", "end")}


def _study(
    directory: Path,
    state: dict,
    policy: dict,
    reviewed: bool,
    job: dict,
    *,
    alpha101=False,
    admitted_count=None,
) -> dict:
    stamp = (
        datetime.fromtimestamp((directory / "study.json").stat().st_mtime, UTC).isoformat()
        if state
        else ""
    )
    phase = job or state
    status = _label(phase.get("status"), 40) or "preparing"
    prescreen = as_object(read_record(directory, "study-context.json").get("prescreen"))
    screened = finite_number(prescreen.get("registered"))
    eligible = finite_number(prescreen.get("eligible"))
    observed = read_record(directory, "novelty-screen.json")
    if state.get("stop_reason") == "budget_exhausted" and status in {"failed", "stopped"}:
        status = "budget_exhausted"
    return {
        "id": directory.name,
        "status": status,
        "updated_at": max(stamp, _label(job.get("updated_at"), 40) or ""),
        "horizon": finite_number(policy.get("horizon", job.get("horizon"))),
        "target": None if alpha101 else finite_number(policy.get("min_rank_ic", job.get("target"))),
        "min_percentile": ALPHA101_MIN_PERCENTILE
        if alpha101
        else finite_number(policy.get("min_percentile")),
        "maximum_similarity": ALPHA101_MAX_SIMILARITY if alpha101 else None,
        "prescreen": (
            {"registered": screened, "eligible": eligible}
            if screened is not None and eligible is not None and 0 <= eligible <= screened
            else None
        ),
        "novelty_screen": (
            {
                key: finite_number(observed.get(key))
                for key in ("screened", "would_block", "would_block_measured")
            }
            if observed.get("mode") == "observe"
            else None
        ),
        "reviewed_rank_ic_floor": finite_number(job.get("reviewed_rank_ic_floor")),
        "reviewed": reviewed,
        "campaign": _label(job.get("campaign"), 48),
        "lane": _label(job.get("lane"), 48),
        "theme": _label(job.get("theme"), 500),
        "phase": _label(state.get("phase"), 40),
        "batch": finite_number(state.get("batch")),
        "slot": finite_number(state.get("slot")),
        "calls_used": finite_number(state.get("calls")),
        "completed_pairs": finite_number(state.get("completed_pairs")),
        "max_calls": finite_number(job.get("max_calls")),
        "max_tokens": finite_number(job.get("max_tokens")),
        "charged_tokens": finite_number(state.get("charged_tokens")),
        "admitted_count": len(object_rows(job.get("admitted")))
        if admitted_count is None
        else admitted_count,
    }


def _job(root: Path, study_id: str) -> dict:
    record = read_record(root.parent, f"jobs/{study_id}.json")
    return record if record.get("id") == study_id else {}


def list_studies(root: Path, library: Path | None = None) -> dict:
    rows = []
    root = root.resolve()
    library_entries = factors.load(library)["factors"] if library is not None else []
    ids = {directory.name for directory in study_directories(root)}
    ids.update(
        path.stem
        for path in (root.parent / "jobs").glob("*.json")
        if IDENTIFIER.fullmatch(path.stem)
    )
    for identity in sorted(ids):
        directory = root / identity
        if directory.is_symlink():
            continue
        state = read_record(directory, "study.json")
        job = _job(root, identity)
        if not (state or job):
            continue
        report = directory / "final-test/report.json"
        numeric = any(
            read_record(directory, name).get(field) == ALPHA101_ADMISSION_RULE
            for name, field in (
                ("study-context.json", "admission_rule"),
                ("admission.json", "rule"),
            )
        )
        try:
            rows.append(
                _study(
                    directory,
                    state,
                    read_record(directory, "policy.json"),
                    report.resolve() == report and report.is_file(),
                    job,
                    alpha101=numeric,
                    admitted_count=sum(row.get("run_id") == identity for row in library_entries)
                    if library is not None
                    else None,
                )
            )
        except FileNotFoundError:
            continue
    rows.sort(key=lambda row: row["updated_at"], reverse=True)
    preferred = next(
        (row for row in rows if row["admitted_count"] or row["status"] in MONITORED),
        next((row for row in rows if row["reviewed"]), rows[0] if rows else None),
    )
    return {"studies": rows, "default_id": preferred["id"] if preferred else None}


def _events(directory: Path) -> dict:
    path = directory / "events.jsonl"
    if path.resolve() != path or not path.is_file():
        return {}
    starts, finishes = {}, {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                event = as_object(json.loads(line))
            except ValueError:
                continue
            call_id = event.get("call_id")
            if not isinstance(call_id, int) or call_id < 1:
                continue
            if event.get("event") == "call_started" and event.get("operation") in OPERATIONS:
                starts[call_id] = event
            elif event.get("event") == "call_finished":
                finishes[call_id] = event
    return {key: (start, finishes.get(key, {})) for key, start in starts.items()}


def _output_note(operation: str, result: dict) -> str | None:
    if operation == "discovery_challenge":
        issues = object_rows(result.get("issues"))
        if issues:
            issue = next((row for row in issues if row.get("blocking")), issues[0])
            return _label(issue.get("concern"))
        return "No issues recorded." if isinstance(result.get("issues"), list) else None
    field = {
        "discovery_scope": "objective",
        "discovery_seed": "theme",
        "discovery_knowledge": "interpretation",
        "discovery_review": "rationale",
        "discovery_design": "rationale",
    }.get(operation)
    if operation == "discovery_defense":
        answers = as_object(result.get("answers"))
        return _label(next(iter(answers.values()), None))
    if operation == "discovery_propose":
        return _label(result.get("mechanism") or result.get("expected_improvement"))
    return _label(result.get(field)) if field else None


def _calls(directory: Path, active: bool) -> tuple[dict, dict, set[str]]:
    groups = {stage: [] for stage in ("brief", "debate", "registration", "backtest")}
    counts = {"live": 0, "replayed": 0, "recorded": 0, "live_tokens": 0}
    proposed = set()
    for call_id, (start, finish) in _events(directory).items():
        operation = start["operation"]
        stage, role, title = OPERATIONS[operation]
        if operation == "discovery_review":
            payload = read_record(directory, f"calls/{call_id:04d}-input.json").get("payload")
            if as_object(payload).get("stage") == "execution":
                stage, title = "backtest", "Rule on measured results"
        if operation == "discovery_propose" and finish.get("status") == "succeeded":
            request = read_record(directory, f"calls/{call_id:04d}-input.json")
            payload = as_object(request.get("payload"))
            if isinstance(candidate_id := payload.get("candidate_id"), str):
                proposed.add(candidate_id)
        mode = as_object(start.get("provider_settings")).get("response_mode")
        source = {"verified_replay": "replayed", "live": "live"}.get(mode, "recorded")
        tokens = finite_number(finish.get("observed_tokens"))
        counts[source] += 1
        if source == "live" and tokens is not None:
            counts["live_tokens"] += tokens
        groups[stage].append(
            {
                "id": call_id,
                "role": role,
                "title": title,
                "source": source,
                "operation": operation,
                "status": finish.get("status")
                if finish.get("status") in {"succeeded", "failed"}
                else "running"
                if active
                else "interrupted",
                "tokens": tokens,
            }
        )
    for stage, calls in groups.items():
        recent = calls[-12:]
        for call in recent:
            operation = call.pop("operation")
            if call["status"] == "succeeded":
                key = call["id"]
                output = read_record(directory, f"calls/{key:04d}-output.json")
                call["note"] = _output_note(operation, output)
        groups[stage] = {"count": len(calls), "items": recent}
    return groups, counts, proposed


def _metrics(row: dict, window: str) -> dict:
    raw = window_metrics(row, window)
    return {
        **{
            key: finite_number(raw.get(key))
            for key in ("rank_ic", "net_return", "coverage", "turnover")
        },
        "yearly_rank_ic": {
            year: score
            for year, value in as_object(raw.get("annual_rank_ic")).items()
            if re.fullmatch(r"\d{4}", year) and (score := finite_number(value)) is not None
        },
    }


def _matched_rank_ic(row: dict) -> dict | None:
    paired = as_object(row.get("paired_rank_ic"))
    validation = as_object(paired.get("validation"))
    if not validation or paired.get("direction") not in (-1, 1):
        return None
    return {
        "direction": paired["direction"],
        "direction_source": _label(paired.get("direction_source"), 40),
        **{
            key: finite_number(validation.get(key))
            for key in (
                "observations",
                "eligible_dates",
                "min_coverage",
                "primary_rank_ic",
                "control_rank_ic",
                "delta_rank_ic",
            )
        },
        "annual": {
            year: finite_number(as_object(values).get("delta_rank_ic"))
            for year, values in as_object(validation.get("annual")).items()
            if re.fullmatch(r"\d{4}", year)
        },
    }


def _matched_portfolio(row: dict) -> dict | None:
    portfolio = as_object(row.get("paired_portfolio"))
    if not portfolio:
        return None

    def deltas(metrics):
        return {
            key: finite_number(metrics.get(key)) for key in ("delta_net_return", "delta_turnover")
        }

    return {
        **deltas(portfolio),
        "annual": {
            year: deltas(as_object(values))
            for year, values in as_object(portfolio.get("annual")).items()
            if re.fullmatch(r"\d{4}", year)
        },
        "portfolio_available": not portfolio.get("errors"),
    }


def _candidate_diagnostics(row: dict, supplemental: dict) -> dict | None:
    native = as_object(row.get("candidate_diagnostics"))
    report = native or supplemental
    if not report:
        return None
    source = "registered" if native else "retrospective"
    if report.get("status") != "measured":
        return {"status": "unavailable", "source": source, "reason": _label(report.get("reason"))}

    def numbers(item, *keys):
        return {key: finite_number(item.get(key)) for key in keys}

    def sample(item):
        return numbers(as_object(item.get("sample")), "dates", "stock_days")

    quintiles = as_object(report.get("quintiles"))
    periods = as_object(report.get("holding_periods"))
    parameters = as_object(report.get("parameter_sensitivity"))
    baseline = as_object(report.get("simple_baseline"))
    return {
        "status": "measured",
        "source": source,
        **numbers(report, "direction", "horizon"),
        "quintiles": {
            "groups": [
                numbers(group, "group", "mean_return", "mean_excess", "days", "stock_days")
                for group in object_rows(quintiles.get("groups"))
                if group.get("group") in range(1, 6)
            ],
            "dates_by_group_count": numbers(
                as_object(quintiles.get("dates_by_group_count")), *map(str, range(6))
            ),
        },
        "holding_periods": {
            "sample": sample(periods),
            "periods": {
                key: finite_number(value)
                for key, value in as_object(periods.get("periods")).items()
                if key in ("1", "3", "5", "10", "20")
            },
        },
        "market_cap": [
            {"group": item["group"], **numbers(item, "rank_ic", "dates", "stock_days")}
            for item in object_rows(report.get("market_cap"))
            if item.get("group") in ("small", "mid", "large")
        ],
        "simple_baseline": {
            "id": _label(baseline.get("id"), 48),
            "expression": _label(baseline.get("expression"), 200),
            **numbers(
                baseline,
                "primary_rank_ic",
                "control_rank_ic",
                "delta_rank_ic",
                "observations",
                "eligible_dates",
                "min_coverage",
            ),
        },
        "parameter_sensitivity": {
            "operator": _label(parameters.get("operator"), 32),
            "original_window": finite_number(parameters.get("original_window")),
            "sample": sample(parameters),
            "variants": [
                {
                    **numbers(item, "window", "rank_ic"),
                    "expression": _label(item.get("expression"), 1500),
                }
                for item in object_rows(parameters.get("variants"))
            ],
        }
        if parameters
        else None,
    }


def _candidate(
    row: dict,
    historical: dict,
    retained: bool,
    supplemental: dict,
    *,
    alpha101_baselines=None,
) -> dict:
    train, validation, later = (
        _metrics(row, "train"),
        _metrics(row, "validation"),
        _metrics(historical, "test"),
    )
    has_result = train["rank_ic"] is not None or validation["rank_ic"] is not None
    reason = decay_reason(validation["rank_ic"], later["rank_ic"])
    mark = historical.get("test_mark")
    if reason or mark == "not_qualified":
        decision = "withheld"
        reason = reason or "The later window did not clear the study’s quality gates."
    elif mark == "qualified" and later["rank_ic"] is not None:
        decision = "review_passed"
    elif retained:
        decision = "pending_review"
    else:
        decision = "not_retained"
    validation_passed = as_object(row.get("quality")).get("passed")
    position = finite_number(row.get("benchmark_percentile"))
    maximum = maximum_training_similarity(as_object(row.get("similarity")))
    if alpha101_baselines is not None:
        position = comparison(validation["rank_ic"], alpha101_baselines)["percentile"]
        validation_passed = alpha101_checks(position, maximum)["passed"] if has_result else None
        decision = "eligible" if validation_passed else "withheld" if has_result else "unmeasured"
        reason = None
    ablation = as_object(row.get("ablation"))
    observation = as_object(row.get("novelty_observation"))
    feedback = as_object(row.get("research_feedback"))
    return {
        "id": _label(row.get("candidate_id"), 80),
        "theme": _label(row.get("theme"), 150),
        "mechanism": _label(row.get("mechanism"), 650),
        "control_note": _label(row.get("change_rationale")),
        "formula": _label(row.get("expression"), 4000),
        "control": _label(row.get("control_expression"), 4000),
        "validation_passed": validation_passed if isinstance(validation_passed, bool) else None,
        "benchmark_percentile": position,
        "maximum_training_similarity": maximum,
        "retained": retained,
        "evaluated": has_result,
        "decision": decision,
        "reason": reason,
        "train": train,
        "validation": validation,
        "later": later,
        "control_validation": _metrics(ablation, "validation"),
        "strategy_directions": {
            "primary": finite_number(row.get("direction")),
            "control": finite_number(ablation.get("direction")),
        },
        "matched_rank_ic": _matched_rank_ic(row),
        "matched_portfolio": _matched_portfolio(row),
        "diagnostics": _candidate_diagnostics(row, supplemental),
        "novelty_observation": _label(observation.get("status"), 32),
        "novelty_reference": _label(observation.get("reference_id"), 100),
        "feedback_tags": [
            label for tag in (feedback.get("tags") or []) if (label := _label(tag, 48)) is not None
        ]
        if isinstance(feedback.get("tags"), list)
        else [],
    }


def _batch_progress(directory, state, policy, proposed, candidates, rows, *, alpha101=False):
    context = read_record(directory, "study-context.json")
    schedule = as_object(context.get("schedule"))
    planned = finite_number(schedule.get("batches", policy.get("batches")))
    active = state.get("status") in ACTIVE
    current = finite_number(state.get("batch")) if active else None
    completed = {}
    for path in directory.glob("batch-*.json"):
        match = re.fullmatch(r"batch-([1-9][0-9]*)", path.stem)
        if match and (record := read_record(directory, path.name)):
            completed[int(match[1])] = record
    selected = {
        entry["candidate_id"]
        for entry in object_rows(state.get("accepted"))
        if isinstance(entry.get("candidate_id"), str)
    }
    for record in completed.values():
        if isinstance(record.get("selected"), list):
            selected.update(key for key in record["selected"] if isinstance(key, str))
    selected.update(row["id"] for row in candidates if row["retained"])
    measured = {row["id"] for row in candidates if row["evaluated"]}
    qualified = (
        {row["id"] for row in candidates if row["validation_passed"]}
        if alpha101
        else {key for key, row in rows.items() if row.get("status") == "eligible"} | selected
    )
    proposed = proposed | rows.keys() | selected
    by_batch = {batch: [] for batch in completed}
    if current is not None:
        by_batch.setdefault(current, [])
    for key in proposed:
        if isinstance(key, str) and (match := re.fullmatch(r"b([1-9][0-9]*)-c\d+(?:-r\d+)?", key)):
            by_batch.setdefault(int(match[1]), []).append(key)
    return {
        "planned": planned,
        "initial_target": finite_number(schedule.get("candidates_per_batch")),
        "initial_current": finite_number(state.get("initial_candidates")) if active else None,
        "completed": len(completed),
        "current": current,
        "slot": finite_number(state.get("slot")) if active else None,
        "revision": finite_number(state.get("revision")) if active else None,
        "proposed": len(proposed),
        "measured": len(measured),
        "qualified": len(qualified),
        "selected": len(selected),
        "batches": [
            {
                "number": number,
                "status": "complete"
                if number in completed
                else "running"
                if number == current
                else "incomplete",
                "proposed": len(keys),
                "initial_candidates": finite_number(
                    completed.get(number, {}).get("initial_candidates")
                ),
                "measured": sum(key in measured for key in keys),
                "qualified": sum(key in qualified for key in keys),
                "selected": sum(key in selected for key in keys),
            }
            for number, keys in sorted(by_batch.items())
        ],
    }


def study_detail(root: Path, study_id: str, library: Path | None = None) -> dict | None:
    if not IDENTIFIER.fullmatch(study_id):
        return None
    directory = root.resolve() / study_id
    if directory.is_symlink():
        return None
    state = read_record(directory, "study.json")
    job = _job(directory.parent, study_id)
    if not (state or job):
        return None
    policy = read_record(directory, "policy.json")
    benchmark = read_record(directory, "benchmark.json")
    alpha101 = full_alpha101(benchmark)
    baselines = (
        [
            (row["factor_id"], window_metrics(row, "validation").get("rank_ic"))
            for row in benchmark["rows"]
            if row["status"] == "included"
        ]
        if alpha101
        else None
    )
    implementation = read_record(directory, "implementation.json")
    release = read_record(directory, "release.json")
    report, reviews = reviewed_candidates(directory, release)
    retained = {
        row["candidate_id"]: row
        for row in object_rows(release.get("candidates"))
        if isinstance(row.get("candidate_id"), str)
    }
    results = (
        read_record(directory, f"results/{path.name}")
        for path in (directory / "results").glob("*.json")
    )
    rows = {row["candidate_id"]: row for row in results if isinstance(row.get("candidate_id"), str)}
    rows.update(retained)
    supplemental = read_record(directory, "supplemental-diagnostics.json")
    supplemental_rows = (
        as_object(supplemental.get("candidates"))
        if release.get("freeze_id") and supplemental.get("freeze_id") == release["freeze_id"]
        else {}
    )
    candidates = [
        _candidate(
            row,
            reviews.get(key, {}),
            key in retained,
            as_object(supplemental_rows.get(key)),
            alpha101_baselines=baselines,
        )
        for key, row in rows.items()
    ]
    admission = read_record(directory, "admission.json")
    if release and admission.get("freeze_id") == release.get("freeze_id"):
        admitted = {
            row.get("candidate_id"): row["factor_id"]
            for row in object_rows(admission.get("admitted"))
            if isinstance(row.get("candidate_id"), str)
            and isinstance(row.get("factor_id"), str)
            and re.fullmatch(r"f-[0-9a-f]{12}", row["factor_id"])
        }
        withheld = {
            row["candidate_id"]: _label(row.get("reason"))
            for row in object_rows(admission.get("withheld"))
            if isinstance(row.get("candidate_id"), str)
        }
    else:
        admitted, withheld = {}, {}
    if library is not None:
        entries = factors.load(library)["factors"]
        current_ids = {row["factor_id"] for row in entries}
        admitted = {key: value for key, value in admitted.items() if value in current_ids}
        admitted.update(
            {
                row["plan_id"]: row["factor_id"]
                for row in entries
                if row.get("run_id") == study_id and row.get("plan_id") in rows
            }
        )
    for row in candidates:
        if row["id"] in admitted:
            row.update(decision="admitted", factor_id=admitted[row["id"]], reason=None)
        elif row["id"] in withheld:
            row.update(decision="withheld", reason=withheld[row["id"]])
    candidates.sort(
        key=lambda row: (
            row["decision"] != "admitted",
            not row["retained"],
            row["validation"]["rank_ic"] is None,
            -(row["validation"]["rank_ic"] or 0),
            row["id"] or "",
        )
    )
    calls, counts, proposed = _calls(directory, state.get("status") in ACTIVE)
    context = as_object(report.get("study_context"))
    return {
        **_study(
            directory,
            state,
            policy,
            bool(report),
            job,
            alpha101=alpha101,
            admitted_count=len(admitted),
        ),
        "model": _label(implementation.get("model", job.get("model")), 100),
        "periods": {
            "train": _period(policy.get("train")),
            "validation": _period(policy.get("validation")),
            "later": _period(report.get("test_period") or policy.get("test")),
        },
        "independent_review": context.get("independent_final_test") is True,
        "minimum_retention": MIN_RANK_IC_RETENTION,
        "calls": calls,
        "call_counts": counts,
        "batch_progress": _batch_progress(
            directory, state, policy, proposed, candidates, rows, alpha101=alpha101
        ),
        "candidates": candidates,
        "candidate_count": len(candidates),
    }
