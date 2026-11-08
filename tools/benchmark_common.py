"""Summarise recurring issues in a completed seed-defect benchmark."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

THEMES = {
    "overlapping labels": r"overlap|serial|newest|hac|autocorrel",
    "costs / turnover": r"cost|turnover|spread|commission|borrow",
    "size / liquidity confound": r"size|liquid|microcap|bid-ask|bounce",
    "point-in-time membership": r"membership|survivor|delist",
    "price adjustment": r"adjust|corporate action|split|dividend",
    "multiple testing": r"multiple|trial|search|fifty",
    "horizon mismatch": r"horizon|holding period|5-day|five-day",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("benchmark", type=Path)
    args = parser.parse_args()
    data = json.loads(args.benchmark.read_text(encoding="utf-8"))
    rows = data["rows"]
    categories: Counter[str] = Counter()
    themes: Counter[str] = Counter()
    total = 0
    for row in rows:
        for issue in (row.get("report") or {}).get("issues", []):
            total += 1
            categories[issue["category"]] += 1
            text = f"{issue.get('concern', '')} {issue.get('required_test', '')}".lower()
            for theme, pattern in THEMES.items():
                if re.search(pattern, text):
                    themes[theme] += 1
    print(f"seeds {len(rows)}  issues {total}")
    print("\n| category | count |")
    print("| --- | --- |")
    for name, count in categories.most_common():
        print(f"| {name} | {count} |")
    print("\n| theme | issues |")
    print("| --- | --- |")
    for name, count in themes.most_common():
        print(f"| {name} | {count} |")


if __name__ == "__main__":
    main()
