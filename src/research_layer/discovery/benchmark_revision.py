"""Register different admission gates while reusing identical frozen baseline calculations."""

import hashlib
import json
import os
import shutil
from pathlib import Path

from execution_layer.protocol import digest

from .evaluation import write_json
from .policy import DiscoveryPolicy
from .study import freeze_threshold, load_benchmark


def derive_benchmark(source, output, policy, similarity_limit):
    source, output = Path(source).resolve(strict=True), Path(output).resolve()
    if output.exists() or output.is_relative_to(source):
        raise ValueError("use a new directory outside the frozen source benchmark")
    parent, parent_policy = load_benchmark(source)
    policy = DiscoveryPolicy.model_validate(
        policy.model_copy(update={"similarity_limit": None}).model_dump(mode="json")
    )
    # Admission rules and the search schedule do not change the frozen baseline measurements.
    gate_fields = {
        "version",
        "min_rank_ic",
        "min_percentile",
        "require_positive_net_return",
        "similarity_limit",
        "candidates_per_batch",
    }
    old_execution = {
        k: v for k, v in parent_policy.model_dump(mode="json").items() if k not in gate_fields
    }
    new_execution = {
        k: v for k, v in policy.model_dump(mode="json").items() if k not in gate_fields
    }
    if old_execution != new_execution:
        raise ValueError(
            "changed execution/data/coverage rules require a freshly computed benchmark"
        )
    DiscoveryPolicy.model_validate(
        policy.model_copy(update={"similarity_limit": similarity_limit}).model_dump(mode="json")
    )
    hashes = json.loads(source.joinpath("signal-hashes.json").read_bytes())
    for name in hashes:
        if (
            Path(name).name != name
            or "\\" in name
            or ":" in name
            or not name.endswith(".npy")
            or source.joinpath(name).is_symlink()
        ):
            raise ValueError("unsafe baseline cache name")
    parent_sha = hashlib.sha256(source.joinpath("benchmark.json").read_bytes()).hexdigest()
    identity = {
        "derivation": "admission-gates-only-v1",
        "parent_benchmark_id": parent["benchmark_id"],
        "parent_benchmark_sha256": parent_sha,
        "policy_id": policy.policy_id,
    }
    revised = {
        **parent,
        "policy_id": policy.policy_id,
        "benchmark_id": "benchmark-" + digest(identity),
        "status": "derived_admission_gates",
        "derived_from": {
            **identity,
            "directory": source.name,
            "metrics_recomputed": False,
            "execution_rules_unchanged": True,
        },
    }
    revised.pop("integrity_sha256", None)
    revised["integrity_sha256"] = digest(revised)
    output.mkdir(parents=True)
    for path in source.glob("*.json"):
        if path.name not in {"policy.json", "benchmark.json", "threshold.json", "derivation.json"}:
            shutil.copy2(path, output / path.name)
    linked = copied = 0
    for name in hashes:
        # All benchmark consumers open caches read-only; preparation refuses frozen directories.
        try:
            os.link(source / name, output / name)
            linked += 1
        except OSError:
            shutil.copy2(source / name, output / name)
            copied += 1
    write_json(output / "policy.json", policy.model_dump(mode="json"))
    write_json(output / "benchmark.json", revised)
    frozen = freeze_threshold(output, similarity_limit)
    proof = {
        **identity,
        "benchmark_id": revised["benchmark_id"],
        "frozen_policy_id": frozen.policy_id,
        "metrics_recomputed": False,
        "linked_cache_files": linked,
        "copied_cache_files": copied,
    }
    write_json(output / "derivation.json", proof)
    return proof
