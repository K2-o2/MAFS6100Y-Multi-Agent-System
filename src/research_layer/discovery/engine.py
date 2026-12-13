"""Safe array AST interpreter. All rolling operations are trailing and strictly complete."""

import ast
import re
from dataclasses import dataclass

import numpy as np

from execution_layer.data import CLASSIFICATIONS

FIELDS = {"open", "high", "low", "close", "volume", "market_cap"}
ROLLING = {
    "mean",
    "sum",
    "std",
    "min",
    "max",
    "ts_min",
    "ts_max",
    "product",
    "ts_rank",
    "ts_argmax",
    "ts_argmin",
    "decay_linear",
    "delay",
    "delta",
    "ret",
}
PAIR = {"correlation", "correlation_flat_zero", "covariance"}
UNARY = {"rank", "scale", "abs", "sign", "log", "log1p", "sqrt"}
ARITY = {
    **dict.fromkeys(ROLLING, 2),
    **dict.fromkeys(PAIR, 3),
    **dict.fromkeys(UNARY, 1),
    "neutralize": 2,
    "indneutralize": 2,
    "coalesce": 2,
    "market_move_scaled": 2,
    "style_premium": 2,
    "ic_weight": 3,
    "rolling_ridge": 5,
    "signedpower": 2,
    "minimum": 2,
    "maximum": 2,
    "where": 3,
    "clip": 3,
}
OPERATOR_VERSION = "alpha101-array-v6"


@dataclass
class Formula:
    expression: str
    tree: ast.Expression
    required_fields: frozenset[str]
    lookback: int


def compile_expression(expression):
    if len(expression) > 1500:
        raise ValueError("expression too long")
    try:
        tree = ast.parse(re.sub(r"\breturn\s*\(", "ret(", expression), mode="eval")
    except SyntaxError as exc:
        raise ValueError("invalid formula syntax") from exc
    fields = set()
    count = 0

    def check(node, depth=0):
        nonlocal count
        count += 1
        if depth > 32 or count > 256:
            raise ValueError("expression complexity limit")
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            if -1e100 <= node.value <= 1e100:
                return 0
        if isinstance(node, ast.Name) and node.id in FIELDS:
            fields.add(node.id)
            return 0
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return check(node.operand, depth + 1)
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)
        ):
            return max(check(node.left, depth + 1), check(node.right, depth + 1))
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and isinstance(node.ops[0], (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq))
        ):
            return max(check(node.left, depth + 1), check(node.comparators[0], depth + 1))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            if name not in ARITY:
                raise ValueError(f"unsupported operator {name!r}")
            if node.keywords or len(node.args) != ARITY[name]:
                raise ValueError(f"{name} requires {ARITY[name]} positional arguments")
            if name == "market_move_scaled":
                if any(
                    not isinstance(arg, ast.Constant)
                    or type(arg.value) is not int
                    or not 2 <= arg.value <= 252
                    for arg in node.args
                ):
                    raise ValueError("market_move_scaled windows must be integers in [2,252]")
                fields.add("open")
                return max(arg.value for arg in node.args)
            if name == "indneutralize":
                group = node.args[1]
                if not isinstance(group, ast.Name) or group.id not in CLASSIFICATIONS:
                    raise ValueError("indneutralize requires sector, industry or subindustry")
                fields.add(group.id)
                return check(node.args[0], depth + 1)
            if name == "style_premium":
                window = node.args[1]
                if (
                    not isinstance(window, ast.Constant)
                    or type(window.value) is not int
                    or not 5 <= window.value <= 250
                ):
                    raise ValueError("style_premium window must be an integer in [5,250]")
                fields.add("open")
                return check(node.args[0], depth + 1) + window.value + 1
            if name in {"ic_weight", "rolling_ridge"}:
                *signals, horizon, window = node.args
                if (
                    not isinstance(horizon, ast.Constant)
                    or type(horizon.value) is not int
                    or horizon.value not in {5, 10, 20}
                    or not isinstance(window, ast.Constant)
                    or type(window.value) is not int
                    or not 20 <= window.value <= 135
                ):
                    raise ValueError(f"{name} requires horizon 5, 10 or 20 and window in [20,135]")
                fields.add("open")
                return (
                    max(check(signal, depth + 1) for signal in signals)
                    + horizon.value
                    + window.value
                )
            history = max(check(x, depth + 1) for x in node.args)
            if name in ROLLING | PAIR:
                w = node.args[-1]
                if (
                    not isinstance(w, ast.Constant)
                    or type(w.value) is not int
                    or not 1 <= w.value <= 1000
                ):
                    raise ValueError("window must be an integer in [1,1000]")
                return history + w.value - (0 if name in {"delay", "delta", "ret"} else 1)
            return history
        raise ValueError("unsafe or unsupported expression")

    lookback = check(tree.body)
    if not fields & FIELDS:
        raise ValueError("constant factor")
    return Formula(expression, tree, frozenset(fields), lookback)


def pearson_rows(x, y):
    mask = np.isfinite(x) & np.isfinite(y)
    n = mask.sum(axis=1)
    with np.errstate(all="ignore"):
        xm = np.where(mask, x, 0).sum(axis=1) / n
        ym = np.where(mask, y, 0).sum(axis=1) / n
        dx, dy = np.where(mask, x - xm[:, None], 0), np.where(mask, y - ym[:, None], 0)
        result = (dx * dy).sum(axis=1) / np.sqrt((dx * dx).sum(axis=1) * (dy * dy).sum(axis=1))
    return np.where((n >= 3) & np.isfinite(result), np.clip(result, -1, 1), np.nan)


def ranks(x):
    """Average tie ranks on [0,1], preserving the legacy core's ranking convention."""
    out = np.full(x.shape, np.nan)
    for i, row in enumerate(x):
        ix = np.flatnonzero(np.isfinite(row))
        if not len(ix):
            continue
        order = ix[np.argsort(row[ix], kind="stable")]
        boundaries = np.r_[0, np.flatnonzero(np.diff(row[order]) != 0) + 1, len(order)]
        values = np.repeat((boundaries[:-1] + boundaries[1:] - 1) / 2, np.diff(boundaries))
        out[i, order] = values / (len(order) - 1) if len(order) > 1 else 0.5
    return out


def rolling_sum(x, w):
    valid = np.isfinite(x)
    acc = np.vstack([np.zeros(x.shape[1]), np.cumsum(np.where(valid, x, 0), axis=0)])
    counts = np.vstack([np.zeros(x.shape[1]), np.cumsum(valid, axis=0)])
    out = np.full(x.shape, np.nan)
    if w <= len(x):
        out[w - 1 :] = np.where(counts[w:] - counts[:-w] == w, acc[w:] - acc[:-w], np.nan)
    return out


def evaluate(formula, fields, membership, *, eligibility=None):
    shape = membership.shape
    market_moves = {}
    eligible = membership if eligibility is None else eligibility
    forward_returns = {}

    def matured_returns(horizon):
        # Row s becomes usable at the open on s+horizon+1.
        if horizon not in forward_returns:
            price = fields["open"]
            realized = price[horizon + 1 :] / price[1:-horizon] - 1
            observed = eligible[: len(realized)] & np.isfinite(realized)
            forward_returns[horizon] = np.where(observed, realized, np.nan)
        return forward_returns[horizon]

    def trailing_matured(values, horizon, window):
        prefix = np.concatenate(
            [np.zeros((1, *values.shape[1:])), np.cumsum(values, axis=0)], axis=0
        )
        end = np.maximum(np.arange(shape[0]) - horizon, 0)
        return prefix[end] - prefix[np.maximum(end - window, 0)]

    def ic_weight(x, horizon, window):
        realized = matured_returns(horizon)
        past = x[: len(realized)]
        paired = np.isfinite(past) & np.isfinite(realized)
        ic = pearson_rows(
            ranks(np.where(paired, past, np.nan)), ranks(np.where(paired, realized, np.nan))
        )
        observed = np.isfinite(ic)
        counts = trailing_matured(observed, horizon, window)
        totals = trailing_matured(np.where(observed, ic, 0.0), horizon, window)
        weight = np.divide(totals, counts, out=np.zeros_like(totals), where=counts >= 0.85 * window)
        return (x - 0.5) * np.clip(weight, -0.08, 0.08)[:, None]

    def rolling_ridge(signals, horizon, window):
        realized = matured_returns(horizon)
        historical = [signal[: len(realized)] - 0.5 for signal in signals]
        paired = np.isfinite(realized) & np.logical_and.reduce([np.isfinite(x) for x in historical])
        target = np.where(paired, ranks(np.where(paired, realized, np.nan)) - 0.5, 0.0)
        x = [np.where(paired, signal, 0.0) for signal in historical]
        n = np.maximum(1, paired.sum(axis=1))
        cov = np.stack([np.einsum("ta,ta->t", a, b) / n for a in x for b in x], axis=1)
        cov = trailing_matured(cov, horizon, window).reshape(-1, 3, 3) / window
        cov += 0.03 * np.eye(3)
        rhs = np.stack([np.einsum("ta,ta->t", signal, target) / n for signal in x], axis=1)
        rhs = trailing_matured(rhs, horizon, window) / window
        weights = np.linalg.solve(cov, rhs[..., None])[..., 0]
        return sum(
            (signal - 0.5) * weight[:, None]
            for signal, weight in zip(signals, weights.T, strict=True)
        )

    def style_premium(x, window):
        # A signal at s enters at the next open and its one-day return ends at s+2.
        price = fields["open"]
        realized = price[2:] / price[1:-1] - 1
        paired = membership[:-2] & np.isfinite(x[:-2]) & np.isfinite(realized)
        ordered = ranks(np.where(paired, x[:-2], np.nan))
        realized = np.clip(realized, -0.25, 0.25)
        high, low = ordered > 0.8, ordered < 0.2
        upper_n, lower_n = high.sum(axis=1), low.sum(axis=1)
        upper = np.where(high, realized, 0.0).sum(axis=1) / np.maximum(upper_n, 1)
        lower = np.where(low, realized, 0.0).sum(axis=1) / np.maximum(lower_n, 1)
        daily = np.full((shape[0], 1), np.nan)
        daily[2:, 0] = np.where((upper_n >= 2) & (lower_n >= 2), upper - lower, np.nan)
        mean = rolling_sum(daily, window) / window
        variance = rolling_sum(daily * daily, window) / window - mean * mean
        z = mean * np.sqrt(window) / np.sqrt(np.maximum(variance, 1e-8))
        return np.broadcast_to(np.clip(z / 2, -1, 1), shape)

    def market_move(window, volatility_window):
        key = (window, volatility_window)
        if key in market_moves:
            return market_moves[key]
        if not market_moves:
            price = fields["open"]
            returns = np.vstack([np.full(shape[1], np.nan), price[1:] / price[:-1] - 1])
            valid = eligible & np.isfinite(returns)
            count = valid.sum(axis=1)
            total = np.where(valid, np.clip(returns, -0.5, 0.5), 0.0).sum(axis=1)
            market_moves[None] = np.divide(total, count, out=np.zeros_like(total), where=count > 0)
        daily = market_moves[None][:, None]
        mean = rolling_sum(daily, volatility_window) / volatility_window
        variance = rolling_sum(daily * daily, volatility_window) / volatility_window - mean * mean
        move = rolling_sum(daily, window) / np.sqrt(np.maximum(variance, 1e-12) * window)
        market_moves[key] = np.broadcast_to(move, shape)
        return market_moves[key]

    def matrix(x):
        return np.full(shape, x, dtype=float) if np.isscalar(x) else x

    def rolling(x, w, name):
        x = matrix(x)
        if name in {"delay", "delta", "ret"}:
            lag = np.full(shape, np.nan)
            if w < len(x):
                lag[w:] = x[:-w]
            return lag if name == "delay" else x - lag if name == "delta" else x / lag - 1
        if name in {"sum", "mean"}:
            return rolling_sum(x, w) / (w if name == "mean" else 1)
        if name == "std":
            # Two-pass window variance avoids catastrophic cancellation in flat series.
            out = np.full(shape, np.nan)
            for i in range(w - 1, len(x)):
                out[i] = np.std(x[i + 1 - w : i + 1], axis=0, ddof=0)
            return out
        out = np.full(shape, np.nan)
        for i in range(w - 1, len(x)):
            v = x[i + 1 - w : i + 1]
            ok = np.isfinite(v).all(axis=0)
            if name in {"min", "ts_min", "max", "ts_max", "product"}:
                value = {
                    "min": np.min,
                    "ts_min": np.min,
                    "max": np.max,
                    "ts_max": np.max,
                    "product": np.prod,
                }[name](v, axis=0)
            elif name == "decay_linear":
                value = (v * np.arange(1, w + 1)[:, None]).sum(axis=0) / (w * (w + 1) / 2)
            elif name == "ts_rank":
                value = (v < v[-1]).sum(axis=0) + ((v == v[-1]).sum(axis=0) - 1) / 2
                value = value / (w - 1) if w > 1 else np.full(shape[1], 0.5)
            else:
                value = (np.argmax(v, axis=0) if name == "ts_argmax" else np.argmin(v, axis=0)) + 1
            out[i] = np.where(ok, value, np.nan)
        return out

    def ev(n):
        if isinstance(n, ast.Constant):
            return float(n.value)
        if isinstance(n, ast.Name):
            return fields[n.id]
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            return {
                ast.Add: np.add,
                ast.Sub: np.subtract,
                ast.Mult: np.multiply,
                ast.Div: np.divide,
                ast.Pow: np.power,
            }[type(n.op)](a, b)
        if isinstance(n, ast.Compare):
            a, b = ev(n.left), ev(n.comparators[0])
            value = {
                ast.Lt: np.less,
                ast.LtE: np.less_equal,
                ast.Gt: np.greater,
                ast.GtE: np.greater_equal,
                ast.Eq: np.equal,
            }[type(n.ops[0])](a, b)
            return np.where(np.isfinite(a) & np.isfinite(b), value.astype(float), np.nan)
        name = n.func.id
        if name == "market_move_scaled":
            return market_move(*(arg.value for arg in n.args))
        args = [ev(a) for a in n.args]
        x = matrix(args[0])
        if name in ROLLING:
            result = rolling(x, int(args[1]), name)
        elif name in PAIR:
            y, w = matrix(args[1]), int(args[2])
            result = np.full(shape, np.nan)
            for i in range(w - 1, len(x)):
                a, b = x[i + 1 - w : i + 1], y[i + 1 - w : i + 1]
                da, db = a - a.mean(axis=0), b - b.mean(axis=0)
                value = (
                    (da * db).sum(axis=0) / (w - 1)
                    if name == "covariance" and w > 1
                    else (da * db).sum(axis=0)
                    / np.sqrt((da * da).sum(axis=0) * (db * db).sum(axis=0))
                )
                if name == "correlation_flat_zero":
                    complete = np.isfinite(a).all(axis=0) & np.isfinite(b).all(axis=0)
                    flat = (a == a[0]).all(axis=0) | (b == b[0]).all(axis=0)
                    value = np.where(complete & flat, 0.0, value)
                result[i] = value
        elif name == "rank":
            result = ranks(np.where(membership, x, np.nan))
        elif name == "scale":
            v = np.where(membership, x, np.nan)
            result = v / np.nansum(np.abs(v), axis=1)[:, None]
        elif name == "indneutralize":
            group = args[1]
            result = np.full(shape, np.nan)
            valid = membership & np.isfinite(x) & np.isfinite(group)
            for i, row in enumerate(valid):
                if not row.any():
                    continue
                values = x[i, row]
                _, codes = np.unique(group[i, row], return_inverse=True)
                means = np.bincount(codes, weights=values) / np.bincount(codes)
                result[i, row] = values - means[codes]
        elif name == "neutralize":
            pair = membership & np.isfinite(x) & np.isfinite(matrix(args[1]))
            a, b = (
                ranks(np.where(pair, x, np.nan)),
                ranks(np.where(pair, matrix(args[1]), np.nan)),
            )
            result = np.full(shape, np.nan)
            for i in range(len(x)):
                ix = np.isfinite(a[i]) & np.isfinite(b[i])
                if ix.sum() < 3:
                    continue
                design = np.column_stack([np.ones(ix.sum()), b[i, ix]])
                result[i, ix] = a[i, ix] - design @ np.linalg.lstsq(design, a[i, ix], rcond=None)[0]
        elif name == "coalesce":
            result = np.where(np.isfinite(x), x, args[1])
        elif name == "style_premium":
            result = style_premium(x, int(args[1]))
        elif name == "ic_weight":
            result = ic_weight(x, int(args[1]), int(args[2]))
        elif name == "rolling_ridge":
            result = rolling_ridge(
                [matrix(signal) for signal in args[:3]], int(args[3]), int(args[4])
            )
        elif name == "where":
            result = np.where(np.isfinite(x), np.where(x != 0, args[1], args[2]), np.nan)
        elif name == "clip":
            result = np.clip(x, args[1], args[2])
        elif name == "signedpower":
            result = np.sign(x) * np.power(np.abs(x), args[1])
        elif name in {"minimum", "maximum"}:
            result = (np.minimum if name == "minimum" else np.maximum)(x, args[1])
        else:
            result = {
                "abs": np.abs,
                "sign": np.sign,
                "log": np.log,
                "log1p": np.log1p,
                "sqrt": np.sqrt,
            }[name](x)
        return np.where(np.isfinite(result), result, np.nan)

    with np.errstate(all="ignore"):
        result = ev(formula.tree.body)
        return np.where(membership & np.isfinite(result), result, np.nan)
