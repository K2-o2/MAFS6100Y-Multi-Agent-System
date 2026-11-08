"""Tests for the read-only workbench API: summaries, transcript, matrix and static data."""

import json
from pathlib import Path

from research_layer import web


def write(path: Path, payload: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def make_run(root: Path) -> Path:
    run = root / "demo-run"
    write(
        run / "request.json",
        {
            "research_id": "demo",
            "question": "Does reversal survive costs?",
            "universe": "S&P 500",
            "research_as_of": "2021-12-01",
        },
    )
    write(
        run / "result.json",
        {
            "status": "plans_ready",
            "stop_reason": "converged",
            "model": "deepseek-flash",
            "charged_tokens": 300,
            "plans": [],
            "reviews": [
                {
                    "round_number": 1,
                    "hypothesis": {"hypothesis_id": "h1"},
                    "challenge": {"hypothesis_id": "h1", "verdict": "revise", "issues": []},
                    "decision": {
                        "hypothesis_id": "h1",
                        "action": "revise",
                        "rulings": [{"issue_id": "i1", "ruling": "sustained", "rationale": "x"}],
                        "resolved_issue_ids": [],
                    },
                },
                {
                    "round_number": 2,
                    "hypothesis": {"hypothesis_id": "h1", "revision": 2},
                    "challenge": {"hypothesis_id": "h1", "verdict": "pass", "issues": []},
                    "decision": {
                        "hypothesis_id": "h1",
                        "action": "advance",
                        "rulings": [{"issue_id": "i2", "ruling": "sustained", "rationale": "y"}],
                        "resolved_issue_ids": ["i1"],
                    },
                },
            ],
            "ledgers": [
                {
                    "hypothesis_id": "h1",
                    "issues": [
                        {
                            "issue": {
                                "issue_id": "i1",
                                "category": "economic",
                                "severity": "blocking",
                                "concern": "A confined concern.",
                            },
                            "status": "resolved",
                            "first_round": 1,
                            "repeats": 0,
                        },
                        {
                            "issue": {
                                "issue_id": "i2",
                                "category": "cost",
                                "severity": "test_required",
                                "concern": "A cost concern.",
                            },
                            "status": "sustained",
                            "first_round": 2,
                            "repeats": 0,
                        },
                    ],
                }
            ],
        },
    )
    (run / "events.jsonl").write_text(
        "\n".join(
            json.dumps(event)
            for event in (
                {"event": "research_started", "timestamp_utc": "2026-01-01T00:00:00+00:00"},
                {
                    "event": "call_finished",
                    "call_id": 1,
                    "role": "C4",
                    "operation": "challenge",
                    "status": "succeeded",
                    "charged_tokens": 120,
                    "elapsed_seconds": 2.5,
                    "model": "deepseek-flash",
                },
            )
        )
        + "\n",
        encoding="utf-8",
    )
    write(
        run / "calls" / "0001-input.json",
        {
            "role": "C4",
            "operation": "challenge",
            "payload": {"round": 1, "hypothesis": {"hypothesis_id": "h1"}},
        },
    )
    write(
        run / "calls" / "0001-output.json",
        {
            "verdict": "revise",
            "issues": [
                {
                    "issue_id": "i1",
                    "category": "economic",
                    "severity": "blocking",
                    "concern": "A confined concern.",
                    "required_test": "Test it.",
                }
            ],
        },
    )
    return run


def test_summary_and_detail(tmp_path):
    run = make_run(tmp_path)
    summary = web.summarize(run)
    assert summary["status"] == "plans_ready"
    assert summary["calls"] == 1
    assert summary["tokens"] == 300
    detail = web.detail(run)
    assert detail["request"]["question"] == "Does reversal survive costs?"
    assert len(detail["transcript"]) == 1
    assert detail["transcript"][0]["kind"] == "challenge"
    assert detail["transcript"][0]["round"] == 1


def test_matrix_tracks_resolution_and_first_round(tmp_path):
    run = make_run(tmp_path)
    block = web.detail(run)["matrix"][0]
    rows = {row["issue_id"]: row for row in block["issues"]}
    assert rows["i1"]["cells"] == ["sustained", "resolved"]
    assert rows["i2"]["cells"] == ["", "sustained"]
    assert rows["i2"]["first_round"] == 2


def test_benchmarks_are_listed(tmp_path):
    write(
        tmp_path / "bench-a" / "benchmark.json", {"provider": "deepseek", "seeds": 8, "passed": 7}
    )
    rows = web.benchmarks(tmp_path)
    assert rows[0]["id"] == "bench-a"
    assert rows[0]["passed"] == 7


def test_handler_configuration_accepts_paths(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    handler = type(
        "Handler",
        (web.Handler,),
        {"runs_root": tmp_path, "data_root": tmp_path, "web_dist": dist},
    )
    assert handler.runs_root == tmp_path
