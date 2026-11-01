import json

import pytest
from conftest import RecordingProvider

from research_layer.mock import MockProvider
from research_layer.orchestrator import ResearchOrchestrator, plan_digest
from research_layer.report import render_report
from research_layer.runtime import InvalidResponse
from research_layer.sample import sample_evidence, sample_request


@pytest.mark.parametrize(
    "scenario,status,count,calls",
    [
        ("pass", "plans_ready", 2, 8),
        ("revise_once", "plans_ready", 2, 12),
        ("reject", "no_viable_hypothesis", 0, 6),
        ("always_revise", "inconclusive", 0, 10),
    ],
)
async def test_workflow_branches(runtime_factory, scenario, status, count, calls):
    runtime = runtime_factory(MockProvider(scenario))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert (result.status, len(result.plans), result.calls) == (status, count, calls)
    assert len(result.unresolved_hypothesis_ids) == (2 if scenario == "always_revise" else 0)
    assert "No backtest has been run" in render_report(result)
    assert result.observed_tokens == calls * 300
    if result.plans:
        assert len(plan_digest(result.plans[0])) == 64


async def test_critic_context_is_isolated(runtime_factory):
    provider = RecordingProvider("revise_once")
    runtime = runtime_factory(provider)
    await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    critics = [r for r in provider.requests if r.role == "C4"]
    assert len(critics) == 4
    for call in critics:
        context = json.loads(call.payload_json)
        assert set(context) == {"brief", "evidence", "assessment", "hypothesis"}
        assert "revisions" not in context and "challenges" not in context
        assert "fresh context" in call.system


async def test_future_evidence_is_rejected_before_model_call(runtime_factory):
    e = sample_evidence()
    future = e.items[0].model_copy(update={"available_at": sample_request().splits.holdout.start})
    runtime = runtime_factory()
    with pytest.raises(InvalidResponse, match="cutoff"):
        await ResearchOrchestrator(runtime).run(
            sample_request(), e.model_copy(update={"items": (future,)})
        )
    assert runtime.calls == 0


def mutate_chair_scope(op, obj):
    if op == "chair_brief":
        obj["universe"] = "current members only"


def mutate_unknown_evidence(op, obj):
    if op == "evidence":
        obj["claims"][0]["evidence_ids"] = ["invented"]


def mutate_dropped_limits(op, obj):
    if op == "evidence":
        obj["limitations"] = ["everything is fine"]


def mutate_unknown_field(op, obj):
    if op == "hypotheses":
        obj["hypotheses"][0]["required_fields"] = ["future_earnings"]


def mutate_duplicate_hypothesis(op, obj):
    if op == "hypotheses":
        obj["hypotheses"][1]["hypothesis_id"] = obj["hypotheses"][0]["hypothesis_id"]


def mutate_challenge_reference(op, obj):
    if op == "challenge":
        obj["hypothesis_id"] = "unrelated"


def mutate_decisions(op, obj):
    if op == "chair_decision":
        obj["decisions"] = obj["decisions"][:1]


def mutate_plan_split(op, obj):
    if op == "design":
        obj["splits"]["holdout"]["end"] = "2025-12-31"


def mutate_plan_expression(op, obj):
    if op == "design":
        obj["factor"]["conceptual_expression"] = "future_return(close, 5)"


def mutate_coverage(op, obj):
    if op == "design":
        obj["tests"][0]["addresses_issue_ids"] = []


@pytest.mark.parametrize(
    "mutation,message",
    [
        (mutate_chair_scope, "scope"),
        (mutate_unknown_evidence, "unknown evidence"),
        (mutate_dropped_limits, "limitations"),
        (mutate_unknown_field, "unavailable fields"),
        (mutate_duplicate_hypothesis, "duplicate hypothesis"),
        (mutate_challenge_reference, "C4 hypothesis"),
        (mutate_decisions, "exactly once"),
        (mutate_plan_split, "time splits"),
        (mutate_plan_expression, "changed the hypothesis"),
        (mutate_coverage, "every challenge"),
    ],
)
async def test_semantically_invalid_outputs_fail_closed(runtime_factory, mutation, message):
    runtime = runtime_factory(RecordingProvider(mutate=mutation))
    with pytest.raises(InvalidResponse, match=message):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_chair_cannot_override_blocking_challenge(runtime_factory):
    def force_advance(op, obj):
        if op == "chair_decision":
            for d in obj["decisions"]:
                d["action"] = "advance"

    runtime = runtime_factory(RecordingProvider("always_revise", force_advance))
    with pytest.raises(InvalidResponse, match="blocking"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_initial_revision_and_revisions_are_checked(runtime_factory):
    def bad_revision(op, obj):
        if op == "hypotheses":
            for h in obj["hypotheses"]:
                h["revision"] += 1

    runtime = runtime_factory(RecordingProvider(mutate=bad_revision))
    with pytest.raises(InvalidResponse, match="initial revisions"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_single_candidate_budget(runtime_factory):
    runtime = runtime_factory(max_hypotheses=1)
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert len(result.plans) == 1
    assert result.calls == 6
