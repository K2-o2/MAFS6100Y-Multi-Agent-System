"""Bounded formal C1--C8 workflow. One runtime, locked scope, immutable execution history."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Literal

from pydantic import Field

from execution_layer.contracts import (
    OUTCOME_ADAPTER,
    ArtifactRef,
    ExecutionFailure,
    FinalResearchDecision,
)
from execution_layer.data import CsvDataService
from execution_layer.packages import export_package
from execution_layer.protocol import MetricsProtocol, canonical, digest
from execution_layer.store import LocalKnowledgeStore

from .agents import ResearchAgents
from .contracts import Contract, Identifier, ResearchRequest, Text
from .orchestrator import ResearchOrchestrator, require, save_json
from .runtime import (
    AgentRuntime,
    AuditLog,
    BudgetExceeded,
    InvalidResponse,
    ModelProvider,
    RunLimits,
    error_diagnostics,
)


class WorkflowLimits(Contract):
    max_cycles: int = Field(default=3, ge=1, le=3)
    max_execution_attempts: int = Field(default=24, ge=1, le=100)
    max_repairs_per_cycle: int = Field(default=1, ge=0, le=1)


class ExecutionReview(Contract):
    action: Literal["accept_candidate", "revise_hypothesis", "repair_execution", "stop"]
    rationale: Text


class WorkflowAttempt(Contract):
    cycle: int = Field(ge=1, le=3)
    registration_id: Identifier
    plan_id: Identifier
    hypothesis_id: Identifier
    revision: int = Field(ge=1)
    parent_registration_id: Identifier | None = None
    execution_run_ids: tuple[Identifier, ...] = ()
    outcome_record: ArtifactRef | None = None
    decision_record: ArtifactRef | None = None
    verdict: Literal["support", "against", "insufficient", "invalid"] | None = None
    action: Literal["accept_candidate", "revise_hypothesis", "repair_execution", "stop"] | None = (
        None
    )


class WorkflowState(Contract):
    workflow_version: Literal["research-workflow-v1"] = "research-workflow-v1"
    workflow_id: Identifier
    status: Literal["running", "completed", "stopped", "failed", "interrupted"]
    phase: Text
    cycle: int = Field(default=0, ge=0, le=3)
    snapshot_id: Identifier | None = None
    stop_reason: Text | None = None
    calls: int = 0
    charged_tokens: int = 0
    execution_attempts: int = 0
    accepted_registration_ids: tuple[Identifier, ...] = ()
    attempts: tuple[WorkflowAttempt, ...] = ()


class LocalWorkflowExecutor:
    """Separate C6/C7 processes can be terminated when the whole-workflow deadline expires."""

    def __init__(self, store: LocalKnowledgeStore, data_root: Path):
        self.store, self.data_root = store, data_root

    async def execute(self, registration, *, split, run_id, train_run=None, validation_run=None):
        args = [
            sys.executable,
            "-m",
            "research_layer",
            "validate-local" if split == "assessment" else "execute-local",
            "--registration",
            registration.registration_id,
            "--store",
            str(self.store.root),
            "--run-id",
            run_id,
        ]
        if split == "assessment":
            args += ["--train-run", train_run, "--validation-run", validation_run]
        else:
            args += ["--data-root", str(self.data_root), "--split", split]
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **({"creationflags": 0x08000000} if os.name == "nt" else {}),
        )
        try:
            stdout, _ = await process.communicate()
        except BaseException:
            if process.returncode is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                await process.wait()
            raise
        # The archived record is authoritative, including a child that exits after committing.
        matches = [
            r
            for r in self.store.records(registration.registration_id)
            if r.kind == "outcome" and r.payload["run_id"] == run_id
        ]
        if len(matches) == 1:
            return OUTCOME_ADAPTER.validate_python(matches[0].payload)
        failure = ExecutionFailure(
            proposal_version="b-c7-metrics-v1" if split == "assessment" else "b-c6-v1",
            protocol_version=registration.protocol.protocol_version,
            run_id=run_id,
            research_id=registration.plan.research_id,
            plan_id=registration.plan.plan_id,
            plan_sha256=registration.plan_sha256,
            stage="validate" if split == "assessment" else "backtest",
            code="TOOL_FAILED",
            retryable=True,
            detail=f"Worker exited without one archived outcome (exit={process.returncode}, "
            f"output_bytes={len(stdout)}).",
        )
        self.store.record_outcome(
            registration.registration_id, failure, idempotency_key=f"{run_id}:worker-failure"
        )
        return failure


class ResearchWorkflow:
    def __init__(
        self,
        runtime: AgentRuntime,
        store: LocalKnowledgeStore,
        data_root: Path,
        output: Path,
        *,
        code_commit: str,
        code_dirty: bool,
        source_kind: Literal["market", "synthetic"],
        limits: WorkflowLimits | None = None,
        executor=None,
    ):
        self.runtime, self.store = runtime, store
        self.data_root, self.output = data_root, output
        self.code_commit, self.code_dirty, self.source_kind = code_commit, code_dirty, source_kind
        self.limits = limits or WorkflowLimits()
        self.protocol = MetricsProtocol()
        self.executor = executor or LocalWorkflowExecutor(store, data_root)
        self.agents = ResearchAgents(runtime)
        self.orchestrator = ResearchOrchestrator(runtime, execution_profile="metrics-only")
        self.state = WorkflowState(
            workflow_id="wf-" + uuid.uuid4().hex, status="running", phase="starting"
        )
        self.attempts: list[WorkflowAttempt] = []
        self.accepted: list[str] = []
        self.executions = 0
        self.started = time.monotonic()
        self.registrations = {}

    def _progress(self, phase, **fields):
        values = self.state.model_dump()
        values.update(
            phase=phase,
            calls=self.runtime.calls,
            charged_tokens=self.runtime.charged_tokens,
            execution_attempts=self.executions,
            attempts=tuple(self.attempts),
            accepted_registration_ids=tuple(self.accepted),
            **fields,
        )
        self.state = WorkflowState.model_validate(values)
        temporary = self.output / "workflow.json.tmp"
        temporary.write_bytes(canonical(self.state) + b"\n")
        temporary.replace(self.output / "workflow.json")
        self.runtime.audit.emit("workflow_progress", **self.state.model_dump(mode="json"))

    def _time_check(self):
        if time.monotonic() - self.started >= self.runtime.limits.run_timeout_seconds:
            raise TimeoutError("whole-workflow time budget exhausted")

    async def _execute(self, registration, *, split, **kwargs):
        self._time_check()
        if self.executions >= self.limits.max_execution_attempts:
            raise BudgetExceeded("workflow execution attempt budget exhausted")
        self.executions += 1
        self._progress("c7_assessment" if split == "assessment" else f"c6_{split}")
        outcome = await self.executor.execute(registration, split=split, **kwargs)
        matches = [
            r
            for r in self.store.records(registration.registration_id)
            if r.kind == "outcome" and r.payload["run_id"] == outcome.run_id
        ]
        require(
            len(matches) == 1 and matches[0].payload == outcome.model_dump(mode="json"),
            "executor must return exactly its archived outcome",
        )
        return outcome, self.store.record_ref(matches[0])

    async def _review(self, registration, outcome, outcome_ref, *, repairs):
        self._progress("c1_execution_review")
        is_failure = isinstance(outcome, ExecutionFailure)
        verdict = "invalid" if is_failure else outcome.evidence_decision.verdict
        can_revise = self.state.cycle < self.limits.max_cycles
        can_repair = (
            is_failure and outcome.retryable and repairs < self.limits.max_repairs_per_cycle
        )
        recommended = {
            "support": "accept_candidate",
            "against": "revise_hypothesis",
            "insufficient": "stop",
            "invalid": "repair_execution",
        }[verdict]
        if (recommended == "revise_hypothesis" and not can_revise) or (
            recommended == "repair_execution" and not can_repair
        ):
            recommended = "stop"
        assessment = None
        if not is_failure:
            uri = outcome.scenarios[0].bundle.knowledge.artifact_uri
            assessment_ref = next(r for r in outcome.scenarios[0].artifacts if r.uri == uri)
            assessment = json.loads(self.store.read_ref(assessment_ref))
        review = await self.agents.invoke(
            "execution_review",
            {
                "workflow_id": self.state.workflow_id,
                "cycle": self.state.cycle,
                "plan": registration.plan.model_dump(mode="json"),
                "protocol": self.protocol.model_dump(mode="json"),
                "evidence_verdict": verdict,
                "assessment": assessment,
                "execution_failure": outcome.model_dump(mode="json") if is_failure else None,
                "remaining_cycles": self.limits.max_cycles - self.state.cycle,
                "can_repair": can_repair,
                "recommended_action": recommended,
                "history": [a.model_dump(mode="json") for a in self.attempts],
                "budget": {
                    "calls": self.runtime.calls,
                    "charged_tokens": self.runtime.charged_tokens,
                    "execution_attempts": self.executions,
                    "max_execution_attempts": self.limits.max_execution_attempts,
                    "model_limits": self.runtime.limits.model_dump(mode="json"),
                },
            },
            ExecutionReview,
        )
        allowed = {
            "support": {"accept_candidate", "stop"},
            "against": {"revise_hypothesis", "stop"},
            "insufficient": {"stop"},
            "invalid": {"repair_execution", "stop"},
        }[verdict]
        if review.action not in allowed:
            self.store.add_artifact_data(
                registration.registration_id,
                canonical(
                    {
                        "kind": "c1-rejected-review-v1",
                        "source": outcome_ref.model_dump(mode="json"),
                        "review": review.model_dump(mode="json"),
                        "reason": "C1 action conflicts with formal execution evidence",
                    }
                ),
                name=f"c1-rejected-{outcome.run_id}.json",
                media_type="application/json",
            )
            raise InvalidResponse("C1 action conflicts with formal execution evidence")
        action, rationale = review.action, review.rationale
        if action == "revise_hypothesis" and not can_revise:
            action, rationale = "stop", "Cycle limit reached. " + rationale
        if action == "repair_execution" and not can_repair:
            action, rationale = (
                "stop",
                "Execution is not retryable or repair limit reached. " + rationale,
            )
        token = digest(
            {"workflow": self.state.workflow_id, "source": outcome_ref.model_dump(mode="json")}
        )[:24]
        review_ref = self.store.add_artifact_data(
            registration.registration_id,
            canonical(
                {
                    "kind": "c1-execution-review-v1",
                    "source": outcome_ref.model_dump(mode="json"),
                    "review": review.model_dump(mode="json"),
                    "effective_action": action,
                    "rationale": rationale[:12000],
                    "cycle": self.state.cycle,
                    "workflow_id": self.state.workflow_id,
                }
            ),
            name=f"c1-review-{token}.json",
            media_type="application/json",
        )
        decision = FinalResearchDecision(
            decision_id=f"decision-{token}",
            run_id=outcome.run_id,
            research_id=outcome.research_id,
            plan_id=outcome.plan_id,
            action=action,
            rationale=rationale[:12000],
            review_record=review_ref,
        )
        decision_ref = self.store.record_decision(
            registration.registration_id,
            decision,
            outcome_record_id=outcome_ref.uri[7:],
            idempotency_key=f"{self.state.workflow_id}:{token}:decision",
        )
        return decision, decision_ref, assessment, verdict

    async def _body(self, request):
        prepare = getattr(self.runtime.provider, "prepare", None)
        if prepare is not None:
            self._progress("checking_model")
            await prepare()
        self._progress("freezing_data")
        service = CsvDataService(self.data_root, self.store.root / "snapshots")
        manifest = service.freeze(
            research_as_of=request.research_as_of, source_kind=self.source_kind
        )
        evidence = service.evidence(manifest.snapshot_id, request.research_as_of)
        save_json(self.output / "evidence.json", evidence)
        from execution_layer.readiness import check_readiness

        self._progress("checking_data", snapshot_id=manifest.snapshot_id)
        readiness = await asyncio.to_thread(
            check_readiness, service, manifest.snapshot_id, request, self.output / "readiness"
        )
        if not readiness["technical_ready"]:
            self._progress("data_not_ready", status="stopped", stop_reason="data_not_ready")
            return
        self._time_check()
        self._progress("c1_c5_research", snapshot_id=manifest.snapshot_id, cycle=1)
        result = await self.orchestrator.run(request, evidence)
        parents, seen_plans = {}, set()
        terminal_reason = "no_viable_hypothesis"
        for cycle in range(1, self.limits.max_cycles + 1):
            self._progress("plans_ready", cycle=cycle)
            directory = self.output / "cycles" / f"cycle-{cycle}"
            directory.mkdir(parents=True, exist_ok=False)
            save_json(directory / "result.json", result)
            feedback = {}
            for plan in result.plans:
                self._time_check()
                require(plan.plan_id not in seen_plans, "workflow cannot reuse a previous plan ID")
                seen_plans.add(plan.plan_id)
                self.protocol.check_plan(plan)
                require(
                    plan.snapshot_id == manifest.snapshot_id and plan.splits == request.splits,
                    "workflow plan changed frozen data or splits",
                )
                reg = self.store.register(
                    plan, self.protocol, code_commit=self.code_commit, code_dirty=self.code_dirty
                )
                self.registrations[reg.registration_id] = reg
                parent = parents.get(plan.hypothesis_id)
                self.store.add_artifact_data(
                    reg.registration_id,
                    canonical(
                        {
                            "workflow_id": self.state.workflow_id,
                            "cycle": cycle,
                            "parent_registration_id": parent,
                            "plan": plan.model_dump(mode="json"),
                            "research": result.model_dump(mode="json"),
                            "workflow_limits": self.limits.model_dump(mode="json"),
                        }
                    ),
                    name=f"workflow-{self.state.workflow_id}-link.json",
                    media_type="application/json",
                )
                for repair in range(self.limits.max_repairs_per_cycle + 1):
                    attempt = WorkflowAttempt(
                        cycle=cycle,
                        registration_id=reg.registration_id,
                        plan_id=plan.plan_id,
                        hypothesis_id=plan.hypothesis_id,
                        revision=plan.revision,
                        parent_registration_id=parent,
                    )
                    self.attempts.append(attempt)
                    ids = {}
                    for split in ("train", "validation", "assessment"):
                        run_id = (
                            "run-"
                            + digest(
                                {
                                    "workflow": self.state.workflow_id,
                                    "registration": reg.registration_id,
                                    "cycle": cycle,
                                    "repair": repair,
                                    "stage": split,
                                }
                            )[:32]
                        )
                        ids[split] = run_id
                        attempt = attempt.model_copy(
                            update={"execution_run_ids": tuple(ids.values())}
                        )
                        self.attempts[-1] = attempt
                        outcome, outcome_ref = await self._execute(
                            reg,
                            split=split,
                            run_id=run_id,
                            **(
                                {"train_run": ids["train"], "validation_run": ids["validation"]}
                                if split == "assessment"
                                else {}
                            ),
                        )
                        if isinstance(outcome, ExecutionFailure):
                            break
                    attempt = attempt.model_copy(update={"outcome_record": outcome_ref})
                    self.attempts[-1] = attempt
                    decision, decision_ref, assessment, verdict = await self._review(
                        reg,
                        outcome,
                        outcome_ref,
                        repairs=repair,
                    )
                    attempt = attempt.model_copy(
                        update={
                            "decision_record": decision_ref,
                            "action": decision.action,
                            "verdict": verdict,
                        }
                    )
                    self.attempts[-1] = attempt
                    self._progress("c8_decision_archived")
                    if decision.action == "repair_execution":
                        continue
                    if decision.action == "accept_candidate":
                        self.accepted.append(reg.registration_id)
                        terminal_reason = "finished"
                    elif decision.action == "revise_hypothesis":
                        feedback[plan.hypothesis_id] = {
                            "assessment": assessment,
                            "c1_rationale": decision.rationale,
                            "outcome_record": outcome_ref.model_dump(mode="json"),
                            "parent_registration_id": reg.registration_id,
                        }
                        parents[plan.hypothesis_id] = reg.registration_id
                    else:
                        terminal_reason = (
                            "cycle_limit"
                            if verdict == "against" and cycle == self.limits.max_cycles
                            else "insufficient_evidence"
                            if verdict == "insufficient"
                            else "execution_failed"
                            if verdict == "invalid"
                            else "chair_stopped"
                        )
                    break
            if not feedback:
                if not result.plans:
                    terminal_reason = (
                        "research_inconclusive"
                        if result.status == "inconclusive"
                        else "no_viable_hypothesis"
                    )
                break
            self._progress("c3_execution_revision", cycle=cycle + 1)
            result = await self.orchestrator.revise(request, evidence, result, feedback)
        self._progress(
            "finished",
            status="completed" if self.accepted else "stopped",
            stop_reason=terminal_reason,
        )

    async def run(self, request: ResearchRequest) -> WorkflowState:
        save_json(self.output / "request.json", request)
        save_json(self.output / "limits.json", self.runtime.limits)
        save_json(self.output / "workflow-limits.json", self.limits)
        self._progress("starting")
        try:
            async with asyncio.timeout(self.runtime.limits.run_timeout_seconds):
                await self._body(request)
        except BudgetExceeded:
            self._progress("stopped", status="stopped", stop_reason="budget_exhausted")
        except TimeoutError:
            self._progress("stopped", status="stopped", stop_reason="time_budget_exhausted")
        except asyncio.CancelledError:
            self._progress("interrupted", status="interrupted", stop_reason="cancelled")
            raise
        except Exception as exc:

            def leaves(error):
                if isinstance(error, BaseExceptionGroup):
                    return [leaf for child in error.exceptions for leaf in leaves(child)]
                return [error]

            if all(isinstance(leaf, BudgetExceeded) for leaf in leaves(exc)):
                self._progress("stopped", status="stopped", stop_reason="budget_exhausted")
            else:
                self._progress("failed", status="failed", stop_reason=type(exc).__name__)
                self.runtime.audit.emit("workflow_error", error_type=type(exc).__name__)
                save_json(
                    self.output / "failure.json",
                    {
                        "error_type": type(exc).__name__,
                        "detail": "Workflow failed; inspect the stage diagnostics below.",
                        "diagnostics": error_diagnostics(exc),
                        "workflow_id": self.state.workflow_id,
                    },
                )
        finally:
            packages, package_errors = [], []
            for registration_id in self.registrations:
                path = self.output / "packages" / f"{registration_id}.zip"
                path.parent.mkdir(exist_ok=True)
                try:
                    export_package(self.store, registration_id, path)
                    packages.append({"registration_id": registration_id, "file": path.name})
                except Exception as exc:
                    package_errors.append(
                        {"registration_id": registration_id, "error_type": type(exc).__name__}
                    )
                    self.runtime.audit.emit(
                        "workflow_export_failed",
                        registration_id=registration_id,
                        error_type=type(exc).__name__,
                    )
            if package_errors and self.state.status != "interrupted":
                self._progress("failed", status="failed", stop_reason="package_export_failed")
            save_json(
                self.output / "package-index.json",
                {
                    "workflow_id": self.state.workflow_id,
                    "packages": packages,
                    "package_errors": package_errors,
                    "state": self.state.model_dump(mode="json"),
                },
            )
        return self.state


async def execute_workflow(
    request: ResearchRequest,
    provider: ModelProvider,
    limits: RunLimits,
    output: Path,
    data_root: Path,
    *,
    code_commit: str,
    code_dirty: bool,
    source_kind,
    workflow_limits: WorkflowLimits | None = None,
    history_index: Path | None = None,
) -> WorkflowState:
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=False)
    audit = AuditLog(output / "events.jsonl")
    try:
        runtime = AgentRuntime(provider, limits, audit)
        runner = ResearchWorkflow(
            runtime,
            LocalKnowledgeStore(output / "store"),
            await asyncio.to_thread(data_root.resolve),
            output,
            code_commit=code_commit,
            code_dirty=code_dirty,
            source_kind=source_kind,
            limits=workflow_limits,
        )
        return await runner.run(request)
    finally:
        if history_index is not None:
            from .history import HistoryIndex

            try:
                index_result = await asyncio.to_thread(
                    HistoryIndex(history_index).refresh, [output]
                )
                save_json(output / "history-index.json", index_result)
            except Exception as exc:
                save_json(output / "history-index.json", {"error_type": type(exc).__name__})
                audit.emit("history_index_failed", error_type=type(exc).__name__)
        audit.close()
