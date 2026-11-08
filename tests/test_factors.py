"""The factor library persists metrics and provenance across run cleanup."""

import json
from pathlib import Path

from research_layer import factors


def write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def make_run(root: Path) -> Path:
    run = root / "run-a"
    write(
        run / "plans" / "plan-1.json",
        {
            "plan_id": "plan-1",
            "research_id": "demo",
            "holding_period_days": 21,
            "universe": "S&P 500",
            "snapshot_id": "snapshot-1",
            "factor": {
                "conceptual_expression": "rank(-return(close, 21))",
                "direction": "positive",
                "lookback_days": 21,
            },
        },
    )
    write(
        run / "sandbox" / "plan-1.json",
        {
            "window": {"start": "2018-01-01", "end": "2021-12-01"},
            "n_signal_dates": 987,
            "mean_coverage": 0.997,
            "metrics": {
                "rank_ic": 0.0232,
                "ic_ir": 0.11,
                "quantile_spread": 0.0077,
                "net_quantile_spread": 0.0047,
                "monotonicity": 0.9,
            },
            "yearly_rank_ic": {"2018": 0.03, "2020": -0.04},
        },
    )
    return run


def test_factor_identity_is_content_based():
    first = factors.factor_id("rank(-return(close, 21))", "positive", 21)
    second = factors.factor_id("rank(-return(close, 21))", "positive", 21)
    assert first == second
    assert first.startswith("f-")


def test_add_update_and_remove(tmp_path):
    run = make_run(tmp_path)
    library = tmp_path / "factor_library.json"
    entry = factors.from_run(run, "plan-1", name="Reversal", notes="first")
    assert entry["metrics"]["rank_ic"] == 0.0232
    assert entry["lookback_days"] == 21
    assert entry["validation"] is None or isinstance(entry["validation"], str)
    saved, created = factors.add(library, entry)
    assert created is True
    assert factors.load(library)["factors"][0]["name"] == "Reversal"

    updated = factors.from_run(run, "plan-1", name="Reversal v2", status="promising")
    saved, created = factors.add(library, updated)
    assert created is False
    data = factors.load(library)
    assert len(data["factors"]) == 1
    assert data["factors"][0]["status"] == "promising"
    assert factors.remove(library, saved["factor_id"]) is True
    assert factors.load(library)["factors"] == []


def test_unknown_plan_is_rejected(tmp_path):
    run = make_run(tmp_path)
    try:
        factors.from_run(run, "missing")
    except KeyError as exc:
        assert "missing" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("missing plan must fail")


def test_screen_rejects_non_tier_holding():
    import pytest

    with pytest.raises(ValueError, match="holding"):
        factors.screen("close", name="bad", holding=7)


def test_train_first_thresholds():
    assert factors.screen_passes(0.05, 0.03)
    assert not factors.screen_passes(0.049, 0.05)
    assert not factors.screen_passes(0.06, 0.029)
