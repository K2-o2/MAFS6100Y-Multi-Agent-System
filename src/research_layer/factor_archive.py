"""Exchange development knowledge and a factor scorecard without execution caches."""

import argparse
import csv
import hashlib
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path

from .discovery.leaderboard import comparison

METRICS = (
    "rank_ic",
    "ic",
    "rank_ic_ir",
    "ic_ir",
    "net_return",
    "sharpe",
    "max_drawdown",
    "turnover",
)


def export_knowledge(study, destination):
    study, destination = Path(study), Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    with zipfile.ZipFile(study / "research-evidence.zip") as source:
        hashes = json.loads(source.read("manifest.json"))

        def read(name):
            body = source.read(name)
            if hashlib.sha256(body).hexdigest() != hashes.get(name):
                raise ValueError(f"Study evidence checksum mismatch for {name}")
            return json.loads(body)

        state, policy = read("study.json"), read("policy.json")
        if state["status"] not in {"development_complete", "stopped", "failed"}:
            raise ValueError("Export a finished or interrupted study")
        benchmark = read("benchmark.json")
        records = [row for row in read("memory-records.json") if row.get("phase") == "development"]
        batch_feedback = {
            row["candidate_id"]: row["research_feedback"]
            for row in records
            if row.get("candidate_id")
            and row.get("batch_redundancy")
            and row.get("research_feedback")
        }
        selected = {row["candidate_id"] for row in state.get("accepted", [])}
        baselines = [
            (row["factor_id"], row["metrics"]["validation"]["rank_ic"])
            for row in benchmark["rows"]
            if row["status"] == "included"
        ]
        # Static and design rejections may exist only in C8. Measured results are authoritative.
        versions = {
            row["candidate_id"]: row
            for row in records
            if row.get("candidate_id") and "status" in row
        }
        for name in hashes:
            if name.startswith("results/") and name.endswith(".json"):
                row = read(name)
                versions[row["candidate_id"]] = row
        metadata = {
            "format": "factor-knowledge-v1",
            "study": study.name,
            "status": state["status"],
            "completed_pairs": state.get("completed_pairs"),
            "selected": sorted(selected),
            "benchmark_id": benchmark["benchmark_id"],
            "snapshot_id": benchmark.get("snapshot_id"),
            "policy": policy,
            "context": read("study-context.json"),
            "implementation": read("implementation.json"),
            "validation_baselines": dict(baselines),
        }
    table = io.StringIO(newline="")
    columns = [
        "candidate_id",
        "status",
        "selected",
        "theme",
        "expression",
        "control_expression",
        "mechanism",
        "source_factor_ids",
        "direction",
        "reason",
        "beats",
        "ties",
        "baseline_count",
        "percentile",
        "nearest_reference",
        "training_similarity",
        "matched_direction",
        "validation_matched_delta_rank_ic",
        "validation_matched_dates",
        "validation_matched_delta_net_return",
        "validation_matched_delta_turnover",
        "development_feedback",
        "feedback_reference",
        "early_novelty_status",
        *(f"{phase}_{metric}" for phase in ("train", "validation") for metric in METRICS),
    ]
    writer = csv.DictWriter(table, fieldnames=columns)
    writer.writeheader()
    for key, row in sorted(versions.items()):
        metrics = row.get("metrics", {})
        score = metrics.get("validation", {})
        rank = comparison(
            score.get("rank_ic") if score.get("comparable", True) else None, baselines
        )
        nearest = row.get("benchmark_comparison", {})
        paired = row.get("paired_rank_ic", {})
        matched = paired.get("validation", {})
        portfolio = row.get("paired_portfolio", {})
        feedback = batch_feedback.get(key, row.get("research_feedback", {}))
        writer.writerow(
            {
                **{
                    name: row.get(name)
                    for name in (
                        "status",
                        "theme",
                        "expression",
                        "control_expression",
                        "mechanism",
                        "direction",
                    )
                },
                "candidate_id": key,
                "selected": key in selected,
                "source_factor_ids": ",".join(row.get("source_factor_ids", [])),
                "reason": row.get("error") or row.get("rationale"),
                **{name: rank[name] for name in ("beats", "ties", "baseline_count", "percentile")},
                "nearest_reference": nearest.get("nearest_reference_id"),
                "training_similarity": (nearest.get("nearest_training_similarity") or {}).get(
                    "value"
                ),
                "matched_direction": paired.get("direction"),
                "validation_matched_delta_rank_ic": matched.get("delta_rank_ic"),
                "validation_matched_dates": matched.get("observations"),
                "validation_matched_delta_net_return": portfolio.get("delta_net_return"),
                "validation_matched_delta_turnover": portfolio.get("delta_turnover"),
                "development_feedback": ",".join(feedback.get("tags", [])),
                "feedback_reference": feedback.get("reference_id"),
                "early_novelty_status": row.get("novelty_observation", {}).get("status"),
                **{
                    f"{phase}_{metric}": metrics.get(phase, {}).get(metric)
                    for phase in ("train", "validation")
                    for metric in METRICS
                },
            }
        )
    members = {
        "factors.csv": table.getvalue().encode("utf-8-sig"),
        "memory-records.json": json.dumps(
            records, ensure_ascii=False, separators=(",", ":")
        ).encode(),
        "study-summary.json": json.dumps(metadata, ensure_ascii=False).encode(),
    }
    later = study / "final-test" / "report.json"
    if later.exists():
        # The review can be produced after development is archived. It is never input to C8.
        release = json.loads((study / "release.json").read_bytes())
        body = later.read_bytes()
        if json.loads(body)["freeze_id"] != release["freeze_id"] or release[
            "freeze_id"
        ] != state.get("freeze_id"):
            raise ValueError("Later review does not match the development release")
        members["later-review.json"] = body
    members["manifest.json"] = json.dumps(
        {name: hashlib.sha256(body).hexdigest() for name, body in members.items()}
    ).encode()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, body in members.items():
                archive.writestr(name, body)
        # Atomic no-clobber publication, including two concurrent exports to the same path.
        os.link(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "archive": str(destination),
        "bytes": destination.stat().st_size,
        "versions": len(versions),
        "measured": sum(bool(row.get("metrics")) for row in versions.values()),
        "selected": len(selected),
        "development_records": len(records),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(export_knowledge(args.study, args.output), indent=2))
