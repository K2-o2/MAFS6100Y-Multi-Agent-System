"""User-authorized, causal, same-column forward fill in a fresh dataset copy."""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import shutil
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from research_layer.contracts import ResearchRequest
from research_layer.us_data import COLUMN_MAP, MEMBERSHIP_FILE, PRICE_DIR, SPY_FILE

from .data import (
    PROCESSING_FILE,
    CsvDataService,
    DataManifest,
    ImputationPolicy,
    parse_date,
    permno,
)
from .protocol import canonical
from .repair_request import file_hash


def build_forward_filled_dataset(
    data_root,
    request,
    dataset,
    output,
    *,
    tail_sessions=21,
    source_kind="market",
    parent_manifest=None,
):
    data_root, dataset, output = map(Path, (data_root, dataset, output))
    if (
        dataset.exists()
        or output.exists()
        or tail_sessions < 0
        or dataset.resolve().is_relative_to(data_root.resolve())
        or output.resolve().is_relative_to(data_root.resolve())
        or output.resolve().is_relative_to(dataset.resolve())
        or dataset.resolve().is_relative_to(output.resolve())
    ):
        raise ValueError("use separate new dataset and output directories outside source data")
    output.mkdir(parents=True, exist_ok=False)
    service = CsvDataService(data_root, output / "parent-snapshots")
    manifest = service.freeze(research_as_of=request.research_as_of, source_kind=source_kind)
    if not request.splits.validation.end <= request.research_as_of < request.splits.holdout.start:
        raise ValueError("cutoff must cover validation and precede holdout")
    entries = {f.path: f for f in manifest.files}
    calendar = [
        parse_date(r["DlyCalDt"])
        for r in service._rows(entries[SPY_FILE], {"DlyCalDt"})
        if parse_date(r["DlyCalDt"]) <= request.research_as_of
    ]
    if calendar != sorted(set(calendar)) or not calendar:
        raise ValueError("calendar must be nonempty and strictly ordered")
    terminal = defaultdict(list)
    for row in service._rows(entries[MEMBERSHIP_FILE], {"permno", "start_date", "end_date"}):
        if parse_date(row["start_date"]) <= request.research_as_of:
            terminal[permno(row["permno"])].append(
                parse_date(row["end_date"]) if row["end_date"].strip() else date.max
            )
    parent_provenance = data_root / ".repair-provenance.json"
    parent = json.loads(parent_provenance.read_bytes()) if parent_provenance.is_file() else {}
    if parent and parent.get("repaired_snapshot_id") != manifest.snapshot_id:
        if parent_manifest is None:
            raise ValueError("parent provenance differs from current input snapshot")
        prior = DataManifest.model_validate_json(Path(parent_manifest).read_bytes())
        if (
            prior.snapshot_id != parent.get("repaired_snapshot_id")
            or prior.files != manifest.files
            or prior.source_kind != manifest.source_kind
        ):
            raise ValueError("parent manifest does not bind the same source bytes")
    shutil.copytree(data_root, dataset)
    copy_service = CsvDataService(dataset, output / "snapshots")
    if (
        copy_service.freeze(
            research_as_of=request.research_as_of, source_kind=source_kind
        ).snapshot_id
        != manifest.snapshot_id
    ):
        raise ValueError("copy differs from frozen parent dataset")
    counts, leading, added, changed_files = Counter(), Counter(), 0, []
    patch_path = output / "fills.csv"
    with patch_path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=(
                "asset",
                "date",
                "field",
                "old_value",
                "new_value",
                "previous_observation_date",
                "new_row",
            ),
        )
        writer.writeheader()
        price_entries = [e for e in manifest.files if e.path.startswith(PRICE_DIR + "/")]
        for number, entry in enumerate(price_entries, 1):
            asset = permno(Path(entry.path).stem)
            reader = csv.DictReader(service._read(entry).splitlines())
            header, rows = reader.fieldnames, list(reader)
            dated = {}
            previous = None
            for row in rows:
                day = parse_date(row["DATE"])
                if previous is not None and day <= previous:
                    raise ValueError(f"unordered or duplicate dates: {asset}")
                dated[day] = row
                previous = day
            past = [d for d in dated if d <= request.research_as_of]
            if not past:
                continue
            first, last = min(past), max(past)
            endpoint = last
            if terminal[asset]:
                right = min(max(terminal[asset]), request.research_as_of)
                location = min(
                    len(calendar) - 1, bisect.bisect_right(calendar, right) - 1 + tail_sessions
                )
                endpoint = max(endpoint, calendar[max(0, location)])
            desired = [d for d in calendar if first <= d <= endpoint]
            observation, observation_dates = {}, {}
            changed = False
            for day in sorted(set(dated) | set(desired)):
                if day > request.research_as_of:
                    continue
                is_new = day not in dated
                row = dated.get(day)
                if is_new:
                    row = dict.fromkeys(header, "")
                    row["DATE"] = day.strftime("%Y%m%d")
                    if "TICKER" in header:
                        row["TICKER"] = asset
                    dated[day] = row
                    added += 1
                    changed = True
                for column, field in COLUMN_MAP.items():
                    raw = (row[column] or "").strip()
                    if raw:
                        value = float(raw)
                        if (
                            not math.isfinite(value)
                            or value < 0
                            or (field in {"open", "high", "low", "close"} and value == 0)
                        ):
                            raise ValueError(f"invalid observed value: {asset} / {day} / {field}")
                        observation[column] = row[column]
                        observation_dates[column] = day
                    elif column in observation:
                        assert observation_dates[column] < day
                        row[column] = observation[column]
                        changed = True
                        counts[field] += 1
                        writer.writerow(
                            {
                                "asset": asset,
                                "date": day.isoformat(),
                                "field": field,
                                "old_value": "",
                                "new_value": row[column],
                                "previous_observation_date": observation_dates[column].isoformat(),
                                "new_row": is_new,
                            }
                        )
                    else:
                        leading[field] += 1
                if (
                    row["Adj_High"]
                    and row["Adj_Low"]
                    and float(row["Adj_High"]) < float(row["Adj_Low"])
                ):
                    raise ValueError(
                        f"forward fill conflicts with observed high/low: {asset} / {day}"
                    )
            if changed:
                path = dataset / entry.path
                with path.open("w", encoding="utf-8-sig", newline="") as target:
                    csv_writer = csv.DictWriter(target, fieldnames=header, lineterminator="\n")
                    csv_writer.writeheader()
                    csv_writer.writerows(dated[d] for d in sorted(dated))
                changed_files.append(
                    {
                        "path": entry.path,
                        "parent_sha256": entry.sha256,
                        "new_sha256": file_hash(path),
                    }
                )
            if number % 200 == 0 or number == len(price_entries):
                print(
                    f"Forward fill: {number}/{len(price_entries)} files; "
                    f"{sum(counts.values()):,} cells",
                    flush=True,
                )
    policy = ImputationPolicy(
        kind="user-authorized-causal-forward-fill-v1",
        purpose="workflow_integration",
        parent_snapshot_id=manifest.snapshot_id,
        root_original_snapshot_id=parent.get(
            "root_original_snapshot_id", parent.get("original_snapshot_id", manifest.snapshot_id)
        ),
        cutoff=request.research_as_of,
        fields=tuple(sorted(COLUMN_MAP.values())),
        holding_tail_sessions=tail_sessions,
        filled_cells=dict(counts),
        added_rows=added,
        unfilled_leading_cells=dict(leading),
        patches_sha256=file_hash(patch_path),
    )
    (dataset / PROCESSING_FILE).write_bytes(canonical(policy))
    (output / "processing.json").write_bytes(canonical(policy))
    revised = copy_service.freeze(research_as_of=request.research_as_of, source_kind=source_kind)
    if (
        service.freeze(research_as_of=request.research_as_of, source_kind=source_kind).snapshot_id
        != manifest.snapshot_id
    ):
        raise ValueError("parent source changed during forward fill")
    summary = {
        "policy": {"version": policy.kind},
        "source": "User-authorized same-column forward fill",
        "status": "forward_fill_completed",
        "purpose": policy.purpose,
        "original_snapshot_id": manifest.snapshot_id,
        "root_original_snapshot_id": policy.root_original_snapshot_id,
        "repaired_snapshot_id": revised.snapshot_id,
        "dataset": str(dataset.resolve()),
        "filled_cells": dict(counts),
        "added_rows": added,
        "unfilled_leading_cells": dict(leading),
        "remaining_original_gap_items": None,
        "original_data_unchanged": True,
        "holdout_evaluated": False,
        "existing_nonmissing_unchanged": True,
        "membership_modified": False,
        "patches_sha256": policy.patches_sha256,
        "changed_files": changed_files,
        "parent_provenance_sha256": file_hash(parent_provenance) if parent else None,
    }
    (dataset / ".repair-provenance.json").write_bytes(canonical(summary))
    (output / "summary.json").write_bytes(canonical(summary))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-root", "request", "dataset", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--tail-sessions", type=int, default=21)
    parser.add_argument("--parent-manifest", type=Path)
    parser.add_argument("--source-kind", choices=("market", "synthetic"), default="market")
    args = parser.parse_args()
    result = build_forward_filled_dataset(
        args.data_root,
        ResearchRequest.model_validate_json(args.request.read_bytes()),
        args.dataset,
        args.output,
        tail_sessions=args.tail_sessions,
        source_kind=args.source_kind,
        parent_manifest=args.parent_manifest,
    )
    print(json.dumps({k: v for k, v in result.items() if k != "changed_files"}, indent=2))
