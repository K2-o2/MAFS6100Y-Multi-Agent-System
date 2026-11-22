"""One validated, causal AST for the formal core DSL; no eval or implicit backend switch."""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass

from .data import CLASSIFICATIONS, FIELDS, MarketPanel

WINDOWS = {"ret", "delay", "mean", "std", "min", "max"}
UNARY = {"abs", "sign", "log1p", "sqrt"}
FUNCTIONS = WINDOWS | UNARY | {"rank", "neutralize", "clip"}


def _literal(node):
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_literal(node.operand)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        if math.isfinite(node.value):
            return float(node.value)
    raise ExpressionError("expected a finite numeric literal")


class ExpressionError(ValueError):
    pass


@dataclass(frozen=True)
class CompiledFormula:
    expression: str
    tree: ast.Expression
    required_fields: frozenset[str]
    lookback: int


def compile_formula(expression: str) -> CompiledFormula:
    if len(expression) > 300:
        raise ExpressionError("formula exceeds 300 characters")
    try:
        tree = ast.parse(re.sub(r"\breturn\s*\(", "ret(", expression), mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise ExpressionError("invalid formula syntax") from exc
    required = set()
    count = 0

    def visit(node, depth=0):
        nonlocal count
        count += 1
        if depth > 32 or count > 256:
            raise ExpressionError("formula complexity limit exceeded")
        if isinstance(node, ast.Constant):
            if type(node.value) not in (int, float) or not math.isfinite(node.value):
                raise ExpressionError("only finite numeric literals are supported")
            return 0, False
        if isinstance(node, ast.Name):
            if node.id not in FIELDS:
                raise ExpressionError("unknown numeric field")
            required.add(node.id)
            return 0, True
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return visit(node.operand, depth + 1)
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            left, lseries = visit(node.left, depth + 1)
            right, rseries = visit(node.right, depth + 1)
            return max(left, right), lseries or rseries
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            raise ExpressionError("unsupported AST node")
        name = node.func.id
        if name not in FUNCTIONS or node.keywords:
            raise ExpressionError("unsupported function or keyword arguments")
        arity = 2 if name in WINDOWS | {"neutralize"} else 3 if name == "clip" else 1
        if len(node.args) != arity:
            raise ExpressionError("function arity mismatch")
        history, is_series = visit(node.args[0], depth + 1)
        if not is_series:
            raise ExpressionError("function requires a series")
        if name in WINDOWS:
            window = node.args[1]
            if (
                not isinstance(window, ast.Constant)
                or type(window.value) is not int
                or not 1 <= window.value <= 252
            ):
                raise ExpressionError("window must be an integer between 1 and 252")
            return history + window.value - (0 if name in {"ret", "delay"} else 1), True
        if name == "neutralize":
            control = node.args[1]
            if not isinstance(control, ast.Name) or control.id not in FIELDS | CLASSIFICATIONS:
                raise ExpressionError("neutralize requires a known control field")
            required.add(control.id)
        if name == "clip":
            low, high = (_literal(v) for v in node.args[1:])
            if low > high:
                raise ExpressionError("clip lower bound exceeds upper bound")
        return history, True

    history, is_series = visit(tree.body)
    if not is_series:
        raise ExpressionError("root formula must produce a series")
    return CompiledFormula(expression, tree, frozenset(required), history)


def average_ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    left = 0
    while left < len(order):
        right = left + 1
        while right < len(order) and values[order[right]] == values[order[left]]:
            right += 1
        for position in range(left, right):
            ranks[order[position]] = (left + right - 1) / 2
        left = right
    return ranks


def spearman(left: list[float], right: list[float]) -> float | None:
    if len(left) < 3 or len(left) != len(right):
        return None
    x, y = average_ranks(left), average_ranks(right)
    xm, ym = sum(x) / len(x), sum(y) / len(y)
    covariance = sum((a - xm) * (b - ym) for a, b in zip(x, y, strict=True))
    variance = sum((a - xm) ** 2 for a in x) * sum((b - ym) ** 2 for b in y)
    return covariance / math.sqrt(variance) if variance > 0 else None


def evaluate(compiled: CompiledFormula, panel: MarketPanel) -> dict[str, list[float | None]]:
    assets, n = panel.assets, len(panel.dates)
    active = [panel.membership[day] for day in panel.dates]

    def clean(fn, *args):
        if any(v is None for v in args):
            return None
        try:
            value = fn(*args)
            return float(value) if math.isfinite(value) else None
        except (OverflowError, ZeroDivisionError, ValueError):
            return None

    def unary(values, fn):
        return {a: [clean(fn, v) for v in values[a]] for a in assets}

    def ev(node):
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return panel.fields[node.id]
        if isinstance(node, ast.UnaryOp):
            values = ev(node.operand)
            return (
                clean(lambda v: -v, values)
                if not isinstance(values, dict)
                else unary(values, lambda v: -v)
            )
        if isinstance(node, ast.BinOp):
            left, right = ev(node.left), ev(node.right)
            fn = (
                (lambda a, b: a + b)
                if isinstance(node.op, ast.Add)
                else (lambda a, b: a - b)
                if isinstance(node.op, ast.Sub)
                else (lambda a, b: a * b)
                if isinstance(node.op, ast.Mult)
                else (lambda a, b: a / b)
            )
            if not isinstance(left, dict) and not isinstance(right, dict):
                return clean(fn, left, right)
            return {
                a: [
                    clean(
                        fn,
                        left if not isinstance(left, dict) else left[a][i],
                        right if not isinstance(right, dict) else right[a][i],
                    )
                    for i in range(n)
                ]
                for a in assets
            }
        name = node.func.id
        values = ev(node.args[0])
        if name in UNARY:
            return unary(
                values,
                {
                    "abs": abs,
                    "sign": lambda v: (v > 0) - (v < 0),
                    "log1p": math.log1p,
                    "sqrt": math.sqrt,
                }[name],
            )
        if name == "clip":
            low, high = (_literal(v) for v in node.args[1:])
            return unary(values, lambda v: min(high, max(low, v)))
        if name in WINDOWS:
            window = node.args[1].value
            result = {a: [None] * n for a in assets}
            for a in assets:
                for i in range(n):
                    if name in {"ret", "delay"}:
                        if i >= window:
                            result[a][i] = (
                                values[a][i - window]
                                if name == "delay"
                                else clean(
                                    lambda v, p: v / p - 1, values[a][i], values[a][i - window]
                                )
                            )
                        continue
                    if i + 1 < window:
                        continue
                    chunk = values[a][i + 1 - window : i + 1]
                    if any(v is None for v in chunk):
                        continue
                    if name in {"min", "max"}:
                        result[a][i] = clean(
                            (lambda *v: min(v)) if name == "min" else (lambda *v: max(v)), *chunk
                        )
                    elif name == "mean":
                        result[a][i] = clean(lambda *v: math.fsum(v) / window, *chunk)
                    else:

                        def deviation(*v):
                            mean = math.fsum(v) / window
                            return math.sqrt(math.fsum((x - mean) ** 2 for x in v) / window)

                        result[a][i] = clean(deviation, *chunk)
            return result
        result = {a: [None] * n for a in assets}
        if name == "rank":
            for i in range(n):
                selected = [a for a in assets if a in active[i] and values[a][i] is not None]
                ranks = average_ranks([values[a][i] for a in selected])
                for a, rank in zip(selected, ranks, strict=True):
                    result[a][i] = rank / (len(selected) - 1) if len(selected) > 1 else 0.5
            return result
        control = node.args[1].id
        controls = (
            panel.classifications[control] if control in CLASSIFICATIONS else panel.fields[control]
        )
        for i in range(n):
            selected = [
                a
                for a in assets
                if a in active[i] and values[a][i] is not None and controls[a][i] is not None
            ]
            groups = {}
            for a in selected:
                groups.setdefault(
                    controls[a][i] if control in CLASSIFICATIONS else "all", []
                ).append(a)
            for group in groups.values():
                if len(group) < (2 if control in CLASSIFICATIONS else 3):
                    continue
                ys = average_ranks([values[a][i] for a in group])
                ym = sum(ys) / len(ys)
                if control in CLASSIFICATIONS:
                    residuals = [v - ym for v in ys]
                else:
                    xs = average_ranks([controls[a][i] for a in group])
                    xm = sum(xs) / len(xs)
                    variance = sum((x - xm) ** 2 for x in xs)
                    beta = (
                        sum((x - xm) * (y - ym) for x, y in zip(xs, ys, strict=True)) / variance
                        if variance > 0
                        else 0
                    )
                    residuals = [y - ym - beta * (x - xm) for x, y in zip(xs, ys, strict=True)]
                for a, residual in zip(group, residuals, strict=True):
                    result[a][i] = residual
        return result

    values = ev(compiled.tree.body)
    return {
        a: [clean(lambda v: v, values[a][i]) if a in active[i] else None for i in range(n)]
        for a in assets
    }
