"""Bounded issue ledger shared by C4, C3 and C1.

The ledger is the only cross-role state in a debate. Roles receive a compact view, never the
conversation: open issues carry their full text, adjudicated issues collapse to one row. Stable
fingerprints stop a challenger from re-litigating the same defect under a new ID.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from .contracts import (
    ChallengeIssue,
    ChallengeReport,
    DefenseReport,
    DefenseStatement,
    HypothesisLedger,
    IssueRecord,
    IssueRuling,
)
from .runtime import InvalidResponse

Status = str  # open | answered | sustained | overruled

CONCERN_LIMIT = 600
RESOLVED_CONCERN_LIMIT = 240
TEST_LIMIT = 240
RATIONALE_LIMIT = 200


def fingerprint(issue: ChallengeIssue) -> str:
    """Content fingerprint: same category and normalized concern means the same defect."""
    text = re.sub(r"\s+", " ", issue.concern.strip().lower())
    return hashlib.sha256(f"{issue.category}\x00{text}".encode()).hexdigest()[:16]


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


@dataclass
class _Entry:
    issue: ChallengeIssue
    first_round: int
    last_round: int
    status: Status = "open"
    defense: DefenseStatement | None = None
    ruling: IssueRuling | None = None
    repeats: int = 0


class IssueLedger:
    """One ledger per candidate. Invalid transitions fail closed instead of guessing."""

    def __init__(self, hypothesis_id: str, max_total: int, max_new_per_round: int):
        self.hypothesis_id = hypothesis_id
        self.max_total = max_total
        self.max_new_per_round = max_new_per_round
        self._entries: list[_Entry] = []
        self._by_fingerprint: dict[str, _Entry] = {}
        self._id_index: dict[str, _Entry] = {}

    @classmethod
    def restore(cls, record: HypothesisLedger, max_total: int, max_new_per_round: int):
        ledger = cls(record.hypothesis_id, max_total, max_new_per_round)
        if len(record.issues) > max_total:
            raise InvalidResponse("saved issue ledger exceeds capacity")
        for row in record.issues:
            entry = _Entry(
                issue=row.issue,
                first_round=row.first_round,
                last_round=row.last_round,
                status=row.status,
                defense=row.defense,
                ruling=row.ruling,
                repeats=row.repeats,
            )
            key = fingerprint(row.issue)
            if key in ledger._by_fingerprint or row.issue.issue_id in ledger._id_index:
                raise InvalidResponse("saved issue ledger contains duplicate identities")
            ledger._entries.append(entry)
            ledger._by_fingerprint[key] = entry
            ledger._id_index[row.issue.issue_id] = entry
        return ledger

    # -- ingestion ---------------------------------------------------------------------
    def add_challenge(
        self, report: ChallengeReport, round_number: int
    ) -> tuple[ChallengeReport, tuple[str, ...]]:
        """Canonicalize C4's issues, deduplicate repeats and return the new issue IDs."""
        if len(report.issues) > self.max_new_per_round:
            raise InvalidResponse("challenger exceeded the per-round issue limit")
        canonical: list[ChallengeIssue] = []
        new_ids: list[str] = []
        for issue in report.issues:
            key = fingerprint(issue)
            seen = self._by_fingerprint.get(key)
            if seen is not None:
                seen.last_round = round_number
                seen.repeats += 1
                canonical.append(seen.issue)
                continue
            if len(self._entries) >= self.max_total:
                raise InvalidResponse("issue ledger capacity exceeded; challenger raised too many")
            issue_id = issue.issue_id
            if issue_id in self._id_index:
                # Reusing an ID for different content would make cross-role references ambiguous.
                issue_id = f"{self.hypothesis_id}-i{len(self._entries) + 1}"
                issue = issue.model_copy(update={"issue_id": issue_id})
            entry = _Entry(issue=issue, first_round=round_number, last_round=round_number)
            self._entries.append(entry)
            self._by_fingerprint[key] = entry
            self._id_index[issue_id] = entry
            canonical.append(issue)
            new_ids.append(issue_id)
        return (
            report.model_copy(update={"issues": tuple(canonical)}),
            tuple(new_ids),
        )

    def apply_defense(self, report: DefenseReport) -> None:
        """C3 must answer every currently open issue exactly once."""
        open_ids = {e.issue.issue_id for e in self._entries if e.status == "open"}
        given = [d.issue_id for d in report.defenses]
        if len(set(given)) != len(given):
            raise InvalidResponse("defense repeats an issue ID")
        if set(given) != open_ids:
            raise InvalidResponse("defense must address every open issue exactly once")
        for defense in report.defenses:
            entry = self._id_index[defense.issue_id]
            entry.defense = defense
            entry.status = "answered"

    def apply_rulings(self, rulings: tuple[IssueRuling, ...], issue_ids: tuple[str, ...]) -> None:
        """C1 rules exactly the issues newly raised in this round."""
        expected = set(issue_ids)
        given = [r.issue_id for r in rulings]
        if len(set(given)) != len(given):
            raise InvalidResponse("duplicate issue rulings")
        if set(given) != expected:
            raise InvalidResponse("chair must rule every new issue exactly once")
        for ruling in rulings:
            entry = self._id_index[ruling.issue_id]
            if entry.status not in {"open", "answered"}:
                raise InvalidResponse("chair re-ruled an issue that was already adjudicated")
            entry.ruling = ruling
            entry.status = "sustained" if ruling.ruling == "sustained" else "overruled"

    def apply_resolutions(self, issue_ids: tuple[str, ...]) -> None:
        """Mark prior sustained issues as repaired by a revision, keeping the audit trail."""
        for issue_id in issue_ids:
            entry = self._id_index.get(issue_id)
            if entry is None:
                raise InvalidResponse("chair resolved an unknown issue")
            if entry.status != "sustained":
                raise InvalidResponse("only a sustained issue can be resolved")
            entry.status = "resolved"

    # -- queries -----------------------------------------------------------------------
    def open_issues(self) -> tuple[ChallengeIssue, ...]:
        return tuple(e.issue for e in self._entries if e.status == "open")

    def sustained(self) -> tuple[IssueRecord, ...]:
        return tuple(self._record(e) for e in self._entries if e.status == "sustained")

    def sustained_ids(self) -> tuple[str, ...]:
        return tuple(e.issue.issue_id for e in self._entries if e.status == "sustained")

    def sustained_blocking_ids(self) -> tuple[str, ...]:
        return tuple(
            e.issue.issue_id
            for e in self._entries
            if e.status == "sustained" and e.issue.severity == "blocking"
        )

    def blocking_sustained(self) -> bool:
        return any(
            e.status == "sustained" and e.issue.severity == "blocking" for e in self._entries
        )

    def records(self) -> HypothesisLedger:
        return HypothesisLedger(
            hypothesis_id=self.hypothesis_id,
            issues=tuple(self._record(e) for e in self._entries),
        )

    def view(self) -> tuple[dict[str, Any], ...]:
        """Compact prompt view. Closed issues collapse; live and sustained issues keep detail."""
        rows = []
        for entry in self._entries:
            resolved = entry.status in {"overruled", "resolved"}
            row: dict[str, Any] = {
                "issue_id": entry.issue.issue_id,
                "category": entry.issue.category,
                "severity": entry.issue.severity,
                "status": entry.status,
                "concern": _short(
                    entry.issue.concern,
                    RESOLVED_CONCERN_LIMIT if resolved else CONCERN_LIMIT,
                ),
                "rounds": [entry.first_round, entry.last_round],
            }
            if entry.repeats:
                row["repeat_count"] = entry.repeats
            if not resolved:
                row["required_test"] = _short(entry.issue.required_test, TEST_LIMIT)
            if entry.defense is not None:
                row["stance"] = entry.defense.stance
                if entry.defense.proposed_change:
                    row["proposed_change"] = _short(entry.defense.proposed_change, TEST_LIMIT)
            if entry.ruling is not None:
                row["ruling"] = entry.ruling.ruling
                row["ruling_reason"] = _short(entry.ruling.rationale, RATIONALE_LIMIT)
            rows.append(row)
        return tuple(rows)

    def summary(self) -> dict[str, int]:
        counts = {"open": 0, "answered": 0, "sustained": 0, "overruled": 0, "resolved": 0}
        for entry in self._entries:
            counts[entry.status] += 1
        counts["total"] = len(self._entries)
        return counts

    @staticmethod
    def _record(entry: _Entry) -> IssueRecord:
        return IssueRecord(
            issue=entry.issue,
            status=entry.status,  # type: ignore[arg-type]
            defense=entry.defense,
            ruling=entry.ruling,
            first_round=entry.first_round,
            last_round=entry.last_round,
            repeats=entry.repeats,
        )
