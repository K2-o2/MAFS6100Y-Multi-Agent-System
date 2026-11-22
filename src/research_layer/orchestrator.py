"""Bounded adversarial research state machine: propose, attack, defend, adjudicate.

Each round is attack (C4) -> defense (C3) -> per-issue adjudication (C1). Only the compact issue
ledger crosses role boundaries, so context grows with the number of distinct defects, not with
conversation length. Member B's execution remains a separate explicit boundary.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from .agents import ResearchAgents
from .contracts import (
    ChallengeReport,
    Contract,
    DefenseReport,
    EvidenceAssessment,
    EvidencePacket,
    ExperimentPlan,
    Hypothesis,
    HypothesisBatch,
    HypothesisDecision,
    HypothesisLedger,
    ResearchBrief,
    ResearchRequest,
    RoundDecision,
)
from .ledger import IssueLedger
from .preflight import data_readiness
from .runtime import AgentRuntime, InvalidResponse

StopReason = Literal["converged", "stable", "round_limit"]


class Review(Contract):
    round_number: int = Field(ge=1)
    hypothesis: Hypothesis
    challenge: ChallengeReport
    defense: DefenseReport | None = None
    decision: HypothesisDecision
    new_issue_ids: tuple[str, ...] = ()


class ResearchResult(Contract):
    provider_name: str
    model: str | None
    research_id: str
    status: Literal["plans_ready", "no_viable_hypothesis", "inconclusive"]
    stop_reason: StopReason
    data_readiness: dict[str, Any] = {}
    brief: ResearchBrief
    evidence_assessment: EvidenceAssessment
    reviews: tuple[Review, ...]
    ledgers: tuple[HypothesisLedger, ...]
    plans: tuple[ExperimentPlan, ...]
    unresolved_hypothesis_ids: tuple[str, ...]
    calls: int
    observed_tokens: int
    charged_tokens: int


def _untestable_reason(
    ledger: IssueLedger,
    challenge: ChallengeReport,
    round_number: int,
    delta: dict[str, Any] | None,
) -> str | None:
    """A data blocker that survived a revision without a formula change is not testable here."""
    if delta is None or delta.get("expression_changed"):
        return None
    still_open = {
        verdict.issue_id
        for verdict in challenge.prior_issue_verdicts
        if verdict.status == "still_open"
    }
    records = {record.issue.issue_id: record for record in ledger.records().issues}
    for issue_id in sorted(still_open):
        record = records.get(issue_id)
        if record is None:
            continue
        if (
            record.issue.severity == "blocking"
            and record.issue.blocker_kind == "data"
            and record.first_round < round_number
        ):
            return (
                f"data blocker {issue_id} is still open after a revision that did not change "
                "the formula"
            )
    return None


def _category_stable(
    ledger: IssueLedger,
    review: Review,
    round_number: int,
    previous: Hypothesis | None,
) -> bool:
    """No new defect category and no formula change means another round adds no information."""
    delta = _revision_delta(previous, review.hypothesis)
    if delta is None or delta["expression_changed"]:
        return False
    records = {record.issue.issue_id: record for record in ledger.records().issues}
    fresh = {records[i].issue.category for i in review.new_issue_ids if i in records}
    if not fresh:
        return False
    prior = {
        record.issue.category
        for record in ledger.records().issues
        if record.first_round < round_number
    }
    return fresh <= prior


def _scope_key(value: str) -> str:
    """Compare scope text without punishing punctuation or whitespace normalization."""
    return " ".join(value.split()).strip().rstrip(".;,").lower()


def _tokens(value: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _scope_key(value)))


def _similar(left: str, right: str) -> float:
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return 1.0 if not a and not b else 0.0
    return len(a & b) / len(a | b)


def _same_scope(brief: str, request: str) -> bool:
    """C1 may clarify or extend the wording, but may not replace the universe."""
    left, right = _scope_key(brief), _scope_key(request)
    if left == right or right in left or left in right:
        return True
    return _similar(brief, request) >= 0.6


def _covers(original: str, candidate: str) -> bool:
    base, other = _scope_key(original), _scope_key(candidate)
    if base == other or base in other:
        return True
    return _similar(original, candidate) >= 0.6


def _revision_delta(previous: Hypothesis | None, current: Hypothesis) -> dict[str, Any] | None:
    """A compact diff so C4 and C1 can see whether a revision actually changed anything."""
    if previous is None:
        return None
    return {
        "previous_expression": previous.conceptual_expression,
        "expression_changed": previous.conceptual_expression != current.conceptual_expression,
        "mechanism_changed": previous.mechanism != current.mechanism,
        "prediction_changed": previous.prediction != current.prediction,
        "assumptions_changed": previous.assumptions != current.assumptions,
        "falsification_changed": previous.falsification != current.falsification,
        "lookback_changed": previous.lookback_days != current.lookback_days,
        "holding_changed": previous.holding_period_days != current.holding_period_days,
        "direction_changed": previous.direction != current.direction,
    }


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
    def __init__(self, runtime: AgentRuntime, metric_feedback=None, execution_profile=None):
        self.runtime = runtime
        self.agents = ResearchAgents(runtime)
        self.metric_feedback = metric_feedback
        self.execution_profile = execution_profile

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
            stop_reason=result.stop_reason,
            plans=len(result.plans),
            calls=result.calls,
            charged_tokens=result.charged_tokens,
        )
        return result

    async def _run(self, request: ResearchRequest, evidence: EvidencePacket) -> ResearchResult:
        brief = await self.agents.invoke(
            "chair_brief",
            {
                "request": dump(request),
                **({"execution_profile": self.execution_profile} if self.execution_profile else {}),
            },
            ResearchBrief,
        )
        require(
            brief.research_id == request.research_id
            and _same_scope(brief.universe, request.universe)
            and brief.research_as_of == request.research_as_of,
            "C1 changed the research scope",
        )
        # User constraints are owned by the request, not by the model's paraphrase.
        # Keep the raw response in calls/ and restore canonical clauses downstream.
        missing_constraints = tuple(c for c in request.constraints if c not in brief.constraints)
        if missing_constraints:
            self.runtime.audit.emit("request_constraints_restored", count=len(missing_constraints))
            brief = brief.model_copy(
                update={
                    "constraints": (
                        *request.constraints,
                        *(c for c in brief.constraints if c not in request.constraints),
                    )
                }
            )
        require(
            all(
                any(_covers(constraint, item) for item in brief.constraints)
                for constraint in request.constraints
            ),
            "C1 dropped constraints",
        )
        readiness = data_readiness(evidence)
        self.runtime.audit.emit("data_readiness", flags=readiness["flags"])
        assessment = await self.agents.invoke(
            "evidence", {"brief": dump(brief), "evidence": dump(evidence)}, EvidenceAssessment
        )
        require(assessment.brief_id == brief.brief_id, "C2 brief reference mismatch")
        allowed_evidence = {item.evidence_id for item in evidence.items}
        require(
            all(set(claim.evidence_ids) <= allowed_evidence for claim in assessment.claims),
            "C2 cited unknown evidence",
        )
        # The packet owns its limitations. A model may rephrase them, but it may not delete one;
        # restore anything omitted and audit the omission instead of trusting a string match.
        missing = tuple(item for item in evidence.limitations if item not in assessment.limitations)
        if missing:
            self.runtime.audit.emit("evidence_limitations_restored", count=len(missing))
            assessment = EvidenceAssessment(
                brief_id=assessment.brief_id,
                claims=assessment.claims,
                limitations=(*assessment.limitations, *missing),
            )
        base = {
            "brief": dump(brief),
            "evidence": dump(evidence),
            "assessment": dump(assessment),
            "max_hypotheses": self.runtime.limits.max_hypotheses,
            **({"execution_profile": self.execution_profile} if self.execution_profile else {}),
        }
        batch = await self.agents.invoke("hypotheses", base, HypothesisBatch)
        self._check_batch(batch, brief, evidence)
        require(all(h.revision == 1 for h in batch.hypotheses), "initial revisions must be 1")
        return await self._debate(request, evidence, brief, assessment, batch)

    async def revise(
        self,
        request: ResearchRequest,
        evidence: EvidencePacket,
        previous: ResearchResult,
        feedback: dict[str, Any],
    ) -> ResearchResult:
        """Continue existing candidates from formal execution evidence without resetting budgets."""
        require(previous.research_id == request.research_id, "revision research mismatch")
        old = {r.hypothesis.hypothesis_id: r.hypothesis for r in previous.reviews}
        require(bool(feedback) and set(feedback) <= set(old), "unknown revision candidate")
        base = {
            "brief": dump(previous.brief),
            "evidence": dump(evidence),
            "assessment": dump(previous.evidence_assessment),
            "max_hypotheses": len(feedback),
            "execution_profile": self.execution_profile,
            "metric_feedback": feedback,
            "execution_feedback": feedback,
            "revisions": [
                {
                    "hypothesis": dump(old[hid]),
                    "execution_feedback": feedback[hid],
                    "sustained_issues": [
                        dump(row)
                        for ledger in previous.ledgers
                        if ledger.hypothesis_id == hid
                        for row in ledger.issues
                        if row.status == "sustained"
                    ],
                }
                for hid in feedback
            ],
        }
        batch = await self.agents.invoke("hypotheses", base, HypothesisBatch)
        self._check_batch(batch, previous.brief, evidence)
        require(
            {h.hypothesis_id for h in batch.hypotheses} == set(feedback),
            "execution revision must preserve exactly the requested candidate IDs",
        )
        for h in batch.hypotheses:
            prior = old[h.hypothesis_id]
            require(h.revision == prior.revision + 1, "execution revision must increment once")
            require(
                (h.conceptual_expression, h.direction, h.holding_period_days)
                != (prior.conceptual_expression, prior.direction, prior.holding_period_days),
                "execution revision must change the signal, direction or horizon",
            )
        return await self._debate(
            request,
            evidence,
            previous.brief,
            previous.evidence_assessment,
            batch,
            previous=previous,
            prior_hypotheses=old,
            execution_feedback=feedback,
        )

    async def _debate(
        self,
        request,
        evidence,
        brief,
        assessment,
        batch,
        *,
        previous=None,
        prior_hypotheses=None,
        execution_feedback=None,
    ) -> ResearchResult:
        readiness = data_readiness(evidence)
        allowed_evidence = {item.evidence_id for item in evidence.items}
        base = {
            "brief": dump(brief),
            "evidence": dump(evidence),
            "assessment": dump(assessment),
            "max_hypotheses": self.runtime.limits.max_hypotheses,
            **({"execution_profile": self.execution_profile} if self.execution_profile else {}),
        }
        active = list(batch.hypotheses)
        ledgers = {
            h.hypothesis_id: IssueLedger(
                h.hypothesis_id,
                self.runtime.limits.max_total_issues,
                self.runtime.limits.max_issues_per_candidate,
            )
            for h in active
        }
        if previous is not None:
            saved = {row.hypothesis_id: row for row in previous.ledgers}
            for h in active:
                ledgers[h.hypothesis_id] = IssueLedger.restore(
                    saved[h.hypothesis_id],
                    self.runtime.limits.max_total_issues,
                    self.runtime.limits.max_issues_per_candidate,
                )
        history: list[Review] = []
        plans: list[ExperimentPlan] = []
        unresolved: tuple[str, ...] = ()
        stop_reason: StopReason = "converged"
        previous_versions = prior_hypotheses or {}
        round_offset = max((r.round_number for r in previous.reviews), default=0) if previous else 0

        for local_round in range(1, self.runtime.limits.max_rounds + 1):
            round_number = round_offset + local_round
            feedback = dict(execution_feedback or {})
            if self.metric_feedback is not None:
                for h in active:
                    try:
                        feedback[h.hypothesis_id] = self.metric_feedback(h, request)
                    except Exception as exc:  # noqa: BLE001
                        feedback[h.hypothesis_id] = {"error": f"{type(exc).__name__}: {exc}"}
                self.runtime.audit.emit("metric_feedback", round=round_number, values=feedback)
            # C4 sees one hypothesis plus the compact ledger, never C3's chat history.
            challenges = await parallel(
                [
                    self.agents.invoke(
                        "challenge",
                        {
                            "brief": dump(brief),
                            "evidence": dump(evidence),
                            "assessment": dump(assessment),
                            "hypothesis": dump(h),
                            **(
                                {"execution_profile": self.execution_profile}
                                if self.execution_profile
                                else {}
                            ),
                            "prior_issues": list(ledgers[h.hypothesis_id].view()),
                            "data_readiness": readiness,
                            "metric_feedback": feedback.get(h.hypothesis_id),
                            "prior_blocking_issues": [
                                row
                                for row in ledgers[h.hypothesis_id].view()
                                if row["severity"] == "blocking" and row["status"] == "sustained"
                            ],
                            "revision_delta": _revision_delta(
                                previous_versions.get(h.hypothesis_id), h
                            ),
                            "round": round_number,
                        },
                        ChallengeReport,
                    )
                    for h in active
                ]
            )
            canonical: dict[str, ChallengeReport] = {}
            new_ids: dict[str, tuple[str, ...]] = {}
            for h, challenge in zip(active, challenges, strict=True):
                require(
                    (challenge.hypothesis_id, challenge.revision) == (h.hypothesis_id, h.revision),
                    "C4 hypothesis reference mismatch",
                )
                require(
                    all(set(issue.evidence_ids) <= allowed_evidence for issue in challenge.issues),
                    "C4 cited unknown evidence",
                )
                prior_blocking = set(ledgers[h.hypothesis_id].sustained_blocking_ids())
                stated = {verdict.issue_id for verdict in challenge.prior_issue_verdicts}
                require(
                    prior_blocking <= stated,
                    "C4 must state resolved/still_open for every sustained blocking issue",
                )
                canonical_report, fresh = ledgers[h.hypothesis_id].add_challenge(
                    challenge, round_number
                )
                canonical[h.hypothesis_id] = canonical_report
                new_ids[h.hypothesis_id] = fresh

            # C3 may defend only the issues still open; repeats of adjudicated issues are skipped.
            defend = [h for h in active if ledgers[h.hypothesis_id].open_issues()]
            defenses = (
                await parallel(
                    [
                        self.agents.invoke(
                            "defense",
                            {
                                "brief": dump(brief),
                                "evidence": dump(evidence),
                                "hypothesis": dump(h),
                                **(
                                    {"execution_profile": self.execution_profile}
                                    if self.execution_profile
                                    else {}
                                ),
                                "issues": [
                                    dump(issue) for issue in ledgers[h.hypothesis_id].open_issues()
                                ],
                                "metric_feedback": feedback.get(h.hypothesis_id),
                            },
                            DefenseReport,
                        )
                        for h in defend
                    ]
                )
                if defend
                else []
            )
            defense_by_id: dict[str, DefenseReport] = {}
            for h, defense in zip(defend, defenses, strict=True):
                require(
                    (defense.hypothesis_id, defense.revision) == (h.hypothesis_id, h.revision),
                    "C3 defense references another hypothesis version",
                )
                ledgers[h.hypothesis_id].apply_defense(defense)
                defense_by_id[h.hypothesis_id] = defense

            decision: RoundDecision = await self.agents.invoke(
                "chair_decision",
                {
                    "brief": dump(brief),
                    **(
                        {"execution_profile": self.execution_profile}
                        if self.execution_profile
                        else {}
                    ),
                    "cases": [
                        {
                            "hypothesis": dump(h),
                            "challenge": dump(canonical[h.hypothesis_id]),
                            "new_issue_ids": list(new_ids[h.hypothesis_id]),
                            "issue_ledger": list(ledgers[h.hypothesis_id].view()),
                            "data_readiness": readiness,
                            "metric_feedback": feedback.get(h.hypothesis_id),
                            "unresolved_blocking": [
                                row
                                for row in ledgers[h.hypothesis_id].view()
                                if row["severity"] == "blocking" and row["status"] == "sustained"
                            ],
                            "prior_issue_verdicts": [
                                dump(v) for v in canonical[h.hypothesis_id].prior_issue_verdicts
                            ],
                            "revision_delta": _revision_delta(
                                previous_versions.get(h.hypothesis_id), h
                            ),
                            "defense": dump(defense_by_id[h.hypothesis_id])
                            if h.hypothesis_id in defense_by_id
                            else None,
                        }
                        for h in active
                    ],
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

            accepted: list[Hypothesis] = []
            revise: list[Review] = []
            rejected = 0
            for hypothesis in active:
                hid = hypothesis.hypothesis_id
                d = decisions[hid]
                ledger = ledgers[hid]
                ledger.apply_rulings(d.rulings, new_ids[hid])
                still_open = {
                    v.issue_id
                    for v in canonical[hid].prior_issue_verdicts
                    if v.status == "still_open"
                }
                require(
                    not (set(d.resolved_issue_ids) & still_open),
                    "C1 cannot resolve an issue the challenger still considers open",
                )
                if d.resolved_issue_ids:
                    require(
                        hypothesis.revision > 1,
                        "C1 cannot resolve prior issues without a revision",
                    )
                    ledger.apply_resolutions(d.resolved_issue_ids)
                challenge = canonical[hid]
                forced = _untestable_reason(
                    ledger,
                    challenge,
                    round_number,
                    _revision_delta(previous_versions.get(hid), hypothesis),
                )
                if forced is not None and d.action != "reject":
                    self.runtime.audit.emit(
                        "candidate_marked_untestable", hypothesis_id=hid, reason=forced
                    )
                    d = d.model_copy(
                        update={
                            "action": "reject",
                            "rationale": f"Protocol: {forced}. No further revision; "
                            "the claim must be rejected or narrowed in a new run.",
                        }
                    )
                if challenge.verdict == "reject":
                    require(d.action == "reject", "C1 cannot override C4 rejection")
                if d.action == "advance":
                    require(
                        challenge.verdict != "reject",
                        "C1 cannot advance a rejected hypothesis",
                    )
                    require(
                        not ledger.blocking_sustained(),
                        "C1 cannot advance unresolved blocking challenges",
                    )
                if d.action == "revise":
                    require(
                        bool(ledger.sustained()),
                        "C1 cannot request revision without a sustained issue",
                    )
                review = Review(
                    round_number=round_number,
                    hypothesis=hypothesis,
                    challenge=challenge,
                    defense=defense_by_id.get(hid),
                    decision=d,
                    new_issue_ids=new_ids[hid],
                )
                history.append(review)
                if d.action == "advance":
                    accepted.append(hypothesis)
                elif d.action == "revise":
                    revise.append(review)
                else:
                    rejected += 1

            designed = await parallel(
                [
                    self.agents.invoke(
                        "design",
                        {
                            "request": dump(request),
                            **(
                                {"execution_profile": self.execution_profile}
                                if self.execution_profile
                                else {}
                            ),
                            "brief": dump(brief),
                            "evidence": dump(evidence),
                            "hypothesis": dump(h),
                            "challenge": dump(canonical[h.hypothesis_id]),
                            "sustained_issues": [
                                row
                                for row in ledgers[h.hypothesis_id].view()
                                if row["status"] == "sustained"
                            ],
                        },
                        ExperimentPlan,
                    )
                    for h in accepted
                ]
            )
            for plan, hypothesis in zip(designed, accepted, strict=True):
                ledger = ledgers[hypothesis.hypothesis_id]
                self._check_plan(plan, request, evidence, hypothesis, ledger)
                require(plan.plan_id not in {p.plan_id for p in plans}, "duplicate plan ID")
                plans.append(plan)
            self.runtime.audit.emit(
                "round_finished",
                round_number=round_number,
                advanced=len(accepted),
                revised=len(revise),
                rejected=rejected,
                issues={h.hypothesis_id: ledgers[h.hypothesis_id].summary() for h in active},
            )
            if not revise:
                break
            if all(not new_ids[r.hypothesis.hypothesis_id] for r in revise):
                # No distinct defect was added this round: another round cannot add information.
                unresolved = tuple(r.hypothesis.hypothesis_id for r in revise)
                stop_reason = "stable"
                self.runtime.audit.emit("debate_stable", reason="no_new_issues")
                break
            if all(
                _category_stable(
                    ledgers[r.hypothesis.hypothesis_id],
                    r,
                    round_number,
                    previous_versions.get(r.hypothesis.hypothesis_id),
                )
                for r in revise
            ):
                # Only same-category defects and an unchanged formula: stop before paying
                # for another full revision round.
                unresolved = tuple(r.hypothesis.hypothesis_id for r in revise)
                stop_reason = "stable"
                self.runtime.audit.emit("debate_stable", reason="same_category")
                break
            if local_round == self.runtime.limits.max_rounds:
                unresolved = tuple(r.hypothesis.hypothesis_id for r in revise)
                stop_reason = "round_limit"
                break
            revised = await self.agents.invoke(
                "hypotheses",
                {
                    **base,
                    "revisions": [
                        {
                            "hypothesis": dump(r.hypothesis),
                            "challenge": dump(r.challenge),
                            "rulings": [dump(x) for x in r.decision.rulings],
                            "sustained_issues": [
                                row
                                for row in ledgers[r.hypothesis.hypothesis_id].view()
                                if row["status"] == "sustained"
                            ],
                        }
                        for r in revise
                    ],
                    "max_hypotheses": len(revise),
                    "metric_feedback": {
                        r.hypothesis.hypothesis_id: feedback.get(r.hypothesis.hypothesis_id)
                        for r in revise
                    },
                },
                HypothesisBatch,
            )
            self._check_batch(revised, brief, evidence)
            old_revisions = {r.hypothesis.hypothesis_id: r.hypothesis.revision for r in revise}
            require(
                {h.hypothesis_id for h in revised.hypotheses} == set(old_revisions),
                "revision must preserve exactly the requested candidate IDs",
            )
            corrected = []
            for hypothesis in revised.hypotheses:
                expected = old_revisions[hypothesis.hypothesis_id] + 1
                if hypothesis.revision != expected:
                    self.runtime.audit.emit(
                        "revision_number_repaired",
                        hypothesis_id=hypothesis.hypothesis_id,
                        returned=hypothesis.revision,
                        expected=expected,
                    )
                    hypothesis = hypothesis.model_copy(update={"revision": expected})
                corrected.append(hypothesis)
            revised = revised.model_copy(update={"hypotheses": tuple(corrected)})
            previous_versions = {h.hypothesis_id: h for h in active}
            active = list(revised.hypotheses)

        status = (
            "inconclusive" if unresolved else "plans_ready" if plans else "no_viable_hypothesis"
        )
        self.runtime.audit.emit(
            "debate_stopped",
            stop_reason=stop_reason,
            unresolved=list(unresolved),
        )
        return ResearchResult(
            provider_name=self.runtime.provider.name,
            model=getattr(self.runtime.provider, "model_summary", None)
            or getattr(self.runtime.provider, "model", None),
            research_id=request.research_id,
            status=status,
            stop_reason=stop_reason,
            data_readiness=readiness,
            brief=brief,
            evidence_assessment=assessment,
            reviews=tuple(history),
            ledgers=tuple(ledgers[h.hypothesis_id].records() for h in self._all_seen(history)),
            plans=tuple(plans),
            unresolved_hypothesis_ids=unresolved,
            calls=self.runtime.calls,
            observed_tokens=self.runtime.observed_tokens,
            charged_tokens=self.runtime.charged_tokens,
        )

    @staticmethod
    def _all_seen(history: list[Review]) -> list[Hypothesis]:
        """Stable candidate order for the exported ledgers, including rejected candidates."""
        seen: dict[str, Hypothesis] = {}
        for review in history:
            seen.setdefault(review.hypothesis.hypothesis_id, review.hypothesis)
        return list(seen.values())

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
            require(h.horizon_tier is not None, "C3 must choose a horizon tier")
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
        ledger: IssueLedger,
    ) -> None:
        require(
            (
                plan.research_id,
                plan.hypothesis_id,
                plan.revision,
                plan.snapshot_id,
                _scope_key(plan.universe),
            )
            == (
                request.research_id,
                hypothesis.hypothesis_id,
                hypothesis.revision,
                evidence.snapshot_id,
                _scope_key(request.universe),
            ),
            f"C5 plan references or universe mismatch: expected revision "
            f"{hypothesis.revision}, got {plan.revision}",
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
        known = {row["issue_id"] for row in ledger.view()}
        sustained = set(ledger.sustained_ids())
        covered = {issue_id for t in plan.tests for issue_id in t.addresses_issue_ids}
        require(covered <= known, "C5 addressed an unknown challenge issue")
        require(covered >= sustained, "C5 must cover every sustained challenge issue")
        require(
            any(
                re.search(
                    r"overlap|serial[- ]dependence|newey|hac|autocorrel|block bootstrap",
                    test.procedure,
                    re.IGNORECASE,
                )
                for test in plan.tests
            ),
            "C5 plan must include a serial-dependence/overlapping-label test",
        )


def save_json(path: Path, value: Contract | dict[str, Any]) -> None:
    content = dump(value) if isinstance(value, Contract) else value
    path.write_text(
        json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def plan_digest(plan: ExperimentPlan) -> str:
    """Content address for member B's registration and future spec freezing."""
    content = dump(plan)
    # An unset optional decay window must not change the content address of plans
    # registered before the window existed.
    if content.get("splits", {}).get("decay") is None:
        content["splits"].pop("decay", None)
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
