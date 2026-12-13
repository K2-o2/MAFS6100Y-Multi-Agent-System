"""Re-evaluate archived candidate expressions against a selected development benchmark."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from execution_layer.protocol import digest

from .diagnostics import candidate_diagnostics, parameter_neighbors, simple_baseline_for
from .evaluation import Evaluator, file_sha256, write_json
from .leaderboard import comparison
from .policy import DiscoveryPolicy
from .study import load_benchmark


def compare_study(data_root, benchmark_root, study, output):
    study, output = Path(study), Path(output)
    benchmark, policy = load_benchmark(benchmark_root)
    source = DiscoveryPolicy.model_validate_json((study / "policy.json").read_bytes())
    for field in (
        "train",
        "validation",
        "horizon",
        "signal_lag",
        "warmup_sessions",
        "market_cap_min_rank",
    ):
        if getattr(source, field) != getattr(policy, field):
            raise ValueError(f"candidate study and benchmark differ in {field}")
    measured = []
    for path in sorted((study / "results").glob("*.json")):
        row = json.loads(path.read_bytes())
        if row.get("direction") in (-1, 1) and row.get("metrics", {}).get("validation"):
            measured.append(row)
    if not measured:
        raise ValueError("study has no measured validation candidates")
    output.mkdir(parents=True, exist_ok=False)
    evaluator = Evaluator(
        data_root, output, policy, classifications=tuple(benchmark.get("classification_fields", ()))
    )
    if (
        evaluator.manifest.snapshot_id != benchmark["snapshot_id"]
        or evaluator.development_fingerprint != benchmark["development_fingerprint"]
    ):
        raise ValueError("supply the development data used to build the selected benchmark")
    baselines = [
        (r["factor_id"], r["metrics"]["validation"]["rank_ic"])
        for r in benchmark["rows"]
        if r["status"] == "included"
    ]
    rows = []
    for row in measured:
        result = {k: row[k] for k in ("candidate_id", "expression", "direction", "benchmark_id")}
        try:
            signal = evaluator.signal(row["expression"]) * row["direction"]
            diagnostics = evaluator.diagnostics(signal, "validation")
            result["validation"] = diagnostics
            score = diagnostics["rank_ic"] if diagnostics["comparable"] else None
        except (ValueError, ArithmeticError) as exc:
            score = None
            result["error"] = str(exc)
        result["comparison"] = comparison(score, baselines)
        rows.append(result)
    report = {
        "kind": "retrospective_validation_comparison",
        "study": study.name,
        "benchmark_id": benchmark["benchmark_id"],
        "data_profile": benchmark.get("data_profile", "observed"),
        "snapshot_id": benchmark["snapshot_id"],
        "horizon": policy.horizon,
        "validation": policy.validation.model_dump(mode="json"),
        "K": len(baselines),
        "rows": rows,
    }
    write_json(output / "comparison.json", report)
    return {"output": str(output / "comparison.json"), "candidates": len(rows), "K": len(baselines)}


def supplement_candidate_diagnostics(data_root, study):
    """Attach a retrospective validation report to an existing frozen study."""
    study = Path(study)
    output = study / "supplemental-diagnostics.json"
    release = json.loads((study / "release.json").read_bytes())
    freeze_id = release.pop("freeze_id")
    if freeze_id != "release-" + digest(release):
        raise ValueError("release manifest was modified")
    benchmark_path = study / "benchmark.json"
    if file_sha256(benchmark_path) != release["benchmark_sha256"]:
        raise ValueError("study benchmark changed after release")
    benchmark = json.loads(benchmark_path.read_bytes())
    policy = DiscoveryPolicy.model_validate(release["policy"])
    rows = {}
    with TemporaryDirectory(dir=study.parent, prefix=".candidate-diagnostics-") as directory:
        evaluator = Evaluator(
            data_root,
            directory,
            policy,
            classifications=tuple(benchmark.get("classification_fields", ())),
        )
        if (
            evaluator.manifest.snapshot_id != release["snapshot_id"]
            or evaluator.development_fingerprint != benchmark["development_fingerprint"]
        ):
            raise ValueError("supply the original development data for the study")
        baseline_signals = {}
        for path in sorted((study / "results").glob("*.json")):
            row = json.loads(path.read_bytes())
            if (
                row.get("direction") not in (-1, 1)
                or row.get("status") == "technical_failure"
                or row.get("candidate_diagnostics")
            ):
                continue
            expression = row["expression"]
            baseline_id = simple_baseline_for(
                f"{row.get('theme', '')} {row.get('mechanism', '')}", policy.horizon
            )
            try:
                rows[row["candidate_id"]] = candidate_diagnostics(
                    evaluator,
                    evaluator.signal(expression),
                    direction=row["direction"],
                    baseline_id=baseline_id,
                    parameters=parameter_neighbors(expression, policy.warmup_sessions)
                    if row["status"] == "eligible"
                    else None,
                    baseline_signals=baseline_signals,
                )
            except (ValueError, ArithmeticError) as exc:
                rows[row["candidate_id"]] = {"status": "unavailable", "reason": str(exc)}
        result_path = Path(directory) / output.name
        write_json(result_path, {"freeze_id": freeze_id, "candidates": rows})
        result_path.replace(output)
    return {
        "output": str(output),
        "measured": sum(row["status"] == "measured" for row in rows.values()),
        "unavailable": sum(row["status"] == "unavailable" for row in rows.values()),
    }
