"""Readers for immutable discovery evidence and atomic progress snapshots."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

from ..factor_admission import decay_reason

STUDIES_ROOT = Path(__file__).resolve().parents[3] / "artifacts/discovery/studies"
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def object_rows(value: object) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def as_object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def read_record(directory: Path, filename: str) -> dict:
    path = directory / filename
    try:
        if path.resolve() != path:
            return {}
        return as_object(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, RuntimeError):
        return {}


def study_directories(root: Path) -> Iterator[Path]:
    if root.is_dir():
        yield from (
            path
            for path in root.iterdir()
            if IDENTIFIER.fullmatch(path.name) and not path.is_symlink() and path.is_dir()
        )


def reviewed_candidates(directory: Path, release: dict) -> tuple[dict, dict]:
    report = read_record(directory, "final-test/report.json")
    if not release.get("freeze_id") or report.get("freeze_id") != release["freeze_id"]:
        return {}, {}
    return report, {
        row["candidate_id"]: row
        for row in object_rows(report.get("candidates"))
        if isinstance(row.get("candidate_id"), str)
    }


def window_metrics(row: dict, window: str) -> dict:
    return as_object(as_object(row.get("metrics")).get(window))


def archived_decay_reason(root: Path, entry: dict) -> str | None:
    """Check later-window evidence when a studied formula comes from a different run."""
    expression = entry.get("expression")
    direction = {"positive": 1, "negative": -1}.get(entry.get("direction"))
    if not isinstance(expression, str) or not expression or direction is None:
        return None
    cap_floor = as_object(entry.get("provenance")).get("market_cap_min_rank")
    for directory in study_directories(root.resolve()):
        if not (directory / "final-test/report.json").is_file():
            continue
        release = read_record(directory, "release.json")
        policy = as_object(release.get("policy"))
        if (
            policy.get("horizon") != entry.get("horizon_days")
            or policy.get("market_cap_min_rank") != cap_floor
        ):
            continue
        matches = [
            row
            for row in object_rows(release.get("candidates"))
            if row.get("expression") == expression.strip()
            and row.get("direction") == direction
            and isinstance(row.get("candidate_id"), str)
        ]
        if not matches:
            continue
        _, reviews = reviewed_candidates(directory, release)
        for row in matches:
            later = reviews.get(row["candidate_id"], {})
            reason = decay_reason(
                window_metrics(row, "validation").get("rank_ic"),
                window_metrics(later, "test").get("rank_ic"),
            )
            if reason:
                return reason
    return None
