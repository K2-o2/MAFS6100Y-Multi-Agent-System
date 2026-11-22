import json

from research_layer.workflow_trace import build_trace


def test_unreached_stages_and_no_raw_prompts_for_inconclusive_research(tmp_path):
    calls = tmp_path / "calls"
    calls.mkdir()
    (calls / "0001-input.json").write_text(
        json.dumps(
            {
                "operation": "chair_brief",
                "role": "C1",
                "system": "private system prompt",
                "payload": {"request": {"question": "test"}, "private": "omit this"},
            }
        )
    )
    (calls / "0001-output.json").write_text('{"objective":"test"}')
    trace = build_trace(tmp_path, {"mode": "hkust", "status": "stopped"}, [], [], [])
    assert not trace["is_demo"] and trace["factor"] is None
    assert trace["stages"][0]["status"] == "completed"
    assert all(stage["status"] == "unreached" for stage in trace["stages"][1:])
    assert "private system prompt" not in json.dumps(trace)
    assert "omit this" not in json.dumps(trace)


def test_c6_failure_does_not_invent_c7_execution(tmp_path):
    details = [
        {
            "assessment": {"verdict": "invalid", "failure": {"code": "missing"}},
            "c7_executed": False,
            "decision": None,
            "attempt": {"plan_id": "p", "registration_id": "r"},
        }
    ]
    execution = [{"output": {"kind": "failed"}}]
    trace = build_trace(tmp_path, {"mode": "hkust", "status": "stopped"}, details, [], execution)
    assert trace["stages"][5]["status"] == "failed"
    assert trace["stages"][6]["status"] == "unreached"
    assert trace["stages"][6]["records"] == []


def test_factor_title_tracks_frozen_plan_in_multiple_candidate_history(tmp_path):
    calls = tmp_path / "calls"
    calls.mkdir()
    hypotheses = [
        {
            "hypothesis_id": f"h{i}",
            "revision": 1,
            "title": f"candidate {i}",
            "holding_period_days": 5,
            "direction": "positive",
            "conceptual_expression": "-return(close, 5)",
        }
        for i in (1, 2)
    ]
    plan = {
        "plan_id": "p1",
        "hypothesis_id": "h1",
        "revision": 1,
        "holding_period_days": 5,
        "factor": {"conceptual_expression": "-return(close, 5)", "direction": "positive"},
    }
    for index, operation, output in [
        (1, "hypotheses", {"hypotheses": hypotheses}),
        (2, "design", plan),
    ]:
        (calls / f"{index:04d}-input.json").write_text(json.dumps({"operation": operation}))
        (calls / f"{index:04d}-output.json").write_text(json.dumps(output))
    trace = build_trace(tmp_path, {"mode": "hkust", "status": "stopped"}, [], [], [])
    assert trace["factor"]["title"] == "candidate 1"
