"""Read saved factor evidence without rerunning evaluation or promoting historical candidates."""

import json
import math
from pathlib import Path

from execution_layer.protocol import digest


def _read(path):
    try:
        return json.loads(path.read_bytes())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def comparison(score, baselines):
    """Count strict wins separately from ties; percentile matches the C7 convention."""
    available = (
        isinstance(score, (int, float))
        and math.isfinite(score)
        and bool(baselines)
        and all(isinstance(value, (int, float)) and math.isfinite(value) for _, value in baselines)
    )
    if not available:
        return {
            "comparable": False,
            "baseline_count": len(baselines),
            "beats": None,
            "ties": None,
            "percentile": None,
            "beaten_factor_ids": [],
            "tied_factor_ids": [],
        }
    beaten = [name for name, value in baselines if score > value]
    tied = [name for name, value in baselines if score == value]
    return {
        "comparable": True,
        "baseline_count": len(baselines),
        "beats": len(beaten),
        "ties": len(tied),
        "percentile": 100 * (len(beaten) + 0.5 * len(tied)) / len(baselines),
        "beaten_factor_ids": beaten,
        "tied_factor_ids": tied,
    }


def _score(metrics):
    return metrics.get("rank_ic") if metrics and metrics.get("comparable", True) else None


def build_leaderboard(artifacts, studies, reviews=()):
    artifacts = Path(artifacts)
    parents = {s["study_id"]: (s.get("continuation") or {}).get("source_study") for s in studies}

    def root(name):
        visited = set()
        while parents.get(name) and name not in visited:
            visited.add(name)
            name = parents[name]
        return name

    selected, rows = {}, {}
    for study in studies:
        policy = study.get("policy")
        if not policy:
            continue
        group = (root(study["study_id"]), digest(policy))
        selected.setdefault(group, set()).update(
            r["candidate_id"] for r in (study.get("state") or {}).get("accepted", [])
        )
    retrospective = {}
    for review in reviews:
        for row in review.get("development_numeric_screen") or []:
            retrospective[(root(review["original_study"]), row["candidate_id"])] = {
                "policy_version": review["new_policy"]["version"],
                "numeric_eligible": row["new_numeric_eligible"],
            }
    for study in sorted(studies, key=lambda s: s["study_id"], reverse=True):
        policy = study.get("policy")
        if not policy:
            continue
        group = (root(study["study_id"]), digest(policy))
        directory = artifacts / "discovery/studies" / study["study_id"]
        benchmark = _read(directory / "benchmark.json")
        if not benchmark:
            continue
        baseline_rows = [r for r in benchmark["rows"] if r["status"] == "included"]
        expression_ids = {}
        for baseline in baseline_rows:
            expression_ids.setdefault(baseline["expression"], []).append(baseline["factor_id"])
        test_report = study.get("test") or {}
        require_coverage = policy.get("require_rank_ic_coverage", True)
        test_candidates = {r["candidate_id"]: r for r in test_report.get("candidates", [])}
        test_baselines = []
        for baseline in test_report.get("baselines", []):
            names = expression_ids.get(baseline.get("expression"), [])
            name = baseline.get("factor_id") or (names[0] if len(names) == 1 else None)
            if name:
                score = _score(baseline["metrics"]["test"])
                if require_coverage or score is not None:
                    test_baselines.append((name, score))
        test_size = (
            len(baseline_rows)
            if require_coverage
            else test_report.get("benchmark_K", len(baseline_rows))
        )
        for path in sorted(directory.joinpath("results").glob("*.json")):
            if path.is_symlink():
                continue
            factor = _read(path)
            if not factor or not factor.get("metrics"):
                continue
            candidate = factor["candidate_id"]
            key = (*group, candidate)
            if key in rows:
                continue
            metrics = {p: factor["metrics"].get(p) for p in ("train", "validation")}
            comparisons = {
                p: comparison(
                    _score(metrics[p]),
                    [(b["factor_id"], _score(b["metrics"][p])) for b in baseline_rows],
                )
                for p in ("train", "validation")
            }
            test = test_candidates.get(candidate)
            metrics["test"] = (test or {}).get("metrics", {}).get("test")
            comparisons["test"] = (
                comparison(_score(metrics["test"]), test_baselines)
                if metrics["test"] and len(test_baselines) == test_size
                else None
            )
            is_selected = candidate in selected.get(group, set())
            status = (
                "development_selected"
                if is_selected
                else ("numeric_eligible" if factor["status"] == "eligible" else "not_selected")
            )
            relations = list(factor.get("similarity", {}).values())
            values = [r["value"] for r in relations if r.get("value") is not None]
            mechanism = factor.get("mechanism", "")
            rows[key] = {
                "factor_key": f"{group[0]}:{group[1][:8]}:{candidate}",
                "study_id": study["study_id"],
                "logical_study_id": group[0],
                "candidate_id": candidate,
                "theme": factor.get("theme") or mechanism.split(". ")[0][:100],
                "expression": factor["expression"],
                "control_expression": factor.get("control_expression"),
                "mechanism": mechanism,
                "source_factor_ids": factor.get("source_factor_ids", []),
                "direction": factor.get("direction"),
                "policy": policy,
                "benchmark_id": benchmark.get("benchmark_id"),
                "benchmark_reference_set": benchmark.get("reference_set"),
                "development_status": status,
                "original_result_status": factor["status"],
                "metrics": metrics,
                "comparison": comparisons,
                "maximum_training_similarity": max(values) if values else None,
                "similarity_comparable": bool(relations)
                and all(r["comparable"] for r in relations),
                "nearest_reference_id": factor.get("benchmark_comparison", {}).get(
                    "nearest_reference_id"
                ),
                "control_metrics": factor.get("ablation", {}).get("metrics"),
                "test_mark": (test or {}).get("test_mark", "not_evaluated"),
                "evaluation_context": test_report.get("study_context")
                or study.get("study_context")
                or {},
                "retrospective_screen": retrospective.get((group[0], candidate)),
            }
    ordered = sorted(
        rows.values(),
        key=lambda r: (
            -r["metrics"]["validation"]["rank_ic"]
            if (r["metrics"]["validation"] or {}).get("rank_ic") is not None
            else math.inf,
            r["factor_key"],
        ),
    )
    return {
        "ranking_phase": "validation",
        "comparison_metric": "mean_rank_ic",
        "restored_attempts_deduplicated": True,
        "rows": ordered,
    }
