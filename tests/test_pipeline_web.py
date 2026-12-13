import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from research_layer import factors
from research_layer.discovery import study_records
from research_layer.discovery.pipeline_web import list_studies, study_detail
from research_layer.web import Handler


def write(root: Path, name: str, payload: dict) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def archived_study(root: Path) -> Path:
    study = root / "study-fixture"
    write(study, "study.json", {"status": "development_complete"})
    write(study, "implementation.json", {"model": "z-ai/glm-5.3-flash"})
    policy = {"horizon": 20, "min_rank_ic": 0.05, "test": {"start": "2023-01-01"}}
    write(study, "policy.json", policy)
    write(
        study,
        "release.json",
        {
            "freeze_id": "release-1",
            "policy": policy,
            "candidates": [
                {
                    "candidate_id": "b1-c1-r1",
                    "expression": "rank(close)",
                    "direction": 1,
                    "quality": {"passed": True},
                    "metrics": {"validation": {"rank_ic": 0.0584}},
                }
            ],
        },
    )
    write(
        study,
        "final-test/report.json",
        {
            "freeze_id": "release-1",
            "study_context": {"independent_final_test": False},
            "candidates": [
                {
                    "candidate_id": "b1-c1-r1",
                    "test_mark": "not_qualified",
                    "metrics": {"test": {"rank_ic": -0.0094}},
                }
            ],
        },
    )
    return study


def test_pipeline_projects_frozen_review_and_labeled_calls(tmp_path):
    study = archived_study(tmp_path)
    secret = "f" * 32
    write(study, "calls/0002-input.json", {"payload": {"stage": "execution"}, "system": secret})
    write(study, "calls/0002-output.json", {"rationale": f"Checked the ledger. {secret}"})
    events = [
        {
            "event": "call_started",
            "call_id": 1,
            "operation": "discovery_scope",
            "provider_settings": {"response_mode": "verified_replay", "api_key": secret},
        },
        {"event": "call_finished", "call_id": 1, "status": "succeeded", "observed_tokens": 800},
        {
            "event": "call_started",
            "call_id": 2,
            "operation": "discovery_review",
            "provider_settings": {"response_mode": "live"},
        },
        {"event": "call_finished", "call_id": 2, "status": "succeeded", "observed_tokens": 100},
    ]
    (study / "events.jsonl").write_text(
        "\n".join(json.dumps(event) for event in events) + '\n{"event":'
    )

    assert list_studies(tmp_path)["default_id"] == study.name
    detail = study_detail(tmp_path, study.name)
    assert not detail["independent_review"]
    assert detail["call_counts"] == {"live": 1, "live_tokens": 100, "replayed": 1, "recorded": 0}
    assert detail["calls"]["backtest"]["items"][0]["note"] == "Checked the ledger. [redacted]"
    assert secret not in json.dumps(detail)
    candidate = detail["candidates"][0]
    assert candidate["validation_passed"]
    assert candidate["later"]["rank_ic"] == -0.0094
    assert candidate["decision"] == "withheld"


def test_pipeline_only_projects_supplement_for_its_frozen_study(tmp_path):
    study = archived_study(tmp_path)
    report = {
        "freeze_id": "another-release",
        "candidates": {
            "b1-c1-r1": {"status": "measured", "simple_baseline": {"id": "reversal-5d"}}
        },
    }
    write(study, "supplemental-diagnostics.json", report)
    assert study_detail(tmp_path, study.name)["candidates"][0]["diagnostics"] is None
    write(study, "supplemental-diagnostics.json", {**report, "freeze_id": "release-1"})
    diagnostic = study_detail(tmp_path, study.name)["candidates"][0]["diagnostics"]
    assert diagnostic["source"] == "retrospective"
    assert diagnostic["simple_baseline"]["id"] == "reversal-5d"


def test_pipeline_ignores_mismatched_release_and_unrelated_directories(tmp_path):
    study = archived_study(tmp_path)
    write(study, "final-test/report.json", {"freeze_id": "another-release"})
    (tmp_path / "linked").symlink_to(study, target_is_directory=True)
    candidate = study_detail(tmp_path, study.name)["candidates"][0]
    assert candidate["decision"] == "pending_review"
    assert candidate["later"]["rank_ic"] is None
    assert study_detail(tmp_path, "linked") is None
    assert study_detail(tmp_path, "../study-fixture") is None


def test_pipeline_exposes_relative_validation_target(tmp_path):
    study = archived_study(tmp_path)
    write(study, "policy.json", {"horizon": 5, "min_rank_ic": None, "min_percentile": 50})
    summary = list_studies(tmp_path)["studies"][0]
    detail = study_detail(tmp_path, study.name)
    for row in (summary, detail):
        assert row["target"] is None
        assert row["min_percentile"] == 50


def test_batch_progress_counts_proposals_and_gate_outcomes_once(tmp_path):
    study = tmp_path / "live-study"
    write(study, "study-context.json", {"schedule": {"batches": 3}})
    write(study, "study.json", {"status": "running", "batch": 2, "slot": 1, "revision": 2})
    write(study, "batch-1.json", {"selected": ["b1-c1-r1"]})
    for key, status in (
        ("b1-c1-r1", "eligible"),
        ("b1-c2-r1", "redundant"),
        ("b2-c1-r1", "eligible"),
    ):
        write(
            study,
            f"results/{key}.json",
            {
                "candidate_id": key,
                "status": status,
                "metrics": {"validation": {"rank_ic": 0.02}},
                "quality": {"passed": True},
            },
        )
    events = []
    for call_id in (1, 2):
        write(study, f"calls/{call_id:04d}-input.json", {"payload": {"candidate_id": "b2-c1-r2"}})
        events.extend(
            [
                {"event": "call_started", "call_id": call_id, "operation": "discovery_propose"},
                {"event": "call_finished", "call_id": call_id, "status": "succeeded"},
            ]
        )
    (study / "events.jsonl").write_text("\n".join(json.dumps(event) for event in events))
    progress = study_detail(tmp_path, study.name)["batch_progress"]
    assert (progress["planned"], progress["completed"], progress["current"]) == (3, 1, 2)
    assert (progress["slot"], progress["revision"]) == (1, 2)
    assert (progress["proposed"], progress["measured"], progress["qualified"]) == (4, 3, 2)
    assert progress["selected"] == 1
    assert progress["batches"] == [
        dict(
            number=1,
            status="complete",
            proposed=2,
            measured=2,
            qualified=1,
            selected=1,
            initial_candidates=None,
        ),
        dict(
            number=2,
            status="running",
            proposed=2,
            measured=1,
            qualified=1,
            selected=0,
            initial_candidates=None,
        ),
    ]


@pytest.mark.parametrize("later", [-0.0094, 0, 0.0291])
def test_admission_rejects_score_decay_without_modifying_library(tmp_path, later):
    library = tmp_path / "library.json"
    entry = {
        "factor_id": "new-factor",
        "windows": {"validation": {"rank_ic": 0.0584}, "decay": {"rank_ic": later}},
    }
    with pytest.raises(factors.AdmissionRejected, match="RankIC"):
        factors.add(library, entry)
    assert not library.exists()

    entry["windows"]["decay"]["rank_ic"] = 0.0584 / 2
    _, created = factors.add(library, entry)
    assert created


def test_admission_uses_archived_evidence_when_resaving_same_formula(tmp_path, monkeypatch):
    studies = tmp_path / "studies"
    archived_study(studies)
    monkeypatch.setattr(study_records, "STUDIES_ROOT", studies)
    library = tmp_path / "library.json"
    entry = {
        "factor_id": "same-formula",
        "expression": "rank(close)",
        "direction": "positive",
        "horizon_days": 20,
    }
    with pytest.raises(factors.AdmissionRejected, match="zero or below"):
        factors.add(library, entry)
    assert not library.exists()


def test_workbench_routes_serve_archives_and_reject_a_library_write(tmp_path, monkeypatch):
    studies, runs = tmp_path / "studies", tmp_path / "runs"
    study = archived_study(studies)
    monkeypatch.setattr(study_records, "STUDIES_ROOT", studies)
    write(
        runs / "sandbox-run",
        "plans/plan-1.json",
        {
            "plan_id": "plan-1",
            "holding_period_days": 20,
            "factor": {"conceptual_expression": "rank(close)", "direction": "positive"},
        },
    )
    library = tmp_path / "library.json"
    handler = type("WorkbenchHandler", (Handler,), {"runs_root": runs, "factor_library": library})
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            for uri in ("/api/pipeline", f"/api/pipeline/{study.name}", "/api/runs/sandbox-run"):
                connection.request("GET", uri)
                response = connection.getresponse()
                assert response.status == 200
                assert json.loads(response.read())
            connection.request(
                "POST",
                "/api/factors",
                json.dumps({"run_id": "sandbox-run", "plan_id": "plan-1"}),
                {"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            assert response.status == 422
            assert "RankIC" in json.loads(response.read())["error"]
            assert not library.exists()
        finally:
            connection.close()
            server.shutdown()
            worker.join()
