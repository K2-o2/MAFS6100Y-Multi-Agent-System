import json
import re
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from execution_layer.packages import import_package
from execution_layer.store import LocalKnowledgeStore
from research_layer import workflow_web
from research_layer.web import Handler
from research_layer.workflow_web import WorkflowLaunch, launch_workflow, resolve_job

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def launches(monkeypatch):
    calls = []

    class Process:
        pid = 12345

        def poll(self):
            return None

    def spawn(command, **kwargs):
        calls.append(command)
        return Process()

    monkeypatch.setattr(workflow_web, "PROCESSES", {})
    monkeypatch.setattr(workflow_web, "_git_version", lambda root: ("a" * 40, True))
    monkeypatch.setattr(workflow_web.subprocess, "Popen", spawn)
    return calls


def test_repeated_request_cannot_start_another_process(tmp_path, launches):
    payload = WorkflowLaunch(request_id="same-intent")
    first = launch_workflow(payload, tmp_path, tmp_path / "data", ROOT)
    second = launch_workflow(payload, tmp_path, tmp_path / "data", ROOT)
    assert first["job_id"] == second["job_id"]
    assert second["reused"] and len(launches) == 1
    with pytest.raises(ValueError, match="different input"):
        launch_workflow(
            payload.model_copy(update={"idea": "different"}), tmp_path, tmp_path / "data", ROOT
        )
    assert len(launches) == 1


def test_server_restart_keeps_identity_without_relaunch(tmp_path, launches, monkeypatch):
    payload = WorkflowLaunch(request_id="restart-intent")
    job = launch_workflow(payload, tmp_path, tmp_path / "data", ROOT)
    monkeypatch.setattr(workflow_web, "PROCESSES", {})
    assert workflow_web.job_summary(tmp_path, job["job_id"])["status"] == "unknown"
    assert launch_workflow(payload, tmp_path, tmp_path / "data", ROOT)["reused"]
    assert len(launches) == 1


def test_custom_budget_is_persisted_and_bound_to_launch_identity(tmp_path, launches):
    from research_layer.runtime import RunLimits

    payload = WorkflowLaunch(request_id="bounded-recovery")
    limits = RunLimits(max_calls=10, max_total_tokens=90000)
    job = launch_workflow(payload, tmp_path, tmp_path / "data", ROOT, model_limits=limits)
    directory, _, _ = resolve_job(tmp_path, job["job_id"])
    assert json.loads((directory / "limits.json").read_text())["max_calls"] == 10
    assert launch_workflow(payload, tmp_path, tmp_path / "data", ROOT, model_limits=limits)[
        "reused"
    ]
    with pytest.raises(ValueError, match="different input"):
        launch_workflow(payload, tmp_path, tmp_path / "data", ROOT)
    assert len(launches) == 1


def test_progress_uses_inflight_calls_without_mutating_archived_state(tmp_path, launches):
    from research_layer.workflow import WorkflowState

    job = launch_workflow(WorkflowLaunch(request_id="progress"), tmp_path, tmp_path, ROOT)
    _, run, _ = resolve_job(tmp_path, job["job_id"])
    run.mkdir(parents=True)
    state = WorkflowState(workflow_id="wf-progress", status="running", phase="c1_c5_research")
    (run / "workflow.json").write_text(state.model_dump_json())
    events = [
        {"event": "call_started", "call_id": 1, "operation": "chair_brief"},
        {"event": "call_finished", "call_id": 1, "charged_tokens": 123},
        {"event": "call_started", "call_id": 2, "operation": "challenge"},
    ]
    (run / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + '\n{"event":')
    summary = workflow_web.job_summary(tmp_path, job["job_id"])
    assert summary["state"]["calls"] == 2 and summary["state"]["charged_tokens"] == 123
    assert summary["active_call"] == "challenge"
    assert json.loads((run / "workflow.json").read_text())["calls"] == 0


def test_market_launch_requires_data_and_server_key(tmp_path, launches, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ValueError, match="key"):
        launch_workflow(
            WorkflowLaunch(request_id="live", mode="market"), tmp_path, tmp_path / "data", ROOT
        )
    assert not launches


def test_local_data_mode_needs_no_model_key(tmp_path, launches, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("HKUST_API_KEY", raising=False)
    data = tmp_path / "data"
    data.mkdir()
    job = launch_workflow(
        WorkflowLaunch(request_id="local-market", mode="local"), tmp_path, data, ROOT
    )
    command = launches[0]
    assert command[command.index("--provider") + 1] == "mock"
    assert command[command.index("--source-kind") + 1] == "market"
    _, _, metadata = resolve_job(tmp_path, job["job_id"])
    assert metadata["provider"] == "mock" and metadata["mode"] == "local"


def test_school_launch_passes_model_without_credentials(tmp_path, launches, monkeypatch):
    key = "fake-school-private-key"
    monkeypatch.setenv("HKUST_API_KEY", key)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    data = tmp_path / "data"
    data.mkdir()
    job = launch_workflow(
        WorkflowLaunch(request_id="school-job", mode="hkust", model="school/model"),
        tmp_path,
        data,
        ROOT,
    )
    command = launches[0]
    assert command[command.index("--provider") + 1] == "hkust"
    assert command[command.index("--model") + 1] == "school/model"
    assert key not in " ".join(command)
    directory, _, metadata = resolve_job(tmp_path, job["job_id"])
    assert metadata["provider"] == "hkust" and metadata["model"] == "school/model"
    assert json.loads((directory / "limits.json").read_text())["max_output_tokens"] == 32000
    for path in directory.iterdir():
        if path.is_file():
            assert key.encode() not in path.read_bytes()


def test_school_launch_never_uses_deepseek_key_as_a_fallback(tmp_path, launches, monkeypatch):
    monkeypatch.setenv("MAFS_CONFIG_DIR", str(tmp_path / "configuration"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-only")
    monkeypatch.delenv("HKUST_API_KEY", raising=False)
    with pytest.raises(ValueError, match="HKUST API key"):
        launch_workflow(
            WorkflowLaunch(request_id="school-missing", mode="hkust"), tmp_path, tmp_path, ROOT
        )
    assert not launches


def test_school_routes_return_only_configuration_and_explicit_checks(tmp_path, monkeypatch):
    from research_layer import hkust

    key = "fake-school-local-key"
    monkeypatch.setenv("HKUST_API_KEY", key)
    monkeypatch.delenv("HKUST_MODEL", raising=False)
    calls = []

    async def check(model, *, probe, timeout_seconds=90):
        calls.append((model, probe))
        return {
            "models": ["school/model"],
            "selected_model": model,
            "model_available": True,
            "probe": {"status": "passed", "model": model} if probe else None,
        }

    monkeypatch.setattr(hkust, "check_connection", check)
    handler = type("SchoolHandler", (Handler,), {"runs_root": tmp_path})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(base + "/api/hkust", timeout=5) as response:
            raw = response.read().decode()
            assert json.loads(raw)["configured"] and key not in raw
        assert not calls
        for probe in (False, True):
            body = json.dumps({"model": "school/model", "probe": probe}).encode()
            req = Request(
                base + "/api/hkust/check", data=body, headers={"Content-Type": "application/json"}
            )
            with urlopen(req, timeout=5) as response:
                raw = response.read().decode()
                assert key not in raw and bool(json.loads(raw)["probe"]) == probe
        assert calls == [("school/model", False), ("school/model", True)]
        bad = Request(
            base + "/api/hkust/check",
            data=b'{"probe":true}',
            headers={"Content-Type": "application/json", "Origin": "https://other.example"},
        )
        with pytest.raises(HTTPError) as denied:
            urlopen(bad, timeout=5)
        assert denied.value.code == 403 and len(calls) == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("job", ["../escape", "job-" + "a" * 24 + "/x", "job-123"])
def test_job_paths_are_confined(tmp_path, job):
    with pytest.raises(KeyError):
        resolve_job(tmp_path, job)


def test_http_demo_status_metrics_and_package_download(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow_web, "PROCESSES", {})
    monkeypatch.setattr(workflow_web, "_git_version", lambda root: ("a" * 40, True))
    handler = type(
        "TestWorkflowHandler",
        (Handler,),
        {
            "runs_root": tmp_path / "runs",
            "data_root": tmp_path / "data",
            "web_dist": tmp_path / "web",
            "factor_library": tmp_path / "factors.json",
        },
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def request(path, payload=None, origin=None):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        return urlopen(
            Request(
                base + path, headers=headers, data=json.dumps(payload).encode() if payload else None
            ),
            timeout=15,
        )

    try:
        payload = {"request_id": "browser-demo", "mode": "demo"}
        with pytest.raises(HTTPError) as forbidden:
            request("/api/workflows", payload, origin="https://unrelated.example")
        assert forbidden.value.code == 403
        with request("/api/workflows", payload) as response:
            assert response.status == 201
            job_id = json.load(response)["job_id"]
        with request("/api/workflows", payload) as response:
            assert response.status == 200 and json.load(response)["reused"]
        for _ in range(80):
            with request(f"/api/workflows/{job_id}") as response:
                detail = json.load(response)
            if detail["status"] not in {"starting", "running"} and detail["packages"]:
                break
            time.sleep(0.25)
        assert detail["status"] == "stopped"
        assert detail["state"]["stop_reason"] == "insufficient_evidence"
        assert detail["details"][0]["assessment"]["metrics"]["train"]["rank_ic"] is not None
        assert detail["details"][0]["decision"]["action"] == "stop"
        assert len(detail["details"][0]["curves"]["validation"]) > 1
        trace = detail["trace"]
        assert trace["is_demo"] is True
        assert trace["factor"]["expression"] == "-return(close, 5)"
        assert [s["id"] for s in trace["stages"]] == [f"C{i}" for i in range(1, 9)]
        assert all(s["status"] == "completed" for s in trace["stages"])
        assert len(trace["stages"][5]["records"]) == 2
        assert [r["operation"] for r in trace["stages"][3]["records"]] == [
            "challenge",
            "defense",
            "chair_decision",
        ]
        boundary = next(
            t for t in trace["factor"]["plan"]["tests"] if t["test_id"] == "c7-boundaries"
        )
        assert boundary["addresses_issue_ids"] == ["DEMO-LABEL-BOUNDARY"]
        assert trace["stages"][6]["records"][0]["output"]["verdict"] == "insufficient"
        assert trace["final_reviews"][0]["output"]["action"] == "stop"
        assert "system" not in json.dumps(trace)
        assert not re.search(r"[\u4e00-\u9fff]", json.dumps(trace, ensure_ascii=False))
        assert trace["factor"]["title"] == "Five-day short-term reversal"
        metrics = detail["details"][0]["assessment"]["metrics"]
        assert metrics["train"]["rank_ic"] == pytest.approx(-0.7522048364153627)
        assert metrics["validation"]["net_return"] == pytest.approx(-0.02382120873889615)
        with request("/api/workflows") as response:
            assert json.load(response)["jobs"][0]["job_id"] == job_id
        registration_id = detail["packages"][0]["registration_id"]
        with request(f"/api/workflows/{job_id}/packages/{registration_id}") as response:
            assert response.headers["Content-Type"] == "application/zip"
            package = tmp_path / "download.zip"
            package.write_bytes(response.read())
        receiver = LocalKnowledgeStore(tmp_path / "receiver")
        reg = import_package(receiver, package)
        assert len([r for r in receiver.records(reg.registration_id) if r.kind == "decision"]) == 1
        with pytest.raises(HTTPError) as missing:
            request(f"/api/workflows/{job_id}/packages/not-registered")
        assert missing.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
