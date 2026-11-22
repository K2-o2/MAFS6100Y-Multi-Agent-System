"""Workbench workflow jobs: durable launch identities and read-only, whitelisted evidence views."""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import Field

from execution_layer.contracts import ArtifactRef
from execution_layer.protocol import canonical, digest
from execution_layer.store import LocalKnowledgeStore

from .contracts import Contract, Identifier
from .hkust import ModelName, selected_model
from .launcher import build_request
from .runtime import RunLimits
from .workflow import WorkflowState
from .workflow_trace import build_trace

PROCESSES: dict[str, subprocess.Popen] = {}


class WorkflowLaunchError(ValueError):
    """A safe, actionable error that may be returned to the browser."""


class WorkflowLaunch(Contract):
    request_id: Identifier
    mode: Literal["demo", "local", "market", "hkust"] = "demo"
    model: ModelName | None = None
    idea: str = Field(default="", max_length=12000)
    train_start: str | None = None
    validation_start: str | None = None
    validation_end: str | None = None
    max_candidates: int = Field(default=1, ge=1, le=4)
    max_rounds: int = Field(default=2, ge=1, le=3)


def job_root(runs_root: Path) -> Path:
    return runs_root / ".workflows"


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _git_version(repo_root):
    args = ["git", "-c", "safe.directory=" + repo_root.as_posix()]
    try:
        commit = subprocess.check_output(
            args + ["rev-parse", "HEAD"], cwd=repo_root, text=True, stderr=subprocess.DEVNULL
        ).strip()
        dirty = bool(
            subprocess.check_output(
                args + ["status", "--porcelain"],
                cwd=repo_root,
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        )
    except subprocess.SubprocessError as exc:
        raise ValueError("A Git checkout is required to record the workflow code version") from exc
    return commit, dirty


def launch_workflow(
    payload: WorkflowLaunch,
    runs_root: Path,
    data_root: Path,
    repo_root: Path,
    *,
    model_limits: RunLimits | None = None,
):
    job_id = "job-" + digest(payload.request_id)[:24]
    directory = job_root(runs_root) / job_id
    launch_input = payload.model_dump(
        mode="json", exclude={"model"} if payload.model is None else set()
    )
    if model_limits is not None:
        launch_input["model_limits"] = model_limits.model_dump(mode="json")
    signature = digest(launch_input)
    if directory.exists():
        saved = _read(directory / "launch.json")
        if saved is None or saved.get("payload_sha256") != signature:
            raise WorkflowLaunchError(
                "This request ID was used for different input; check the "
                "existing task before creating a new one."
            )
        return {"job_id": job_id, "reused": True}
    request = None
    model = None
    if payload.mode in {"local", "market", "hkust"}:
        if payload.mode == "hkust":
            from . import local_config

            if not local_config.has_local_key(provider="hkust"):
                raise WorkflowLaunchError(
                    "HKUST API key is not configured. In PowerShell, run "
                    "config set-key --provider hkust, then restart the server."
                )
            model = selected_model(payload.model)
        elif payload.mode == "market" and not os.environ.get("DEEPSEEK_API_KEY"):
            raise WorkflowLaunchError("Configure the DeepSeek API key and restart the server.")
        if not data_root.is_dir():
            raise WorkflowLaunchError(
                "Market data directory is unavailable. Start the server with "
                "--data-root pointing to your market data directory."
            )
        request = build_request(
            idea=payload.idea,
            train_start=payload.train_start,
            validation_start=payload.validation_start,
            validation_end=payload.validation_end,
        )
    commit, dirty = _git_version(repo_root)
    directory.parent.mkdir(parents=True, exist_ok=True)
    try:
        directory.mkdir(exist_ok=False)
    except FileExistsError:
        return launch_workflow(payload, runs_root, data_root, repo_root, model_limits=model_limits)
    metadata = {
        "job_id": job_id,
        "mode": payload.mode,
        "provider": "hkust"
        if payload.mode == "hkust"
        else "deepseek"
        if payload.mode == "market"
        else "mock",
        "model": model,
        "payload_sha256": signature,
        "created": datetime.now(UTC).isoformat(),
        "pid": None,
        "launch_error": None,
        "code_commit": commit,
        "code_dirty": dirty,
    }
    (directory / "launch.json").write_bytes(canonical(metadata))
    limits = model_limits or RunLimits(
        max_hypotheses=payload.max_candidates,
        max_rounds=payload.max_rounds,
        max_calls=60,
        max_total_tokens=1200000,
        max_output_tokens=32000 if payload.mode == "hkust" else 16384,
        max_input_bytes=200000,
        call_timeout_seconds=300,
        run_timeout_seconds=5400,
    )
    (directory / "limits.json").write_bytes(canonical(limits))
    command = [
        sys.executable,
        "-m",
        "research_layer",
        "workflow-demo" if payload.mode == "demo" else "workflow",
        "--output",
        str(directory / ("workspace" if payload.mode == "demo" else "run")),
        "--code-commit",
        commit,
        "--code-state",
        "dirty" if dirty else "clean",
        "--limits",
        str(directory / "limits.json"),
    ]
    if request is not None:
        (directory / "request.json").write_bytes(canonical(request))
        command += [
            "--request",
            str(directory / "request.json"),
            "--data-root",
            str(data_root),
            "--source-kind",
            "market",
            "--provider",
            "hkust"
            if payload.mode == "hkust"
            else "deepseek"
            if payload.mode == "market"
            else "mock",
        ]
        if model is not None:
            command += ["--model", model]
    try:
        with (directory / "worker.log").open("xb") as stream:
            process = subprocess.Popen(
                command,
                cwd=repo_root,
                stdout=stream,
                stderr=stream,
                **({"creationflags": 0x08000000} if os.name == "nt" else {}),
            )
        PROCESSES[job_id] = process
        metadata["pid"] = process.pid
    except OSError as exc:
        metadata["launch_error"] = type(exc).__name__
        raise
    finally:
        temporary = directory / "launch.json.tmp"
        temporary.write_bytes(canonical(metadata))
        temporary.replace(directory / "launch.json")
    return {"job_id": job_id, "reused": False}


def resolve_job(runs_root: Path, job_id: str):
    import re

    if not re.fullmatch(r"job-[a-f0-9]{24}", job_id):
        raise KeyError("unknown workflow job")
    root = job_root(runs_root).resolve()
    directory = (root / job_id).resolve()
    if not directory.is_relative_to(root) or not directory.is_dir():
        raise KeyError("unknown workflow job")
    metadata = _read(directory / "launch.json")
    if metadata is None:
        raise KeyError("workflow launch is not yet available")
    run = directory / ("workspace/run" if metadata["mode"] == "demo" else "run")
    return directory, run, metadata


def job_summary(runs_root, job_id):
    _, run, metadata = resolve_job(runs_root, job_id)
    raw_state = _read(run / "workflow.json")
    state = WorkflowState.model_validate(raw_state) if raw_state else None
    status = state.status if state else "starting"
    active_call = None
    if state is not None and state.status == "running":
        # Runtime events advance during a long debate, between workflow phase boundaries.
        events_path = run / "events.jsonl"
        pending, finished, started = {}, {}, set()
        if events_path.is_file():
            for line in events_path.read_text(encoding="utf-8").splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue  # A concurrent writer may not yet have completed the last line.
                call_id = event.get("call_id")
                if event.get("event") == "call_started":
                    started.add(call_id)
                    pending[call_id] = event.get("operation")
                elif event.get("event") == "call_finished":
                    finished[call_id] = event.get("charged_tokens", 0)
                    pending.pop(call_id, None)
        state = state.model_copy(
            update={
                "calls": max(state.calls, len(started)),
                "charged_tokens": max(state.charged_tokens, sum(finished.values())),
            }
        )
        active_call = ", ".join(sorted({value for value in pending.values() if value})) or None
    if status in {"running", "starting"}:
        process = PROCESSES.get(job_id)
        if metadata.get("launch_error") or (process is not None and process.poll() is not None):
            status = "interrupted"
        elif process is None:
            # A server restart must not silently launch another paid experiment.
            status = "unknown"
    return {
        "job_id": job_id,
        "mode": metadata["mode"],
        "provider": metadata.get("provider"),
        "model": metadata.get("model"),
        "created": metadata["created"],
        "status": status,
        "active_call": active_call,
        "state": state.model_dump(mode="json") if state else None,
    }


def list_workflows(runs_root):
    root = job_root(runs_root)
    if not root.is_dir():
        return []
    rows = []
    for directory in root.iterdir():
        if directory.is_dir():
            try:
                rows.append(job_summary(runs_root, directory.name))
            except (KeyError, ValueError):
                continue
    return sorted(rows, key=lambda r: r["created"], reverse=True)


def workflow_detail(runs_root, job_id):
    _, run, _ = resolve_job(runs_root, job_id)
    summary = job_summary(runs_root, job_id)
    details, execution_records = [], []
    seen_execution_ids = set()
    if summary["state"] and (run / "store/research.sqlite3").is_file():
        store = LocalKnowledgeStore(run / "store")
        for attempt in summary["state"]["attempts"]:
            records = {r.record_id: r for r in store.records(attempt["registration_id"])}
            for record in records.values():
                if (
                    record.kind == "outcome"
                    and record.payload["proposal_version"] == "b-c6-v1"
                    and record.record_id not in seen_execution_ids
                ):
                    seen_execution_ids.add(record.record_id)
                    output = record.payload
                    execution_records.append(
                        {
                            "operation": "backtest",
                            "role": "C6",
                            "input": {"plan_id": attempt["plan_id"]},
                            "output": {
                                key: value for key, value in output.items() if key != "scenarios"
                            }
                            | {
                                "scenarios": [
                                    {
                                        "cost_bps": item["cost_bps"],
                                        "result": item["bundle"]["result"],
                                        "artifact_count": len(item["artifacts"]),
                                    }
                                    for item in output.get("scenarios", [])
                                ]
                            },
                        }
                    )
            names = {
                r.payload["ref"]["uri"]: r.logical_key
                for r in records.values()
                if r.kind == "artifact"
            }
            assessment, decision, curves = None, None, {}
            if attempt["decision_record"]:
                decision = records[attempt["decision_record"]["uri"][7:]].payload["decision"]
            if attempt["outcome_record"]:
                outcome = records[attempt["outcome_record"]["uri"][7:]].payload
                if (
                    outcome["kind"] == "completed"
                    and outcome["proposal_version"] == "b-c7-metrics-v1"
                ):
                    scenario = outcome["scenarios"][0]
                    uri = scenario["bundle"]["knowledge"]["artifact_uri"]
                    ref = next(r for r in scenario["artifacts"] if r["uri"] == uri)
                    assessment = json.loads(store.read_ref(ArtifactRef.model_validate(ref)))
                    for source_ref in assessment["sources"]:
                        source = records[source_ref["uri"][7:]].payload
                        points = []
                        for artifact in source["scenarios"][0]["artifacts"]:
                            if artifact["media_type"] != "text/csv" or "-daily-" not in names.get(
                                artifact["uri"], ""
                            ):
                                continue
                            data = store.read_ref(ArtifactRef.model_validate(artifact))
                            reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
                            if "nav" in (reader.fieldnames or []):
                                points.extend(
                                    {"date": row["date"], "nav": float(row["nav"])}
                                    for row in reader
                                )
                        points.sort(key=lambda p: p["date"])
                        stride = max(1, len(points) // 600)
                        sampled = points[::stride]
                        if points and sampled[-1] != points[-1]:
                            sampled.append(points[-1])
                        curves[source["split"]] = sampled
                elif outcome["kind"] == "failed":
                    assessment = {
                        "verdict": "invalid",
                        "failure": {
                            "stage": outcome["stage"],
                            "code": outcome["code"],
                            "detail": outcome["detail"],
                        },
                    }
            details.append(
                {
                    "attempt": attempt,
                    "assessment": assessment,
                    "decision": decision,
                    "curves": curves,
                    "c7_executed": any(
                        r.kind == "outcome"
                        and r.payload["proposal_version"] == "b-c7-metrics-v1"
                        and r.payload["run_id"] in attempt["execution_run_ids"]
                        for r in records.values()
                    ),
                }
            )
    packages = (_read(run / "package-index.json") or {}).get("packages", [])
    return {
        **summary,
        "details": details,
        "failure": _read(run / "failure.json"),
        "packages": packages,
        "trace": build_trace(run, summary, details, packages, execution_records),
        "readiness": _read(run / "readiness/report.json"),
        "history_index": _read(run / "history-index.json"),
    }


def package_path(runs_root, job_id, registration_id):
    _, run, _ = resolve_job(runs_root, job_id)
    index = _read(run / "package-index.json") or {}
    entry = next(
        (p for p in index.get("packages", []) if p["registration_id"] == registration_id), None
    )
    if entry is None:
        raise KeyError("unknown workflow package")
    root = (run / "packages").resolve()
    path = (root / entry["file"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise KeyError("unknown workflow package")
    return path
