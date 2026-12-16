"""Read-only research workbench API and static server.

Serves run artifacts from `runs/`, normalizes the call log into a debate transcript, and can run the
sandbox reference evaluator on a plan. No model calls happen in this server.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import sqlite3
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
PRICES = {
    "deepseek-flash": (0.15, 0.60),
    "deepseek-v4-pro": (0.66, 1.98),
}
KIND = {
    "chair_brief": ("brief", "C1"),
    "evidence": ("evidence", "C2"),
    "hypotheses": ("proposal", "C3"),
    "challenge": ("challenge", "C4"),
    "defense": ("defense", "C3"),
    "chair_decision": ("ruling", "C1"),
    "design": ("plan", "C5"),
}


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _events(run_dir: Path) -> list[dict]:
    path = run_dir / "events.jsonl"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _runs(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        (path for path in root.iterdir() if path.is_dir() and (path / "request.json").is_file()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )


def _timestamp(events: list[dict], fallback: float) -> str:
    for event in events:
        if event.get("timestamp_utc"):
            return event["timestamp_utc"]
    return datetime.fromtimestamp(fallback, tz=UTC).isoformat()


def summarize(run_dir: Path) -> dict:
    result = _read_json(run_dir / "result.json")
    failure = _read_json(run_dir / "failure.json")
    request = _read_json(run_dir / "request.json", {}) or {}
    events = _events(run_dir)
    status = (
        result["status"] if result else "failed" if failure else "running" if events else "empty"
    )
    calls = len([event for event in events if event.get("event") == "call_finished"])
    tokens = (result or {}).get("charged_tokens") or sum(
        event.get("charged_tokens", 0) for event in events if event.get("event") == "call_finished"
    )
    return {
        "id": run_dir.name,
        "research_id": request.get("research_id", run_dir.name),
        "question": request.get("question", ""),
        "universe": request.get("universe", ""),
        "as_of": request.get("research_as_of"),
        "status": status,
        "stop_reason": (result or {}).get("stop_reason"),
        "plans": len((result or {}).get("plans", [])),
        "calls": calls,
        "tokens": tokens,
        "model": (result or {}).get("model"),
        "created": _timestamp(events, run_dir.stat().st_mtime),
        "error": (failure or {}).get("error"),
    }


def _plans(run_dir: Path, result: dict | None) -> list[dict]:
    if result and result.get("plans"):
        return list(result["plans"])
    folder = run_dir / "plans"
    if not folder.is_dir():
        return []
    return [plan for plan in (_read_json(path) for path in sorted(folder.glob("*.json"))) if plan]


def _cost(run_dir: Path, events: list[dict]) -> dict:
    finished = {
        event["call_id"]: event for event in events if event.get("event") == "call_finished"
    }
    total_in = total_out = 0
    by_model: dict[str, list[int]] = {}
    for path in sorted((run_dir / "calls").glob("*-response.json")):
        call_id = int(path.name.split("-")[0])
        response = _read_json(path, {})
        model = (
            response.get("model") or (finished.get(call_id) or {}).get("model") or "deepseek-flash"
        )
        inp = int(response.get("input_tokens") or 0)
        out = int(response.get("output_tokens") or 0)
        total_in += inp
        total_out += out
        bucket = by_model.setdefault(model, [0, 0])
        bucket[0] += inp
        bucket[1] += out
    usd = 0.0
    for model, (inp, out) in by_model.items():
        price_in, price_out = PRICES.get(model, PRICES["deepseek-flash"])
        usd += inp * price_in / 1_000_000 + out * price_out / 1_000_000
    return {
        "input_tokens": total_in,
        "output_tokens": total_out,
        "total_tokens": total_in + total_out,
        "estimated_usd": round(usd, 4),
        "by_model": [
            {"model": model, "input_tokens": value[0], "output_tokens": value[1]}
            for model, value in sorted(by_model.items())
        ],
    }


def _hypotheses(output: dict) -> list[dict]:
    return [
        {
            key: item.get(key)
            for key in (
                "hypothesis_id",
                "title",
                "revision",
                "conceptual_expression",
                "direction",
                "lookback_days",
                "horizon_tier",
                "holding_period_days",
                "mechanism",
                "prediction",
                "assumptions",
                "falsification",
            )
        }
        for item in (output or {}).get("hypotheses", [])
    ]


def _summary(operation: str, payload: dict, output: dict | None) -> dict:
    if operation == "chair_brief" and output:
        return {
            "objective": output.get("objective"),
            "success_criteria": output.get("success_criteria", []),
            "constraints": output.get("constraints", []),
        }
    if operation == "evidence" and output:
        return {
            "claims": output.get("claims", []),
            "limitations": output.get("limitations", []),
        }
    if operation == "hypotheses" and output:
        previous = {}
        for item in payload.get("revisions", []):
            old = item.get("hypothesis") or {}
            if old.get("hypothesis_id"):
                previous[old["hypothesis_id"]] = old.get("conceptual_expression")
        return {
            "revision": bool(payload.get("revisions")),
            "hypotheses": _hypotheses(output),
            "previous_expressions": previous,
        }
    if operation == "challenge" and output:
        return {
            "verdict": output.get("verdict"),
            "issues": output.get("issues", []),
            "alternative_explanation": output.get("alternative_explanation"),
            "no_issue_justification": output.get("no_issue_justification"),
            "prior_issue_verdicts": output.get("prior_issue_verdicts", []),
            "revision_delta": payload.get("revision_delta"),
        }
    if operation == "defense" and output:
        return {
            "hypothesis_id": output.get("hypothesis_id"),
            "revision": output.get("revision"),
            "defenses": output.get("defenses", []),
        }
    if operation == "chair_decision" and output:
        return {"decisions": output.get("decisions", [])}
    if operation == "design" and output:
        return {
            "plan_id": output.get("plan_id"),
            "hypothesis_id": output.get("hypothesis_id"),
            "revision": output.get("revision"),
            "expression": (output.get("factor") or {}).get("conceptual_expression"),
            "direction": (output.get("factor") or {}).get("direction"),
            "holding_period_days": output.get("holding_period_days"),
            "signal_lag_days": output.get("signal_lag_days"),
            "costs_bps": output.get("costs_bps", []),
            "tests": output.get("tests", []),
            "rejection_criteria": output.get("rejection_criteria", []),
        }
    return {}


def transcript(run_dir: Path) -> list[dict]:
    events = _events(run_dir)
    finished = {
        event["call_id"]: event for event in events if event.get("event") == "call_finished"
    }
    calls = run_dir / "calls"
    if not calls.is_dir():
        return []
    entries = []
    last_round = 0
    for path in sorted(calls.glob("*-input.json")):
        call_id = int(path.name.split("-")[0])
        source = _read_json(path, {}) or {}
        operation = source.get("operation", "")
        payload = source.get("payload", {}) or {}
        output = _read_json(calls / f"{call_id:04d}-output.json")
        event = finished.get(call_id, {})
        kind, role = KIND.get(operation, ("turn", source.get("role", "C?")))
        if operation in {"chair_brief", "evidence"}:
            round_number = 1
        elif operation == "hypotheses":
            round_number = last_round + 1 if payload.get("revisions") else 1
        elif operation == "challenge":
            round_number = int(payload.get("round") or last_round or 1)
        else:
            round_number = last_round or 1
        if operation in {"hypotheses", "challenge", "defense", "chair_decision", "design"}:
            last_round = round_number
        hypothesis_id = None
        if operation in {"challenge", "defense", "design"}:
            hypothesis_id = (payload.get("hypothesis") or {}).get("hypothesis_id") or (
                payload.get("hypothesis") or {}
            ).get("hypothesis_id")
            if operation == "design":
                hypothesis_id = (output or {}).get("hypothesis_id") or hypothesis_id
        entry = {
            "call_id": call_id,
            "role": role,
            "operation": operation,
            "kind": kind,
            "round": round_number,
            "hypothesis_id": hypothesis_id,
            "model": event.get("model"),
            "tokens": event.get("charged_tokens"),
            "seconds": event.get("elapsed_seconds"),
            "error": event.get("error_type") if event.get("status") == "failed" else None,
            "summary": _summary(operation, payload, output),
        }
        if operation == "chair_decision":
            entry["hypotheses"] = [
                (case.get("hypothesis") or {}).get("hypothesis_id")
                for case in payload.get("cases", [])
            ]
        entries.append(entry)
    return entries


def _matrix(result: dict | None) -> list[dict]:
    if not result:
        return []
    reviews = result.get("reviews", [])
    output = []
    for ledger in result.get("ledgers", []):
        hid = ledger.get("hypothesis_id")
        rounds = sorted(
            {
                review["round_number"]
                for review in reviews
                if (review.get("hypothesis") or {}).get("hypothesis_id") == hid
            }
        )
        rows = []
        for issue in ledger.get("issues", []):
            issue_id = (issue.get("issue") or {}).get("issue_id")
            current = None
            cells = []
            for round_number in rounds:
                review = next(
                    (
                        item
                        for item in reviews
                        if item["round_number"] == round_number
                        and (item.get("hypothesis") or {}).get("hypothesis_id") == hid
                    ),
                    None,
                )
                if review is None:
                    cells.append("")
                    continue
                decision = review.get("decision") or {}
                resolved = issue_id in decision.get("resolved_issue_ids", [])
                rulings = {
                    ruling["issue_id"]: ruling["ruling"] for ruling in decision.get("rulings", [])
                }
                if resolved:
                    current = "resolved"
                elif issue_id in rulings:
                    current = rulings[issue_id]
                elif current is None:
                    current = ""
                cells.append(current)
            rows.append(
                {
                    "issue_id": issue_id,
                    "concern": (issue.get("issue") or {}).get("concern", ""),
                    "category": (issue.get("issue") or {}).get("category"),
                    "severity": (issue.get("issue") or {}).get("severity"),
                    "blocker_kind": (issue.get("issue") or {}).get("blocker_kind"),
                    "status": issue.get("status"),
                    "first_round": issue.get("first_round"),
                    "repeats": issue.get("repeats", 0),
                    "cells": cells,
                }
            )
        output.append({"hypothesis_id": hid, "rounds": rounds, "issues": rows})
    return output


def detail(run_dir: Path) -> dict:
    summary = summarize(run_dir)
    result = _read_json(run_dir / "result.json")
    failure = _read_json(run_dir / "failure.json")
    request = _read_json(run_dir / "request.json", {}) or {}
    plans = _plans(run_dir, result)
    executions = {}
    execution_dir = run_dir / "execution"
    if execution_dir.is_dir():
        for path in execution_dir.glob("*.json"):
            bundle = _read_json(path)
            if bundle:
                executions[(bundle.get("result") or {}).get("plan_id") or path.stem] = bundle
    sandbox = {}
    sandbox_dir = run_dir / "sandbox"
    if sandbox_dir.is_dir():
        for path in sandbox_dir.glob("*.json"):
            report = _read_json(path)
            if report:
                sandbox[path.stem] = report
    return {
        "summary": summary,
        "request": request,
        "result": result,
        "failure": failure,
        "plans": plans,
        "executions": executions,
        "sandbox": sandbox,
        "transcript": transcript(run_dir),
        "matrix": _matrix(result),
        "cost": _cost(run_dir, _events(run_dir)),
        "limits": _read_json(run_dir / "limits.json"),
    }


def evaluate(run_dir: Path, plan_id: str, data_root: Path) -> dict:
    from sandbox.gateway import SandboxGateway, build_bundle

    plan = next(
        (
            item
            for item in _plans(run_dir, _read_json(run_dir / "result.json"))
            if item.get("plan_id") == plan_id
        ),
        None,
    )
    if plan is None:
        path = run_dir / "plans" / f"{plan_id}.json"
        plan = _read_json(path)
    if plan is None:
        raise KeyError(f"unknown plan: {plan_id}")
    from research_layer.contracts import ExperimentPlan

    model = ExperimentPlan.model_validate(plan)
    gateway = SandboxGateway(data_root)
    report = gateway.evaluate_report(model)
    bundle = build_bundle(model, report)
    (run_dir / "sandbox").mkdir(exist_ok=True)
    (run_dir / "execution").mkdir(exist_ok=True)
    (run_dir / "sandbox" / f"{plan_id}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (run_dir / "execution" / f"{plan_id}.json").write_text(
        bundle.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return {"report": report, "bundle": bundle.model_dump(mode="json")}


def benchmarks(root: Path) -> list[dict]:
    rows = []
    for path in sorted(root.glob("bench-*"), key=lambda p: p.stat().st_mtime, reverse=True):
        data = _read_json(path / "benchmark.json")
        if data:
            rows.append(
                {
                    "id": path.name,
                    "provider": data.get("provider"),
                    "seeds": data.get("seeds"),
                    "passed": data.get("passed"),
                    "hit_rate": data.get("hit_rate"),
                    "estimated_usd": data.get("estimated_usd"),
                    "created": datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat(),
                    "rows": data.get("rows", []),
                }
            )
    return rows


class Handler(BaseHTTPRequestHandler):
    runs_root: Path
    data_root: Path
    web_dist: Path
    factor_library: Path

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _send(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _static(self, path: str) -> None:
        relative = "index.html" if path in {"", "/"} else path.lstrip("/")
        target = (self.web_dist / relative).resolve()
        if not str(target).startswith(str(self.web_dist.resolve())) or not target.is_file():
            target = self.web_dist / "index.html"
        if not target.is_file():
            self._send({"error": "web build missing; run npm --prefix web run build"}, 503)
            return
        body = target.read_bytes()
        mime, _ = mimetypes.guess_type(target.name)
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        if target.name == "index.html":
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _run_dir(self, run_id: str) -> Path | None:
        if not RUN_ID.match(run_id):
            return None
        candidate = (self.runs_root / run_id).resolve()
        if not str(candidate).startswith(str(self.runs_root.resolve())) or not candidate.is_dir():
            return None
        return candidate

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path == "/api/pipeline" or path.startswith("/api/pipeline/"):
            from .discovery.pipeline_web import list_studies, study_detail
            from .discovery.study_records import STUDIES_ROOT

            if path == "/api/pipeline":
                self._send(list_studies(STUDIES_ROOT, self.factor_library))
            else:
                study = study_detail(
                    STUDIES_ROOT, path.removeprefix("/api/pipeline/"), self.factor_library
                )
                if study is None:
                    self._send({"error": "Unknown discovery study."}, 404)
                else:
                    self._send(study)
            return
        if path == "/api/discovery":
            from .discovery.web import overview

            self._send(overview(Path(__file__).resolve().parents[2], self.factor_library))
            return
        if path == "/api/hkust":
            from .hkust import configuration

            try:
                self._send(configuration())
            except ValueError:
                self._send({"error": "HKUST_MODEL 配置无效，请检查学校模型名称。"}, 400)
            return
        if path == "/api/workflows":
            from .workflow_web import list_workflows

            self._send({"jobs": list_workflows(self.runs_root)})
            return
        if path.startswith("/api/workflows/"):
            from .workflow_web import package_path, workflow_detail

            parts = path.split("/")
            try:
                if len(parts) == 4:
                    self._send(workflow_detail(self.runs_root, parts[3]))
                elif len(parts) == 6 and parts[4] == "packages":
                    package = package_path(self.runs_root, parts[3], parts[5])
                    body = package.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header(
                        "Content-Disposition", f'attachment; filename="{package.name}"'
                    )
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self._send({"error": "not found"}, 404)
            except KeyError:
                self._send({"error": "unknown workflow or package"}, 404)
            except (ValueError, OSError, sqlite3.Error):
                self._send({"error": "workflow evidence could not be read"}, 409)
            return
        if path == "/api/runs":
            self._send({"runs": [summarize(path) for path in _runs(self.runs_root)]})
            return
        if path == "/api/benchmarks":
            self._send({"benchmarks": benchmarks(self.runs_root)})
            return
        if path == "/api/factors":
            from . import factors

            self._send(factors.load(self.factor_library))
            return
        if path.startswith("/api/runs/"):
            parts = path.split("/")
            run_dir = self._run_dir(parts[3]) if len(parts) >= 4 else None
            if run_dir is None:
                self._send({"error": "unknown run"}, 404)
                return
            if len(parts) == 4:
                self._send(detail(run_dir))
            elif len(parts) == 5 and parts[4] == "transcript":
                self._send({"transcript": transcript(run_dir)})
            else:
                self._send({"error": "not found"}, 404)
            return
        self._static(path)

    def do_DELETE(self) -> None:  # noqa: N802
        parts = unquote(urlparse(self.path).path).split("/")
        if len(parts) == 4 and parts[1] == "api" and parts[2] == "factors":
            from . import factors

            removed = factors.remove(self.factor_library, parts[3])
            self._send({"removed": removed}, 200 if removed else 404)
            return
        self._send({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        parts = unquote(parsed.path).split("/")
        if parts == ["", "api", "hkust", "check"]:
            from .hkust import ConnectionCheck, check_connection
            from .runtime import ResearchError

            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32768:
                    self._send({"error": "invalid check request size"}, 400)
                    return
                raw = self.rfile.read(length)
                origin = self.headers.get("Origin")
                if (
                    origin and urlparse(origin).netloc != self.headers.get("Host")
                ) or self.headers.get_content_type() != "application/json":
                    self._send({"error": "school check requires a same-origin JSON request"}, 403)
                    return
                options = ConnectionCheck.model_validate_json(raw)
                self._send(
                    asyncio.run(
                        check_connection(
                            options.model,
                            probe=options.probe,
                            timeout_seconds=options.timeout_seconds,
                        )
                    )
                )
            except ResearchError as exc:
                self._send({"error": str(exc)}, 502)
            except (ValueError, OSError):
                self._send({"error": "学校接口检查配置无效，请检查模型名称和本机设置。"}, 400)
            return
        if parts == ["", "api", "workflows"]:
            from .workflow_web import WorkflowLaunch, WorkflowLaunchError, launch_workflow

            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32768:
                    self._send({"error": "workflow request must be at most 32 KiB"}, 400)
                    return
                raw_payload = self.rfile.read(length)
                origin = self.headers.get("Origin")
                if (
                    origin and urlparse(origin).netloc != self.headers.get("Host")
                ) or self.headers.get_content_type() != "application/json":
                    self._send(
                        {"error": "workflow launch requires a same-origin JSON request"}, 403
                    )
                    return
                payload = WorkflowLaunch.model_validate_json(raw_payload)
                result = launch_workflow(
                    payload, self.runs_root, self.data_root, Path(__file__).resolve().parents[2]
                )
                self._send(result, 200 if result["reused"] else 201)
            except WorkflowLaunchError as exc:
                self._send({"error": str(exc)}, 400)
            except (ValueError, OSError):
                self._send(
                    {
                        "error": "Cannot launch workflow: check dates, data, model key and "
                        "whether this request ID was used for different input."
                    },
                    400,
                )
            return
        if len(parts) == 3 and parts[1] == "api" and parts[2] == "launch":
            from .launcher import launch

            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                result = launch(
                    idea=body.get("idea", ""),
                    question=body.get("question", ""),
                    train_start=body.get("train_start") or None,
                    validation_start=body.get("validation_start") or None,
                    validation_end=body.get("validation_end") or None,
                    max_candidates=int(body.get("max_candidates", 1)),
                    max_rounds=int(body.get("max_rounds", 4)),
                    runs_root=self.runs_root,
                    data_root=self.data_root,
                    repo_root=Path(__file__).resolve().parents[2],
                )
                self._send(result, 201)
            except Exception as exc:  # noqa: BLE001
                self._send({"error": f"{type(exc).__name__}: {exc}"}, 400)
            return
        if len(parts) == 3 and parts[1] == "api" and parts[2] == "factors":
            from . import factors

            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                run_dir = self._run_dir(body["run_id"])
                if run_dir is None:
                    self._send({"error": "unknown run"}, 404)
                    return
                entry = factors.from_run(
                    run_dir,
                    body["plan_id"],
                    name=body.get("name"),
                    status=body.get("status", "candidate"),
                    notes=body.get("notes", ""),
                )
                saved, created = factors.add(self.factor_library, entry)
                self._send({"factor": saved, "created": created})
            except factors.AdmissionRejected as exc:
                self._send({"error": str(exc)}, 422)
            except KeyError as exc:
                self._send({"error": str(exc)}, 404)
            except Exception as exc:  # noqa: BLE001
                self._send({"error": f"{type(exc).__name__}: {exc}"}, 500)
            return
        if len(parts) == 5 and parts[1] == "api" and parts[2] == "runs" and parts[4] == "evaluate":
            run_dir = self._run_dir(parts[3])
            if run_dir is None:
                self._send({"error": "unknown run"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                result = evaluate(run_dir, body["plan_id"], self.data_root)
                self._send(result)
            except KeyError as exc:
                self._send({"error": str(exc)}, 404)
            except Exception as exc:  # noqa: BLE001
                self._send({"error": f"{type(exc).__name__}: {exc}"}, 500)
            return
        self._send({"error": "not found"}, 404)


def serve(
    runs_root: Path = Path("runs"),
    data_root: Path = Path("data"),
    host: str = "127.0.0.1",
    port: int = 8765,
    web_dist: Path = Path("web/dist"),
    factor_library: Path = Path("factor_library.json"),
) -> None:
    from .local_config import load_local_env

    load_local_env()
    handler = type(
        "ResearchHandler",
        (Handler,),
        {
            "runs_root": runs_root.resolve(),
            "data_root": data_root.resolve(),
            "web_dist": web_dist.resolve(),
            "factor_library": factor_library.resolve(),
        },
    )
    server = ThreadingHTTPServer((host, port), handler)
    print(f"Research workbench: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
