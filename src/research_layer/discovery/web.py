"""Read-only views of whitelisted benchmark and study artifacts."""

import json
from pathlib import Path

from .. import factors
from .catalogue import cards
from .leaderboard import build_leaderboard


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def overview(repo, library=None):
    artifacts = Path(repo) / "artifacts"
    benchmarks = []
    comparisons = {}
    for path in sorted((artifacts / "discovery/comparisons").glob("*/comparison.json")):
        if path.is_symlink() or path.parent.is_symlink():
            continue
        report = read(path)
        if not report or report.get("kind") != "retrospective_validation_comparison":
            continue
        comparisons.setdefault(report["benchmark_id"], []).append(
            {
                "study": report["study"],
                "rows": [
                    {
                        "candidate_id": row["candidate_id"],
                        "rank_ic": (row.get("validation") or {}).get("rank_ic"),
                        "beats": row["comparison"]["beats"],
                        "percentile": row["comparison"]["percentile"],
                    }
                    for row in report["rows"]
                ],
            }
        )
    benchmark_directories = (
        *artifacts.glob("alpha101-benchmark-*"),
        *artifacts.glob("alpha101-dated-*"),
    )
    for directory in sorted(
        (p for p in benchmark_directories if not p.is_symlink() and p.is_dir()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        benchmark = read(directory / "benchmark.json")
        if benchmark and benchmark.get("reference_set"):
            continue
        progress = read(directory / "progress.json") or []
        if not benchmark and not progress:
            continue
        calibration = read(directory / "calibration.json")
        benchmarks.append(
            {
                "directory": directory.name,
                "benchmark": benchmark,
                "comparisons": comparisons.get(benchmark.get("benchmark_id"), [])
                if benchmark
                else [],
                "computed": sum(bool(r.get("metrics")) for r in progress),
                "policy": read(directory / "policy.json"),
                "calibration": {
                    "quantiles": calibration["quantiles"],
                    "pairs": len(calibration["pairs"]),
                }
                if calibration
                else None,
                "threshold": read(directory / "threshold.json"),
            }
        )
    studies = []
    for directory in sorted((artifacts / "discovery/studies").glob("*"), reverse=True):
        if directory.is_symlink() or not directory.is_dir():
            continue
        recovery = read(artifacts / "discovery/logs" / f"{directory.name}-resume.json") or {}
        source = recovery.get("source_study")
        continuation = (
            {
                "source_study": source.replace("\\", "/").rsplit("/", 1)[-1],
                "replayed_responses": recovery.get("replayed_validated_responses", 0),
            }
            if isinstance(source, str) and source
            else None
        )
        studies.append(
            {
                "study_id": directory.name,
                "continuation": continuation,
                "state": read(directory / "study.json"),
                "policy": read(directory / "policy.json"),
                "study_context": read(directory / "study-context.json"),
                "test": read(directory / "final-test/report.json"),
            }
        )
    reviews = []
    for path in sorted((artifacts / "discovery/policy-reviews").glob("*.json"), reverse=True):
        if path.is_symlink():
            continue
        body = read(path)
        if not isinstance(body, dict) or body.get("kind") != "retrospective_threshold_comparison":
            continue
        reviews.append(
            {
                "review_id": path.stem,
                **{
                    key: body.get(key)
                    for key in (
                        "original_study",
                        "new_benchmark_id",
                        "new_policy",
                        "metrics_recomputed",
                        "original_results_unchanged",
                        "development_numeric_screen",
                    )
                },
            }
        )
    leaderboard = build_leaderboard(artifacts, studies, reviews)
    if library is not None:
        current = {
            (entry["run_id"], entry["plan_id"]): entry["factor_id"]
            for entry in factors.load(library)["factors"]
            if (entry.get("provenance") or {}).get("alpha101_admission")
        }
        for row in leaderboard["rows"]:
            if factor_id := current.get((row["study_id"], row["candidate_id"])):
                row["library_factor_id"] = factor_id
    return {
        "catalogue": cards(),
        "benchmarks": benchmarks,
        "studies": studies,
        "policy_reviews": reviews,
        "leaderboard": leaderboard,
    }
