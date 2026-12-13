"""Restore verified deterministic evidence; model decisions still replay exact inputs."""

import copy
import hashlib
import json
import re
import zipfile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from execution_layer.protocol import digest
from research_layer.campaign_storage import DIGESTS, array_digest, retain_ledger


class EvidenceReplayCache:
    def __init__(self, source, benchmark_root, history, audit_path, *, factor_storage=False):
        self.source = Path(source)
        self.audit_path = Path(audit_path)
        self.archive = zipfile.ZipFile(self.source / "research-evidence.zip")
        self.manifest = json.loads(self.archive.read("manifest.json"))
        self.factor_storage = factor_storage
        self.compact_source = DIGESTS in self.manifest
        self.signal_keys = json.loads(self.verified(DIGESTS)) if self.compact_source else {}
        self.policy = json.loads(self.verified("policy.json"))
        self.benchmark = json.loads(self.verified("benchmark.json"))
        current = json.loads(Path(benchmark_root, "benchmark.json").read_bytes())
        if current != self.benchmark:
            self.archive.close()
            raise ValueError("cached evidence benchmark differs")
        self.rows, self.left, self.references = {}, defaultdict(list), defaultdict(set)
        self.expression_references = defaultdict(set)
        for name in self.manifest:
            if not name.startswith("results/") or not name.endswith(".json"):
                continue
            row = json.loads(self.verified(name))
            if not row.get("metrics") or not row.get("ablation", {}).get("metrics"):
                continue
            if (
                not re.fullmatch(r"b\d+-c\d+-r\d+", row["candidate_id"])
                or row["signal_file"] != row["candidate_id"] + ".npy"
            ):
                raise ValueError("invalid cached candidate signal path")
            self.rows[row["candidate_id"]] = row
            if self.compact_source:
                key = self.signal_keys.get(row["candidate_id"])
                if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
                    raise ValueError("missing or invalid archived signal digest")
            else:
                signal = np.load(
                    self.source / row["signal_file"], mmap_mode="r", allow_pickle=False
                )
                key = array_digest(signal)
                self.signal_keys[row["candidate_id"]] = key
            self.left[key].append(row)
            self.references[key].add(row["candidate_id"])
        for row in current["rows"]:
            if row["status"] == "included":
                values = np.load(
                    Path(benchmark_root, row["factor_id"] + ".npy"),
                    mmap_mode="r",
                    allow_pickle=False,
                )
                self.references[array_digest(values)].add(row["factor_id"])
        used = {ref for row in self.rows.values() for ref in row.get("similarity", {})}
        for record in history:
            name = "history-" + digest(record)[:16]
            if name in used and record.get("expression"):
                self.expression_references[record["expression"]].add(name)
        self.train_mask_digest = None
        self.verified_left_keys = set()

    def verified(self, name):
        body = self.archive.read(name)
        if hashlib.sha256(body).hexdigest() != self.manifest.get(name):
            self.archive.close()
            raise ValueError("cached evidence member hash mismatch: " + name)
        return body

    def log(self, body):
        with self.audit_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"source_study": self.source.name, **body}) + "\n")

    def assess(self, evaluator, original, expression, **kwargs):
        identity = kwargs.get("identity", "candidate")
        primary_id = identity.removesuffix("-control")
        row = self.rows.get(primary_id)
        if (
            row is None
            or evaluator.final_test
            or (self.compact_source and not self.factor_storage)
            or kwargs.get("phases", ("train", "validation")) != ("train", "validation")
        ):
            return original(evaluator, expression, **kwargs)
        control = identity.endswith("-control")
        result = (
            row["ablation"]
            if control
            else {
                key: row[key]
                for key in (
                    "expression",
                    "direction",
                    "original_train_rank_ic",
                    "metrics",
                    "snapshot_id",
                )
            }
        )
        if expression != result["expression"] or kwargs.get("direction") not in (
            None,
            result["direction"],
        ):
            raise ValueError("cached expression/direction differs from the registered pair")
        values = kwargs.get("values")
        if values is None:
            values = evaluator.signal(expression)
        key = array_digest(values)
        if not control:
            if key != self.signal_keys[primary_id]:
                raise ValueError("cached primary signal differs from current frozen inputs")
            self.verified_left_keys.add(key)
        for phase in ("train", "validation"):
            for filename in ("daily.json", "trades.json", "ic.json"):
                if self.factor_storage and not retain_ledger(identity, phase, filename):
                    continue
                name = f"execution/ledgers/{identity}/{phase}/{filename}"
                body = self.verified(name)
                target = evaluator.output / "ledgers" / identity / phase / filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(body)
        self.log({"component": "assessment", "identity": identity, "signal_sha256": key})
        return copy.deepcopy(result), values

    @contextmanager
    def install(self, study):
        cache = self
        original_evaluator, original_similarity = study.Evaluator, study.similarity

        class CachedEvaluator(original_evaluator):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                if (
                    self.manifest.snapshot_id != cache.benchmark["snapshot_id"]
                    or self.development_fingerprint != cache.benchmark["development_fingerprint"]
                    or self.policy.model_dump(mode="json") != cache.policy
                ):
                    raise ValueError("cached evidence data/policy differs")
                cache.train_mask_digest = array_digest(self.mask("train"))

            def signal(self, expression):
                values = super().signal(expression)
                names = cache.expression_references.get(expression)
                if names:
                    cache.references[array_digest(values)].update(names)
                return values

            def assess(self, expression, **kwargs):
                return cache.assess(self, original_evaluator.assess, expression, **kwargs)

        def cached_similarity(left, right, mask, policy, *args, **kwargs):
            if (
                all(arg is None for arg in args)
                and not kwargs
                and policy.model_dump(mode="json") == cache.policy
                and array_digest(mask) == cache.train_mask_digest
            ):
                left_key, right_key = array_digest(left), array_digest(right)
                found = [
                    row["similarity"][name]
                    for row in (
                        cache.left.get(left_key, []) if left_key in cache.verified_left_keys else []
                    )
                    for name in cache.references.get(right_key, ())
                    if name in row.get("similarity", {})
                ]
                if found:
                    if any(value != found[0] for value in found):
                        raise ValueError("cached relations disagree for identical inputs")
                    cache.log(
                        {
                            "component": "similarity",
                            "left_sha256": left_key,
                            "right_sha256": right_key,
                            "mask_sha256": cache.train_mask_digest,
                        }
                    )
                    return copy.deepcopy(found[0])
            return original_similarity(left, right, mask, policy, *args, **kwargs)

        study.Evaluator, study.similarity = CachedEvaluator, cached_similarity
        try:
            yield
        finally:
            study.Evaluator, study.similarity = original_evaluator, original_similarity
            self.archive.close()
