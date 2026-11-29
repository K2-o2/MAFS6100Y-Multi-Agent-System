"""Fixed local controls for absolute RankIC research."""

import json
from datetime import date

from .contracts import Proposal
from .engine import compile_expression
from .evaluation import prepare_benchmark
from .policy import DiscoveryPolicy
from .study import freeze_threshold

REFERENCE_SIGNALS = {
    "ref-price": "rank(-close)",
    "ref-size": "rank(-market_cap)",
    "ref-reversal": "rank(-ret(close,20))",
    "ref-range": "rank(-(mean(high,20)-mean(low,20))/mean(close,20))",
    "ref-trend": "rank(-mean(close,20)/mean(close,60))",
}


def prepare_target_benchmark(data_root, output, *, horizon):
    policy = DiscoveryPolicy(horizon=horizon, min_rank_ic=0.05, min_percentile=0)
    controls = [
        {
            "factor_id": name,
            "expression": expression,
            "status": "implemented",
            "exclusion_reasons": [],
            "input_basis": "source_fields",
        }
        for name, expression in REFERENCE_SIGNALS.items()
    ]
    benchmark = prepare_benchmark(data_root, output, policy, references=controls)
    freeze_threshold(output, 0.90)
    return benchmark


def read_training_shortlist(path, policy):
    manifest = json.loads(path.read_bytes())
    if manifest["horizon"] != policy.horizon or manifest["target_rank_ic"] != policy.min_rank_ic:
        raise ValueError("training shortlist does not match frozen horizon or target")
    windows = [(date.fromisoformat(a), date.fromisoformat(b)) for a, b in manifest["train_windows"]]
    if not windows or any(not policy.train.start <= a <= b <= policy.train.end for a, b in windows):
        raise ValueError("training shortlist must use only registered training dates")
    rows = manifest["candidates"]
    if not rows or len(rows) > policy.batches * policy.candidates_per_batch:
        raise ValueError("invalid training shortlist size")
    for row in rows:
        for key in ("expression", "control_expression"):
            if len(row[key]) > Proposal.model_fields[key].metadata[-1].max_length:
                raise ValueError("shortlist formula exceeds the proposal contract")
            if compile_expression(row[key]).lookback > policy.warmup_sessions:
                raise ValueError("shortlist formula exceeds registered lookback")
        if not row.get("theme"):
            raise ValueError("training shortlist theme missing")
    return rows


def target_progress(study):
    state = json.loads((study / "study.json").read_bytes())
    policy = DiscoveryPolicy.model_validate_json((study / "policy.json").read_bytes())
    measured = []
    for path in sorted((study / "results").glob("*.json")):
        row = json.loads(path.read_bytes())
        metrics = row.get("metrics", {}).get("validation", {})
        if metrics.get("rank_ic") is not None:
            measured.append(
                {
                    "candidate_id": row["candidate_id"],
                    "rank_ic": metrics["rank_ic"],
                    "comparable": metrics["comparable"],
                    "status": row["status"],
                }
            )
    best = max(measured, key=lambda row: row["rank_ic"], default=None)
    accepted = [row["candidate_id"] for row in state.get("accepted", [])]
    return {
        "status": state["status"],
        "horizon": policy.horizon,
        "target_rank_ic": policy.min_rank_ic,
        "latest_batch": state.get("batch"),
        "model_calls": state["calls"],
        "observed_tokens": state.get("observed_tokens"),
        "completed_pairs": state.get("completed_pairs"),
        "best_measured": best,
        "accepted": accepted,
        "released": (study / "release.json").is_file(),
    }
