"""Conservative train/validation universe coverage gate; never repairs or filters assets."""

from __future__ import annotations

import csv
import math
from collections import Counter
from datetime import date
from pathlib import Path

from research_layer.contracts import ResearchRequest
from research_layer.us_data import COLUMN_MAP, MEMBERSHIP_FILE, PRICE_DIR, SPY_FILE

from .data import FIELDS, CsvDataService, DataError, parse_date, permno
from .protocol import canonical, digest


def check_readiness(
    service: CsvDataService,
    snapshot_id: str,
    request: ResearchRequest,
    output: Path,
    *,
    required_fields: tuple[str, ...] = ("open", "close"),
) -> dict:
    """Ready means basic active-universe coverage, not plan-specific backtest certification."""
    required = set(required_fields) | {"open", "close"}
    if not required <= FIELDS:
        raise ValueError("readiness supports known numeric fields only")
    output = output.resolve()
    if output.is_relative_to(service.root):
        raise ValueError("readiness output must be outside the source dataset")
    output.mkdir(parents=True, exist_ok=False)
    gap_path = output / "gaps.csv"
    counts, assets, summary, errors = Counter(), set(), {}, []
    manifest = service.manifest(snapshot_id)
    report = {
        "readiness_version": "universe-coverage-v1",
        "snapshot_id": snapshot_id,
        "research_as_of": request.research_as_of.isoformat(),
        "required_fields": sorted(required),
        "source_kind": manifest.source_kind,
        "scope": "Active membership on train/validation calendar dates only. "
        "Only required_fields are checked for coverage. No asset filtering or source repair. "
        "Additional formula inputs, warmup and positions held after membership exit "
        "remain plan-specific C6 checks. Ready is not a completed backtest or source audit.",
        "holdout_evaluated": False,
        "technical_ready": False,
    }
    with gap_path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=("asset", "split", "date", "field", "problem"))
        writer.writeheader()

        def gap(asset, split, day, field, problem):
            writer.writerow(
                {
                    "asset": asset,
                    "split": split,
                    "date": day.isoformat(),
                    "field": field,
                    "problem": problem,
                }
            )
            counts[problem] += 1
            assets.add(asset)
            summary[split][problem] = summary[split].get(problem, 0) + 1

        try:
            if manifest.research_as_of != request.research_as_of:
                raise DataError("snapshot cutoff differs from request")
            if (
                not request.splits.validation.end
                <= request.research_as_of
                < request.splits.holdout.start
            ):
                raise DataError("cutoff must include validation and precede holdout")
            if service._paths() != [entry.path for entry in manifest.files]:
                raise DataError("source file set changed after freezing")
            entries = {entry.path: entry for entry in manifest.files}
            catalog = service.catalog(snapshot_id)
            report["limitations"] = catalog.limitations
            report["available_fields"] = catalog.available_fields
            calendar, previous = [], None
            covers_end = False
            for row in service._rows(entries[SPY_FILE], {"DlyCalDt"}):
                day = parse_date(row["DlyCalDt"])
                covers_end |= day >= request.splits.validation.end
                if day > request.research_as_of:
                    continue
                if previous is not None and day <= previous:
                    raise DataError("calendar dates are duplicated or unordered")
                previous = day
                calendar.append(day)
            if not covers_end:
                raise DataError("calendar does not cover validation endpoint")
            periods = {name: getattr(request.splits, name) for name in ("train", "validation")}
            dates = {
                name: {d for d in calendar if period.start <= d <= period.end}
                for name, period in periods.items()
            }
            if not all(dates.values()):
                raise DataError("a requested sample has no calendar observations")
            membership = {}
            for row in service._rows(
                entries[MEMBERSHIP_FILE], {"permno", "start_date", "end_date"}
            ):
                asset, left = permno(row["permno"]), parse_date(row["start_date"])
                if left > request.research_as_of:
                    continue
                right = parse_date(row["end_date"]) if row["end_date"].strip() else date.max
                if right < left:
                    raise DataError("membership interval ends before it starts")
                membership.setdefault(asset, []).append((left, right))
            summary.update(
                {
                    name: {"calendar_days": len(days), "active_observations": 0}
                    for name, days in dates.items()
                }
            )
            day_counts = {name: Counter() for name in dates}
            price_entries = {
                permno(Path(e.path).stem): e
                for e in manifest.files
                if e.path.startswith(PRICE_DIR + "/")
            }
            for asset in sorted(set(membership) | set(price_entries)):
                intervals = membership.get(asset, [])
                expected = {
                    name: {d for d in days if any(left <= d <= right for left, right in intervals)}
                    for name, days in dates.items()
                }
                for name, days in expected.items():
                    day_counts[name].update(days)
                    summary[name]["active_observations"] += len(days)
                observed, previous = {}, None
                entry = price_entries.get(asset)
                if entry is not None:
                    rows = service._rows(entry, {"DATE", *COLUMN_MAP})
                    # Hash/schema verification applies even to inactive files, like C6.
                    if any(expected.values()):
                        for row in rows:
                            day = parse_date(row["DATE"])
                            if day not in dates["train"] and day not in dates["validation"]:
                                continue
                            if previous is not None and day <= previous:
                                raise DataError(f"duplicate or unordered price dates: {asset}")
                            previous = day
                            values = {}
                            for column, field in COLUMN_MAP.items():
                                raw = (row[column] or "").strip()
                                value = float(raw) if raw else None
                                if value is not None and (
                                    not math.isfinite(value)
                                    or value < 0
                                    or (field in {"open", "high", "low", "close"} and value == 0)
                                ):
                                    raise DataError(f"invalid numeric observation: {asset} / {day}")
                                values[field] = value
                            if values["high"] is not None and values["low"] is not None:
                                if values["high"] < values["low"]:
                                    raise DataError(f"high below low: {asset} / {day}")
                            observed[day] = values
                for name, days in expected.items():
                    for day in sorted(days):
                        if day not in observed:
                            gap(asset, name, day, "row", "missing_row")
                        else:
                            for field in sorted(required):
                                if observed[day][field] is None:
                                    gap(asset, name, day, field, "missing_" + field)
            for name, days in dates.items():
                if any(day_counts[name][day] < 10 for day in days):
                    errors.append(f"{name}: fewer than 10 active assets on a sample date")
            if service._paths() != [entry.path for entry in manifest.files]:
                raise DataError("source file set changed during readiness scan")
        except (DataError, ValueError, KeyError, OSError, TypeError, csv.Error) as exc:
            errors.append(str(exc)[:512])
    report.update(
        status="invalid" if errors else "blocked" if counts else "ready",
        technical_ready=not errors and not counts,
        errors=errors,
        affected_assets=len(assets),
        gap_counts=dict(counts),
        samples=summary,
        gaps={"file": "gaps.csv", "sha256": digest_bytes(gap_path.read_bytes())},
    )
    report["report_id"] = "readiness-" + digest(report)
    (output / "report.json").write_bytes(canonical(report))
    return report


def digest_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()
