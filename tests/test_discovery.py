import csv
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from execution_layer.protocol import digest
from research_layer.discovery.agents import DiscoveryAgents, constrain_reference_ids
from research_layer.discovery.catalogue import CLOSE_ADV, cards
from research_layer.discovery.contracts import ExecutionReview, Knowledge, Review
from research_layer.discovery.engine import compile_expression, evaluate, pearson_rows, ranks
from research_layer.discovery.evaluation import (
    Evaluator,
    percentile,
    quality,
    similarity,
    write_json,
)
from research_layer.discovery.memory import Memory, retrieve
from research_layer.discovery.policy import DiscoveryPolicy
from research_layer.discovery.study import final_test, freeze_threshold, run_study, select_batch
from research_layer.runtime import InvalidResponse, ModelResponse
from research_layer.us_data import MEMBERSHIP_FILE, PRICE_DIR, SPY_FILE


def test_role_contracts_limit_references_and_execution_actions():
    scoped = constrain_reference_ids(Knowledge, "reference_ids", [{"factor_id": "ref-range"}])
    explanation = {"interpretation": "Rank comparison", "limitations": []}
    assert scoped.model_validate({**explanation, "reference_ids": ["ref-range"]}).reference_ids
    with pytest.raises(ValidationError):
        scoped.model_validate({**explanation, "reference_ids": ["unretrieved"]})
    with pytest.raises(ValidationError):
        ExecutionReview(action="evaluate", overruled_issue_ids=(), rationale="Use design ruling")
    ruling = ExecutionReview(action="retain", overruled_issue_ids=(), rationale="Gates pass")
    assert ruling.action == "retain"


def test_style_premium_uses_only_completed_next_open_returns():
    rows, assets = 12, 10
    score = np.broadcast_to(np.arange(assets, dtype=float), (rows, assets))
    growth = np.linspace(0.97, 1.03, assets)
    opening = 100 * growth ** np.arange(rows)[:, None]
    membership = np.ones((rows, assets), dtype=bool)
    formula = compile_expression("style_premium(market_cap,5)")
    assert formula.lookback == 6 and formula.required_fields == {"market_cap", "open"}
    fields = {"market_cap": score, "open": opening}
    result = evaluate(formula, fields, membership)
    assert np.isnan(result[:6]).all()
    assert (result[6:] > 0).all()
    changed = opening.copy()
    changed[9:, :5] *= 20
    revised = evaluate(formula, {**fields, "open": changed}, membership)
    np.testing.assert_allclose(result[:9], revised[:9], equal_nan=True)


@pytest.mark.parametrize(
    "expression",
    (
        "ic_weight(rank(market_cap),5,20)",
        "rolling_ridge(rank(market_cap),rank(volume),rank(close),5,20)",
    ),
)
def test_adaptive_signals_use_only_settled_labels(expression):
    rows, assets = 60, 10
    rank = np.arange(assets, dtype=float)
    growth = np.linspace(0.97, 1.03, assets)
    opening = 100 * growth ** np.arange(rows)[:, None]
    fields = {
        "open": opening,
        "market_cap": np.broadcast_to(rank, opening.shape),
        "volume": np.broadcast_to(rank[::-1], opening.shape),
        "close": np.broadcast_to(np.roll(rank, 3), opening.shape),
    }
    membership = np.ones(opening.shape, dtype=bool)
    formula = compile_expression(expression)
    assert formula.lookback == 25 and "open" in formula.required_fields
    result = evaluate(formula, fields, membership)
    np.testing.assert_allclose(result[:6], 0)
    assert pearson_rows(result[30:], fields["market_cap"][30:]).min() > 0.95

    cutoff = 38
    prefix = {name: values[:cutoff] for name, values in fields.items()}
    shorter = evaluate(formula, prefix, membership[:cutoff])
    np.testing.assert_allclose(result[:cutoff], shorter)
    opening[cutoff:] = opening[cutoff:, ::-1]
    revised = evaluate(formula, fields, membership)
    np.testing.assert_allclose(result[:cutoff], revised[:cutoff])
    assert not np.allclose(result[-1], revised[-1])


def test_safe_dsl_known_values_and_future_prefix_invariance():
    x = np.array([[1.0, 4, 2], [2, 2, 2], [3, 1, 4], [4, 3, 6], [5, 6, 8]])
    f = {
        "close": x,
        "open": x - 0.5,
        "volume": x * 3,
        "high": x + 1,
        "low": x - 1,
        "market_cap": x * 100,
    }
    mask = np.ones(x.shape, dtype=bool)
    out = evaluate(compile_expression("delta(close,2)"), f, mask)
    np.testing.assert_equal(out[2:], x[2:] - x[:-2])
    np.testing.assert_allclose(ranks(np.array([[3.0, 3, 9]])), [[0.25, 0.25, 1.0]])
    c = evaluate(compile_expression("correlation(close,volume,3)"), f, mask)
    np.testing.assert_allclose(c[2:], 1)
    old = evaluate(compile_expression("ts_rank(mean(close,2),2)"), f, mask)
    changed = {k: v.copy() for k, v in f.items()}
    changed["close"][-1] = 999
    new = evaluate(compile_expression("ts_rank(mean(close,2),2)"), changed, mask)
    np.testing.assert_equal(old[:-1], new[:-1])
    assert np.isnan(pearson_rows(np.ones((1, 5)), np.arange(5)[None, :])[0])
    for bad in (
        '__import__("os")',
        "close.__class__",
        "[x for x in close]",
        "mean(close,0)",
        "delay(close,-1)",
    ):
        with pytest.raises((ValueError, SyntaxError)):
            compile_expression(bad)


@pytest.mark.parametrize(
    "expression,expected",
    [
        ("sum(close,3)", 6.0),
        ("mean(close,3)", 2.0),
        ("std(close,3)", np.sqrt(2 / 3)),
        ("ts_min(close,3)", 1.0),
        ("ts_max(close,3)", 3.0),
        ("ts_argmax(close,3)", 3.0),
        ("ts_argmin(close,3)", 1.0),
        ("product(close,3)", 6.0),
        ("decay_linear(close,3)", 14 / 6),
        ("ts_rank(close,3)", 1.0),
        ("delay(close,2)", 1.0),
        ("delta(close,2)", 2.0),
        ("ret(close,2)", 2.0),
        ("signedpower(-close,2)", -9.0),
        ("clip(close,0,2)", 2.0),
        ("where(close>2,7,9)", 7.0),
        ("minimum(close,2)", 2.0),
        ("maximum(close,2)", 3.0),
        ("covariance(close,volume,3)", 2.0),
        ("correlation(close,volume,3)", 1.0),
    ],
)
def test_operator_golden_values(expression, expected):
    close = np.repeat(np.arange(1.0, 5.0)[:, None], 3, axis=1)
    result = evaluate(
        compile_expression(expression),
        {"close": close, "volume": 2 * close},
        np.ones(close.shape, dtype=bool),
    )
    assert result[2, 0] == pytest.approx(expected)


@pytest.mark.parametrize(
    "card",
    [c for c in cards(CLOSE_ADV) if c["status"] == "implemented"],
    ids=lambda c: c["factor_id"],
)
def test_every_translated_formula_is_causal(card):
    rng = np.random.default_rng(7)
    fields = {
        f: 10 + rng.random((300, 10))
        for f in ("open", "close", "high", "low", "volume", "market_cap")
    }
    for level in ("sector", "industry", "subindustry"):
        fields[level] = np.broadcast_to(np.arange(10) % 3, (300, 10)).astype(float)
    member = np.ones((300, 10), dtype=bool)
    before = evaluate(compile_expression(card["expression"]), fields, member)
    future = {k: v.copy() for k, v in fields.items()}
    for x in future.values():
        x[220:] *= 3
    after = evaluate(compile_expression(card["expression"]), future, member)
    np.testing.assert_equal(before[:220], after[:220])


def test_neutralization_uses_the_same_paired_universe_and_invalid_root_is_missing():
    close = np.array([[1.0, 2, 3, 4, 5]])
    cap = np.array([[5.0, np.nan, 3, 2, 1]])
    member = np.ones(close.shape, dtype=bool)
    neutral = evaluate(
        compile_expression("neutralize(close,market_cap)"),
        {"close": close, "market_cap": cap},
        member,
    )
    assert np.isnan(neutral[0, 1])
    np.testing.assert_allclose(neutral[np.isfinite(neutral)], 0, atol=1e-12)
    invalid = evaluate(compile_expression("close/(close-close)"), {"close": close}, member)
    assert np.isnan(invalid).all()


def test_industry_neutralization_uses_current_member_groups():
    x = np.array([[2.0, 4.0, 6.0, 8.0, 10.0], [2.0, 4.0, 6.0, 8.0, 10.0]])
    group = np.array([[1.0, 1.0, 2.0, 2.0, np.nan], [1.0, 2.0, 1.0, 2.0, 2.0]])
    member = np.array([[True, True, True, False, True], [True, True, True, True, False]])
    result = evaluate(
        compile_expression("indneutralize(close,subindustry)"),
        {"close": x, "subindustry": group},
        member,
    )
    np.testing.assert_allclose(result, [[-1, 1, 0, np.nan, np.nan], [-2, -2, 2, 2, np.nan]])
    with pytest.raises(ValueError, match="requires sector"):
        compile_expression("indneutralize(close,open)")
    with pytest.raises(ValueError, match="invalid formula syntax"):
        compile_expression("rank(close")


def test_market_move_scaled_uses_only_point_in_time_returns_and_eligibility():
    close = np.array(
        [[100.0, 100.0, 100.0], [110.0, 100.0, 100.0], [132.0, 100.0, 60.0], [110.0, 90.0, 55.0]]
    )
    eligible = np.ones(close.shape, dtype=bool)
    eligible[2, 2] = False
    f = compile_expression("market_move_scaled(2,2)")
    a = evaluate(f, {"open": close}, np.ones_like(eligible), eligibility=eligible)
    expected = (0.1 / 3 + 0.2 / 2) / ((0.2 / 2 - 0.1 / 3) / 2 * np.sqrt(2.0))
    assert a[2, 0] == pytest.approx(expected)
    close[3] *= 3
    b = evaluate(f, {"open": close}, np.ones_like(eligible), eligibility=eligible)
    np.testing.assert_array_equal(a[:3], b[:3])
    assert f.required_fields == {"open"}
    assert f.lookback == 2


def test_target_shortlist_rejects_validation_as_training(tmp_path):
    from research_layer.discovery.target import read_training_shortlist

    path = tmp_path / "shortlist.json"
    contents = {
        "horizon": 20,
        "target_rank_ic": 0.05,
        "train_windows": [["2001-01-01", "2019-12-01"]],
        "candidates": [
            {
                "theme": "Reversal",
                "expression": "rank(-ret(close,20))",
                "control_expression": "rank(-ret(close,5))",
            }
        ],
    }
    p = DiscoveryPolicy(horizon=20, min_rank_ic=0.05)
    path.write_text(json.dumps(contents))
    assert read_training_shortlist(path, p) == contents["candidates"]
    contents["train_windows"][0][1] = "2020-01-01"
    path.write_text(json.dumps(contents))
    with pytest.raises(ValueError, match="only registered training dates"):
        read_training_shortlist(path, p)


def test_catalogue_is_complete_and_exclusions_are_not_performance_based():
    items = cards()
    assert [c["number"] for c in items] == list(range(1, 102))
    assert sum(c["status"] == "implemented" for c in items) == 42
    proxy = cards(CLOSE_ADV)
    assert sum(c["status"] == "implemented" for c in proxy) == 58
    assert all(
        "observed_vwap" in c["exclusion_reasons"]
        for c in proxy
        if "vwap" in c["original_formula"].lower()
    )
    no_group = {c["number"]: c for c in cards(classification_fields=())}
    assert no_group[48]["exclusion_reasons"] == ["dated_classification:subindustry"]
    assert all(c["exclusion_reasons"] for c in items if c["status"] == "excluded")
    assert all("vwap" not in c["required_fields"] for c in items if c["status"] == "implemented")


@pytest.mark.parametrize("always_bad", [False, True])
async def test_semantic_repairs_are_bounded_and_preserve_original_responses(
    runtime_factory, always_bad
):
    class Provider:
        name = "repair-test"

        def __init__(self):
            self.calls = 0

        async def generate(self, request):
            self.calls += 1
            body = {
                "reference_ids": ["invented"] if always_bad or self.calls == 1 else [],
                "interpretation": "Test",
                "limitations": ["Test"],
            }
            return ModelResponse(json.dumps(body), 1, 1)

    provider = Provider()
    runtime = runtime_factory(provider)
    call = DiscoveryAgents(runtime).invoke(
        "discovery_knowledge", {"retrieved": {"references": [{"factor_id": "alpha001"}]}}, Knowledge
    )
    if always_bad:
        with pytest.raises(InvalidResponse, match="after repair"):
            await call
    else:
        assert (await call).reference_ids == ()
    assert provider.calls == 2
    original = json.loads((runtime.audit.directory / "calls/0001-output.json").read_bytes())
    assert original["reference_ids"] == ["invented"]


def test_similarity_is_train_only_sign_and_affine_invariant():
    rng = np.random.default_rng(2)
    x = rng.normal(size=(100, 20))
    y = 3 * x + 7
    policy = DiscoveryPolicy(min_similarity_days=10)
    mask = np.arange(100) < 70
    assert similarity(x, y, mask, policy)["value"] == pytest.approx(1)
    assert similarity(x, -x, mask, policy)["value"] == pytest.approx(1)
    y[70:] = rng.normal(size=(30, 20))
    assert similarity(x, y, mask, policy)["value"] == pytest.approx(1)
    assert not similarity(x, np.full(x.shape, np.nan), mask, policy)["comparable"]
    assert percentile(2, [1, 2, 3]) == 50
    legacy = DiscoveryPolicy(version="alpha101-discovery-v1")
    assert not quality({"rank_ic": 0.009, "net_return": 0.1}, 90, legacy)["passed"]
    assert quality({"rank_ic": 0.01, "net_return": 0.01}, 60, legacy)["passed"]


def test_batch_selection_retains_better_candidate_independent_of_finish_order():
    p = DiscoveryPolicy(similarity_limit=0.8, min_similarity_days=3)
    x = np.random.default_rng(1).normal(size=(10, 20))

    def item(i, score):
        return {"candidate_id": i, "metrics": {"validation": {"rank_ic": score}}}

    lo, hi = item("lo", 0.02), item("hi", 0.04)
    chosen, _ = select_batch([lo, hi], [], lambda _: x, np.ones(10, dtype=bool), p)
    assert chosen == [hi]


def test_v2_uses_relative_rank_without_absolute_ic_or_positive_return_gate():
    policy = DiscoveryPolicy(similarity_limit=0.7)
    assert policy.version == "alpha101-discovery-v2"
    assert policy.min_rank_ic is None and not policy.require_positive_net_return
    metrics = {"rank_ic": -0.002, "net_return": -0.2}
    assert quality(metrics, 50, policy) == {"passed": True, "checks": {"percentile": True}}
    assert not quality(metrics, 49.99, policy)["passed"]
    assert not quality(metrics, None, policy)["passed"]
    assert policy.cost_bps == 1.0


def test_v1_policy_serialization_and_identity_survive_new_optional_gate():
    legacy = DiscoveryPolicy(version="alpha101-discovery-v1")
    assert legacy.min_rank_ic == 0.01 and legacy.min_percentile == 60
    assert legacy.require_positive_net_return
    assert "require_positive_net_return" not in legacy.model_dump(mode="json")
    assert (
        legacy.policy_id
        == "policy-e4b76b982ffef6416574ab0280ccb7ffb36edc70d7c100bb48e84930dee5ca6c"
    )
    round_trip = DiscoveryPolicy.model_validate_json(legacy.model_dump_json())
    assert round_trip.policy_id == legacy.policy_id
    assert not quality({"rank_ic": 0.02, "net_return": -0.01}, 90, round_trip)["passed"]


@pytest.mark.parametrize(
    "changes",
    [
        {"min_rank_ic": None},
        {"min_percentile": 50.0},
        {"require_positive_net_return": False},
    ],
)
def test_v1_admission_gates_cannot_be_rewritten(changes):
    with pytest.raises(ValueError, match="v1 gates are frozen"):
        DiscoveryPolicy(version="alpha101-discovery-v1", **changes)


def test_gate_only_benchmark_derivation_preserves_calculations_and_parent(tmp_path):
    from research_layer.discovery.benchmark_revision import derive_benchmark
    from research_layer.discovery.study import load_benchmark

    source, output = tmp_path / "old", tmp_path / "new"
    fixture_benchmark(
        source, DiscoveryPolicy(version="alpha101-discovery-v1", min_similarity_days=3)
    )
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    old, old_policy = load_benchmark(source)
    policy = DiscoveryPolicy.model_validate(
        {
            **old_policy.model_dump(mode="json"),
            "version": "alpha101-discovery-v2",
            "min_rank_ic": None,
            "min_percentile": 50.0,
            "require_positive_net_return": False,
            "similarity_limit": None,
        }
    )
    proof = derive_benchmark(source, output, policy, 0.7)
    new, frozen = load_benchmark(output)
    assert new["rows"] == old["rows"] and new["benchmark_id"] != old["benchmark_id"]
    assert frozen.similarity_limit == 0.7 and frozen.min_rank_ic is None
    assert not frozen.require_positive_net_return and frozen.min_percentile == 50
    assert proof["metrics_recomputed"] is False
    assert proof["linked_cache_files"] + proof["copied_cache_files"] == 3
    assert before == {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    with pytest.raises(ValueError, match="new directory"):
        derive_benchmark(source, output, policy, 0.7)


@pytest.mark.parametrize("changes", [{"warmup_sessions": 300}, {"min_daily_coverage": 0.9}])
def test_gate_derivation_rejects_changes_requiring_recalculation(tmp_path, changes):
    from research_layer.discovery.benchmark_revision import derive_benchmark

    source, output = tmp_path / "old", tmp_path / "new"
    fixture_benchmark(source, DiscoveryPolicy())
    policy = DiscoveryPolicy(**changes)
    with pytest.raises(ValueError, match="freshly computed benchmark"):
        derive_benchmark(source, output, policy, 0.7)
    assert not output.exists()


def test_batch_memory_cannot_see_own_batch_or_test_records(tmp_path):
    m = Memory(tmp_path)
    m.append(
        {"phase": "development", "batch": 1, "status": "metric_rejected", "mechanism": "volume"}
    )
    m.append({"phase": "test", "batch": 0, "secret": "must not leak"})
    initial = [
        {"phase": "test", "secret": "external test"},
        {"status": "accepted", "metrics": {"test": {"rank_ic": 9}, "train": {"rank_ic": 0.01}}},
    ]
    _, before = m.snapshot(1, initial)
    assert len(before["records"]) == 1 and before["records"][0]["metrics"] == {
        "train": {"rank_ic": 0.01}
    }
    first, _ = m.snapshot(2)
    m.append({"phase": "development", "batch": 2, "status": "metric_rejected"})
    second, snap = m.snapshot(2)
    assert first == second and len(snap["records"]) == 1
    context = retrieve({"mechanism": "volume", "theme": "reversal"}, snap, {"rows": []})
    assert len(context["references"]) == 2 and context["failure"]["mechanism"] == "volume"


def fixture_benchmark(root, policy, snapshot="snapshot", prefix="prefix", validation_rank_ic=0.005):
    root.mkdir()
    base = policy.model_copy(update={"similarity_limit": None})
    write_json(root / "policy.json", base.model_dump(mode="json"))
    rows = []
    hashes = {}
    for i in range(3):
        key = f"alpha{i + 1:03}"
        data = np.random.default_rng(i).normal(size=(10, 20))
        np.save(root / (key + ".npy"), data)
        hashes[key + ".npy"] = hashlib.sha256((root / (key + ".npy")).read_bytes()).hexdigest()
        rows.append(
            {
                "factor_id": key,
                "expression": f"open*close+{i}",
                "direction": 1,
                "status": "included",
                "metrics": {
                    "validation": {"rank_ic": validation_rank_ic},
                    "train": {"rank_ic": 0.01},
                },
            }
        )
    body = {
        "benchmark_id": "benchmark-fixture",
        "policy_id": base.policy_id,
        "snapshot_id": snapshot,
        "development_fingerprint": prefix,
        "rows": rows,
        "K": 3,
    }
    body["integrity_sha256"] = digest(body)
    write_json(root / "benchmark.json", body)
    write_json(root / "signal-hashes.json", hashes)
    write_json(root / "calibration.json", {"pairs": [], "window": "train"})
    freeze_threshold(root, 0.99)


class ScriptedDiscovery:
    name = "scripted-discovery-test"

    def __init__(self):
        self.count = 0
        self.operations = []

    async def generate(self, request):
        self.operations.append(request.operation)
        p = json.loads(request.payload_json)
        op = request.operation
        if op == "discovery_scope":
            o = {"objective": "Synthetic test"}
        elif op == "discovery_seed":
            o = {
                "mechanism": "Test volume",
                "theme": "Test",
                "falsification": "Fail the frozen gates",
            }
        elif op == "discovery_knowledge":
            o = {"reference_ids": [], "interpretation": "Test", "limitations": ["Synthetic"]}
        elif op == "discovery_propose":
            self.count += 1
            o = {
                "expression": f"close+{self.count}",
                "mechanism": "Test",
                "change_rationale": "Test",
                "source_factor_ids": [],
                "control_expression": f"open+{self.count}",
                "expected_improvement": "Test",
            }
        elif op == "discovery_challenge":
            o = {"issues": []}
        elif op == "discovery_defense":
            o = {"answers": {}, "accepted_issue_ids": []}
        elif op == "discovery_design":
            o = {
                "expression": p["proposal"]["expression"],
                "control_expression": p["proposal"]["control_expression"],
                "extra_required_capabilities": [],
                "rationale": "Test",
            }
        else:
            o = {
                "action": "evaluate" if p["stage"] == "design" else "retain",
                "overruled_issue_ids": [],
                "rationale": "Test",
            }
        return ModelResponse(json.dumps(o), 1, 1)


class FakeEvaluator:
    calls = []

    def __init__(self, data_root, output, policy, final_test=False):
        self.policy = policy
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.manifest = SimpleNamespace(snapshot_id="snapshot")
        self.evidence = {"limitations": ["Synthetic"]}
        self.development_fingerprint = "prefix"
        self.final_test = final_test
        FakeEvaluator.calls.append(final_test)

    def signal(self, expr):
        seed = int(hashlib.sha256(expr.encode()).hexdigest()[:8], 16)
        return np.random.default_rng(seed).normal(size=(10, 20))

    def mask(self, phase):
        return np.ones(10, dtype=bool)

    def assess(self, expression, *, direction=None, phases=("train", "validation"), identity="x"):
        return {
            "expression": expression,
            "direction": 1 if direction is None else direction,
            "snapshot_id": "snapshot",
            "metrics": {
                s: {"rank_ic": 0.03, "net_return": 0.02, "turnover": 0.03, "comparable": True}
                for s in phases
            },
        }, self.signal(expression)


async def test_three_batch_orchestration_and_one_time_final_release(tmp_path, monkeypatch):
    from research_layer.discovery import study

    policy = DiscoveryPolicy(version="alpha101-discovery-v1", min_similarity_days=3)
    bench = tmp_path / "benchmark"
    fixture_benchmark(bench, policy)
    monkeypatch.setattr(study, "Evaluator", FakeEvaluator)
    provider = ScriptedDiscovery()
    output = tmp_path / "study"
    FakeEvaluator.calls = []
    release = await run_study("unused", bench, output, provider)
    assert provider.operations.count("discovery_seed") == 15
    assert provider.operations.count("discovery_scope") == 1
    assert len(list(output.glob("batch-*.json"))) == 3
    assert FakeEvaluator.calls == [False]
    assert release["candidates"]
    from research_layer.discovery.exchange import import_evidence

    copied = import_evidence(output / "research-evidence.zip", tmp_path / "imported-memory")
    assert copied["records_imported"] > 0
    assert (
        import_evidence(output / "research-evidence.zip", tmp_path / "imported-memory")[
            "records_imported"
        ]
        == 0
    )
    report = final_test("unused", bench, output)
    assert report["feeds_development"] is False
    # All candidate and baseline test scores tie: percentile 50 fails the fixed 60 gate.
    assert all(r["test_mark"] == "not_qualified" for r in report["candidates"])
    assert len(report["candidates"]) == len(release["candidates"])
    assert FakeEvaluator.calls == [False, True]
    with pytest.raises(ValueError, match="already released"):
        final_test("unused", bench, output)
    release["candidates"][0]["direction"] = -1
    write_json(output / "release.json", release)
    with pytest.raises(ValueError, match="modified"):
        final_test("unused", bench, output)


async def test_lane_rejects_long_formulas_before_debate_or_execution(tmp_path, monkeypatch):
    from research_layer.discovery import study

    bench, out = tmp_path / "benchmark", tmp_path / "study"
    fixture_benchmark(bench, DiscoveryPolicy(min_similarity_days=3))
    monkeypatch.setattr(study, "Evaluator", FakeEvaluator)
    provider = ScriptedDiscovery()
    result = await run_study(
        "unused",
        bench,
        out,
        provider,
        pilot=True,
        study_context={"research_theme": "Trend persistence", "max_expression_chars": 5},
    )
    assert not result["candidates"]
    assert "discovery_challenge" not in provider.operations
    assert not (out / "execution/ledgers").exists()
    proposals = [
        call["payload"]
        for path in (out / "calls").glob("*-input.json")
        if (call := json.loads(path.read_bytes()))["operation"] == "discovery_propose"
    ]
    assert proposals and all(row["max_expression_chars"] == 5 for row in proposals)
    assert all(row["research_theme"] == "Trend persistence" for row in proposals)


async def test_pilot_preserves_the_chain_and_sends_compact_measured_feedback(tmp_path, monkeypatch):
    from research_layer.discovery import study

    bench, out = tmp_path / "benchmark", tmp_path / "study"
    fixture_benchmark(bench, DiscoveryPolicy(min_similarity_days=3))
    monkeypatch.setattr(study, "Evaluator", FakeEvaluator)
    provider = ScriptedDiscovery()
    result = await run_study("unused", bench, out, provider, pilot=True)
    assert result["study_context"]["schedule"] == {"batches": 1, "candidates_per_batch": 1}
    assert len(result["candidates"]) == 1
    assert provider.operations == [
        "discovery_scope",
        "discovery_seed",
        "discovery_knowledge",
        "discovery_propose",
        "discovery_challenge",
        "discovery_review",
        "discovery_design",
        "discovery_review",
    ]
    calls = sorted((out / "calls").glob("*-input.json"))
    payload = json.loads(calls[-1].read_bytes())["payload"]
    assert payload["result"]["primary"]["validation"]["rank_ic"] == 0.03
    assert payload["result"]["control"]["validation"]["rank_ic"] == 0.03
    assert "similarity" not in payload["result"]
    assert payload["result"]["validation_rank_ic_comparison"] == {
        "train_selected_baseline_id": "alpha001",
        "primary_minus_baseline": pytest.approx(0.025),
    }
    assert payload["result"]["nearest_training_reference"]["reference_id"].startswith("alpha")
    assert "test" not in payload["policy"]
    full = json.loads((out / "results/b1-c1-r1.json").read_bytes())
    assert full["similarity"] and full["experience"]


@pytest.mark.parametrize("shortlist_only", [False, True])
async def test_described_shortlist_preserves_plan_and_registered_caveats(
    tmp_path, monkeypatch, shortlist_only
):
    from research_layer.discovery import study

    class LockedDiscovery(ScriptedDiscovery):
        async def generate(self, request):
            operation = request.operation
            if operation == "discovery_propose":
                assert request.response_type.__name__ == "FrozenProposalAssessment"
                return ModelResponse(
                    json.dumps(
                        {"source_factor_ids": [], "expected_improvement": "Test the switch"}
                    ),
                    1,
                    1,
                )
            if operation == "discovery_design":
                assert request.response_type.__name__ == "FrozenDesignAssessment"
                return ModelResponse(
                    json.dumps(
                        {
                            "rationale": "Register exact pair",
                            "caveats": ["Industry classifications are provisional."],
                        }
                    ),
                    1,
                    1,
                )
            return await super().generate(request)

    bench, out = tmp_path / "benchmark", tmp_path / "study"
    fixture_benchmark(bench, DiscoveryPolicy(horizon=20, min_rank_ic=0.02, min_similarity_days=3))
    monkeypatch.setattr(study, "Evaluator", FakeEvaluator)
    prior = {
        "theme": "Frozen branch",
        "expression": "where(market_move_scaled(20,126)<-1,rank(-ret(close,20)),rank(-close))",
        "control_expression": "rank(-close)",
        "mechanism": "Switch between weakness and price ranks.",
        "ablation": "Remove the market-state switch.",
        "validation_informed_round": True,
    }
    provider = LockedDiscovery()
    result = await run_study(
        "unused",
        bench,
        out,
        provider,
        pilot=not shortlist_only,
        training_shortlist=[prior],
        stop_on_target=not shortlist_only,
        study_context={"shortlist_only": shortlist_only},
    )
    assert provider.operations.count("discovery_seed") == 1
    (measured,) = result["candidates"]
    assert measured["expression"] == prior["expression"]
    assert measured["control_expression"] == prior["control_expression"]
    assert measured["mechanism"] == prior["mechanism"]
    assert result["study_context"]["validation_informed_development"] is True
    plan = json.loads((out / "plans" / "b1-c1-r1.json").read_bytes())
    assert plan["design"]["extra_required_capabilities"] == []
    assert "Industry classifications are provisional." in plan["design"]["rationale"]


async def test_bad_role_output_isolated_to_its_candidate_slot(tmp_path, monkeypatch):
    from research_layer.discovery import study

    class FailsFirstProposal(ScriptedDiscovery):
        async def generate(self, request):
            payload = json.loads(request.payload_json)
            if request.operation == "discovery_propose" and payload["candidate_id"] == "b1-c1-r1":
                raise InvalidResponse("first proposal cannot be decoded")
            return await super().generate(request)

    bench, out = tmp_path / "benchmark", tmp_path / "study"
    fixture_benchmark(bench, DiscoveryPolicy(min_similarity_days=3))
    monkeypatch.setattr(study, "Evaluator", FakeEvaluator)
    result = await run_study("unused", bench, out, FailsFirstProposal())
    assert len(result["candidates"]) == 14
    record = next(r for r in Memory(out / "memory").records() if r["candidate_id"] == "b1-c1-r1")
    assert record["status"] == "technical_failure"


async def test_v2_full_workflow_and_test_mark_allow_negative_reported_metrics(
    tmp_path, monkeypatch
):
    from research_layer.discovery import study

    class NegativeEvaluator(FakeEvaluator):
        def assess(self, *args, **kwargs):
            result, values = super().assess(*args, **kwargs)
            for metrics in result["metrics"].values():
                metrics.update(rank_ic=-0.001, net_return=-0.02)
            return result, values

    bench, output = tmp_path / "benchmark", tmp_path / "study"
    fixture_benchmark(bench, DiscoveryPolicy(min_similarity_days=3), validation_rank_ic=-0.005)
    monkeypatch.setattr(study, "Evaluator", NegativeEvaluator)
    context = {"final_window_kind": "historical_review", "independent_final_test": False}
    release = await run_study("unused", bench, output, ScriptedDiscovery(), study_context=context)
    assert release["candidates"]
    assert release["policy"]["min_rank_ic"] is None
    assert release["policy"]["require_positive_net_return"] is False
    assert all(r["quality"]["passed"] for r in release["candidates"])
    report = final_test("unused", bench, output)
    assert (
        release["study_context"]
        == report["study_context"]
        == {
            **context,
            "schedule": {"batches": 3, "candidates_per_batch": 5},
            "pilot": False,
        }
    )
    assert all("factor_id" in row for row in report["baselines"])
    assert report["feeds_development"] is False
    assert all(r["test_mark"] == "qualified" for r in report["candidates"])
    assert all(
        r["percentile"] == 50 and r["metrics"]["test"]["net_return"] < 0
        for r in report["candidates"]
    )


class ControlRepairDiscovery(ScriptedDiscovery):
    def __init__(self):
        super().__init__()
        self.slot = None
        self.first_proposals = []
        self.first_design_reviews = []

    async def generate(self, request):
        payload = json.loads(request.payload_json)
        operation = request.operation
        if operation == "discovery_seed":
            self.slot = payload["slot"]
        body = None
        if self.slot == "b1-c1":
            if operation == "discovery_propose":
                self.first_proposals.append(payload)
                body = {
                    "expression": "close+1001",
                    "mechanism": "A fixed primary hypothesis with an isolated control repair.",
                    "change_rationale": "Correct the control, preserving the primary signal.",
                    "source_factor_ids": [],
                    "control_expression": "open+1001"
                    if payload["revision"] == 1
                    else "volume+1001",
                    "expected_improvement": "Untested; use the registered assessment.",
                }
            elif operation == "discovery_challenge":
                body = {
                    "issues": [
                        {
                            "issue_id": "control",
                            "concern": "Repair only the control.",
                            "blocking": True,
                            "required_capability": "ablation",
                        }
                    ]
                    if payload["proposal"]["control_expression"] == "open+1001"
                    else []
                }
            elif operation == "discovery_defense":
                ids = [issue["issue_id"] for issue in payload["challenge"]["issues"]]
                body = {
                    "answers": {key: "Correct the control in the next revision." for key in ids},
                    "accepted_issue_ids": ids,
                }
            elif operation == "discovery_review" and payload["stage"] == "design":
                self.first_design_reviews.append(payload)
                body = {
                    "action": "revise" if payload["challenge"]["issues"] else "evaluate",
                    "overruled_issue_ids": [],
                    "rationale": "Use the registered control.",
                }
        if body is None:
            return await super().generate(request)
        self.operations.append(operation)
        return ModelResponse(json.dumps(body), 1, 1)


async def test_control_only_revision_is_assessed_with_full_feedback_and_actual_budget(
    tmp_path, monkeypatch
):
    from research_layer.discovery import study

    bench = tmp_path / "benchmark"
    fixture_benchmark(bench, DiscoveryPolicy(min_similarity_days=3))
    monkeypatch.setattr(study, "Evaluator", FakeEvaluator)
    provider = ControlRepairDiscovery()
    output = tmp_path / "study"
    await run_study("unused", bench, output, provider)
    result = json.loads((output / "results/b1-c1-r2.json").read_bytes())
    assert result["status"] == "eligible"
    assert result["expression"] == "close+1001"
    assert result["control_expression"] == "volume+1001"
    assert len(provider.first_proposals) == 2
    feedback = provider.first_proposals[1]["feedback"]
    assert feedback["challenge"]["issues"][0]["issue_id"] == "control"
    assert feedback["defense"]["accepted_issue_ids"] == ["control"]
    assert feedback["design_review"]["action"] == "revise"
    assert [p["remaining_revisions"] for p in provider.first_design_reviews] == [2, 1]
    assert [p["revision"] for p in provider.first_design_reviews] == [1, 2]
    assert provider.operations.count("discovery_seed") == 15


async def test_distinct_initial_slots_cannot_repeat_primary_with_different_controls(
    tmp_path, monkeypatch
):
    from research_layer.discovery import study

    class RepeatedPrimary(ScriptedDiscovery):
        async def generate(self, request):
            if request.operation != "discovery_propose":
                return await super().generate(request)
            self.operations.append(request.operation)
            self.count += 1
            return ModelResponse(
                json.dumps(
                    {
                        "expression": "close+1001",
                        "mechanism": "Same primary hypothesis.",
                        "change_rationale": "A different control cannot create a new primary.",
                        "source_factor_ids": [],
                        "control_expression": f"open+{2000 + self.count}",
                        "expected_improvement": "Untested.",
                    }
                ),
                1,
                1,
            )

    bench = tmp_path / "benchmark"
    fixture_benchmark(bench, DiscoveryPolicy(min_similarity_days=3))
    monkeypatch.setattr(study, "Evaluator", FakeEvaluator)
    provider = RepeatedPrimary()
    output = tmp_path / "study"
    release = await run_study("unused", bench, output, provider)
    assert len(release["candidates"]) == 1
    assert provider.operations.count("discovery_seed") == 15
    assert provider.operations.count("discovery_challenge") == 1
    failures = [
        r for r in Memory(output / "memory").records() if r.get("status") == "technical_failure"
    ]
    assert len(failures) == 42
    assert len(list(output.joinpath("results").glob("*.json"))) == 1


@pytest.mark.parametrize("accepted,overruled", [(True, True), (True, False), (False, False)])
async def test_evaluate_with_unresolved_blocking_issue_requires_semantic_repair(
    runtime_factory, accepted, overruled
):
    class Provider:
        name = "semantic-repair-test"

        def __init__(self):
            self.calls = 0

        async def generate(self, request):
            self.calls += 1
            return ModelResponse(
                json.dumps(
                    {
                        "action": "evaluate" if self.calls == 1 else "revise",
                        "overruled_issue_ids": ["guard"] if self.calls == 1 and overruled else [],
                        "rationale": "The registered formula does not implement the promised edit.",
                    }
                ),
                1,
                1,
            )

    provider = Provider()
    runtime = runtime_factory(provider)
    ruling = await DiscoveryAgents(runtime).invoke(
        "discovery_review",
        {
            "stage": "design",
            "revision": 2,
            "remaining_revisions": 1,
            "challenge": {"issues": [{"issue_id": "guard", "blocking": True}]},
            "defense": {"accepted_issue_ids": ["guard"] if accepted else []},
        },
        Review,
    )
    assert ruling.action == "revise"
    assert provider.calls == 2
    first = json.loads((runtime.audit.directory / "calls/0001-output.json").read_bytes())
    assert first["action"] == "evaluate"


def test_imported_development_failure_keeps_diagnosis_without_test_metrics(tmp_path):
    memory = Memory(tmp_path)
    failure = {
        "phase": "development",
        "status": "insufficient",
        "expression": "close",
        "development_as_of": "2022-12-01",
        "rationale": "Guard missing from registered formula.",
        "unresolved": ["guard"],
        "error": "Design cannot proceed.",
        "challenge": {"issues": [{"issue_id": "guard", "blocking": True}]},
        "defense": {"accepted_issue_ids": ["guard"]},
        "design_review": {"action": "revise"},
        "metrics": {"train": {"rank_ic": 0.01}, "test": {"secret": "locked"}},
    }
    _, snapshot = memory.snapshot(1, [failure, {"phase": "test", "secret": "locked"}])
    (record,) = snapshot["records"]
    for field in ("rationale", "unresolved", "error", "challenge", "defense", "design_review"):
        assert record[field] == failure[field]
    assert record["metrics"] == {"train": {"rank_ic": 0.01}}


def test_web_continuation_identifies_reused_execution_without_exposing_full_metadata(tmp_path):
    from research_layer.discovery.web import overview

    artifacts = tmp_path / "artifacts/discovery"
    write_json(artifacts / "studies/study-002/study.json", {"status": "running", "accepted": []})
    write_json(
        artifacts / "logs/study-002-resume.json",
        {
            "source_study": r"D:\project\studies\study-001",
            "replayed_validated_responses": 12,
            "internal_extra": "not part of the public overview",
        },
    )
    body = overview(tmp_path)
    assert body["studies"][0]["continuation"] == {
        "source_study": "study-001",
        "replayed_responses": 12,
    }
    assert "not part of the public overview" not in json.dumps(body)


def test_real_ledger_adapter_and_prefix_guard(tmp_path):
    root = tmp_path / "data"
    (root / PRICE_DIR).mkdir(parents=True)
    dates = []
    day = date(2017, 1, 2)
    while day <= date(2023, 6, 30):
        if day.weekday() < 5:
            dates.append(day)
        day += timedelta(days=1)
    with (root / SPY_FILE).open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["DlyCalDt"])
        w.writerows([[d.isoformat()] for d in dates])
    with (root / MEMBERSHIP_FILE).open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["permno", "start_date", "end_date"])
        w.writerows([[i, "2017-01-02", "2023-06-30"] for i in range(1, 21)])
    for i in range(1, 21):
        with (root / PRICE_DIR / f"s{i}.csv").open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                ["DATE", "Adj_Open", "Adj_High", "Adj_Low", "Adj_Close", "Adj_Volume", "Adj_MktCap"]
            )
            for t, d in enumerate(dates):
                close = 50 + i + 0.01 * t + np.sin(t / 10 + i)
                w.writerow(
                    [
                        d.strftime("%Y%m%d"),
                        close,
                        close + 1,
                        close - 1,
                        close + 0.1,
                        1000 + i,
                        1e6 * i,
                    ]
                )
    p = DiscoveryPolicy(
        train={"start": "2018-01-01", "end": "2020-12-01"},
        validation={"start": "2021-01-01", "end": "2022-12-01"},
        test={"start": "2023-01-01", "end": "2023-06-30"},
    )
    e = Evaluator(root, tmp_path / "out", p)
    result, _ = e.assess("-return(close,5)")
    assert result["metrics"]["validation"]["comparable"]
    assert result["metrics"]["validation"]["rank_ic_ir"] is not None
    assert (tmp_path / "out/ledgers/candidate/validation/trades.json").exists()
    h20 = Evaluator(root, tmp_path / "out-20d", p.model_copy(update={"horizon": 20}))
    long_formula = "+".join(["rank(-ret(close,5))"] * 19)
    assert len(long_formula) > 300
    long_result, _ = h20.assess(long_formula, identity="long-formula")
    assert long_result["metrics"]["validation"]["comparable"]
    assert (tmp_path / "out-20d/ledgers/long-formula/validation/trades.json").exists()
    # The new interpreter preserves the old core on a shared input universe.
    from execution_layer.dsl import compile_formula
    from execution_layer.dsl import evaluate as legacy_evaluate

    original = legacy_evaluate(compile_formula("-return(close,5)"), e.panel)
    matrix = e.signal("-return(close,5)")
    for j, a in enumerate(e.assets):
        expected = np.array(original[a], dtype=float)
        np.testing.assert_allclose(matrix[e.common[:, j], j], expected[e.common[:, j]])
    # Cross-sectional intermediates may use valid pre-evaluation history before the common mask.
    ranked = "mean(rank(close),5)"
    original = legacy_evaluate(compile_formula(ranked), e.panel)
    matrix = e.signal(ranked)
    for j, a in enumerate(e.assets):
        expected = np.array(original[a], dtype=float)
        np.testing.assert_allclose(matrix[e.common[:, j], j], expected[e.common[:, j]])
    with pytest.raises(ValueError, match="locked"):
        e.assess("close", phases=("test",))
    test = Evaluator(root, tmp_path / "test", p, final_test=True)
    assert e.development_fingerprint == test.development_fingerprint
