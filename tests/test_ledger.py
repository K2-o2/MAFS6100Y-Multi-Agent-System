"""Unit tests for the debate ledger: dedupe, transitions, capacity and compaction."""

import pytest

from research_layer.contracts import (
    ChallengeIssue,
    ChallengeReport,
    DefenseReport,
    DefenseStatement,
    IssueRuling,
)
from research_layer.ledger import IssueLedger
from research_layer.runtime import InvalidResponse


def issue(
    issue_id: str,
    concern: str,
    severity: str = "blocking",
    category: str = "economic",
    test: str = "Run the control experiment.",
) -> ChallengeIssue:
    return ChallengeIssue(
        issue_id=issue_id,
        category=category,
        severity=severity,
        concern=concern,
        required_test=test,
    )


def report(hypothesis_id: str, revision: int, *issues: ChallengeIssue) -> ChallengeReport:
    return ChallengeReport(
        challenge_id=f"c-{hypothesis_id}-{revision}",
        hypothesis_id=hypothesis_id,
        revision=revision,
        verdict="revise" if any(i.severity == "blocking" for i in issues) else "pass",
        issues=issues,
        alternative_explanation="Some other mechanism could explain the result.",
    )


def defense(hypothesis_id: str, revision: int, *issue_ids: str) -> DefenseReport:
    return DefenseReport(
        hypothesis_id=hypothesis_id,
        revision=revision,
        defenses=tuple(
            DefenseStatement(
                issue_id=issue_id,
                stance="accept",
                argument="The defect is real.",
                proposed_change="Change the design.",
            )
            for issue_id in issue_ids
        ),
    )


def ruling(issue_id: str, value: str = "sustained") -> IssueRuling:
    return IssueRuling(issue_id=issue_id, ruling=value, rationale="Reasoned decision.")


def test_duplicate_concern_is_merged_into_one_ledger_row():
    ledger = IssueLedger("h-1", max_total=16, max_new_per_round=6)
    first, new = ledger.add_challenge(report("h-1", 1, issue("liquidity", "Liquidity  demand.")), 1)
    assert new == ("liquidity",)
    second, new = ledger.add_challenge(report("h-1", 2, issue("liq-again", "liquidity demand.")), 2)
    assert new == ()
    assert [row.issue_id for row in second.issues] == ["liquidity"]
    records = ledger.records().issues
    assert len(records) == 1
    assert records[0].repeats == 1
    assert records[0].first_round == 1 and records[0].last_round == 2


def test_reused_id_with_new_content_is_reassigned():
    ledger = IssueLedger("h-1", max_total=16, max_new_per_round=6)
    ledger.add_challenge(report("h-1", 1, issue("dup", "First concern.")), 1)
    _, new = ledger.add_challenge(report("h-1", 2, issue("dup", "A different concern.")), 2)
    assert new == ("h-1-i2",)
    assert [row.issue.issue_id for row in ledger.records().issues] == ["dup", "h-1-i2"]


def test_per_round_and_total_capacity_are_enforced():
    ledger = IssueLedger("h-1", max_total=2, max_new_per_round=1)
    with pytest.raises(InvalidResponse, match="per-round"):
        ledger.add_challenge(report("h-1", 1, issue("a", "A."), issue("b", "B.")), 1)
    ledger.add_challenge(report("h-1", 1, issue("a", "A.")), 1)
    ledger.add_challenge(report("h-1", 2, issue("b", "B.")), 2)
    with pytest.raises(InvalidResponse, match="capacity"):
        ledger.add_challenge(report("h-1", 3, issue("c", "C.")), 3)


def test_defense_and_rulings_follow_the_issue_lifecycle():
    ledger = IssueLedger("h-1", max_total=16, max_new_per_round=6)
    _, new = ledger.add_challenge(report("h-1", 1, issue("a", "A.", severity="test_required")), 1)
    with pytest.raises(InvalidResponse, match="every open issue"):
        ledger.apply_defense(defense("h-1", 1))
    ledger.apply_defense(defense("h-1", 1, *new))
    assert ledger.records().issues[0].status == "answered"
    with pytest.raises(InvalidResponse, match="rule every new issue"):
        ledger.apply_rulings((), new)
    ledger.apply_rulings((ruling("a", "overruled"),), new)
    record = ledger.records().issues[0]
    assert record.status == "overruled"
    assert record.ruling is not None and record.ruling.ruling == "overruled"


def test_resolution_requires_a_currently_sustained_issue():
    ledger = IssueLedger("h-1", max_total=16, max_new_per_round=6)
    ledger.add_challenge(report("h-1", 1, issue("a", "A.")), 1)
    with pytest.raises(InvalidResponse, match="only a sustained"):
        ledger.apply_resolutions(("a",))
    ledger.apply_defense(defense("h-1", 1, "a"))
    ledger.apply_rulings((ruling("a"),), ("a",))
    assert ledger.blocking_sustained() is True
    ledger.apply_resolutions(("a",))
    assert ledger.blocking_sustained() is False
    assert ledger.records().issues[0].status == "resolved"
    with pytest.raises(InvalidResponse, match="unknown issue"):
        ledger.apply_resolutions(("missing",))


def test_view_compacts_closed_rows_and_keeps_sustained_tests():
    ledger = IssueLedger("h-1", max_total=16, max_new_per_round=6)
    long_text = "x" * 900
    ledger.add_challenge(
        report(
            "h-1",
            1,
            issue("a", long_text, category="statistical"),
            issue("b", long_text, category="cost"),
        ),
        1,
    )
    ledger.apply_defense(defense("h-1", 1, "a", "b"))
    ledger.apply_rulings((ruling("a", "overruled"), ruling("b", "sustained")), ("a", "b"))
    rows = {row["issue_id"]: row for row in ledger.view()}
    assert len(rows["a"]["concern"]) <= 240
    assert "required_test" not in rows["a"]
    assert len(rows["b"]["concern"]) <= 600
    assert rows["b"]["required_test"]
    assert rows["b"]["status"] == "sustained"


def test_revise_without_issues_is_rejected():
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="at least one issue"):
        ChallengeReport(
            challenge_id="c-1",
            hypothesis_id="h-1",
            revision=1,
            verdict="revise",
            issues=(),
            alternative_explanation="Something else.",
        )
