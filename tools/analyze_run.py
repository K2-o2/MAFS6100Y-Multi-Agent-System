"""Summarize one live research run for supervision.

Usage: python -m tools.analyze_run runs/live-deepseek-02

Reads only local run artifacts. It prints call-level accounting, the issue ledger, revision
changes and a cost estimate; it does not call a model.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Off-peak USD per 1M tokens from the DeepSeek pricing page on 2026-11-07.
PRICES = {
    "deepseek-flash": (0.15, 0.60),
    "deepseek-v4-pro": (0.66, 1.98),
}


def load_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def money(model: str | None, inp: int, out: int) -> float:
    if model not in PRICES:
        return 0.0
    price_in, price_out = PRICES[model]
    return inp / 1_000_000 * price_in + out / 1_000_000 * price_out


def main(run_dir: Path) -> int:
    events = load_jsonl(run_dir / "events.jsonl")
    finished = [e for e in events if e["event"] == "call_finished"]
    started = [e for e in events if e["event"] == "call_started"]
    print(f"# Run {run_dir.name}")
    if not finished:
        print("no completed calls")
        return 1

    print("\n## Calls")
    print("| role | operation | calls | tokens | seconds | model |")
    print("| --- | --- | --- | --- | --- | --- |")
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for call in finished:
        grouped[(call["role"], call["operation"])].append(call)
    for (role, operation), calls in sorted(grouped.items()):
        tokens = sum(call["charged_tokens"] for call in calls)
        seconds = sum(call["elapsed_seconds"] for call in calls)
        models = ",".join(sorted({call.get("model") or "?" for call in calls}))
        print(f"| {role} | {operation} | {len(calls)} | {tokens} | {seconds:.1f} | {models} |")
    retries = [e for e in started if e.get("attempt", 1) > 1]
    failures = [e for e in finished if e["status"] == "failed"]
    print(
        f"\nstarted={len(started)} finished={len(finished)} "
        f"retries={len(retries)} failures={len(failures)}"
    )

    by_model: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for call in finished:
        model = call.get("model") or "unknown"
        by_model[model][0] += call.get("charged_tokens", 0)
        by_model[model][1] += 1
    total = 0.0
    print("\n## Cost estimate (off-peak; peak is double)")
    print("| model | calls | tokens | USD |")
    print("| --- | --- | --- | --- |")
    for model, (tokens, calls) in sorted(by_model.items()):
        # The audit stores total charged tokens; split is unknown here, so use a 75/25 blend.
        usd = money(model, int(tokens * 0.75), int(tokens * 0.25))
        total += usd
        print(f"| {model} | {calls} | {tokens} | ${usd:.3f} |")
    print(f"\nestimated total: **${total:.3f}** (blend assumption; verify against the account)")

    result_path = run_dir / "result.json"
    if not result_path.is_file():
        failure = run_dir / "failure.json"
        if failure.is_file():
            print("\n## Failure")
            print(json.loads(failure.read_text(encoding="utf-8")))
        return 1
    result = json.loads(result_path.read_text(encoding="utf-8"))
    print("\n## Outcome")
    print(
        f"status={result['status']} stop_reason={result['stop_reason']} "
        f"plans={len(result['plans'])} unresolved={result['unresolved_hypothesis_ids']}"
    )

    print("\n## Debate ledger")
    for ledger in result["ledgers"]:
        print(f"\n### {ledger['hypothesis_id']}")
        print("| issue | sev | status | repeats | stance | ruling |")
        print("| --- | --- | --- | --- | --- | --- |")
        for row in ledger["issues"]:
            defense = row.get("defense") or {}
            ruling = row.get("ruling") or {}
            print(
                f"| `{row['issue']['issue_id']}` | {row['issue']['severity']} | {row['status']} | "
                f"{row['repeats']} | {defense.get('stance', '-')} | {ruling.get('ruling', '-')} |"
            )
        statuses = Counter(row["status"] for row in ledger["issues"])
        print(f"counts: {dict(statuses)}")

    print("\n## Rounds")
    print("| round | hypothesis | revision | verdict | action | new issues |")
    print("| --- | --- | --- | --- | --- | --- |")
    for review in result["reviews"]:
        print(
            f"| {review['round_number']} | {review['hypothesis']['hypothesis_id']} | "
            f"{review['hypothesis']['revision']} | {review['challenge']['verdict']} | "
            f"{review['decision']['action']} | {len(review['new_issue_ids'])} |"
        )

    print("\n## Revisions")
    by_hypothesis: dict[str, list[dict]] = defaultdict(list)
    for review in result["reviews"]:
        by_hypothesis[review["hypothesis"]["hypothesis_id"]].append(review["hypothesis"])
    for hypothesis_id, versions in by_hypothesis.items():
        versions.sort(key=lambda item: item["revision"])
        print(f"\n### {hypothesis_id}")
        for version in versions:
            print(
                f"- r{version['revision']}: `{version['conceptual_expression']}` | "
                f"lookback={version['lookback_days']} holding={version['holding_period_days']}"
            )
            print(f"  mechanism: {version['mechanism'][:300]}")
        if len(versions) > 1:
            changed = versions[0]["conceptual_expression"] != versions[-1]["conceptual_expression"]
            print(f"- expression changed across revisions: {changed}")

    print("\n## Plans")
    for plan in result["plans"]:
        covered = {issue for test in plan["tests"] for issue in test["addresses_issue_ids"]}
        print(
            f"- {plan['plan_id']}: `{plan['factor']['conceptual_expression']}` "
            f"(direction={plan['factor']['direction']}, holding={plan['holding_period_days']}, "
            f"costs={plan['costs_bps']}, tests={len(plan['tests'])}, "
            f"covered issues={sorted(covered)})"
        )
    return 0


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "runs/live-deepseek-01")
    raise SystemExit(main(target))
