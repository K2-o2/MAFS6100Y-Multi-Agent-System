"""Safe array AST interpreter. All rolling operations are trailing and strictly complete."""

import ast
import re
from dataclasses import dataclass

import numpy as np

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
PAIR = {"correlation", "covariance"}
UNARY = {"rank", "scale", "abs", "sign", "log", "log1p", "sqrt"}
ARITY = {
    **dict.fromkeys(ROLLING, 2),
    **dict.fromkeys(PAIR, 3),
    **dict.fromkeys(UNARY, 1),
    "neutralize": 2,
    "signedpower": 2,
    "minimum": 2,
    "maximum": 2,
    "where": 3,
    "clip": 3,
}
OPERATOR_VERSION = "alpha101-array-v2"


@dataclass
class Formula:
    expression: str
    tree: ast.Expression
    required_fields: frozenset[str]
    lookback: int


def compile_expression(expression):
    if len(expression) > 1500:
        raise ValueError("expression too long")
    tree = ast.parse(re.sub(r"\breturn\s*\(", "ret(", expression), mode="eval")
    fields = set()
    count = 0

    def check(node, depth=0):
        nonlocal count
        count += 1
        if depth > 32 or count > 256:
            raise ValueError("expression complexity limit")
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            if np.isfinite(node.value):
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
            if name not in ARITY or node.keywords or len(node.args) != ARITY[name]:
                raise ValueError("unsupported operator or arity")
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
    if not fields:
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


def evaluate(formula, fields, membership):
    shape = membership.shape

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
                result[i] = value
        elif name == "rank":
            result = ranks(np.where(membership, x, np.nan))
        elif name == "scale":
            v = np.where(membership, x, np.nan)
            result = v / np.nansum(np.abs(v), axis=1)[:, None]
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
