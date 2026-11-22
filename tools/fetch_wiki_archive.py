"""Fetch a public frozen Quandl WIKI archive and extract only requested security/date windows."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import zipfile
from collections import defaultdict
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx

SOURCE = (
    "https://www.kaggle.com/api/v1/datasets/download/marketneutral/quandl-wiki-prices-us-equites"
)


def sha(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            result.update(chunk)
    return result.hexdigest()


def main(args):
    args.output.mkdir(parents=True, exist_ok=False)
    archive = args.archive
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        partial = archive.with_suffix(".part")
        total, reported = 0, 0
        with httpx.stream("GET", SOURCE, follow_redirects=True, timeout=60) as response:
            response.raise_for_status()
            with partial.open("xb") as stream:
                for chunk in response.iter_bytes(1024 * 1024):
                    total += len(chunk)
                    if total > 800_000_000:
                        raise ValueError("unexpected archive size; stopping download")
                    stream.write(chunk)
                    if total - reported >= 32 * 1024 * 1024:
                        print(
                            f"Downloading public WIKI archive: {total / 1024**2:.0f} MiB",
                            flush=True,
                        )
                        reported = total
        if not zipfile.is_zipfile(partial):
            raise ValueError("source did not return a ZIP archive")
        partial.replace(archive)
    archive_sha = sha(archive)
    with args.mapping.open(encoding="utf-8-sig", newline="") as stream:
        mapping = {r["PERMNO"]: r["Ticker"].strip() for r in csv.DictReader(stream)}
    with args.gaps.open(encoding="utf-8-sig", newline="") as stream:
        grouped = defaultdict(list)
        for row in csv.DictReader(stream):
            grouped[row["asset"]].append(date.fromisoformat(row["date"]))
    wanted = defaultdict(list)
    for asset, days in grouped.items():
        if asset in mapping:
            wanted[mapping[asset]].append(
                (
                    asset,
                    min(days) - timedelta(days=120),
                    min(max(days) + timedelta(days=120), args.cutoff),
                )
            )
    counts, writers, metadata = defaultdict(int), {}, []
    with zipfile.ZipFile(archive) as zipped, ExitStack() as stack:
        names = [n for n in zipped.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError("expected one documented WIKI CSV member")
        reader = csv.DictReader(
            io.TextIOWrapper(zipped.open(names[0]), encoding="utf-8-sig", newline="")
        )
        if not {"ticker", "date", "open", "high", "low", "close", "adj_close", "volume"} <= set(
            reader.fieldnames or []
        ):
            raise ValueError("unexpected WIKI schema")
        for number, row in enumerate(reader, 1):
            if row["ticker"] in wanted:
                day = date.fromisoformat(row["date"][:10])
                for asset, start, end in wanted[row["ticker"]]:
                    if start <= day <= end:
                        if asset not in writers:
                            stream = stack.enter_context(
                                (args.output / f"{asset}.csv").open(
                                    "x", encoding="utf-8", newline=""
                                )
                            )
                            writers[asset] = csv.DictWriter(stream, fieldnames=reader.fieldnames)
                            writers[asset].writeheader()
                        writers[asset].writerow(row)
                        counts[asset] += 1
            if number % 1_000_000 == 0:
                print(
                    f"Scanning WIKI: {number:,} rows; {sum(counts.values()):,} requested rows",
                    flush=True,
                )
    for asset in grouped:
        path = args.output / f"{asset}.csv"
        metadata.append(
            {
                "asset": asset,
                "symbol": mapping.get(asset),
                "mapped_ticker": mapping.get(asset),
                "status": "downloaded" if counts[asset] else "source_unavailable",
                "rows": counts[asset],
                "source_format": "quandl_wiki_csv",
                "provider": "Frozen Quandl WIKI archive via Kaggle",
                "cache_file": path.name,
                "sha256": sha(path) if path.exists() else None,
                "url": SOURCE,
                "archive_sha256": archive_sha,
                "archive_path": str(archive.resolve()),
                "mapping_source_sha256": sha(args.mapping),
                "research_as_of": args.cutoff.isoformat(),
                "retrieved_at": datetime.now(UTC).isoformat(),
                "mapping_verified_historical": False,
            }
        )
    (args.output / "fetch-summary.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "archive_sha256": archive_sha,
                "available_securities": len(writers),
                "requested_securities": len(grouped),
                "selected_rows": sum(counts.values()),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "mapping", "gaps", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--cutoff", type=date.fromisoformat, required=True)
    main(parser.parse_args())
