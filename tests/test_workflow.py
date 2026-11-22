"""Formal workflow integration using deterministic prices, never empirical research claims."""

import asyncio
import csv
import io
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from execution_layer.contracts import ExecutionFailure
from execution_layer.demo import demo_plan, write_demo_data
from execution_layer.packages import import_package
from execution_layer.store import LocalKnowledgeStore
from research_layer.contracts import ChallengeIssue, ChallengeReport, ResearchRequest
from research_layer.mock import MockProvider
from research_layer.runtime import AgentRuntime, AuditLog, RunLimits
from research_layer.us_data import PRICE_DIR
from research_layer.workflow import (
    LocalWorkflowExecutor,
    ResearchWorkflow,
    WorkflowLimits,
    WorkflowState,
    execute_workflow,
)

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "a" * 40


class WorkflowProvider(MockProvider):
    def __init__(self, *, positive=False, always_against=False, illegal=False, unchanged=False):
        super().__init__(metrics_only=True)
        self.positive, self.always_against = positive, always_against
        self.illegal, self.unchanged = illegal, unchanged
        self.requests = []

    async def generate(self, request):
        payload = json.loads(request.payload_json)
        self.requests.append((request.operation, payload))
        response = await super().generate(request)
        body = json.loads(response.content)
        if request.operation == "hypotheses":
            for h in body["hypotheses"]:
                if "revisions" not in payload:
                    h["conceptual_expression"] = (
                        "return(close, 5)" if self.positive else "-return(close, 5)"
                    )
                elif self.always_against or self.unchanged:
                    old = payload["revisions"][0]["hypothesis"]
                    h["conceptual_expression"] = old["conceptual_expression"] + (
                        " * 1.01" if self.always_against else ""
                    )
        if request.operation == "execution_review" and self.illegal:
            body["action"] = "accept_candidate"
        return replace(response, content=json.dumps(body))


def inputs(tmp_path, *, linear=True):
    data = tmp_path / "data"
    write_demo_data(data)
    if linear:
        # Market declaration below exercises the non-mock branch on explicitly invented data.
        for path in (data / PRICE_DIR).glob("*.csv"):
            asset = int(path.stem[1:]) - 10000
            rows = list(csv.DictReader(io.StringIO(path.read_text())))
            for n, row in enumerate(rows):
                price = (100 + asset) * (1 + asset * n / 10000)
                for field in ("Adj_Open", "Adj_Close"):
                    row[field] = str(price)
                row["Adj_High"], row["Adj_Low"] = str(price + 1), str(price - 1)
            with path.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    plan = demo_plan("placeholder", metrics_only=True)
    request = ResearchRequest(
        research_id="test-workflow",
        question="Exercise the workflow without empirical claims.",
        universe=plan.universe,
        research_as_of=plan.splits.validation.end,
        splits=plan.splits,
    )
    return data, request


async def run(tmp_path, *, provider=None, kind="market", limits=None, workflow_limits=None):
    data, request = inputs(tmp_path)
    output = tmp_path / "run"
    state = await execute_workflow(
        request,
        provider or WorkflowProvider(),
        limits or RunLimits(max_hypotheses=1, max_calls=60, max_total_tokens=1000000),
        output,
        data,
        code_commit=COMMIT,
        code_dirty=True,
        source_kind=kind,
        workflow_limits=workflow_limits,
    )
    assert WorkflowState.model_validate_json((output / "workflow.json").read_text()) == state
    return state, LocalKnowledgeStore(output / "store"), output


async def test_first_cycle_can_accept_only_supported_metrics(tmp_path):
    state, store, _ = await run(tmp_path, provider=WorkflowProvider(positive=True))
    assert state.status == "completed" and state.cycle == 1
    assert state.execution_attempts == 3 and len(state.accepted_registration_ids) == 1
    attempt = state.attempts[0]
    assert attempt.verdict == "support" and attempt.action == "accept_candidate"
    records = store.records(attempt.registration_id)
    decision = next(r for r in records if r.kind == "decision")
    assert decision.payload["decision"]["review_record"] is not None
    assert len([r for r in records if r.kind == "outcome"]) == 3


async def test_against_revises_existing_candidate_then_accepts(tmp_path):
    provider = WorkflowProvider()
    state, store, output = await run(tmp_path, provider=provider)
    assert state.status == "completed" and state.cycle == 2
    assert state.execution_attempts == 6
    assert [a.action for a in state.attempts] == ["revise_hypothesis", "accept_candidate"]
    first, second = state.attempts
    assert second.parent_registration_id == first.registration_id
    assert (first.hypothesis_id, second.hypothesis_id) == ("h-1", "h-1")
    assert second.revision == first.revision + 1
    assert first.plan_id != second.plan_id
    ops = [op for op, _ in provider.requests]
    assert ops.count("chair_brief") == ops.count("evidence") == 1
    assert ops.count("challenge") == ops.count("design") == 2
    revision = next(p for op, p in provider.requests if op == "hypotheses" and "revisions" in p)
    feedback = revision["execution_feedback"]["h-1"]
    assert feedback["assessment"]["verdict"] == "against"
    assert feedback["c1_rationale"]
    assert state.calls == len(provider.requests) and state.charged_tokens == state.calls * 300
    for reg in store.list_registrations():
        assert reg.plan.costs_bps == (1.0,) and reg.plan.splits.holdout.start.year == 2020
        for r in store.records(reg.registration_id):
            if r.kind == "outcome" and r.payload["kind"] == "completed":
                assert r.payload["split"] in {"train", "validation"}
    # Import every cycle into a second member's store, including C1 decisions.
    receiver = LocalKnowledgeStore(tmp_path / "receiver")
    for path in (output / "packages").glob("*.zip"):
        reg = import_package(receiver, path)
        assert len(receiver.records(reg.registration_id)) == len(store.records(reg.registration_id))


async def test_three_cycles_stop_and_preserve_all_failures(tmp_path):
    state, store, _ = await run(tmp_path, provider=WorkflowProvider(always_against=True))
    assert state.status == "stopped" and state.stop_reason == "cycle_limit"
    assert state.cycle == 3 and state.execution_attempts == 9
    assert [a.action for a in state.attempts] == ["revise_hypothesis", "revise_hypothesis", "stop"]
    assert len(store.list_registrations()) == 3
    assert len({a.plan_id for a in state.attempts}) == 3
    assert not state.accepted_registration_ids


async def test_multiple_candidates_keep_their_own_revision_parent(tmp_path):
    class Mixed(WorkflowProvider):
        async def generate(self, request):
            response = await super().generate(request)
            payload = json.loads(request.payload_json)
            if request.operation == "hypotheses" and "revisions" not in payload:
                obj = json.loads(response.content)
                obj["hypotheses"][0]["conceptual_expression"] = "return(close, 5)"
                response = replace(response, content=json.dumps(obj))
            return response

    state, _, _ = await run(
        tmp_path,
        provider=Mixed(),
        limits=RunLimits(
            max_hypotheses=2,
            max_calls=60,
            max_total_tokens=1000000,
        ),
    )
    assert state.status == "completed" and len(state.accepted_registration_ids) == 2
    assert state.execution_attempts == 9
    first, second, revised = state.attempts
    assert first.hypothesis_id == "h-1" and first.action == "accept_candidate"
    assert second.hypothesis_id == revised.hypothesis_id == "h-2"
    assert revised.parent_registration_id == second.registration_id


async def test_execution_revision_keeps_the_original_issue_ledger(tmp_path):
    class WithIssue(WorkflowProvider):
        def __init__(self):
            super().__init__()
            self.scenario = "defense_wins"

        def _challenge(self, p):
            h = p["hypothesis"]
            if h["revision"] == 1:
                return ChallengeReport(
                    challenge_id="fixture-challenge",
                    hypothesis_id=h["hypothesis_id"],
                    revision=1,
                    verdict="pass",
                    alternative_explanation="Fixture concern.",
                    issues=(
                        ChallengeIssue(
                            issue_id="fixture-concern",
                            category="economic",
                            severity="advisory",
                            concern="Fixture proposes an alternative mechanism.",
                            required_test="Explain the existing controls.",
                        ),
                    ),
                )
            return super()._challenge(p)

    provider = WithIssue()
    state, _, output = await run(tmp_path, provider=provider)
    assert state.status == "completed" and state.cycle == 2
    later = [p for op, p in provider.requests if op == "challenge"][1]
    assert later["prior_issues"][0]["issue_id"] == "fixture-concern"
    assert later["prior_issues"][0]["status"] == "overruled"
    final = json.loads((output / "cycles/cycle-2/result.json").read_text())
    assert final["ledgers"][0]["issues"][0]["status"] == "overruled"


async def test_synthetic_stops_inconclusive_with_one_review(tmp_path):
    state, _, _ = await run(tmp_path, kind="synthetic", provider=WorkflowProvider(positive=True))
    assert state.status == "stopped" and state.stop_reason == "insufficient_evidence"
    assert state.cycle == 1 and state.attempts[0].verdict == "insufficient"


async def test_c1_cannot_override_synthetic_gate(tmp_path):
    state, store, _ = await run(tmp_path, kind="synthetic", provider=WorkflowProvider(illegal=True))
    assert state.status == "failed" and state.stop_reason == "InvalidResponse"
    assert not state.accepted_registration_ids
    assert not [r for r in store.records(state.attempts[0].registration_id) if r.kind == "decision"]


async def test_execution_revision_must_change_the_signal(tmp_path):
    state, store, _ = await run(tmp_path, provider=WorkflowProvider(unchanged=True))
    assert state.status == "failed" and state.stop_reason == "InvalidResponse"
    assert len(store.list_registrations()) == 1


@pytest.mark.parametrize("cap", [1, 3, 4])
async def test_global_execution_budget_is_not_reset_on_revision(tmp_path, cap):
    state, _, _ = await run(tmp_path, workflow_limits=WorkflowLimits(max_execution_attempts=cap))
    assert state.status == "stopped" and state.stop_reason == "budget_exhausted"
    assert state.execution_attempts == cap
    assert not state.accepted_registration_ids


@pytest.mark.parametrize("max_calls,executions", [(3, 0), (5, 0), (7, 3)])
async def test_model_budget_is_not_reset_on_revision(tmp_path, max_calls, executions):
    state, _, _ = await run(
        tmp_path,
        limits=RunLimits(
            max_hypotheses=1,
            max_calls=max_calls,
            max_total_tokens=1000000,
        ),
    )
    assert state.status == "stopped" and state.stop_reason == "budget_exhausted"
    assert state.calls == max_calls and state.execution_attempts == executions
    assert len(state.attempts) == (1 if executions else 0)


class FailingExecutor:
    def __init__(self, store, *, retryable=True):
        self.store, self.retryable = store, retryable

    async def execute(self, registration, *, run_id, **kwargs):
        outcome = ExecutionFailure(
            proposal_version="b-c6-v1",
            protocol_version=registration.protocol.protocol_version,
            run_id=run_id,
            research_id=registration.plan.research_id,
            plan_id=registration.plan.plan_id,
            plan_sha256=registration.plan_sha256,
            stage="backtest",
            code="TOOL_FAILED" if self.retryable else "DATA_QUALITY_FAILED",
            retryable=self.retryable,
            detail="Deliberate test fixture failure.",
        )
        self.store.record_outcome(registration.registration_id, outcome, idempotency_key=run_id)
        return outcome


async def engine(tmp_path, *, retryable=True, slow=False):
    data, request = inputs(tmp_path)
    output = tmp_path / "run"
    output.mkdir()
    audit = AuditLog(output / "events.jsonl")
    runtime = AgentRuntime(
        WorkflowProvider(),
        RunLimits(
            max_hypotheses=1,
            max_total_tokens=1000000,
            run_timeout_seconds=1 if slow else 60,
        ),
        audit,
    )
    store = LocalKnowledgeStore(output / "store")
    executor = FailingExecutor(store, retryable=retryable)
    if slow:

        async def wait_for_cancel(*args, **kwargs):
            await asyncio.sleep(10)

        executor.execute = wait_for_cancel
    runner = ResearchWorkflow(
        runtime,
        store,
        data,
        output,
        code_commit=COMMIT,
        code_dirty=True,
        source_kind="market",
        executor=executor,
    )
    try:
        return await runner.run(request), store
    finally:
        audit.close()


@pytest.mark.parametrize("retryable,expected", [(True, 2), (False, 1)])
async def test_execution_repair_is_separate_and_bounded(tmp_path, retryable, expected):
    state, store = await engine(tmp_path, retryable=retryable)
    assert state.status == "stopped" and state.stop_reason == "execution_failed"
    assert state.cycle == 1 and state.execution_attempts == expected
    assert len(store.list_registrations()) == 1
    assert len(state.attempts) == expected
    assert state.attempts[-1].action == "stop"


async def test_whole_workflow_timeout_preserves_partial_history(tmp_path):
    state, store = await engine(tmp_path, slow=True)
    assert state.status == "stopped" and state.stop_reason == "time_budget_exhausted"
    assert state.execution_attempts == 1 and len(store.list_registrations()) == 1


async def test_worker_is_terminated_on_cancellation(tmp_path, monkeypatch):
    class Process:
        returncode = None
        terminated = False

        async def communicate(self):
            raise asyncio.CancelledError

        def terminate(self):
            self.terminated = True

        async def wait(self):
            self.returncode = 1

    child = Process()

    async def spawn(*args, **kwargs):
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    store = LocalKnowledgeStore(tmp_path / "store")
    from execution_layer.protocol import MetricsProtocol

    reg = store.register(
        demo_plan("demo", metrics_only=True), MetricsProtocol(), code_commit=COMMIT, code_dirty=True
    )
    with pytest.raises(asyncio.CancelledError):
        await LocalWorkflowExecutor(store, tmp_path).execute(reg, split="train", run_id="cancel")
    assert child.terminated and child.returncode == 1


def test_cli_workflow_demo_needs_no_api_and_exchanges(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "research_layer",
            "workflow-demo",
            "--output",
            str(tmp_path / "demo"),
            "--code-commit",
            COMMIT,
            "--code-state",
            "dirty",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    state = WorkflowState.model_validate_json((tmp_path / "demo/run/workflow.json").read_text())
    assert state.stop_reason == "insufficient_evidence"
    assert (tmp_path / "demo/run/package-index.json").is_file()
