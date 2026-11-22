"""Bounded semantic contract repair without changing plans or fabricating role outputs."""

from research_layer.agents import ResearchAgents
from research_layer.runtime import InvalidResponse


def unresolved_design_issues(challenge, defense, overruled_issue_ids):
    accepted = set(defense["accepted_issue_ids"])
    overruled = set(overruled_issue_ids)
    return [
        issue["issue_id"]
        for issue in challenge["issues"]
        if issue["blocking"]
        and (issue["issue_id"] not in overruled or issue["issue_id"] in accepted)
    ]


class DiscoveryAgents(ResearchAgents):
    async def invoke(self, operation, payload, schema):
        incoming = payload
        for attempt in range(2):
            result = await super().invoke(operation, incoming, schema)
            try:
                validate(operation, payload, result)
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
                    **payload,
                    "contract_error": str(exc),
                    "repair_instruction": "Return a valid object preserving the frozen policy.",
                }
        raise AssertionError("unreachable")


def validate(operation, payload, result):
    if operation == "discovery_knowledge":
        known = {r["factor_id"] for r in payload["retrieved"]["references"]}
        if not set(result.reference_ids) <= known:
            raise ValueError("C2 cited an unretrieved reference")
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
