import json

import pytest

from execution_layer.demo import run_demo
from research_layer.history import HistoryIndex, expression_key


def test_formal_demo_is_deduplicated_and_kept_technical(tmp_path):
    output = tmp_path / "demo"
    run_demo(output, code_commit="a" * 40, code_dirty=True, metrics_only=True)
    index = HistoryIndex(tmp_path / "index.sqlite3")
    db = output / "store/research.sqlite3"
    original = db.read_bytes()
    first = index.refresh([output])
    assert not first["errors"]
    second = index.refresh([output])
    assert not second["errors"] and not second["changes"].get("inserted")
    assert db.read_bytes() == original
    entries = index.query()
    assert all(row["use_scope"] == "technical_only" for row in entries)
    assert not index.query(status="accepted")
    assert index.query(status="insufficient")[0]["metrics"]["train"]["rank_ic"] is not None
    # Artifact corruption quarantines old results instead of treating them as factor rejection.
    blob = next((output / "store/artifacts").iterdir())
    blob.write_bytes(b"corrupt")
    assert index.refresh([output])["errors"]
    assert all(row["status"] == "source_invalid" for row in index.query())


def test_legacy_candidate_does_not_become_success_or_leak_decay(tmp_path):
    source = tmp_path / "factors.json"
    source.write_text(
        json.dumps(
            {
                "factors": [
                    {
                        "factor_id": "f1",
                        "expression": "-return(close,5)",
                        "status": "candidate",
                        "windows": {"decay": {"rank_ic": 0.9}},
                        "notes": "Secret holdout performance",
                    }
                ]
            }
        )
    )
    before = source.read_bytes()
    index = HistoryIndex(tmp_path / "index.sqlite3")
    result = index.refresh([], library=source)
    assert result["summary"] == {"legacy_exploratory": 1}
    row = index.query()[0]
    assert row["metrics"] == {} and row["holdout_exposure_unknown"]
    assert "Secret" not in json.dumps(row) and "0.9" not in json.dumps(row)
    assert source.read_bytes() == before
    source.write_text("invalid JSON")
    assert index.refresh([], library=source)["errors"]
    assert index.summary() == {"source_invalid": 1}


def test_ast_key_normalizes_whitespace_not_sign_or_horizon():
    assert expression_key("-return(close,5)") == expression_key("-return( close, 5 )")
    assert expression_key("-return(close,5)") != expression_key("return(close,5)")
    assert expression_key("-return(close,5)") != expression_key("-return(close,10)")
    assert not expression_key("unknown(close)")[1]


def test_unrelated_database_is_not_initialized(tmp_path):
    import sqlite3

    path = tmp_path / "other.sqlite3"
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE private_data (value TEXT)")
    with pytest.raises(ValueError, match="unrelated"):
        HistoryIndex(path)


def test_rejected_preplan_hypothesis_is_searchable(tmp_path):
    import asyncio

    from research_layer.contracts import HypothesisBatch
    from research_layer.mock import MockProvider
    from research_layer.runtime import ModelRequest
    from research_layer.sample import sample_evidence, sample_request

    run = tmp_path / "run"
    (run / "calls").mkdir(parents=True)
    request = sample_request()
    (run / "request.json").write_text(request.model_dump_json())
    (run / "workflow.json").write_text('{"status":"stopped","stop_reason":"no_viable_hypothesis"}')
    payload = {
        "brief": {"brief_id": "b1"},
        "evidence": sample_evidence().model_dump(mode="json"),
        "max_hypotheses": 1,
    }
    response = asyncio.run(
        MockProvider().generate(
            ModelRequest("C3", "hypotheses", "", json.dumps(payload), HypothesisBatch, 4096)
        )
    )
    (run / "calls/0001-input.json").write_text('{"operation":"hypotheses"}')
    (run / "calls/0001-output.json").write_text(response.content)
    (run / "calls/0002-input.json").write_text('{"operation":"chair_decision"}')
    (run / "calls/0002-output.json").write_text(
        json.dumps(
            {
                "decisions": [
                    {
                        "hypothesis_id": "h-1",
                        "revision": 1,
                        "action": "reject",
                        "rationale": "Irreparable design issue",
                        "rulings": [],
                    }
                ]
            }
        )
    )
    index = HistoryIndex(tmp_path / "index.sqlite3")
    assert not index.refresh([run])["errors"]
    assert index.query(status="research_rejected")[0]["expression"]
    assert (
        index.query(status="research_rejected")[0]["debate_records"][0]["record"]["rationale"]
        == "Irreparable design issue"
    )
    (run / "calls/0002-output.json").write_text("invalid JSON")
    assert index.refresh([run])["errors"]
    assert index.summary() == {"source_invalid": 1}
