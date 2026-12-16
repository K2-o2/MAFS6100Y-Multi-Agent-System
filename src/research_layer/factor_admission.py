"""Numeric Alpha101 admission and retention checks for legacy studies."""

from math import isfinite

MIN_RANK_IC_RETENTION = 0.5
ALPHA101_MIN_PERCENTILE = 50.0
ALPHA101_MAX_SIMILARITY = 0.60
ALPHA101_ADMISSION_RULE = "alpha101-p50-s060"
ALPHA101_IDS = frozenset(f"alpha{i:03}" for i in range(1, 102))


def finite_number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return value
    return None


def full_alpha101(benchmark: dict) -> bool:
    identifiers = [
        row.get("factor_id") for row in benchmark.get("rows", ()) if row.get("status") == "included"
    ]
    return len(identifiers) == len(ALPHA101_IDS) and set(identifiers) == ALPHA101_IDS


def maximum_training_similarity(relations: dict) -> float | None:
    return max(
        (
            score
            for relation in relations.values()
            if relation.get("comparable")
            and (score := finite_number(relation.get("value"))) is not None
        ),
        default=None,
    )


def alpha101_checks(position: object, similarity: object) -> dict:
    percentile = finite_number(position)
    maximum = finite_number(similarity)
    checks = {
        "percentile": percentile is not None and percentile >= ALPHA101_MIN_PERCENTILE,
        "training_similarity": maximum is not None and maximum < ALPHA101_MAX_SIMILARITY,
    }
    return {"passed": all(checks.values()), "checks": checks}


def decay_reason(validation: object, later: object) -> str | None:
    validation_ic = finite_number(validation)
    later_ic = finite_number(later)
    if validation_ic is None or validation_ic <= 0 or later_ic is None:
        return None
    if later_ic <= 0:
        return "RankIC fell to zero or below in the later window."
    if later_ic < validation_ic * MIN_RANK_IC_RETENTION:
        return f"Later RankIC retained less than {MIN_RANK_IC_RETENTION:.0%} of validation RankIC."
    return None
