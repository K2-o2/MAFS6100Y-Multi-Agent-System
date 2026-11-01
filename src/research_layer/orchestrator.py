"""Deterministic research state machine. Member B's execution is a separate explicit boundary."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from .agents import ResearchAgents
from .contracts import (
    ChallengeReport,
    Contract,
    EvidenceAssessment,
    EvidencePacket,
    ExperimentPlan,
    Hypothesis,
    HypothesisBatch,
    HypothesisDecision,
    ResearchBrief,
    ResearchRequest,
    RoundDecision,
)
from .runtime import AgentRuntime, InvalidResponse


class Review(Contract):
    round_number: int = Field(ge=1)
    hypothesis: Hypothesis
    challenge: ChallengeReport
    decision: HypothesisDecision


class ResearchResult(Contract):
    provider_name: str
    model: str | None
    research_id: str
    status: Literal["plans_ready", "no_viable_hypothesis", "inconclusive"]
    brief: ResearchBrief
    evidence_assessment: EvidenceAssessment
    reviews: tuple[Review, ...]
    plans: tuple[ExperimentPlan, ...]
    unresolved_hypothesis_ids: tuple[str, ...]
    calls: int
    observed_tokens: int
    charged_tokens: int


def dump(value: Contract) -> dict[str, Any]:
    return value.model_dump(mode="json")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidResponse(message)


async def parallel(coroutines: list[Any]) -> list[Any]:
    # TaskGroup cancels and awaits siblings on failure; no orphan requests can outlive the run.
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(coro) for coro in coroutines]
    return [task.result() for task in tasks]


class ResearchOrchestrator:
    def __init__(self, runtime: AgentRuntime):
        self.runtime = runtime
        self.agents = ResearchAgents(runtime)

    async def run(self, request: ResearchRequest, evidence: EvidencePacket) -> ResearchResult:
        require(bool(evidence.items), "evidence packet is empty")
        ids = [item.evidence_id for item in evidence.items]
        require(len(ids) == len(set(ids)), "duplicate evidence IDs")
        require(
            all(item.available_at <= request.research_as_of for item in evidence.items),
            "evidence extends beyond research cutoff",
        )
        self.runtime.audit.emit(
            "research_started",
            research_id=request.research_id,
            snapshot_id=evidence.snapshot_id,
            limits=dump(self.runtime.limits),
        )
        try:
            async with asyncio.timeout(self.runtime.limits.run_timeout_seconds):
                result = await self._run(request, evidence)
        except BaseException as exc:
            self.runtime.audit.emit(
                "research_failed",
                error_type=type(exc).__name__,
                calls=self.runtime.calls,
                charged_tokens=self.runtime.charged_tokens,
            )
            raise
        self.runtime.audit.emit(
            "research_finished",
            status=result.status,
            plans=len(result.plans),
            calls=result.calls,
            charged_tokens=result.charged_tokens,
        )
        return result

    async def _run(self, request: ResearchRequest, evidence: EvidencePacket) -> ResearchResult:
        brief = await self.agents.invoke("chair_brief", {"request": dump(request)}, ResearchBrief)
        require(
            brief.research_id == request.research_id
            and brief.universe == request.universe
            and brief.research_as_of == request.research_as_of,
            "C1 changed the research scope",
        )
        require(set(request.constraints) <= set(brief.constraints), "C1 dropped constraints")
        assessment = await self.agents.invoke(
            "evidence", {"brief": dump(brief), "evidence": dump(evidence)}, EvidenceAssessment
        )
        require(assessment.brief_id == brief.brief_id, "C2 brief reference mismatch")
        allowed_evidence = {item.evidence_id for item in evidence.items}
        require(
            all(set(claim.evidence_ids) <= allowed_evidence for claim in assessment.claims),
            "C2 cited unknown evidence",
        )
        require(
            set(evidence.limitations) <= set(assessment.limitations), "C2 omitted data limitations"
        )
        base = {
            "brief": dump(brief),
            "evidence": dump(evidence),
            "assessment": dump(assessment),
            "max_hypotheses": self.runtime.limits.max_hypotheses,
        }
        batch = await self.agents.invoke("hypotheses", base, HypothesisBatch)
        self._check_batch(batch, brief, evidence)
        require(all(h.revision == 1 for h in batch.hypotheses), "initial revisions must be 1")
        active = list(batch.hypotheses)
        history: list[Review] = []
        plans: list[ExperimentPlan] = []
        unresolved: tuple[str, ...] = ()
        for round_number in range(1, self.runtime.limits.max_rounds + 1):
            # Each C4 call sees one hypothesis and source material, with no C3 chat history,
            # other candidates' critiques, previous verdicts or chair's preferred outcome.
            challenges = await parallel(
                [
                    self.agents.invoke(
                        "challenge",
                        {
                            "brief": dump(brief),
                            "evidence": dump(evidence),
                            "assessment": dump(assessment),
                            "hypothesis": dump(h),
                        },
                        ChallengeReport,
                    )
                    for h in active
                ]
            )
            for h, challenge in zip(active, challenges, strict=True):
                require(
                    (challenge.hypothesis_id, challenge.revision) == (h.hypothesis_id, h.revision),
                    "C4 hypothesis reference mismatch",
                )
            decision = await self.agents.invoke(
                "chair_decision",
                {
                    "brief": dump(brief),
                    "hypotheses": [dump(h) for h in active],
                    "challenges": [dump(c) for c in challenges],
                },
                RoundDecision,
            )
            expected = {(h.hypothesis_id, h.revision) for h in active}
            actual = [(d.hypothesis_id, d.revision) for d in decision.decisions]
            require(
                len(actual) == len(expected) and set(actual) == expected,
                "C1 decisions must cover each current hypothesis exactly once",
            )
            decisions = {d.hypothesis_id: d for d in decision.decisions}
            accepted: list[tuple[Hypothesis, ChallengeReport]] = []
            revise: list[Review] = []
            for hypothesis, challenge in zip(active, challenges, strict=True):
                d = decisions[hypothesis.hypothesis_id]
                if challenge.verdict == "reject":
                    require(d.action == "reject", "C1 cannot override C4 rejection")
                if d.action == "advance":
                    require(
                        challenge.verdict == "pass"
                        and not any(i.severity == "blocking" for i in challenge.issues),
                        "C1 cannot advance unresolved blocking challenges",
                    )
                    accepted.append((hypothesis, challenge))
                review = Review(
                    round_number=round_number,
                    hypothesis=hypothesis,
                    challenge=challenge,
                    decision=d,
                )
                history.append(review)
                if d.action == "revise":
                    revise.append(review)
            designed = await parallel(
                [
                    self.agents.invoke(
                        "design",
                        {
                            "request": dump(request),
                            "brief": dump(brief),
                            "evidence": dump(evidence),
                            "hypothesis": dump(h),
                            "challenge": dump(c),
                        },
                        ExperimentPlan,
                    )
                    for h, c in accepted
                ]
            )
            for plan, (h, c) in zip(designed, accepted, strict=True):
                self._check_plan(plan, request, evidence, h, c)
                require(plan.plan_id not in {p.plan_id for p in plans}, "duplicate plan ID")
                plans.append(plan)
            self.runtime.audit.emit(
                "round_finished",
                round_number=round_number,
                advanced=len(accepted),
                revised=len(revise),
                rejected=len(active) - len(accepted) - len(revise),
            )
            if not revise:
                break
            if round_number == self.runtime.limits.max_rounds:
                unresolved = tuple(r.hypothesis.hypothesis_id for r in revise)
                break
            revised = await self.agents.invoke(
                "hypotheses",
                {
                    **base,
                    "revisions": [dump(r) for r in revise],
                    "max_hypotheses": len(revise),
                },
                HypothesisBatch,
            )
            self._check_batch(revised, brief, evidence)
            old_revisions = {r.hypothesis.hypothesis_id: r.hypothesis.revision for r in revise}
            require(
                {h.hypothesis_id for h in revised.hypotheses} == set(old_revisions),
                "revision must preserve exactly the requested candidate IDs",
            )
            require(
                all(h.revision == old_revisions[h.hypothesis_id] + 1 for h in revised.hypotheses),
                "revision must increment exactly once",
            )
            active = list(revised.hypotheses)
        status = (
            "inconclusive" if unresolved else "plans_ready" if plans else "no_viable_hypothesis"
        )
        return ResearchResult(
            provider_name=self.runtime.provider.name,
            model=getattr(self.runtime.provider, "model", None),
            research_id=request.research_id,
            status=status,
            brief=brief,
            evidence_assessment=assessment,
            reviews=tuple(history),
            plans=tuple(plans),
            unresolved_hypothesis_ids=unresolved,
            calls=self.runtime.calls,
            observed_tokens=self.runtime.observed_tokens,
            charged_tokens=self.runtime.charged_tokens,
        )

    def _check_batch(
        self, batch: HypothesisBatch, brief: ResearchBrief, evidence: EvidencePacket
    ) -> None:
        require(
            len(batch.hypotheses) <= self.runtime.limits.max_hypotheses,
            "C3 exceeded candidate budget",
        )
        ids = [h.hypothesis_id for h in batch.hypotheses]
        require(len(set(ids)) == len(ids), "duplicate hypothesis IDs")
        allowed = {e.evidence_id for e in evidence.items}
        for h in batch.hypotheses:
            require(h.brief_id == brief.brief_id, "C3 brief reference mismatch")
            require(
                set(h.required_fields) <= set(evidence.available_fields),
                "C3 requested unavailable fields",
            )
            require(set(h.evidence_ids) <= allowed, "C3 cited unknown evidence")

    @staticmethod
    def _check_plan(
        plan: ExperimentPlan,
        request: ResearchRequest,
        evidence: EvidencePacket,
        hypothesis: Hypothesis,
        challenge: ChallengeReport,
    ) -> None:
        require(
            (plan.research_id, plan.hypothesis_id, plan.revision, plan.snapshot_id, plan.universe)
            == (
                request.research_id,
                hypothesis.hypothesis_id,
                hypothesis.revision,
                evidence.snapshot_id,
                request.universe,
            ),
            "C5 plan references or universe mismatch",
        )
        require(plan.splits == request.splits, "C5 changed locked time splits")
        factor = plan.factor
        require(
            (
                factor.conceptual_expression,
                factor.lookback_days,
                factor.direction,
                set(factor.required_fields),
                plan.holding_period_days,
            )
            == (
                hypothesis.conceptual_expression,
                hypothesis.lookback_days,
                hypothesis.direction,
                set(hypothesis.required_fields),
                hypothesis.holding_period_days,
            ),
            "C5 changed the hypothesis instead of designing its experiment",
        )
        issues = {i.issue_id for i in challenge.issues}
        covered = {issue_id for t in plan.tests for issue_id in t.addresses_issue_ids}
        require(covered == issues, "C5 must cover every challenge issue without unknown IDs")


def save_json(path: Path, value: Contract | dict[str, Any]) -> None:
    content = dump(value) if isinstance(value, Contract) else value
    path.write_text(
        json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def plan_digest(plan: ExperimentPlan) -> str:
    """Content address for member B's registration and future spec freezing."""
    return hashlib.sha256(json.dumps(dump(plan), sort_keys=True).encode()).hexdigest()
