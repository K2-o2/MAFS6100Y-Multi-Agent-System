"""RankIC retention rule for formal factor-library admission."""

from math import isfinite

MIN_RANK_IC_RETENTION = 0.5


def finite_number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return value
    return None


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
