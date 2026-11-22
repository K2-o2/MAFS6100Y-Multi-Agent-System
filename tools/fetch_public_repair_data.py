"""Fetch bounded, cached Yahoo chart evidence without keys; do not alter source prices."""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import re
import time
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode

import httpx


async def fetch(args):
    args.output.mkdir(parents=True, exist_ok=True)
    with args.requests.open(encoding="utf-8-sig", newline="") as stream:
        requests = list(csv.DictReader(stream))
    mapping = defaultdict(set)
    with args.mapping.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            mapping[row["PERMNO"]].add(row["Ticker"].strip())
    semaphore, pacing = asyncio.Semaphore(3), asyncio.Lock()
    next_request = 0.0
    summary = []
    rate_limited = False
    async with httpx.AsyncClient(
        timeout=30, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}
    ) as client:

        async def one(row):
            nonlocal next_request, rate_limited
            asset = row["asset"]
            if not re.fullmatch(r"s[0-9]+", asset):
                raise ValueError("unsafe asset identifier")
            tickers = mapping[asset]
            meta = {
                "asset": asset,
                "mapping_source_sha256": hashlib.sha256(args.mapping.read_bytes()).hexdigest(),
                "mapping_verified_historical": False,
            }
            if len(tickers) != 1:
                return {**meta, "status": "ambiguous_or_missing_mapping"}
            ticker = next(iter(tickers))
            symbol = ticker.replace(".", "-")
            if not re.fullmatch(r"[A-Za-z0-9^=\-]{1,24}", symbol):
                return {**meta, "status": "unsupported_ticker", "mapped_ticker": ticker}
            start = date.fromisoformat(row["from_date"]) - timedelta(days=120)
            end = min(date.fromisoformat(row["through_date"]) + timedelta(days=120), args.cutoff)

            def epoch(day):
                return int(datetime.combine(day, datetime.min.time(), UTC).timestamp())

            query = urlencode(
                {
                    "period1": epoch(start),
                    "period2": epoch(end + timedelta(days=1)),
                    "interval": "1d",
                    "events": "div,splits",
                    "includeAdjustedClose": "true",
                }
            )
            url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol) + "?" + query
            raw_path, meta_path = args.output / f"{asset}.json", args.output / f"{asset}.meta.json"
            if raw_path.is_file() and meta_path.is_file():
                cached = json.loads(meta_path.read_bytes())
                if (
                    cached.get("url") == url
                    and cached.get("sha256") == hashlib.sha256(raw_path.read_bytes()).hexdigest()
                ):
                    return cached
                raise ValueError("cached source identity differs; use a new directory")
            meta.update(
                mapped_ticker=ticker,
                symbol=symbol,
                url=url,
                from_date=start.isoformat(),
                through_date=end.isoformat(),
                research_as_of=args.cutoff.isoformat(),
            )
            async with semaphore:
                async with pacing:
                    await asyncio.sleep(max(0, next_request - time.monotonic()))
                    next_request = time.monotonic() + 0.65
                if rate_limited:
                    return {**meta, "status": "skipped_after_rate_limit"}
                try:
                    response = await client.get(url)
                    raw_path.write_bytes(response.content)
                    meta.update(
                        http_status=response.status_code,
                        bytes=len(response.content),
                        sha256=hashlib.sha256(response.content).hexdigest(),
                        retrieved_at=datetime.now(UTC).isoformat(),
                    )
                    if response.status_code == 429:
                        rate_limited = True
                    try:
                        chart = response.json()["chart"]
                        result = (chart.get("result") or [None])[0]
                        meta.update(
                            status="downloaded"
                            if response.status_code == 200 and result
                            else "source_unavailable",
                            rows=len(result.get("timestamp", [])) if result else 0,
                            source_error=chart.get("error"),
                        )
                    except (ValueError, KeyError, TypeError):
                        meta["status"] = "invalid_source_response"
                except httpx.HTTPError as exc:
                    meta.update(status="network_failed", error_type=type(exc).__name__)
                meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
                return meta

        for future in asyncio.as_completed([one(row) for row in requests]):
            summary.append(await future)
            if len(summary) % 10 == 0 or len(summary) == len(requests):
                print(
                    f"Fetched {len(summary)}/{len(requests)} securities; "
                    f"available: {sum(r['status'] == 'downloaded' for r in summary)}",
                    flush=True,
                )
    (args.output / "fetch-summary.json").write_text(
        json.dumps(sorted(summary, key=lambda r: r["asset"]), indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=Path, required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cutoff", type=date.fromisoformat, required=True)
    asyncio.run(fetch(parser.parse_args()))
