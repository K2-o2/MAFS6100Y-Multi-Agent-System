"""Read-only C1--C8 presentation built from archived outputs, never invented stage results."""

import json
import re

STAGES = (
    ("C1", "Scope", "Research question, universe, samples and success criteria"),
    ("C2", "Evidence", "Available fields, source identity and limitations"),
    ("C3", "Hypothesis", "Expression, economic reasoning, direction and holding horizon"),
    ("C4", "Debate", "Independent challenge → C3 defense → C1 issue-by-issue ruling"),
    ("C5", "Design", "Register the expression, samples, costs and assessment criteria"),
    ("C6", "Backtest", "Independent train / validation ledgers, NAV, trades and fees"),
    ("C7", "Validate", "Recompute metrics, reconcile ledgers and check frozen gates"),
    ("C8", "Archive", "Save plans, evidence and C1 decisions; export research packages"),
)
OPERATIONS = {
    "chair_brief": "C1",
    "evidence": "C2",
    "hypotheses": "C3",
    "challenge": "C4",
    "defense": "C4",
    "chair_decision": "C4",
    "design": "C5",
}
INPUT_KEYS = {
    "evidence",
    "evidence_assessment",
    "cases",
    "round_number",
    "request",
    "brief",
    "hypothesis",
    "issues",
    "sustained_issues",
    "prior_blocking_issues",
    "revision_delta",
    "execution_profile",
}


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def build_trace(run, summary, details, packages, execution_records):
    stages = {
        code: {"id": code, "title": title, "description": description, "records": []}
        for code, title, description in STAGES
    }
    reviews, hypotheses, plans = [], [], []
    for path in sorted((run / "calls").glob("*-output.json")):
        if not re.fullmatch(r"\d{4,}-output\.json", path.name):
            continue
        incoming = _read(path.with_name(path.name.replace("-output", "-input")))
        outgoing = _read(path)
        if incoming is None or outgoing is None:
            continue
        operation = incoming.get("operation")
        record = {
            "call_id": int(path.name.split("-")[0]),
            "role": incoming.get("role"),
            "operation": operation,
            "input": {
                key: value
                for key, value in incoming.get("payload", {}).items()
                if key in INPUT_KEYS
            },
            "output": outgoing,
        }
        if operation == "execution_review":
            reviews.append(record)
        elif operation in OPERATIONS:
            stages[OPERATIONS[operation]]["records"].append(record)
        if operation == "hypotheses":
            hypotheses.extend(outgoing.get("hypotheses", []))
        if operation == "design":
            plans.append(outgoing)
    for record in execution_records:
        stages["C6"]["records"].append(record)
    for detail in details:
        if detail["assessment"] is not None and detail.get("c7_executed"):
            stages["C7"]["records"].append(
                {
                    "operation": "assessment",
                    "role": "C7",
                    "input": {"plan_id": detail["attempt"]["plan_id"]},
                    "output": detail["assessment"],
                }
            )
        if detail["decision"] is not None:
            stages["C8"]["records"].append(
                {
                    "operation": "archive_decision",
                    "role": "C8",
                    "input": {"registration_id": detail["attempt"]["registration_id"]},
                    "output": detail["decision"],
                }
            )
    if packages:
        stages["C8"]["records"].append(
            {
                "operation": "export_package",
                "role": "C8",
                "input": {},
                "output": {"packages": packages},
            }
        )
    terminal = summary["status"] in {"completed", "stopped", "failed", "interrupted"}
    for stage in stages.values():
        stage["status"] = (
            "completed" if stage["records"] else "unreached" if terminal else "pending"
        )
    if any(r["output"].get("kind") == "failed" for r in execution_records):
        stages["C6"]["status"] = "failed"
    if any(r["output"].get("failure") for r in stages["C7"]["records"]):
        stages["C7"]["status"] = "failed"
    latest = plans[-1] if plans else None
    hypothesis = hypotheses[-1] if hypotheses else None
    if latest:
        hypothesis = next(
            (
                h
                for h in reversed(hypotheses)
                if h["hypothesis_id"] == latest["hypothesis_id"]
                and h["revision"] == latest["revision"]
            ),
            None,
        )
    factor = None
    if latest or hypothesis:
        factor = {
            "title": hypothesis["title"] if hypothesis else latest["plan_id"],
            "expression": latest["factor"]["conceptual_expression"]
            if latest
            else hypothesis["conceptual_expression"],
            "mechanism": hypothesis.get("mechanism") if hypothesis else None,
            "holding_period_days": (latest or hypothesis)["holding_period_days"],
            "direction": latest["factor"]["direction"] if latest else hypothesis["direction"],
            "plan": latest,
        }
    return {
        "is_demo": summary["mode"] == "demo",
        "is_local": summary["mode"] == "local",
        "factor": factor,
        "request": _read(run / "request.json"),
        "stages": list(stages.values()),
        "final_reviews": reviews,
        "provenance": "Scripted role outputs + actual calculations on synthetic prices"
        if summary["mode"] == "demo"
        else "Scripted role outputs + actual calculations on the configured local dataset"
        if summary["mode"] == "local"
        else "Archived model outputs + local execution records",
    }
