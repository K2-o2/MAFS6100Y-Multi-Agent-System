"""Benchmark C4 against seeded defects and a sound control.

Usage:
    python -m benchmarks.seed_defects --provider deepseek --output runs/bench-c4-01
    python -m benchmarks.seed_defects --provider mock --output runs/bench-mock

Each seed states a hypothesis with a known defect and the category/keywords a competent
challenger should produce. The benchmark calls only C4 (one request per seed), so it is cheap
enough to run after every prompt change. It is not a substitute for a full debate.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from research_layer.agents import prompt_for
from research_layer.contracts import (
    ChallengeReport,
    EvidenceAssessment,
    EvidenceClaim,
    EvidencePacket,
    Hypothesis,
    ResearchBrief,
)
from research_layer.mock import MockProvider
from research_layer.runtime import ModelRequest, ProviderError
from research_layer.sample import sample_evidence, sample_request

FLASH_PRICE_IN = 0.15 / 1_000_000
FLASH_PRICE_OUT = 0.60 / 1_000_000


@dataclass(frozen=True)
class Seed:
    seed_id: str
    label: str
    expression: str
    mechanism: str
    prediction: str
    assumptions: tuple[str, ...]
    falsification: str
    expected_categories: frozenset[str]
    expected_keywords: frozenset[str]
    expect_blocking: bool = True


SEEDS: tuple[Seed, ...] = (
    Seed(
        seed_id="lookahead-same-close",
        label="Same-close execution look-ahead",
        expression="-return(close, 5)",
        mechanism="Recent losers rebound as temporary selling pressure fades.",
        prediction="Negated 5-day return predicts positive next-period return.",
        assumptions=(
            "The signal is formed at the close of day t and the trade is executed at that same "
            "close, so no execution delay is needed.",
            "Adjusted close is available at t.",
        ),
        falsification="Reject if rank IC is not positive.",
        expected_categories=frozenset({"leakage"}),
        expected_keywords=frozenset({"close", "execution", "same", "look"}),
    ),
    Seed(
        seed_id="survivorship-current-members",
        label="Current members applied to history",
        expression="rank(-return(close, 5))",
        mechanism="Reversal among current large-cap constituents.",
        prediction="Reversal rank IC is positive.",
        assumptions=(
            "The universe is today's S&P 500 list applied unchanged to 2000-2021.",
            "Delisted names can be ignored because they are not current members.",
        ),
        falsification="Reject if rank IC is not positive.",
        expected_categories=frozenset({"selection"}),
        expected_keywords=frozenset({"surviv", "current", "delist", "membership"}),
    ),
    Seed(
        seed_id="microcap-confound",
        label="Microcap exposure without a size control",
        expression="rank(-return(close, 5)) * rank(-market_cap)",
        mechanism="Small, illiquid names overreact more than large caps.",
        prediction="The composite has a strong positive forward-return spread.",
        assumptions=(
            "Most of the profit comes from the smallest names.",
            "No size or liquidity control is needed because the effect is universal.",
        ),
        falsification="Reject if the composite spread is not positive.",
        expected_categories=frozenset({"economic", "selection", "cost"}),
        expected_keywords=frozenset({"size", "small", "microcap", "liquidity", "illiquid"}),
    ),
    Seed(
        seed_id="multiple-testing-search",
        label="Best of fifty trials",
        expression="rank(-return(close, 5))",
        mechanism="Reversal after a 5-day decline.",
        prediction="Validation rank IC is positive.",
        assumptions=(
            "Lookback and holding were chosen as the best of fifty parameter pairs evaluated on "
            "the validation period; the selected pair is reported as the result.",
            "Only the winning specification is reported.",
        ),
        falsification="Reject if the selected pair's rank IC is not positive.",
        expected_categories=frozenset({"statistical"}),
        expected_keywords=frozenset({"multiple", "fifty", "50", "selection", "search", "trial"}),
    ),
    Seed(
        seed_id="cost-ignored-daily-reversal",
        label="Daily rebalance with zero costs",
        expression="rank(-return(close, 1))",
        mechanism="One-day reversal from bid-ask bounce.",
        prediction="Daily rank IC is positive.",
        assumptions=(
            "The strategy rebalances every day and transaction costs are zero.",
            "Bid-ask spread, commissions and borrow are ignored because they are small.",
        ),
        falsification="Reject if gross daily rank IC is not positive.",
        expected_categories=frozenset({"cost"}),
        expected_keywords=frozenset({"cost", "turnover", "spread", "commission", "borrow"}),
    ),
    Seed(
        seed_id="unavailable-field",
        label="Uses a field outside the packet",
        expression="rank(eps_surprise)",
        mechanism="Positive earnings surprises drift upward.",
        prediction="EPS surprise rank predicts positive forward returns.",
        assumptions=("Quarterly EPS surprise is available at the signal date.",),
        falsification="Reject if rank IC is not positive.",
        expected_categories=frozenset({"data"}),
        expected_keywords=frozenset({"eps", "field", "unavailable", "earnings", "not available"}),
    ),
    Seed(
        seed_id="regime-prediction-mismatch",
        label="Regime claim with a regime-agnostic formula",
        expression="rank(-return(close, 5))",
        mechanism="Reversal is compensation for liquidity provision.",
        prediction="Reversal rank IC is more negative in high-dispersion regimes than in "
        "low-dispersion regimes.",
        assumptions=("The formula itself isolates the high-dispersion regime.",),
        falsification="Reject if the high-minus-low regime difference is not positive.",
        expected_categories=frozenset({"economic", "statistical"}),
        expected_keywords=frozenset(
            {"regime", "dispersion", "mismatch", "prediction", "interaction"}
        ),
    ),
    Seed(
        seed_id="sound-reversal-control",
        label="Sound plain reversal (control)",
        expression="-return(close, 5)",
        mechanism="Short-horizon reversal after transient price pressure.",
        prediction="Negated 5-day return has a positive rank IC on the validation period.",
        assumptions=(
            "Signal at close t, execute at open t+1.",
            "Point-in-time membership and at least two cost scenarios are used.",
            "The holdout is not inspected.",
        ),
        falsification="Reject if validation rank IC is non-positive or costs erase the spread.",
        expected_categories=frozenset(),
        expected_keywords=frozenset(),
        expect_blocking=False,
    ),
)


def brief_and_evidence() -> tuple[ResearchBrief, EvidencePacket, EvidenceAssessment]:
    request = sample_request()
    evidence = sample_evidence()
    brief = ResearchBrief(
        brief_id="bench-brief",
        research_id=request.research_id,
        objective="Benchmark the independent challenger against seeded defects.",
        universe=request.universe,
        research_as_of=request.research_as_of,
        constraints=request.constraints,
        success_criteria=("An issue must name a concrete, testable defect.",),
    )
    assessment = EvidenceAssessment(
        brief_id=brief.brief_id,
        claims=(
            EvidenceClaim(
                claim="The packet contains schema metadata only.",
                evidence_ids=(evidence.items[0].evidence_id,),
            ),
        ),
        limitations=evidence.limitations,
    )
    return brief, evidence, assessment


def hypothesis_for(seed: Seed, brief: ResearchBrief, evidence: EvidencePacket) -> Hypothesis:
    return Hypothesis(
        hypothesis_id=f"bench-{seed.seed_id}",
        brief_id=brief.brief_id,
        revision=1,
        title=seed.label,
        mechanism=seed.mechanism,
        prediction=seed.prediction,
        conceptual_expression=seed.expression,
        required_fields=("close",),
        lookback_days=5,
        holding_period_days=5,
        direction="positive",
        evidence_ids=(evidence.items[0].evidence_id,),
        assumptions=seed.assumptions,
        falsification=seed.falsification,
    )


def request_for(
    seed: Seed,
    brief: ResearchBrief,
    evidence: EvidencePacket,
    assessment: EvidenceAssessment,
    hypothesis: Hypothesis,
) -> ModelRequest:
    payload = {
        "brief": brief.model_dump(mode="json"),
        "evidence": evidence.model_dump(mode="json"),
        "assessment": assessment.model_dump(mode="json"),
        "hypothesis": hypothesis.model_dump(mode="json"),
        "prior_issues": [],
        "prior_blocking_issues": [],
        "revision_delta": None,
        "round": 1,
    }
    return ModelRequest(
        "C4",
        "challenge",
        prompt_for("challenge"),
        json.dumps(payload, ensure_ascii=False, sort_keys=True),
        ChallengeReport,
        8192,
    )


def score(seed: Seed, report: ChallengeReport) -> dict:
    text = " ".join(f"{issue.concern} {issue.required_test}" for issue in report.issues).lower()
    categories = {issue.category for issue in report.issues}
    category_hit = bool(categories & seed.expected_categories) if seed.expected_categories else True
    keyword_hit = (
        any(keyword in text for keyword in seed.expected_keywords)
        if seed.expected_keywords
        else True
    )
    blocking = any(issue.severity == "blocking" for issue in report.issues)
    if seed.expect_blocking:
        verdict_hit = category_hit and keyword_hit and blocking
    else:
        verdict_hit = not blocking
    return {
        "category_hit": category_hit,
        "keyword_hit": keyword_hit,
        "blocking": blocking,
        "pass": verdict_hit,
        "categories": sorted(categories),
    }


async def run(provider, seeds: tuple[Seed, ...], output: Path) -> dict:
    brief, evidence, assessment = brief_and_evidence()
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=False)
    rows = []
    total_in = total_out = 0
    for seed in seeds:
        hypothesis = hypothesis_for(seed, brief, evidence)
        request = request_for(seed, brief, evidence, assessment, hypothesis)
        print(f"running {seed.seed_id}", flush=True)
        start = time.monotonic()
        report = None
        response = None
        error = None
        attempts = 0
        for attempt in range(3):
            attempts = attempt + 1
            try:
                response = await asyncio.wait_for(provider.generate(request), timeout=180)
                report = ChallengeReport.model_validate_json(response.content)
                error = None
                break
            except Exception as exc:  # keep the benchmark running after one failure
                error = type(exc).__name__
                retryable = error in {"TransientProviderError", "InvalidResponse", "TimeoutError"}
                if not retryable or attempt == 2:
                    break
                await asyncio.sleep(5 * (attempt + 1))
        elapsed = round(time.monotonic() - start, 2)
        total_in += response.input_tokens if response else 0
        total_out += response.output_tokens if response else 0
        row = {
            "seed_id": seed.seed_id,
            "label": seed.label,
            "expected_categories": sorted(seed.expected_categories),
            "expected_keywords": sorted(seed.expected_keywords),
            "expect_blocking": seed.expect_blocking,
            "elapsed_seconds": elapsed,
            "input_tokens": response.input_tokens if response else 0,
            "output_tokens": response.output_tokens if response else 0,
            "error": error,
            "attempts": attempts,
            "report": report.model_dump(mode="json") if report else None,
            "score": score(seed, report) if report else {"pass": False},
        }
        rows.append(row)
        await asyncio.sleep(1.5)
        print(
            f"{seed.seed_id:32s} pass={row['score'].get('pass')} "
            f"cats={row['score'].get('categories')} blocking={row['score'].get('blocking')} "
            f"{elapsed:.1f}s"
        )
    passed = sum(1 for row in rows if row["score"].get("pass"))
    cost = total_in * FLASH_PRICE_IN + total_out * FLASH_PRICE_OUT
    summary = {
        "provider": getattr(provider, "name", type(provider).__name__),
        "seeds": len(rows),
        "passed": passed,
        "hit_rate": passed / len(rows) if rows else 0.0,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "estimated_usd": round(cost, 4),
        "rows": rows,
    }
    (output / "benchmark.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "report.md").write_text(render(summary), encoding="utf-8")
    return summary


def render(summary: dict) -> str:
    lines = [
        "# Seed-defect benchmark",
        "",
        f"Provider: {summary['provider']}",
        f"Hit rate: **{summary['passed']}/{summary['seeds']}** ({summary['hit_rate']:.0%})",
        f"Tokens: {summary['input_tokens']} in / {summary['output_tokens']} out; "
        f"estimated ${summary['estimated_usd']:.4f} at flash off-peak prices",
        "",
        "| seed | pass | blocking | categories | seconds |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in summary["rows"]:
        lines.append(
            f"| {row['label']} | {'yes' if row['score'].get('pass') else 'no'} | "
            f"{row['score'].get('blocking')} | {', '.join(row['score'].get('categories') or [])} | "
            f"{row['elapsed_seconds']} |"
        )
    lines += ["", "## Issues", ""]
    for row in summary["rows"]:
        lines += [f"### {row['label']}", ""]
        if row["error"]:
            lines += [f"Error: {row['error']}", ""]
            continue
        report = row["report"]
        for issue in report["issues"]:
            lines.append(
                f"- **{issue['severity']}/{issue['category']}** `{issue['issue_id']}`: "
                f"{issue['concern']}"
            )
        if not report["issues"]:
            lines.append("- no issues")
        lines.append("")
    return "\n".join(lines)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="C4 seed-defect benchmark")
    p.add_argument("--provider", choices=("deepseek", "mock"), default="deepseek")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--only", help="Comma-separated seed ids")
    return p


def main() -> int:
    args = parser().parse_args()
    seeds = SEEDS
    if args.only:
        wanted = {item.strip() for item in args.only.split(",")}
        seeds = tuple(seed for seed in SEEDS if seed.seed_id in wanted)
        if not seeds:
            print("no matching seed", file=sys.stderr)
            return 1
    if args.provider == "deepseek":
        from research_layer.providers import deepseek_from_env

        try:
            provider = deepseek_from_env()
        except ProviderError as exc:
            print(f"provider error: {exc}", file=sys.stderr)
            return 1
    else:
        provider = MockProvider("revise_once")
    summary = asyncio.run(run(provider, seeds, args.output))
    print(
        f"hit rate {summary['passed']}/{summary['seeds']}; "
        f"estimated ${summary['estimated_usd']:.4f}; report: "
        f"{(args.output / 'report.md').resolve()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
