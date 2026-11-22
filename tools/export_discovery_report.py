"""Export the same saved evidence used by the factor leaderboard, without evaluating prices."""

# Long literals below preserve generated Markdown paragraphs and table rows.
# ruff: noqa: E501

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path

from research_layer.discovery.web import overview


def number(value, digits=6):
    return "—" if value is None else f"{value:.{digits}f}"


def percent(value):
    return "—" if value is None else f"{value * 100:.4f}%"


def wins(comparison):
    if not comparison or not comparison["comparable"]:
        return "—"
    return f"{comparison['beats']}/{comparison['baseline_count']} ({comparison['ties']} ties)"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("study", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    root = args.study
    state = json.loads(root.joinpath("study.json").read_bytes())
    if state["status"] != "development_complete":
        raise ValueError("freeze the whole development candidate list before exporting")
    evidence = overview(Path.cwd())["leaderboard"]
    rows = [r for r in evidence["rows"] if r["study_id"] == root.name]
    selected = [r for r in rows if r["development_status"] == "development_selected"]
    audit_path = Path("artifacts/discovery/logs", root.name + "-audit.json")
    audit = json.loads(audit_path.read_bytes()) if audit_path.exists() else None
    provenance = json.loads(
        Path("artifacts/discovery/logs", root.name + "-resume.json").read_bytes()
    )
    with sqlite3.connect(
        root.joinpath("memory/discovery.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
    ) as db:
        versions = {}
        for (body,) in db.execute("SELECT payload FROM records ORDER BY rowid"):
            row = json.loads(body)
            if row.get("phase") == "development" and row.get("status"):
                versions[row["candidate_id"]] = row
    policy = json.loads(root.joinpath("policy.json").read_bytes())
    if (
        policy["version"] != "alpha101-discovery-v2"
        or policy["min_percentile"] != 50
        or policy["similarity_limit"] != 0.7
        or policy["min_rank_ic"] is not None
        or policy["require_positive_net_return"]
        or json.loads(root.joinpath("benchmark.json").read_bytes())["K"] != 36
    ):
        raise ValueError("this report template requires the frozen relative-v2 protocol")
    exported = {
        "study_id": root.name,
        "study_context": json.loads(root.joinpath("study-context.json").read_bytes()),
        "ranking_phase": "validation",
        "comparison_metric": "mean_rank_ic",
        "policy": policy,
        "selected_ids": [r["candidate_id"] for r in selected],
        "historical_review_marks": {r["candidate_id"]: r["test_mark"] for r in selected},
        "measured_versions": len(rows),
        "version_status_counts": dict(Counter(r["status"] for r in versions.values())),
        "model_audit": audit,
        "factors": rows,
    }
    destination = root / "factor-leaderboard.json"
    with destination.open("x", encoding="utf-8") as stream:
        json.dump(exported, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    lines = [
        "# Relative-quality factor discovery results",
        "",
        f"Study: `{root.name}`. Complete candidate list was frozen before opening the historical review.",
        "",
        f"{policy['batches']} batches × {policy['candidates_per_batch']} initial candidates; at most {policy['max_revisions']} revisions per initial candidate. "
        f"{len(versions)} proposal versions, {len(rows)} measured primary/control pairs and {len(selected)} development-selected factors.",
        "",
        f"Provider/model: HKUST `{provenance['model']}`. "
        + (
            f"{audit['actual_api_attempts_finished']} actual API attempts, {audit['actual_api_succeeded']} calls passed structured-output validation; "
            f"{audit['replayed_response_records_across_attempts']} replay records are excluded from new API usage."
            if audit
            else "See per-call audit records for measured model usage."
        ),
        "",
        "Admission: validation benchmark percentile ≥ 50 and maximum training similarity < 0.70, plus executable design, common coverage and C1/batch selection. "
        "There is no absolute RankIC floor or positive-net-return requirement. Net return still includes 1 bps one-way actual-notional cost.",
        "",
        "Strict wins compare mean RankIC with the 36 comparable Alpha101 implementations under the same data and execution protocol. "
        "The other 65 formulas are not in the denominator. Percentile = 100 × (strict wins + 0.5 × ties) / 36. "
        "All tables are ordered by validation RankIC; historical-review performance does not change admission or ranking.",
        "",
        f"Training: {policy['train']['start']} to {policy['train']['end']}; validation: {policy['validation']['start']} to {policy['validation']['end']}; "
        f"historical review: {policy['test']['start']} to {policy['test']['end']}. The 2023+ window was previously inspected and is not a new independent holdout.",
        "",
        "Portfolio: top/bottom stock deciles, 10% NAV long and 10% NAV short, five-day rebalancing, train-frozen direction and next-open execution.",
        "",
        "Similarity is the training-period mean daily absolute cross-sectional Spearman correlation. Its displayed maximum is over the reference set at the version's evaluation. Batch selection separately checks within-batch redundancy.",
        "",
        "## Development-selected factors",
        "",
        "| Factor | Theme | Validation RankIC | Alpha101 beaten | Percentile | Net return | Sharpe | Max drawdown | Maximum training similarity |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in selected:
        metrics = row["metrics"]["validation"]
        comp = row["comparison"]["validation"]
        lines.append(
            f"| {row['candidate_id']} | {row['theme'].replace('|', '/')} | {number(metrics['rank_ic'])} | {wins(comp)} | "
            f"{number(comp['percentile'], 2)} | {percent(metrics['net_return'])} | {number(metrics['sharpe'], 3)} | "
            f"{percent(metrics['max_drawdown'])} | {number(row['maximum_training_similarity'], 4)} |"
        )
    if not selected:
        lines.extend(
            [
                "",
                "No factor was retained. All failed and measured versions remain in the JSON evidence and development index.",
            ]
        )
    if any(row["metrics"]["test"] for row in selected):
        marks = dict(Counter(row["test_mark"] for row in selected))
        lines.extend(
            [
                "",
                "## Historical review of all frozen candidates",
                "",
                f"Review marks: {json.dumps(marks, sort_keys=True)}. Development identities are preserved.",
                "",
                "| Factor | RankIC | Alpha101 beaten | Percentile | Net return | Sharpe | Max drawdown | Review mark |",
                "| --- | ---: | --- | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for row in selected:
            metrics = row["metrics"]["test"] or {}
            comp = row["comparison"]["test"]
            lines.append(
                f"| {row['candidate_id']} | {number(metrics.get('rank_ic'))} | {wins(comp)} | "
                f"{number((comp or {}).get('percentile'), 2)} | {percent(metrics.get('net_return'))} | "
                f"{number(metrics.get('sharpe'), 3)} | {percent(metrics.get('max_drawdown'))} | {row['test_mark']} |"
            )
    for row in selected:
        lines.extend(
            [
                "",
                f"## {row['candidate_id']}: {row['theme']}",
                "",
                row["mechanism"],
                "",
                "Registered primary:",
                "",
                "```text",
                row["expression"],
                "```",
                "",
                "Registered control:",
                "",
                "```text",
                row["control_expression"],
                "```",
                "",
                f"Direction: {row['direction']}; source references: {', '.join(row['source_factor_ids']) or 'none'}; nearest training reference: {row['nearest_reference_id']}.",
                "",
                "| Period | Pearson IC | RankIC | ICIR | RankICIR | Net return | Sharpe | Max drawdown | Mean daily turnover | Alpha101 beaten | Percentile |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |",
            ]
        )
        for phase in ("train", "validation", "test"):
            metrics = row["metrics"][phase]
            if not metrics:
                continue
            comp = row["comparison"][phase]
            label = "historical review" if phase == "test" else phase
            lines.append(
                f"| {label} | {number(metrics['ic'])} | {number(metrics['rank_ic'])} | {number(metrics['ic_ir'], 4)} | "
                f"{number(metrics['rank_ic_ir'], 4)} | {percent(metrics['net_return'])} | {number(metrics['sharpe'], 3)} | "
                f"{percent(metrics['max_drawdown'])} | {percent(metrics['turnover'])} | {wins(comp)} | {number((comp or {}).get('percentile'), 2)} |"
            )
        lines.extend(
            [
                "",
                f"Historical-review mark: `{row['test_mark']}`. This does not rewrite the development identity.",
                "",
            ]
        )
        for phase in ("validation", "test"):
            comp = row["comparison"][phase]
            if comp and comp["comparable"]:
                lines.append(
                    f"Strictly beaten in {phase}: {', '.join(comp['beaten_factor_ids']) or 'none'}."
                )
                if comp["tied_factor_ids"]:
                    lines.append(f"Tied in {phase}: {', '.join(comp['tied_factor_ids'])}.")
        control = row.get("control_metrics") or {}
        if control.get("validation"):
            lines.extend(
                [
                    "",
                    f"Control validation RankIC: {number(control['validation']['rank_ic'])}; net return: {percent(control['validation']['net_return'])}. "
                    "A paired descriptive comparison does not establish a causal mechanism.",
                ]
            )
    lines.extend(
        [
            "",
            "## Proposal outcomes",
            "",
            "```json",
            json.dumps(exported["version_status_counts"], indent=2),
            "```",
            "",
            "RankIC and all return metrics remain diagnostics, including losses. Development selection is relative-quality eligibility and does not guarantee profitability.",
            "",
            f"Machine-readable evidence: `{destination.as_posix()}`. The complete research package contains source hashes, model requests/responses, failed attempts and audit lineage.",
            "",
        ]
    )
    with args.report.open("x", encoding="utf-8") as stream:
        stream.write("\n".join(lines))
    print(
        json.dumps(
            {
                "report": str(args.report),
                "json": str(destination),
                "measured": len(rows),
                "selected": len(selected),
            }
        )
    )


if __name__ == "__main__":
    main()
