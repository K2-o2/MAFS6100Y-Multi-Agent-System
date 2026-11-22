import json

import pytest
from conftest import RecordingProvider

from research_layer.mock import MockProvider
from research_layer.orchestrator import ResearchOrchestrator, plan_digest
from research_layer.report import render_report
from research_layer.runtime import InvalidResponse
from research_layer.sample import sample_evidence, sample_request


@pytest.mark.parametrize(
    "scenario,status,count,calls,stop,unresolved",
    [
        ("pass", "plans_ready", 2, 10, "converged", 0),
        ("revise_once", "plans_ready", 2, 16, "converged", 0),
        ("reject", "no_viable_hypothesis", 0, 8, "converged", 0),
        ("always_revise", "inconclusive", 0, 14, "round_limit", 2),
        ("stable", "inconclusive", 0, 12, "stable", 2),
        ("defense_wins", "plans_ready", 2, 10, "converged", 0),
        ("data_blocker", "no_viable_hypothesis", 0, 12, "converged", 0),
        ("same_category", "inconclusive", 0, 14, "stable", 2),
    ],
)
async def test_workflow_branches(runtime_factory, scenario, status, count, calls, stop, unresolved):
    runtime = runtime_factory(MockProvider(scenario))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert (result.status, len(result.plans), result.calls) == (status, count, calls)
    assert result.stop_reason == stop
    assert len(result.unresolved_hypothesis_ids) == unresolved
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
        assert set(context) == {
            "brief",
            "evidence",
            "assessment",
            "hypothesis",
            "prior_issues",
            "prior_blocking_issues",
            "revision_delta",
            "data_readiness",
            "metric_feedback",
            "round",
        }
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
        obj["splits"]["holdout"]["start"] = "2023-06-01"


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
        (mutate_unknown_field, "unavailable fields"),
        (mutate_duplicate_hypothesis, "duplicate hypothesis"),
        (mutate_challenge_reference, "C4 hypothesis"),
        (mutate_decisions, "exactly once"),
        (mutate_plan_split, "time splits"),
        (mutate_plan_expression, "changed the hypothesis"),
        (mutate_coverage, "every sustained"),
    ],
)
async def test_semantically_invalid_outputs_fail_closed(runtime_factory, mutation, message):
    runtime = runtime_factory(RecordingProvider(mutate=mutation))
    with pytest.raises(InvalidResponse, match=message):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_omitted_limitations_are_restored_from_the_packet(runtime_factory):
    provider = RecordingProvider(mutate=mutate_dropped_limits)
    runtime = runtime_factory(provider)
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert set(sample_evidence().limitations) <= set(result.evidence_assessment.limitations)
    assert "everything is fine" in result.evidence_assessment.limitations
    events = (runtime.audit.directory / "events.jsonl").read_text(encoding="utf-8")
    assert "evidence_limitations_restored" in events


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
    assert result.calls == 7


async def test_defense_must_answer_every_open_issue(runtime_factory):
    def drop_defense(op, obj):
        if op == "defense":
            obj["defenses"] = obj["defenses"][:0]

    runtime = runtime_factory(RecordingProvider(mutate=drop_defense))
    with pytest.raises(InvalidResponse, match="defense must address"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_chair_must_rule_every_new_issue(runtime_factory):
    def drop_rulings(op, obj):
        if op == "chair_decision":
            for d in obj["decisions"]:
                d["rulings"] = []

    runtime = runtime_factory(RecordingProvider(mutate=drop_rulings))
    with pytest.raises(InvalidResponse, match="rule every new issue"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_chair_cannot_resolve_unknown_issue(runtime_factory):
    def unknown_resolution(op, obj):
        if op == "chair_decision":
            for d in obj["decisions"]:
                if d["revision"] > 1:
                    d["resolved_issue_ids"] = ["not-in-the-ledger"]

    runtime = runtime_factory(RecordingProvider("revise_once", mutate=unknown_resolution))
    with pytest.raises(InvalidResponse, match="unknown issue"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_revision_resolution_clears_a_blocking_issue(runtime_factory):
    runtime = runtime_factory(MockProvider("revise_once"))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "plans_ready"
    statuses = {
        row.issue.issue_id: row.status for ledger in result.ledgers for row in ledger.issues
    }
    assert statuses["liquidity-confounding"] == "resolved"
    assert statuses["cost-sensitivity"] == "sustained"


async def test_defense_overruling_allows_advancement(runtime_factory):
    runtime = runtime_factory(MockProvider("defense_wins"))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "plans_ready"
    row = next(
        row
        for ledger in result.ledgers
        for row in ledger.issues
        if row.issue.issue_id == "size-exposure"
    )
    assert row.status == "overruled"
    assert row.defense is not None and row.defense.stance == "contest"


async def test_stable_debate_stops_without_new_issues(runtime_factory):
    runtime = runtime_factory(MockProvider("stable"))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "inconclusive"
    assert result.stop_reason == "stable"
    ledgers = {ledger.hypothesis_id: ledger for ledger in result.ledgers}
    issue = ledgers["h-1"].issues[0]
    assert issue.repeats == 1
    assert issue.first_round == 1 and issue.last_round == 2


async def test_c4_must_close_prior_blocking_issues(runtime_factory):
    def drop_verdicts(op, obj):
        if op == "challenge":
            obj["prior_issue_verdicts"] = []

    runtime = runtime_factory(RecordingProvider("revise_once", drop_verdicts))
    with pytest.raises(InvalidResponse, match="resolved/still_open"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_chair_cannot_resolve_issue_challenger_still_considers_open(runtime_factory):
    def force_resolve(op, obj):
        if op == "chair_decision":
            for decision in obj["decisions"]:
                if decision["revision"] > 1:
                    decision["resolved_issue_ids"] = ["liquidity-confounding"]

    runtime = runtime_factory(RecordingProvider("stable", force_resolve))
    with pytest.raises(InvalidResponse, match="still considers open"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_revision_delta_exposes_a_no_op_expression_change(runtime_factory):
    provider = RecordingProvider("revise_once")
    runtime = runtime_factory(provider)
    await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    round_two = [
        json.loads(call.payload_json)
        for call in provider.requests
        if call.role == "C4" and json.loads(call.payload_json)["round"] == 2
    ]
    assert round_two
    delta = round_two[0]["revision_delta"]
    assert delta["expression_changed"] is False
    assert delta["previous_expression"] == "-return(close, 5)"
    assert round_two[0]["prior_blocking_issues"][0]["issue_id"] == "liquidity-confounding"


async def test_scope_punctuation_is_tolerated_but_scope_changes_are_not(runtime_factory):
    def add_period(op, obj):
        if op == "chair_brief":
            obj["universe"] += "."

    runtime = runtime_factory(RecordingProvider(mutate=add_period))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "plans_ready"


async def test_request_constraints_are_restored_before_downstream_roles(runtime_factory):
    def drop_constraints(op, obj):
        if op == "chair_brief":
            obj["constraints"] = []

    provider = RecordingProvider(mutate=drop_constraints)
    runtime = runtime_factory(provider)
    request = sample_request()
    result = await ResearchOrchestrator(runtime).run(request, sample_evidence())
    assert set(request.constraints) <= set(result.brief.constraints)
    evidence_call = next(r for r in provider.requests if r.operation == "evidence")
    assert set(request.constraints) <= set(
        json.loads(evidence_call.payload_json)["brief"]["constraints"]
    )
    assert '"request_constraints_restored"' in (runtime.audit.directory / "events.jsonl").read_text(
        encoding="utf-8"
    )
    raw = json.loads((runtime.audit.directory / "calls/0001-output.json").read_bytes())
    assert raw["constraints"] == []


async def test_data_blocker_is_rejected_after_one_failed_revision(runtime_factory):
    runtime = runtime_factory(MockProvider("data_blocker"))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "no_viable_hypothesis"
    final = [review for review in result.reviews if review.round_number == 2]
    assert final and all(review.decision.action == "reject" for review in final)
    assert all("Protocol:" in review.decision.rationale for review in final)
    events = (runtime.audit.directory / "events.jsonl").read_text(encoding="utf-8")
    assert "candidate_marked_untestable" in events


async def test_same_category_revision_stops_before_another_round(runtime_factory):
    runtime = runtime_factory(MockProvider("same_category"))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "inconclusive"
    assert result.stop_reason == "stable"
    events = (runtime.audit.directory / "events.jsonl").read_text(encoding="utf-8")
    assert '"reason": "same_category"' in events


async def test_data_blocker_overrides_an_advance_attempt(runtime_factory):
    def force_advance(op, obj):
        if op == "chair_decision":
            for decision in obj["decisions"]:
                if decision["revision"] > 1:
                    decision["action"] = "advance"

    runtime = runtime_factory(RecordingProvider("data_blocker", force_advance))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "no_viable_hypothesis"
    final = [review for review in result.reviews if review.round_number == 2]
    assert final and all(review.decision.action == "reject" for review in final)


async def test_scope_extension_is_tolerated(runtime_factory):
    def extend_scope(op, obj):
        if op == "chair_brief":
            obj["universe"] += " Each signal date must intersect membership with available data."

    runtime = runtime_factory(RecordingProvider(mutate=extend_scope))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status == "plans_ready"


async def test_c3_must_choose_a_horizon_tier(runtime_factory):
    def drop_tier(op, obj):
        if op == "hypotheses":
            for hypothesis in obj["hypotheses"]:
                hypothesis.pop("horizon_tier", None)

    runtime = runtime_factory(RecordingProvider(mutate=drop_tier))
    with pytest.raises(InvalidResponse, match="horizon tier"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_plan_must_address_overlapping_labels(runtime_factory):
    def weaken_plan(op, obj):
        if op == "design":
            for test in obj["tests"]:
                test["procedure"] = "Report the point estimate."

    runtime = runtime_factory(RecordingProvider(mutate=weaken_plan))
    with pytest.raises(InvalidResponse, match="overlapping-label"):
        await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())


async def test_c4_may_report_extra_prior_verdicts(runtime_factory):
    def add_extra(op, obj):
        if op == "challenge" and obj.get("prior_issue_verdicts"):
            obj["prior_issue_verdicts"].append(
                {
                    "issue_id": "extra-nonblocking",
                    "status": "still_open",
                    "reason": "extra test-required issue",
                }
            )

    runtime = runtime_factory(RecordingProvider(mutate=add_extra))
    result = await ResearchOrchestrator(runtime).run(sample_request(), sample_evidence())
    assert result.status in {"plans_ready", "inconclusive", "no_viable_hypothesis"}


async def test_metric_feedback_reaches_c4_and_chair(runtime_factory):
    feedback = {"train": {"rank_ic": 0.06}, "validation": {"rank_ic": 0.04}}
    provider = RecordingProvider()
    runtime = runtime_factory(provider)
    result = await ResearchOrchestrator(
        runtime, metric_feedback=lambda _hypothesis, _request: feedback
    ).run(sample_request(), sample_evidence())
    assert result.status in {"plans_ready", "inconclusive", "no_viable_hypothesis"}
    c4 = [json.loads(call.payload_json) for call in provider.requests if call.role == "C4"]
    assert c4 and c4[0]["metric_feedback"] == feedback
    chair = [
        json.loads(call.payload_json)
        for call in provider.requests
        if call.role == "C1" and call.operation == "chair_decision"
    ]
    assert chair and chair[0]["cases"][0]["metric_feedback"] == feedback
