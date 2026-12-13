"""Bounded semantic contract repair without changing plans or fabricating role outputs."""

from typing import Literal

from pydantic import Field, create_model

from research_layer.agents import ResearchAgents
from research_layer.runtime import InvalidResponse, TruncatedResponse

from .briefs import compact_payload
from .contracts import (
    DesignRationale,
    ExecutionReview,
    FrozenChallenge,
    FrozenDesignAssessment,
    FrozenProposalAssessment,
    ProposalRationale,
)
from .memory import history_case


def unresolved_design_issues(challenge, defense, overruled_issue_ids):
    accepted = set(defense["accepted_issue_ids"])
    overruled = set(overruled_issue_ids)
    return [
        issue["issue_id"]
        for issue in challenge["issues"]
        if issue["blocking"]
        and (issue["issue_id"] not in overruled or issue["issue_id"] in accepted)
    ]


def constrain_reference_ids(schema, field, references):
    allowed = tuple(sorted({row["factor_id"] for row in references}))
    annotation = tuple[Literal[allowed], ...] if allowed else tuple[str, ...]
    required = ... if allowed else Field(max_length=0)
    return create_model(schema.__name__, __base__=schema, **{field: (annotation, required)})


class DiscoveryAgents(ResearchAgents):
    async def invoke(self, operation, payload, schema):
        brief = compact_payload(operation, payload)
        incoming = brief
        frozen = payload.get("training_prior")
        response_schema = schema
        described = frozen and "mechanism" in frozen and "ablation" in frozen
        if frozen and operation == "discovery_propose":
            response_schema = FrozenProposalAssessment if described else ProposalRationale
        if frozen and operation == "discovery_design":
            response_schema = FrozenDesignAssessment if described else DesignRationale
        if described and operation == "discovery_challenge":
            response_schema = FrozenChallenge
        if operation == "discovery_review" and payload.get("stage") == "execution":
            response_schema = ExecutionReview
        references = payload.get("retrieved", {}).get("references", ())
        if payload.get("constrain_reference_ids") and operation in {
            "discovery_knowledge",
            "discovery_propose",
        }:
            field = "reference_ids" if operation == "discovery_knowledge" else "source_factor_ids"
            response_schema = constrain_reference_ids(response_schema, field, references)
        for attempt in range(2):
            try:
                result = await super().invoke(operation, incoming, response_schema)
            except TruncatedResponse:
                if response_schema is not FrozenChallenge or attempt:
                    raise
                incoming = {
                    **brief,
                    "issue_limit": 1,
                    "repair_instruction": (
                        "Return a short assessment of the most material concrete flaw, "
                        "or an empty issues list if the frozen pair has no concrete flaw."
                    ),
                }
                continue
            if frozen and operation in {"discovery_propose", "discovery_design"}:
                text = (
                    {"mechanism": frozen["mechanism"], "change_rationale": frozen["ablation"]}
                    if issubclass(response_schema, FrozenProposalAssessment)
                    else {}
                )
                values = result.model_dump()
                if response_schema is FrozenDesignAssessment:
                    caveats = values.pop("caveats")
                    values["extra_required_capabilities"] = ()
                    values["rationale"] = " ".join((values["rationale"], *caveats))
                result = schema(
                    **values,
                    **text,
                    expression=frozen["expression"],
                    control_expression=frozen["control_expression"],
                )
            try:
                validate(operation, payload, result)
                if operation == "discovery_propose" and payload.get("idea_source") == "independent":
                    result = result.model_copy(
                        update={"comparison_direction": payload["seed"]["comparison_direction"]}
                    )
                return result
            except ValueError as exc:
                self.runtime.audit.emit(
                    "discovery_contract_rejected",
                    operation=operation,
                    attempt=attempt + 1,
                    reason=str(exc),
                )
                if attempt:
                    raise InvalidResponse(
                        "discovery semantic contract failed after repair"
                    ) from exc
                incoming = {
                    **brief,
                    "contract_error": str(exc),
                    "repair_instruction": "Return a valid object preserving the frozen policy.",
                }
        raise AssertionError("unreachable")


def validate(operation, payload, result):
    if operation == "discovery_knowledge":
        known = {r["factor_id"] for r in payload["retrieved"]["references"]}
        if not set(result.reference_ids) <= known:
            raise ValueError("C2 cited an unretrieved reference")
    elif operation == "discovery_propose":
        if "retrieved" in payload:
            known = {row["factor_id"] for row in payload["retrieved"]["references"]}
            if not set(result.source_factor_ids) <= known:
                raise ValueError("use allowed_source_factor_ids, or [] for no direct reference")
        if evidence_id := getattr(result, "development_evidence_id", None):
            retrieved = payload.get("retrieved", {})
            allowed = {
                case["evidence_id"]
                for kind in ("experience", "failure")
                if (case := history_case(retrieved.get(kind)))
            }
            if evidence_id not in allowed:
                raise ValueError("development_evidence_id must come from a retrieved case")
        if payload.get("idea_source") == "independent" and result.comparison_direction not in (
            None,
            payload["seed"]["comparison_direction"],
        ):
            raise ValueError("use the comparison direction frozen before retrieval")
        if prior := payload.get("training_prior"):
            if (result.expression, result.control_expression) != (
                prior["expression"],
                prior["control_expression"],
            ):
                raise ValueError("copy the training-frozen formula and ablation exactly")
    elif operation == "discovery_challenge":
        if len({i.issue_id for i in result.issues}) != len(result.issues):
            raise ValueError("duplicate challenge issue IDs")
    elif operation == "discovery_defense":
        known = {i["issue_id"] for i in payload["challenge"]["issues"]}
        if set(result.answers) != known or not set(result.accepted_issue_ids) <= known:
            raise ValueError("answer exactly the supplied challenge IDs")
    elif operation == "discovery_design":
        proposal = payload["proposal"]
        if (
            result.expression != proposal["expression"]
            or result.control_expression != proposal["control_expression"]
        ):
            raise ValueError("copy both proposal expressions exactly")
    elif operation == "discovery_review":
        if payload["stage"] == "design":
            known = {i["issue_id"] for i in payload["challenge"]["issues"]}
            if (
                result.action not in {"evaluate", "revise", "stop"}
                or not set(result.overruled_issue_ids) <= known
            ):
                raise ValueError("invalid design ruling")
            if result.action == "evaluate":
                unresolved = unresolved_design_issues(
                    payload["challenge"], payload["defense"], result.overruled_issue_ids
                )
                if unresolved:
                    raise ValueError(
                        "evaluate conflicts with unresolved blocking issues: "
                        + ", ".join(unresolved)
                        + ". Promised changes are not implemented; revise or stop."
                    )
        elif result.action not in {"retain", "revise", "stop"} or result.overruled_issue_ids:
            raise ValueError("invalid execution ruling")
        elif result.action == "retain" and payload["result"]["status"] != "eligible":
            raise ValueError("retention requires all deterministic gates to pass")
