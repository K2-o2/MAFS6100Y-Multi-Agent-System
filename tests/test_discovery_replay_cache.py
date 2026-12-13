"""Evidence reuse requires exact frozen inputs and verified saved ledger members."""

import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

spec = importlib.util.spec_from_file_location(
    "replay_cache", Path(__file__).resolve().parents[1] / "tools/discovery_replay_cache.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def fixture(tmp_path, *, tamper=False, compact=False, factor_storage=False):
    source, benchmark = tmp_path / "source", tmp_path / "benchmark"
    source.mkdir()
    benchmark.mkdir()
    values = np.array([[1.0, 2.0, np.nan], [3.0, 1.0, 2.0]])
    reference = np.array([[2.0, 1.0, np.nan], [1.0, 2.0, 3.0]])
    np.save(source / "b1-c1-r1.npy", values)
    np.save(benchmark / "alpha001.npy", reference)
    relation = dict(comparable=True, value=0.25, days=2, min_overlap=1.0)
    result = dict(
        expression="x",
        direction=-1,
        original_train_rank_ic=-0.01,
        metrics={"train": {"rank_ic": 0.01}, "validation": {"rank_ic": 0.02}},
        snapshot_id="snapshot",
    )
    row = {
        **result,
        "candidate_id": "b1-c1-r1",
        "signal_file": "b1-c1-r1.npy",
        "ablation": {**result, "expression": "control"},
        "similarity": {"alpha001": relation},
    }
    base = dict(
        benchmark_id="benchmark",
        snapshot_id="snapshot",
        development_fingerprint="prefix",
        rows=[dict(factor_id="alpha001", status="included")],
    )
    benchmark.joinpath("benchmark.json").write_text(json.dumps(base))
    members = {
        "benchmark.json": json.dumps(base).encode(),
        "policy.json": b'{"version":1}',
        "results/b1-c1-r1.json": json.dumps(row).encode(),
    }
    for phase in ("train", "validation"):
        for name in ("daily.json", "trades.json", "ic.json"):
            if compact and not module.retain_ledger("b1-c1-r1", phase, name):
                continue
            members[f"execution/ledgers/b1-c1-r1/{phase}/{name}"] = b"[]"
    if compact:
        members[module.DIGESTS] = json.dumps({"b1-c1-r1": module.array_digest(values)}).encode()
        (source / "b1-c1-r1.npy").unlink()
    hashes = {key: hashlib.sha256(body).hexdigest() for key, body in members.items()}
    if tamper:
        members["policy.json"] = b'{"version":2}'
    with zipfile.ZipFile(source / "research-evidence.zip", "w") as archive:
        for name, body in members.items():
            archive.writestr(name, body)
        archive.writestr("manifest.json", json.dumps(hashes))
    cache = module.EvidenceReplayCache(
        source, benchmark, [], tmp_path / "audit.jsonl", factor_storage=factor_storage
    )
    return cache, values, reference, result, relation


def evaluator_type(tmp_path, values):
    class Evaluator:
        def __init__(self):
            self.output = tmp_path / "new-ledgers"
            self.final_test = False
            self.manifest = SimpleNamespace(snapshot_id="snapshot")
            self.development_fingerprint = "prefix"
            self.policy = SimpleNamespace(model_dump=lambda **kw: {"version": 1})

        def signal(self, expression):
            return values.copy()

        def mask(self, phase):
            return np.array([True, True])

        def assess(self, expression, **kwargs):
            return ("fresh", expression)

    return Evaluator


def test_exact_evidence_restores_metrics_ledgers_and_similarity(tmp_path):
    cache, values, reference, result, relation = fixture(tmp_path)
    original = evaluator_type(tmp_path, values)
    study = SimpleNamespace(Evaluator=original, similarity=lambda *a, **kw: {"fresh": True})
    with cache.install(study):
        evaluator = study.Evaluator()
        restored, raw = evaluator.assess("x", identity="b1-c1-r1")
        assert restored == result
        np.testing.assert_array_equal(raw, values)
        assert evaluator.output.joinpath("ledgers/b1-c1-r1/train/daily.json").read_bytes() == b"[]"
        assert (
            study.similarity(values, reference, evaluator.mask("train"), evaluator.policy)
            == relation
        )
        changed = values.copy()
        changed[0, 0] = 99
        assert study.similarity(changed, reference, evaluator.mask("train"), evaluator.policy) == {
            "fresh": True
        }
        assert study.similarity(values, reference, np.array([False, True]), evaluator.policy) == {
            "fresh": True
        }
        assert evaluator.assess("new", identity="b1-c2-r1") == ("fresh", "new")
    assert study.Evaluator is original


def test_changed_primary_signal_is_rejected(tmp_path):
    cache, values, *_ = fixture(tmp_path)
    values[0, 0] = 100
    study = SimpleNamespace(Evaluator=evaluator_type(tmp_path, values), similarity=lambda *a: None)
    with cache.install(study), pytest.raises(ValueError, match="signal differs"):
        study.Evaluator().assess("x", identity="b1-c1-r1")


def test_tampered_evidence_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="hash mismatch"):
        fixture(tmp_path, tamper=True)


@pytest.mark.parametrize("compact_source", [True, False])
def test_factor_mode_recovers_without_restoring_working_files(tmp_path, compact_source):
    cache, values, reference, result, relation = fixture(
        tmp_path, compact=compact_source, factor_storage=True
    )
    study = SimpleNamespace(Evaluator=evaluator_type(tmp_path, values), similarity=lambda *a: None)
    with cache.install(study):
        evaluator = study.Evaluator()
        restored, _ = evaluator.assess("x", identity="b1-c1-r1")
        assert restored == result
        assert (
            study.similarity(values, reference, evaluator.mask("train"), evaluator.policy)
            == relation
        )
        assert [p.name for p in evaluator.output.rglob("*.json")] == ["ic.json"]
        values[0, 0] += 1
        with pytest.raises(ValueError, match="signal differs"):
            evaluator.assess("x", identity="b1-c1-r1")
