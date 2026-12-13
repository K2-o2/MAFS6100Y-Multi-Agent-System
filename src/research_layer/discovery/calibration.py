"""Exact pairwise training Spearman calibration for larger reference sets."""

import numpy as np


def calibrate_training(signals, train_mask, policy):
    """Group factors with identical stock availability on each session.

    Every group pair shares one stock intersection. Rerank each signal on that
    intersection once, then obtain all its pairwise correlations by dot product.
    Read small date blocks so the full catalogue and rank caches need not fit in RAM.
    """
    names = list(signals)
    size = len(names)
    total = np.zeros((size, size))
    counts = np.zeros((size, size), dtype=int)
    days = np.zeros_like(counts)
    minimum = np.ones_like(total)
    dates = np.flatnonzero(train_mask)
    for start in range(0, len(dates), 32):
        block = np.stack([s[dates[start : start + 32]] for s in signals.values()], axis=1)
        for daily in block:
            finite = np.isfinite(daily)
            _, labels = np.unique(np.packbits(finite, axis=1), axis=0, return_inverse=True)
            groups = [np.flatnonzero(labels == group) for group in range(int(labels.max()) + 1)]
            for i, left in enumerate(groups):
                a = finite[left[0]]
                for right in groups[: i + 1]:
                    b = finite[right[0]]
                    union = np.count_nonzero(a | b)
                    if not union:
                        continue
                    indices = np.ix_(left, right)
                    days[indices] += 1
                    overlap = a & b
                    n = np.count_nonzero(overlap)
                    coverage = n / union
                    if n >= 3 and coverage >= policy.min_similarity_overlap:
                        x = _standardized_ranks(daily[np.ix_(left, overlap)])
                        y = (
                            x
                            if left is right
                            else _standardized_ranks(daily[np.ix_(right, overlap)])
                        )
                        rho = np.abs(np.clip(x @ y.T, -1, 1))
                        valid = np.isfinite(rho)
                        counts[indices] += valid
                        total[indices] += np.where(valid, rho, 0)
                        minimum[indices] = np.where(
                            valid, np.minimum(minimum[indices], coverage), minimum[indices]
                        )
                    # Group membership/order can change tomorrow. Accumulate symmetrically.
                    if left is not right:
                        reverse = np.ix_(right, left)
                        for matrix in (days, counts, total, minimum):
                            matrix[reverse] = matrix[indices].T
    pairs = []
    for i, left_name in enumerate(names):
        for j, right_name in enumerate(names[:i]):
            count = int(counts[i, j])
            enough = (
                count >= policy.min_similarity_days
                and count >= days[i, j] * policy.min_similarity_overlap
            )
            pairs.append(
                {
                    "left": left_name,
                    "right": right_name,
                    "comparable": bool(enough),
                    "value": float(total[i, j] / count) if enough else None,
                    "days": count,
                    "min_overlap": float(minimum[i, j]) if count else 0,
                }
            )
    return pairs


def _standardized_ranks(rows):
    # All rows are finite on this intersection. Equal values share the midpoint
    # of their first and last sorted positions.
    order = np.argsort(rows, axis=1, kind="stable")
    sorted_rows = np.take_along_axis(rows, order, axis=1)
    different = sorted_rows[:, 1:] != sorted_rows[:, :-1]
    edge = np.ones((len(rows), 1), dtype=bool)
    positions = np.arange(rows.shape[1])
    first = np.maximum.accumulate(np.where(np.hstack((edge, different)), positions, 0), axis=1)
    last = np.minimum.accumulate(
        np.where(np.hstack((different, edge)), positions, positions[-1])[:, ::-1], axis=1
    )[:, ::-1]
    ranked = np.empty_like(rows, dtype=float)
    np.put_along_axis(ranked, order, (first + last - positions[-1]) / 2, axis=1)
    norm = np.sqrt(np.einsum("ij,ij->i", ranked, ranked))[:, None]
    return np.divide(ranked, norm, out=np.full_like(ranked, np.nan), where=norm > 0)
