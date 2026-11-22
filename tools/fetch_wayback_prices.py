"""Recover public Yahoo CSV snapshots via the Internet Archive availability API."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import time
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx


def main(args):
    args.output.mkdir(parents=True, exist_ok=False)
    with args.mapping.open(encoding="utf-8-sig", newline="") as stream:
        mapping = {r["PERMNO"]: r["Ticker"].strip() for r in csv.DictReader(stream)}
    with args.gaps.open(encoding="utf-8-sig", newline="") as stream:
        groups = defaultdict(list)
        for row in csv.DictReader(stream):
            if row["problem"] == "missing_open":
                groups[row["asset"]].append(row)
    mapping_sha = hashlib.sha256(args.mapping.read_bytes()).hexdigest()
    summary = []
    with httpx.Client(timeout=20, follow_redirects=True) as client:
        for number, (asset, gaps) in enumerate(sorted(groups.items()), 1):
            ticker = mapping[asset]
            symbols = [ticker] + (["SUNW"] if ticker == "JAVA" else [])
            timestamp = (
                max(date.fromisoformat(r["date"]) for r in gaps) + timedelta(days=30)
            ).strftime("%Y%m%d")
            best = None
            best_score = -1
            attempts = []
            for symbol in symbols:
                for domain in (
                    "real-chart.finance.yahoo.com",
                    "ichart.finance.yahoo.com",
                    "chart.finance.yahoo.com",
                ):
                    original = f"{domain}/table.csv?s={symbol}"
                    attempt = {"query_url": original, "timestamp": timestamp}
                    try:
                        time.sleep(0.5)
                        response = client.get(
                            "https://archive.org/wayback/available",
                            params={"url": original, "timestamp": timestamp},
                        )
                        attempt["availability_http_status"] = response.status_code
                        if response.status_code != 200:
                            attempts.append(attempt)
                            continue
                        available = response.json().get("archived_snapshots", {}).get("closest")
                        attempt["snapshot"] = available
                        if not available or not available.get("available"):
                            attempts.append(attempt)
                            continue
                        parts = urlsplit(available["url"])
                        if parts.hostname != "web.archive.org":
                            raise ValueError("unexpected archive host")
                        path = parts.path.replace(
                            "/web/" + available["timestamp"] + "/",
                            "/web/" + available["timestamp"] + "id_/",
                        )
                        url = urlunsplit(("https", parts.netloc, path, parts.query, ""))
                        time.sleep(0.5)
                        response = client.get(url)
                        attempt.update(
                            snapshot_http_status=response.status_code, bytes=len(response.content)
                        )
                        if response.status_code != 200 or len(response.content) > 5_000_000:
                            attempts.append(attempt)
                            continue
                        reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))
                        if not {
                            "Date",
                            "Open",
                            "High",
                            "Low",
                            "Close",
                            "Adj Close",
                            "Volume",
                        } <= set(reader.fieldnames or []):
                            attempt["reason"] = "not_a_price_csv"
                            attempts.append(attempt)
                            continue
                        rows = list(reader)
                        dates = {
                            row["Date"]
                            for row in rows
                            if row.get("Open") and row["Open"] not in {"null", "-"}
                        }
                        score = sum(r["date"] in dates for r in gaps)
                        attempt["target_dates_covered"] = score
                        if score > best_score:
                            path = args.output / f"{asset}.csv"
                            path.write_bytes(response.content)
                            best = {
                                "asset": asset,
                                "mapped_ticker": ticker,
                                "symbol": symbol,
                                "cache_file": path.name,
                                "status": "downloaded",
                                "rows": len(rows),
                                "url": url,
                                "provider": "Internet Archive / original Yahoo Finance CSV",
                                "source_format": "yahoo_archived_csv",
                                "sha256": hashlib.sha256(response.content).hexdigest(),
                                "mapping_source_sha256": mapping_sha,
                                "research_as_of": args.cutoff.isoformat(),
                                "snapshot_timestamp": available["timestamp"],
                                "retrieved_at": datetime.now(UTC).isoformat(),
                                "mapping_verified_historical": False,
                            }
                            best_score = score
                        attempts.append(attempt)
                        if score == len(gaps):
                            break
                    except (httpx.HTTPError, ValueError, KeyError, UnicodeDecodeError) as exc:
                        attempt["error_type"] = type(exc).__name__
                        attempts.append(attempt)
                if best_score == len(gaps):
                    break
            (args.output / f"{asset}.attempts.json").write_text(
                json.dumps(attempts, indent=2), encoding="utf-8"
            )
            summary.append(
                best or {"asset": asset, "status": "source_unavailable", "mapped_ticker": ticker}
            )
            (args.output / "fetch-summary.json").write_text(
                json.dumps(summary, indent=2), encoding="utf-8"
            )
            print(
                f"Archive {number}/{len(groups)}: {ticker}, "
                f"covered {max(0, best_score)}/{len(gaps)} targets",
                flush=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("mapping", "gaps", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--cutoff", type=date.fromisoformat, required=True)
    main(parser.parse_args())
