"""Prepare a source-data request; never infer prices or shorten membership intervals."""

from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from research_layer.us_data import COLUMN_MAP, MEMBERSHIP_FILE, PRICE_DIR

from .data import CsvDataService, parse_date, permno
from .protocol import canonical, digest


def file_hash(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            value.update(chunk)
    return value.hexdigest()


def write_csv(path, rows, fields):
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def prepare_repair_request(data_root, report_path, output, *, archive=None):
    data_root, report_path, output = map(Path, (data_root, report_path, output))
    report = json.loads(report_path.read_bytes())
    identity = {k: v for k, v in report.items() if k != "report_id"}
    if report["report_id"] != "readiness-" + digest(identity):
        raise ValueError("readiness report identity mismatch")
    if report["status"] not in {"ready", "blocked"} or report["holdout_evaluated"]:
        raise ValueError("requires a valid train/validation coverage report")
    gap_path = report_path.parent / report["gaps"]["file"]
    if gap_path.resolve().parent != report_path.resolve().parent:
        raise ValueError("gap file escapes report directory")
    if file_hash(gap_path) != report["gaps"]["sha256"]:
        raise ValueError("gap file hash mismatch")
    if output.resolve().is_relative_to(data_root.resolve()):
        raise ValueError("repair request output must be outside source data")
    output.mkdir(parents=True, exist_ok=False)
    service = CsvDataService(data_root, output / "snapshots")
    manifest = service.freeze(
        research_as_of=parse_date(report["research_as_of"]), source_kind=report["source_kind"]
    )
    if manifest.snapshot_id != report["snapshot_id"]:
        raise ValueError("source changed since coverage report; run data-check again")
    entries = {entry.path: entry for entry in manifest.files}
    memberships = defaultdict(list)
    for row in service._rows(entries[MEMBERSHIP_FILE], {"permno", "start_date", "end_date"}):
        memberships[permno(row["permno"])].append(row)
    with gap_path.open(encoding="utf-8-sig", newline="") as stream:
        gaps = list(csv.DictReader(stream))
    if dict(Counter(row["problem"] for row in gaps)) != report["gap_counts"]:
        raise ValueError("gap counts differ from report")
    grouped = defaultdict(list)
    for row in gaps:
        grouped[permno(row["asset"])].append(row)
    reviews, queries, blocks = [], [], []
    for asset, missing in sorted(grouped.items()):
        entry = entries.get(f"{PRICE_DIR}/{asset}.csv")
        observed = {}
        if entry is not None:
            for row in service._rows(entry, {"DATE"}):
                day = parse_date(row["DATE"])
                if day <= manifest.research_as_of:
                    observed[day] = row
        dates = sorted(observed)
        asset_counts = Counter()
        for gap in missing:
            day = parse_date(gap["date"])
            if day > manifest.research_as_of:
                raise ValueError("gap date exceeds cutoff")
            position = bisect.bisect_left(dates, day)
            category = "missing_field"
            if gap["problem"] == "missing_row":
                category = (
                    "no_observations"
                    if not dates
                    else "before_first_observation"
                    if day < dates[0]
                    else "after_last_observation"
                    if day > dates[-1]
                    else "interior_missing_row"
                )
            elif (
                day not in observed
                or (
                    observed[day].get(
                        next(
                            column for column, field in COLUMN_MAP.items() if field == gap["field"]
                        )
                    )
                    or ""
                ).strip()
            ):
                raise ValueError("reported field gap does not match source")
            if gap["problem"] == "missing_row" and day in observed:
                raise ValueError("reported row gap exists in source")
            intervals = [
                r
                for r in memberships[asset]
                if parse_date(r["start_date"]) <= day
                and (not r["end_date"].strip() or day <= parse_date(r["end_date"]))
            ]
            if not intervals:
                raise ValueError("gap has no matching membership interval")
            asset_counts[category] += 1
            reviews.append(
                {
                    **gap,
                    "permno": asset[1:],
                    "category": category,
                    "prior_observation": dates[position - 1].isoformat() if position else "",
                    "next_observation": dates[bisect.bisect_right(dates, day)].isoformat()
                    if bisect.bisect_right(dates, day) < len(dates)
                    else "",
                    "membership_intervals": json.dumps(intervals, sort_keys=True),
                    "required_action": "verify_listing_delisting_and_membership_dates"
                    if category in {"after_last_observation", "before_first_observation"}
                    else "retrieve_original_observation_and_adjustment_method",
                }
            )
        queries.append(
            {
                "permno": asset[1:],
                "asset": asset,
                "from_date": min(r["date"] for r in missing),
                "through_date": max(r["date"] for r in missing),
                "gap_items": len(missing),
                "categories": json.dumps(dict(asset_counts), sort_keys=True),
            }
        )
        open_dates = [r["date"] for r in missing if r["problem"] == "missing_open"]
        if open_dates:
            blocks.append(
                {
                    "asset": asset,
                    "permno": asset[1:],
                    "count": len(open_dates),
                    "first_missing": min(open_dates),
                    "last_missing": max(open_dates),
                }
            )
    backup = None
    if archive is not None:
        archive = Path(archive)
        matched, mismatched, absent = [], [], []
        with zipfile.ZipFile(archive) as zipped:
            for entry in manifest.files:
                names = [
                    n for n in zipped.namelist() if n == entry.path or n.endswith("/" + entry.path)
                ]
                if len(names) != 1:
                    absent.append(entry.path)
                elif hashlib.sha256(zipped.read(names[0])).hexdigest() == entry.sha256:
                    matched.append(entry.path)
                else:
                    mismatched.append(entry.path)
        backup = {
            "path": str(archive.resolve()),
            "sha256": file_hash(archive),
            "matching_files": len(matched),
            "different_files": mismatched,
            "missing_or_ambiguous_files": absent,
            "has_different_backup_files": bool(mismatched),
        }
    write_csv(
        output / "gap-review.csv",
        reviews,
        (
            "asset",
            "split",
            "date",
            "field",
            "problem",
            "permno",
            "category",
            "prior_observation",
            "next_observation",
            "membership_intervals",
            "required_action",
        ),
    )
    write_csv(
        output / "source-query-ranges.csv",
        queries,
        ("permno", "asset", "from_date", "through_date", "gap_items", "categories"),
    )
    write_csv(
        output / "missing-open-blocks.csv",
        sorted(blocks, key=lambda r: -r["count"]),
        ("asset", "permno", "count", "first_missing", "last_missing"),
    )
    (output / "permnos.txt").write_text("\n".join(r["permno"] for r in queries) + "\n")
    summary = {
        "snapshot_id": manifest.snapshot_id,
        "readiness_report_id": report["report_id"],
        "research_as_of": report["research_as_of"],
        "status": "source_evidence_required",
        "affected_assets": len(grouped),
        "gap_counts": report["gap_counts"],
        "categories": dict(Counter(r["category"] for r in reviews)),
        "backup_comparison": backup,
        "repairs_applied": 0,
        "membership_changed": False,
        "holdout_evaluated": False,
        "limitations": [
            "Boundary categories are diagnostics, not evidence of correct membership endpoints.",
            "PERMNO patterns suggest CRSP identifiers; "
            "the teacher's upstream source is unconfirmed.",
            "Request raw OHLCV, corporate actions/adjustment factors and dated security mappings.",
            "Do not splice vendor-adjusted prices or infer missing prices from adjacent days.",
        ],
        "files": {p.name: file_hash(p) for p in output.iterdir() if p.is_file()},
    }
    if (
        service.freeze(
            research_as_of=manifest.research_as_of, source_kind=manifest.source_kind
        ).snapshot_id
        != manifest.snapshot_id
    ):
        raise ValueError("source changed during diagnosis")
    (output / "summary.json").write_bytes(canonical(summary))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            prepare_repair_request(args.data_root, args.report, args.output, archive=args.archive),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
