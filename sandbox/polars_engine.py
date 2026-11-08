"""Polars-backed development evaluator for the sandbox DSL.

This module mirrors ``sandbox.engine.evaluate_window`` on the same panel objects and returns the
same report shape, but evaluates the factor with Polars window/group-by expressions instead of
Python row loops. It also understands ``neutralize(expr, control)`` in addition to the reference
DSL (fields, numeric constants, + - * /, unary minus, return/delay/mean/std/rank).

``neutralize`` matches the current reference engine: controls in ``FIELDS`` are handled as a
cross-sectional regression of average ranks, while ``industry``/``sector`` are handled by
demeaning average ranks inside each point-in-time classification group.

The evaluator is development-only, like the reference engine: labels are overlapping daily
forward open-to-open returns, costs are a single simplified round-trip charge, and nothing here
is member B's execution engine or a holdout test.
"""

from __future__ import annotations

import ast
import math
import re
from datetime import date

import polars as pl

from .engine import (
    CLASSIFICATION_CONTROLS,
    FIELDS,
    MAX_DEPTH,
    MAX_NODES,
    MAX_WINDOW,
    ExpressionError,
)

RETURN_CALL = re.compile(r"\breturn\s*\(")
WINDOW_FUNCTIONS = {"ret", "delay", "mean", "std", "max", "min"}
INDICATOR_CALLS = {
    "ts_rank",
    "ts_zscore",
    "rsi",
    "boll",
    "boll_pctb",
    "kdj",
    "macd",
    "ewm",
    "abs",
    "sign",
    "log1p",
    "clip",
    "where",
    "skew",
    "kurt",
    "corr",
    "cs_mean",
    "cs_demean",
}
PARSED_CALLS = WINDOW_FUNCTIONS | {"rank", "neutralize", "sqrt"} | INDICATOR_CALLS
CONTROL_FIELDS = set(FIELDS) | set(CLASSIFICATION_CONTROLS)
MIN_CROSS_SECTION = 5
NOTES = (
    "Sandbox reference evaluation only. Non-overlapping quantile labels, simplified "
    "round-trip cost charged once per rebalance; not member B's engine, not a tradable "
    "portfolio, and not a holdout test."
)


# --------------------------------------------------------------------------------------
# Expression parsing (reference DSL plus neutralize)
# --------------------------------------------------------------------------------------
def _check(node: ast.AST, depth: int, seen: list[int]) -> None:
    if depth > MAX_DEPTH:
        raise ExpressionError("expression is too deep")
    seen[0] += 1
    if seen[0] > MAX_NODES:
        raise ExpressionError("expression has too many nodes")
    if isinstance(node, ast.Expression):
        _check(node.body, depth, seen)
    elif isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float)) or isinstance(node.value, bool):
            raise ExpressionError("only numeric constants are allowed")
    elif isinstance(node, ast.Name):
        if node.id not in FIELDS:
            raise ExpressionError(f"unknown field or name: {node.id}")
    elif isinstance(node, ast.BinOp):
        if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            raise ExpressionError("only + - * / are allowed")
        _check(node.left, depth + 1, seen)
        _check(node.right, depth + 1, seen)
    elif isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, ast.USub):
            raise ExpressionError("only unary minus is allowed")
        _check(node.operand, depth + 1, seen)
    elif isinstance(node, ast.Compare):
        if len(node.ops) != 1 or not isinstance(node.ops[0], (ast.Gt, ast.GtE, ast.Lt, ast.LtE)):
            raise ExpressionError("only single > >= < <= comparisons are allowed")
        _check(node.left, depth + 1, seen)
        _check(node.comparators[0], depth + 1, seen)
    elif isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in PARSED_CALLS:
            raise ExpressionError("only return/delay/mean/std/rank/neutralize are allowed")
        if node.keywords:
            raise ExpressionError("keyword arguments are not allowed")
        name = node.func.id
        if name in {"cs_mean", "cs_demean"}:
            if len(node.args) != 1:
                raise ExpressionError(f"{name} takes exactly one expression")
            _check(node.args[0], depth + 1, seen)
            return
        if name in {"abs", "sign", "log1p"}:
            if len(node.args) != 1:
                raise ExpressionError(f"{name} takes exactly one argument")
            _check(node.args[0], depth + 1, seen)
            return
        if name == "clip":
            if len(node.args) != 3:
                raise ExpressionError("clip takes an expression and two bounds")
            _check(node.args[0], depth + 1, seen)
            for bound in node.args[1:]:
                if not isinstance(bound, ast.Constant) or not isinstance(bound.value, (int, float)):
                    raise ExpressionError("clip bounds must be numeric")
            return
        if name == "where":
            if len(node.args) != 3:
                raise ExpressionError("where takes condition, value and otherwise")
            for arg in node.args:
                _check(arg, depth + 1, seen)
            return
        if name in {"ts_rank", "ts_zscore", "rsi", "ewm", "skew", "kurt"}:
            if len(node.args) != 2:
                raise ExpressionError(f"{name} takes an expression and a window")
            _check(node.args[0], depth + 1, seen)
            window = node.args[1]
            if not isinstance(window, ast.Constant) or not isinstance(window.value, int):
                raise ExpressionError(f"{name} requires an integer window")
            if not 1 <= window.value <= MAX_WINDOW:
                raise ExpressionError(f"window must be between 1 and {MAX_WINDOW}")
            return
        if name == "corr":
            if len(node.args) != 3:
                raise ExpressionError("corr takes two expressions and a window")
            _check(node.args[0], depth + 1, seen)
            _check(node.args[1], depth + 1, seen)
            window = node.args[2]
            if not isinstance(window, ast.Constant) or not isinstance(window.value, int):
                raise ExpressionError("corr requires an integer window")
            if not 2 <= window.value <= MAX_WINDOW:
                raise ExpressionError(f"window must be between 2 and {MAX_WINDOW}")
            return
        if name == "boll_pctb":
            if len(node.args) != 3:
                raise ExpressionError("boll_pctb takes 3 arguments")
            _check(node.args[0], depth + 1, seen)
            for arg in node.args[1:]:
                if not isinstance(arg, ast.Constant) or not isinstance(arg.value, (int, float)):
                    raise ExpressionError("boll_pctb requires numeric window and width")
            return
        if name in {"boll", "kdj", "macd"}:
            expected = 4 if name == "boll" else 5
            if len(node.args) != expected:
                raise ExpressionError(f"{name} takes {expected} arguments")
            for arg in node.args[:-1]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    continue
                _check(arg, depth + 1, seen)
            part = node.args[-1]
            allowed = {
                "boll": {"upper", "middle", "lower"},
                "boll_pctb": {"pctb"},
                "kdj": {"k", "d", "j"},
                "macd": {"dif", "dea", "hist"},
            }[name]
            if (
                not isinstance(part, ast.Constant)
                or not isinstance(part.value, str)
                or part.value not in allowed
            ):
                raise ExpressionError(f"{name} part must be one of {sorted(allowed)}")
            return
        if name == "rank":
            if len(node.args) != 1:
                raise ExpressionError("rank takes exactly one argument")
            _check(node.args[0], depth + 1, seen)
            return
        if name == "sqrt":
            if len(node.args) != 1:
                raise ExpressionError("sqrt takes exactly one argument")
            _check(node.args[0], depth + 1, seen)
            return
        if name == "neutralize":
            if len(node.args) != 2:
                raise ExpressionError("neutralize takes an expression and a control")
            _check(node.args[0], depth + 1, seen)
            control = node.args[1]
            if isinstance(control, ast.Name) and control.id in CONTROL_FIELDS:
                return
            # A computed control is allowed in the development evaluator. It is
            # residualised the same way as a field control.
            _check(control, depth + 1, seen)
            return
        if len(node.args) != 2:
            raise ExpressionError(f"{name} takes a field and a window")
        if name in {"mean", "std", "max", "min", "delay"}:
            _check(node.args[0], depth + 1, seen)
        else:
            field = node.args[0]
            if not isinstance(field, ast.Name) or field.id not in FIELDS:
                raise ExpressionError(f"{name} requires a known field name")
        window = node.args[1]
        if not isinstance(window, ast.Constant) or not isinstance(window.value, int):
            raise ExpressionError(f"{name} requires an integer window")
        if not 1 <= window.value <= MAX_WINDOW:
            raise ExpressionError(f"window must be between 1 and {MAX_WINDOW}")
    else:
        raise ExpressionError(f"unsupported syntax: {type(node).__name__}")


def parse(expression: str) -> ast.Expression:
    """Parse a DSL expression, accepting ``neutralize`` in addition to the reference calls."""
    try:
        tree = ast.parse(RETURN_CALL.sub("ret(", expression), mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"invalid syntax: {exc.msg}") from exc
    _check(tree, 0, [0])
    return tree


def max_window(tree: ast.Expression) -> int:
    """Largest lookback used by return/delay/mean/std anywhere in the expression."""
    windows = [
        node.args[1].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in WINDOW_FUNCTIONS
    ]
    return max(windows, default=1)


def _is_constant(node: ast.AST) -> bool:
    """True for subtrees the reference evaluator would reduce to a scalar float."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, (int, float)) and not isinstance(node.value, bool)
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, ast.USub) and _is_constant(node.operand)
    if isinstance(node, ast.BinOp):
        return (
            isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div))
            and _is_constant(node.left)
            and _is_constant(node.right)
        )
    return False


def _field_names(tree: ast.Expression) -> set[str]:
    return {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id in CONTROL_FIELDS
    }


# --------------------------------------------------------------------------------------
# Polars expression compilation
# --------------------------------------------------------------------------------------
def _average_rank(expr: pl.Expr) -> pl.Expr:
    return expr.rank("average").over("date")


def _percentile_rank(expr: pl.Expr) -> pl.Expr:
    """Replicate the reference cross-sectional percentile rank, including ties and n == 1."""
    rank = expr.rank("average").over("date")
    count = expr.is_not_null().sum().over("date").cast(pl.Float64)
    return pl.when(count == 1.0).then(pl.lit(0.5)).otherwise((rank - 1.0) / (count - 1.0))


def _lagged(expr: pl.Expr, periods: int) -> pl.Expr:
    return expr.shift(periods).over("asset", order_by="date")


class _Compiler:
    """Compiles an AST to a ``(LazyFrame, Expr)`` pair, materialising windows as columns.

    A window expression is never applied directly on top of another window expression;
    intermediate values are written to their own columns first. Polars is not reliable when
    windows are nested, and the reference evaluator computes each AST node eagerly.
    """

    def __init__(self) -> None:
        self._counter = 0

    def _fresh(self) -> str:
        self._counter += 1
        return f"_e{self._counter}"

    def compile(self, frame: pl.LazyFrame, node: ast.AST) -> tuple[pl.LazyFrame, pl.Expr]:
        if isinstance(node, ast.Constant):
            return frame, pl.lit(float(node.value))
        if isinstance(node, ast.Name):
            return frame, pl.col(node.id)
        if isinstance(node, ast.UnaryOp):
            frame, operand = self.compile(frame, node.operand)
            return frame, -operand
        if isinstance(node, ast.Compare):
            frame, left = self.compile(frame, node.left)
            frame, right = self.compile(frame, node.comparators[0])
            op = node.ops[0]
            if isinstance(op, ast.Gt):
                return frame, left > right
            if isinstance(op, ast.GtE):
                return frame, left >= right
            if isinstance(op, ast.Lt):
                return frame, left < right
            return frame, left <= right
        if isinstance(node, ast.BinOp):
            frame, left = self.compile(frame, node.left)
            frame, right = self.compile(frame, node.right)
            if isinstance(node.op, ast.Add):
                return frame, left + right
            if isinstance(node.op, ast.Sub):
                return frame, left - right
            if isinstance(node.op, ast.Mult):
                return frame, left * right
            # A zero or null denominator is missing in the reference engine, not infinity.
            safe = pl.when(right.eq(0)).then(None).otherwise(right)
            return frame, left / safe
        if isinstance(node, ast.Call):
            return self._call(frame, node)
        raise ExpressionError("unsupported node")

    def _materialise(self, frame: pl.LazyFrame, expr: pl.Expr) -> tuple[pl.LazyFrame, str]:
        name = self._fresh()
        return frame.with_columns(expr.alias(name)), name

    def _call(self, frame: pl.LazyFrame, node: ast.Call) -> tuple[pl.LazyFrame, pl.Expr]:
        name = node.func.id  # type: ignore[attr-defined]
        if name in {"cs_mean", "cs_demean"}:
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            mean = pl.col(column).mean().over("date")
            if name == "cs_mean":
                return frame, mean
            return frame, pl.col(column) - mean
        if name in {"abs", "sign", "log1p"}:
            frame, inner = self.compile(frame, node.args[0])
            return frame, {"abs": inner.abs(), "sign": inner.sign(), "log1p": inner.log1p()}[name]
        if name == "clip":
            frame, inner = self.compile(frame, node.args[0])
            return frame, inner.clip(node.args[1].value, node.args[2].value)
        if name == "where":
            frame, condition = self.compile(frame, node.args[0])
            frame, yes = self.compile(frame, node.args[1])
            frame, no = self.compile(frame, node.args[2])
            return frame, pl.when(condition).then(yes).otherwise(no)
        if name in {"ts_rank", "ts_zscore", "ewm", "skew", "kurt"}:
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            series = pl.col(column)
            window = node.args[1].value  # type: ignore[attr-defined]
            if name == "ewm":
                return frame, series.ewm_mean(span=window, adjust=False, min_samples=window).over(
                    "asset", order_by="date"
                )
            if name == "skew":
                return frame, series.rolling_skew(window_size=window, min_samples=window).over(
                    "asset", order_by="date"
                )
            if name == "kurt":
                return frame, series.rolling_kurtosis(window_size=window, min_samples=window).over(
                    "asset", order_by="date"
                )
            if name == "ts_rank":
                ranked = series.rolling_rank(window, method="average", min_samples=window).over(
                    "asset", order_by="date"
                )
                return frame, (ranked - 1) / (window - 1)
            mean = series.rolling_mean(window, min_samples=window).over("asset", order_by="date")
            std = series.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
            return frame, (series - mean) / std
        if name == "corr":
            frame, left_expr = self.compile(frame, node.args[0])
            frame, left_name = self._materialise(frame, left_expr)
            frame, right_expr = self.compile(frame, node.args[1])
            frame, right_name = self._materialise(frame, right_expr)
            left, right = pl.col(left_name), pl.col(right_name)
            window = node.args[2].value  # type: ignore[attr-defined]
            mean_left = left.rolling_mean(window, min_samples=window).over("asset", order_by="date")
            mean_right = right.rolling_mean(window, min_samples=window).over(
                "asset", order_by="date"
            )
            mean_product = (
                (left * right)
                .rolling_mean(window, min_samples=window)
                .over("asset", order_by="date")
            )
            std_left = left.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
            std_right = right.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
            return frame, (mean_product - mean_left * mean_right) / (std_left * std_right)
        if name == "rsi":
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            series = pl.col(column)
            window = node.args[1].value  # type: ignore[attr-defined]
            delta = series - _lagged(series, 1)
            gain = pl.when(delta > 0).then(delta).otherwise(0.0)
            loss = pl.when(delta < 0).then(-delta).otherwise(0.0)
            up = gain.ewm_mean(alpha=1 / window, adjust=False, min_samples=window).over(
                "asset", order_by="date"
            )
            down = loss.ewm_mean(alpha=1 / window, adjust=False, min_samples=window).over(
                "asset", order_by="date"
            )
            return frame, pl.when(up + down == 0).then(50.0).otherwise(100 * up / (up + down))
        if name in {"boll", "boll_pctb"}:
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            series = pl.col(column)
            window = node.args[1].value  # type: ignore[attr-defined]
            k = node.args[2].value  # type: ignore[attr-defined]
            middle = series.rolling_mean(window, min_samples=window).over("asset", order_by="date")
            width = k * series.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
            if name == "boll_pctb":
                return frame, (series - middle) / width
            part = node.args[-1].value  # type: ignore[attr-defined]
            return frame, {"upper": middle + width, "middle": middle, "lower": middle - width}[part]
        if name == "kdj":
            frame, high_expr = self.compile(frame, node.args[0])
            frame, high_name = self._materialise(frame, high_expr)
            frame, low_expr = self.compile(frame, node.args[1])
            frame, low_name = self._materialise(frame, low_expr)
            frame, close_expr = self.compile(frame, node.args[2])
            frame, close_name = self._materialise(frame, close_expr)
            high, low, close = pl.col(high_name), pl.col(low_name), pl.col(close_name)
            window = node.args[3].value  # type: ignore[attr-defined]
            lowest = low.rolling_min(window, min_samples=window).over("asset", order_by="date")
            highest = high.rolling_max(window, min_samples=window).over("asset", order_by="date")
            rsv = 100 * (close - lowest) / (highest - lowest + 1e-8)
            k = rsv.ewm_mean(alpha=1 / 3, adjust=False, min_samples=window).over(
                "asset", order_by="date"
            )
            d = k.ewm_mean(alpha=1 / 3, adjust=False, min_samples=window).over(
                "asset", order_by="date"
            )
            part = node.args[4].value  # type: ignore[attr-defined]
            return frame, {"k": k, "d": d, "j": 3 * k - 2 * d}[part]
        if name == "macd":
            frame, close_expr = self.compile(frame, node.args[0])
            frame, close_name = self._materialise(frame, close_expr)
            close = pl.col(close_name)
            fast, slow, signal = (node.args[i].value for i in (1, 2, 3))  # type: ignore[attr-defined]
            dif = close.ewm_mean(span=fast, adjust=False, min_samples=fast).over(
                "asset", order_by="date"
            ) - close.ewm_mean(span=slow, adjust=False, min_samples=slow).over(
                "asset", order_by="date"
            )
            dea = dif.ewm_mean(span=signal, adjust=False, min_samples=signal).over(
                "asset", order_by="date"
            )
            part = node.args[4].value  # type: ignore[attr-defined]
            return frame, {"dif": dif, "dea": dea, "hist": dif - dea}[part]
        if name in {"abs", "sign", "log1p"}:
            frame, inner = self.compile(frame, node.args[0])
            return frame, {"abs": inner.abs(), "sign": inner.sign(), "log1p": inner.log1p()}[name]
        if name == "clip":
            frame, inner = self.compile(frame, node.args[0])
            return frame, inner.clip(node.args[1].value, node.args[2].value)
        if name == "where":
            frame, condition = self.compile(frame, node.args[0])
            frame, yes = self.compile(frame, node.args[1])
            frame, no = self.compile(frame, node.args[2])
            return frame, pl.when(condition).then(yes).otherwise(no)
        if name in {"ts_rank", "ts_zscore", "ewm", "skew", "kurt"}:
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            series = pl.col(column)
            window = node.args[1].value  # type: ignore[attr-defined]
            if name == "ewm":
                return frame, series.ewm_mean(span=window, adjust=False, min_samples=window).over(
                    "asset", order_by="date"
                )
            if name == "skew":
                return frame, series.rolling_skew(window_size=window, min_samples=window).over(
                    "asset", order_by="date"
                )
            if name == "kurt":
                return frame, series.rolling_kurtosis(window_size=window, min_samples=window).over(
                    "asset", order_by="date"
                )
            if name == "ts_rank":
                ranked = series.rolling_rank(window, method="average", min_samples=window).over(
                    "asset", order_by="date"
                )
                return frame, (ranked - 1) / (window - 1)
            mean = series.rolling_mean(window, min_samples=window).over("asset", order_by="date")
            std = series.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
            return frame, (series - mean) / std
        if name == "corr":
            frame, left_expr = self.compile(frame, node.args[0])
            frame, left_name = self._materialise(frame, left_expr)
            frame, right_expr = self.compile(frame, node.args[1])
            frame, right_name = self._materialise(frame, right_expr)
            left, right = pl.col(left_name), pl.col(right_name)
            window = node.args[2].value  # type: ignore[attr-defined]
            mean_left = left.rolling_mean(window, min_samples=window).over("asset", order_by="date")
            mean_right = right.rolling_mean(window, min_samples=window).over(
                "asset", order_by="date"
            )
            mean_product = (
                (left * right)
                .rolling_mean(window, min_samples=window)
                .over("asset", order_by="date")
            )
            std_left = left.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
            std_right = right.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
            return frame, (mean_product - mean_left * mean_right) / (std_left * std_right)
        if name == "rsi":
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            series = pl.col(column)
            window = node.args[1].value  # type: ignore[attr-defined]
            delta = series - _lagged(series, 1)
            gain = pl.when(delta > 0).then(delta).otherwise(0.0)
            loss = pl.when(delta < 0).then(-delta).otherwise(0.0)
            up = gain.ewm_mean(alpha=1 / window, adjust=False, min_samples=window).over(
                "asset", order_by="date"
            )
            down = loss.ewm_mean(alpha=1 / window, adjust=False, min_samples=window).over(
                "asset", order_by="date"
            )
            return frame, pl.when(up + down == 0).then(50.0).otherwise(100 * up / (up + down))
        if name in {"boll", "boll_pctb"}:
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            series = pl.col(column)
            window = node.args[1].value  # type: ignore[attr-defined]
            k = node.args[2].value  # type: ignore[attr-defined]
            middle = series.rolling_mean(window, min_samples=window).over("asset", order_by="date")
            width = k * series.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
            if name == "boll_pctb":
                return frame, (series - middle) / width
            part = node.args[-1].value  # type: ignore[attr-defined]
            return frame, {"upper": middle + width, "middle": middle, "lower": middle - width}[part]
        if name == "kdj":
            frame, high_expr = self.compile(frame, node.args[0])
            frame, high_name = self._materialise(frame, high_expr)
            frame, low_expr = self.compile(frame, node.args[1])
            frame, low_name = self._materialise(frame, low_expr)
            frame, close_expr = self.compile(frame, node.args[2])
            frame, close_name = self._materialise(frame, close_expr)
            high, low, close = pl.col(high_name), pl.col(low_name), pl.col(close_name)
            window = node.args[3].value  # type: ignore[attr-defined]
            lowest = low.rolling_min(window, min_samples=window).over("asset", order_by="date")
            highest = high.rolling_max(window, min_samples=window).over("asset", order_by="date")
            rsv = 100 * (close - lowest) / (highest - lowest + 1e-8)
            k = rsv.ewm_mean(alpha=1 / 3, adjust=False, min_samples=window).over(
                "asset", order_by="date"
            )
            d = k.ewm_mean(alpha=1 / 3, adjust=False, min_samples=window).over(
                "asset", order_by="date"
            )
            part = node.args[4].value  # type: ignore[attr-defined]
            return frame, {"k": k, "d": d, "j": 3 * k - 2 * d}[part]
        if name == "macd":
            frame, close_expr = self.compile(frame, node.args[0])
            frame, close_name = self._materialise(frame, close_expr)
            close = pl.col(close_name)
            fast, slow, signal = (node.args[i].value for i in (1, 2, 3))  # type: ignore[attr-defined]
            dif = close.ewm_mean(span=fast, adjust=False, min_samples=fast).over(
                "asset", order_by="date"
            ) - close.ewm_mean(span=slow, adjust=False, min_samples=slow).over(
                "asset", order_by="date"
            )
            dea = dif.ewm_mean(span=signal, adjust=False, min_samples=signal).over(
                "asset", order_by="date"
            )
            part = node.args[4].value  # type: ignore[attr-defined]
            return frame, {"dif": dif, "dea": dea, "hist": dif - dea}[part]
        if name == "rank":
            arg = node.args[0]
            if _is_constant(arg):
                raise ExpressionError("rank needs a series, not a constant")
            frame, inner = self.compile(frame, arg)
            frame, column = self._materialise(frame, inner)
            output = self._fresh()
            return frame.with_columns(_percentile_rank(pl.col(column)).alias(output)), pl.col(
                output
            )
        if name == "sqrt":
            frame, inner = self.compile(frame, node.args[0])
            return frame, inner.sqrt()
        if name == "neutralize":
            if _is_constant(node.args[0]):
                raise ExpressionError("neutralize needs a series, not a constant")
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            control_node = node.args[1]
            if isinstance(control_node, ast.Name) and control_node.id in CLASSIFICATION_CONTROLS:
                return self._group_neutralize(frame, pl.col(column), pl.col(control_node.id))
            if isinstance(control_node, ast.Name) and control_node.id in CONTROL_FIELDS:
                control = pl.col(control_node.id)
            else:
                frame, control_expr = self.compile(frame, control_node)
                frame, control_name = self._materialise(frame, control_expr)
                control = pl.col(control_name)
            return self._regression_neutralize(frame, pl.col(column), control)
        window = node.args[1].value  # type: ignore[attr-defined]
        if name in {"mean", "std", "max", "min", "delay"}:
            frame, inner = self.compile(frame, node.args[0])
            frame, column = self._materialise(frame, inner)
            series = pl.col(column)
            if name == "delay":
                return frame, _lagged(series, window)
            if name == "mean":
                return frame, series.rolling_mean(window, min_samples=window).over(
                    "asset", order_by="date"
                )
            return frame, series.rolling_std(window, ddof=0, min_samples=window).over(
                "asset", order_by="date"
            )
        field = pl.col(node.args[0].id)  # type: ignore[attr-defined]
        if name == "ret":
            previous = _lagged(field, window)
            safe = pl.when(previous.eq(0)).then(None).otherwise(previous)
            return frame, field / safe - 1.0
        if name == "delay":
            return frame, _lagged(field, window)
        raise ExpressionError(f"unknown function: {name}")

    def _group_neutralize(
        self, frame: pl.LazyFrame, target: pl.Expr, control: pl.Expr
    ) -> tuple[pl.LazyFrame, pl.Expr]:
        """Demean rank(target) inside each (date, industry/sector code) group."""
        rank_name, mean_name = self._fresh(), self._fresh()
        frame = frame.with_columns(target.rank("average").over(["date", control]).alias(rank_name))
        frame = frame.with_columns(
            pl.col(rank_name).mean().over(["date", control]).alias(mean_name)
        )
        count_name = self._fresh()
        frame = frame.with_columns(
            (pl.col(rank_name).is_not_null().sum().over(["date", control])).alias(count_name)
        )
        residual = (
            pl.when(control.is_not_null() & (pl.col(count_name) >= 2))
            .then(pl.col(rank_name) - pl.col(mean_name))
            .otherwise(None)
        )
        return frame, residual

    def _regression_neutralize(
        self, frame: pl.LazyFrame, target: pl.Expr, control: pl.Expr
    ) -> tuple[pl.LazyFrame, pl.Expr]:
        """Cross-sectional residual of average rank(target) on average rank(control)."""
        target_pair, control_pair = self._fresh(), self._fresh()
        frame = frame.with_columns(
            pl.when(control.is_not_null()).then(target).otherwise(None).alias(target_pair),
            pl.when(target.is_not_null()).then(control).otherwise(None).alias(control_pair),
        )
        y_name, x_name = self._fresh(), self._fresh()
        frame = frame.with_columns(
            pl.col(target_pair).rank("average").over("date").alias(y_name),
            pl.col(control_pair).rank("average").over("date").alias(x_name),
        )
        dy_name, dx_name = self._fresh(), self._fresh()
        frame = frame.with_columns(
            (pl.col(y_name) - pl.col(y_name).mean().over("date")).alias(dy_name),
            (pl.col(x_name) - pl.col(x_name).mean().over("date")).alias(dx_name),
        )
        var_name, cov_name, count_name = self._fresh(), self._fresh(), self._fresh()
        frame = frame.with_columns(
            (pl.col(dx_name) * pl.col(dx_name)).sum().over("date").alias(var_name),
            (pl.col(dx_name) * pl.col(dy_name)).sum().over("date").alias(cov_name),
            (pl.col(target_pair).is_not_null() & pl.col(control_pair).is_not_null())
            .sum()
            .over("date")
            .alias(count_name),
        )
        var, dy, dx = pl.col(var_name), pl.col(dy_name), pl.col(dx_name)
        beta = pl.when(var <= 1e-12).then(None).otherwise(pl.col(cov_name) / var)
        residual = pl.when(var <= 1e-12).then(dy).otherwise(dy - beta * dx)
        output = (
            pl.when((pl.col(count_name) >= 3) & pl.col(target_pair).is_not_null())
            .then(residual)
            .otherwise(None)
        )
        return frame, output


# --------------------------------------------------------------------------------------
# Panel materialisation
# --------------------------------------------------------------------------------------
def _panel_assets(panel) -> list[str]:
    """Asset order used by the reference field dictionaries, starting with ``open``."""
    assets: list[str] = []
    seen: set[str] = set()
    field_order = ["open", *(name for name in panel.fields if name != "open")]
    for field in field_order:
        if field not in panel.fields:
            continue
        for asset in panel.fields[field]:
            if asset not in seen:
                seen.add(asset)
                assets.append(asset)
    return assets


def _panel_frame(panel, needed: set[str]) -> pl.DataFrame:
    assets = _panel_assets(panel)
    dates = list(panel.dates)
    length = len(dates)
    data: dict[str, list] = {
        "date": dates * len(assets),
        "asset": [asset for asset in assets for _ in range(length)],
        "asset_pos": [position for position, _ in enumerate(assets) for _ in range(length)],
        "cal_idx": list(range(length)) * len(assets),
    }
    for name in sorted(needed):
        source = panel.fields[name]
        column: list[float | None] = []
        for asset in assets:
            series = source.get(asset)
            if series is None:
                column.extend([None] * length)
            else:
                column.extend(series)
        data[name] = column
    schema = {
        "date": pl.Date,
        "asset": pl.String,
        "asset_pos": pl.Int64,
        "cal_idx": pl.Int64,
        **{name: pl.Float64 for name in needed},
    }
    return pl.DataFrame(data, schema=schema)


def _membership_frames(panel) -> tuple[pl.DataFrame | None, pl.DataFrame | None]:
    dates: list[date] = []
    assets: list[str] = []
    size_dates: list[date] = []
    sizes: list[int] = []
    for day, members in panel.membership.items():
        if not members:
            continue
        size_dates.append(day)
        sizes.append(len(members))
        for asset in members:
            dates.append(day)
            assets.append(asset)
    if not size_dates:
        return None, None
    members_frame = pl.DataFrame(
        {"date": dates, "asset": assets, "is_member": [True] * len(assets)}
    )
    sizes_frame = pl.DataFrame({"date": size_dates, "universe_size": sizes})
    return members_frame, sizes_frame


# --------------------------------------------------------------------------------------
# Metrics helpers
# --------------------------------------------------------------------------------------
def _average_ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    position = 0
    while position < len(order):
        end = position
        while end + 1 < len(order) and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = (position + end) / 2 + 1
        for offset in range(position, end + 1):
            ranks[order[offset]] = average
        position = end + 1
    return ranks


def _spearman(left: list[float], right: list[float]) -> float | None:
    if len(left) < 3:
        return None
    a = _average_ranks(left)
    b = _average_ranks(right)
    mean_a = sum(a) / len(a)
    mean_b = sum(b) / len(b)
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b, strict=True))
    var_a = sum((x - mean_a) ** 2 for x in a)
    var_b = sum((y - mean_b) ** 2 for y in b)
    if var_a == 0 or var_b == 0:
        return None
    return cov / math.sqrt(var_a * var_b)


def _to_float(value: object) -> float | None:
    if value is None:
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _empty_report(
    expression: str,
    direction: str,
    start: date,
    end: date,
    lag: int,
    holding: int,
    cost_bps: float | None,
    n_assets: int,
) -> dict:
    return {
        "expression": expression,
        "direction": direction,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "lag": lag,
        "holding": holding,
        "n_signal_dates": 0,
        "n_assets": n_assets,
        "mean_coverage": None,
        "metrics": {
            "rank_ic": None,
            "ic_ir": None,
            "quantile_spread": None,
            "net_quantile_spread": None,
            "monotonicity": None,
        },
        "cost_bps": cost_bps,
        "yearly_rank_ic": {},
        "quantile_mean_returns": [],
        "notes": NOTES,
    }


# --------------------------------------------------------------------------------------
# Public evaluation
# --------------------------------------------------------------------------------------
def evaluate_frame(panel, expression: str) -> pl.DataFrame:
    """Evaluate an expression over a panel, returning long ``date``/``asset``/``value`` rows."""
    tree = parse(expression)
    base = _panel_frame(panel, _field_names(tree))
    compiler = _Compiler()
    frame, expr = compiler.compile(base.lazy(), tree.body)
    return (
        frame.select(pl.col("date"), pl.col("asset"), expr.alias("value"))
        .sort(["date", "asset"])
        .collect()
    )


def evaluate_window(
    panel,
    expression: str,
    *,
    start: date,
    end: date,
    direction: str = "positive",
    lag: int = 1,
    holding: int = 5,
    cost_bps: float | None = 10.0,
    quantiles: int = 5,
) -> dict:
    """Evaluate a factor over ``[start, end]`` with the same report as the reference engine."""
    if quantiles < 1:
        raise ValueError("quantiles must be at least 1")
    tree = parse(expression)
    needed = _field_names(tree) | {"open"}
    close_fields = panel.fields.get("close")
    n_assets = (
        len(close_fields)
        if close_fields is not None
        else len(next(iter(panel.fields.values()), {}))
    )
    base = _panel_frame(panel, needed)
    compiler = _Compiler()
    frame, factor = compiler.compile(base.lazy(), tree.body)

    # Open-to-open labels: Adj_Open[t+lag+holding] / Adj_Open[t+lag] - 1.
    entry = _lagged(pl.col("open"), -lag)
    exit_ = _lagged(pl.col("open"), -(lag + holding))
    safe_entry = pl.when(entry.eq(0)).then(None).otherwise(entry)
    labels = exit_ / safe_entry - 1.0
    scored = frame.select(
        pl.col("date"),
        pl.col("asset"),
        pl.col("asset_pos"),
        pl.col("cal_idx"),
        factor.alias("factor"),
        labels.alias("fwd"),
    ).collect()

    dates = list(panel.dates)
    end_idx = -1
    for index, day in enumerate(dates):
        if day <= end:
            end_idx = index
        else:
            break
    scored = scored.filter(
        pl.col("date").is_between(start, end)
        & (pl.col("cal_idx") + (lag + holding) <= end_idx)
        & pl.col("fwd").is_not_null()
        & pl.col("factor").is_finite().fill_null(False)
        & pl.col("fwd").is_finite().fill_null(False)
    )

    members_frame, sizes_frame = _membership_frames(panel)
    if members_frame is not None and sizes_frame is not None:
        scored = scored.join(members_frame, on=["date", "asset"], how="left").join(
            sizes_frame, on="date", how="left"
        )
        # A missing or empty membership entry falls back to all assets with labels.
        scored = scored.filter(
            pl.col("universe_size").is_null() | pl.col("is_member").fill_null(False)
        )

    sign = -1.0 if direction == "negative" else 1.0
    scored = scored.with_columns((pl.col("factor") * sign).alias("signal"))
    scored = scored.with_columns(pl.len().over("date").alias("n_paired"))
    paired = scored.filter(pl.col("n_paired") >= max(MIN_CROSS_SECTION, quantiles))
    if paired.height == 0:
        return _empty_report(expression, direction, start, end, lag, holding, cost_bps, n_assets)

    # Rank IC: Spearman between signal and forward return on each signal date, then mean.
    ranked = paired.with_columns(
        _average_rank(pl.col("signal")).alias("rank_signal"),
        _average_rank(pl.col("fwd")).alias("rank_fwd"),
    )
    ranked = ranked.with_columns(
        (pl.col("rank_signal") - pl.col("rank_signal").mean().over("date")).alias("d_signal"),
        (pl.col("rank_fwd") - pl.col("rank_fwd").mean().over("date")).alias("d_fwd"),
    )
    ranked = ranked.with_columns(
        (pl.col("d_signal") * pl.col("d_fwd")).alias("cov"),
        (pl.col("d_signal") * pl.col("d_signal")).alias("var_signal"),
        (pl.col("d_fwd") * pl.col("d_fwd")).alias("var_fwd"),
    )
    ic_frame = ranked.group_by("date").agg(
        pl.when((pl.col("var_signal").mean() > 0) & (pl.col("var_fwd").mean() > 0))
        .then(
            pl.col("cov").mean() / (pl.col("var_signal").mean() * pl.col("var_fwd").mean()).sqrt()
        )
        .otherwise(None)
        .alias("ic")
    )
    ic_frame = ic_frame.filter(pl.col("ic").is_finite().fill_null(False)).sort("date")

    ics = ic_frame["ic"]
    mean_ic = _to_float(ics.mean()) if ics.len() else None
    ic_ir = None
    if ics.len() > 1:
        spread_std = _to_float(ics.std(ddof=1))
        if mean_ic is not None and spread_std is not None and spread_std > 0:
            ic_ir = mean_ic / spread_std

    yearly_frame = (
        ic_frame.with_columns(pl.col("date").dt.year().alias("year"))
        .group_by("year")
        .agg(pl.col("ic").mean())
        .sort("year")
    )
    yearly_rank_ic = {
        str(int(year)): float(value)
        for year, value in zip(
            yearly_frame["year"].to_list(), yearly_frame["ic"].to_list(), strict=True
        )
    }

    # Quantile means: equal-count groups by ascending signal value on each date.
    ordered = paired.sort(["date", "signal", "asset_pos"])
    ordered = ordered.with_columns(
        (pl.col("signal").cum_count().over("date") - 1).cast(pl.Int64).alias("position"),
        pl.len().over("date").cast(pl.Int64).alias("n_group"),
    )
    ordered = ordered.with_columns(
        ((pl.col("position") * quantiles) // pl.col("n_group"))
        .clip(0, quantiles - 1)
        .alias("bucket")
    )
    bucket_means = ordered.group_by(["date", "bucket"]).agg(
        pl.col("fwd").mean().alias("mean_return")
    )
    complete_dates = (
        bucket_means.group_by("date")
        .agg(pl.len().alias("n_buckets"))
        .filter(pl.col("n_buckets") == quantiles)
        .select("date")
    )
    bucket_means = bucket_means.join(complete_dates, on="date", how="inner")
    quantile_frame = (
        bucket_means.group_by("bucket").agg(pl.col("mean_return").mean()).sort("bucket")
    )
    quantile_mean_returns = [float(value) for value in quantile_frame["mean_return"].to_list()]
    per_date = bucket_means.group_by("date").agg(
        pl.col("mean_return").sort_by("bucket").last().alias("top"),
        pl.col("mean_return").sort_by("bucket").first().alias("bottom"),
    )
    raw_spread = _to_float((per_date["top"] - per_date["bottom"]).mean())
    net_spread = raw_spread - 2 * (cost_bps or 0) / 10000 if raw_spread is not None else None
    monotonicity = (
        _spearman(
            [float(index) for index in range(len(quantile_mean_returns))],
            quantile_mean_returns,
        )
        if quantile_mean_returns
        else None
    )

    mean_coverage = None
    if sizes_frame is not None:
        coverage_counts = paired.group_by("date").agg(pl.len().alias("paired_assets"))
        coverage = coverage_counts.join(sizes_frame, on="date", how="inner")
        if coverage.height:
            ratios = coverage["paired_assets"] / coverage["universe_size"]
            mean_coverage = _to_float(ratios.mean())

    return {
        "expression": expression,
        "direction": direction,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "lag": lag,
        "holding": holding,
        "n_signal_dates": ic_frame.height,
        "n_assets": n_assets,
        "mean_coverage": mean_coverage,
        "metrics": {
            "rank_ic": mean_ic,
            "ic_ir": ic_ir,
            "quantile_spread": raw_spread,
            "net_quantile_spread": net_spread,
            "monotonicity": monotonicity,
        },
        "cost_bps": cost_bps,
        "yearly_rank_ic": yearly_rank_ic,
        "quantile_mean_returns": quantile_mean_returns,
        "notes": NOTES,
    }
