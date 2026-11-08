"""Development-only reference evaluator for the research layer.

This is NOT member B's execution engine and is not shipped in the wheel. It mirrors the first
version of B's proposed DSL (constants, fields, + - * /, unary minus, return/delay/mean/std/rank)
and computes rank IC, ICIR, quantile means and a simplified cost check on the US panel. It is
meant to ground a conversation about a formula and to demo the debate, never to certify a factor.

Only the validation window is evaluated; the locked holdout is refused.
"""

from __future__ import annotations

import ast
import csv
import math
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

MAX_NODES = 120
MAX_DEPTH = 24
MAX_WINDOW = 252
FIELDS = {
    "open": "Adj_Open",
    "high": "Adj_High",
    "low": "Adj_Low",
    "close": "Adj_Close",
    "volume": "Adj_Volume",
    "market_cap": "Adj_MktCap",
}
FUNCTIONS = {"return", "delay", "mean", "std", "rank", "neutralize"}
# `return` is a Python keyword, so the DSL form return(field,n) is parsed as ret(field,n).
RETURN_CALL = re.compile(r"\breturn\s*\(")
PARSED_CALLS = {"ret", "delay", "mean", "std", "rank", "neutralize"}
PRICE_DIR = "OHLCVolumeMktCap"
MEMBERSHIP_FILE = "MASTER_UNIVERSE_sp500_membership_extended_asOf20260930_v2.csv"
SECURITY_FILE = "security_master_with_provisional_classifications.csv"
CLASSIFICATION_CONTROLS = {"industry": "gind", "sector": "gsector"}
SPY_FILE = "SPY_OHLCVolume_upTo20260930.csv"


class ExpressionError(ValueError):
    """The conceptual expression cannot be compiled by the sandbox DSL."""


# --------------------------------------------------------------------------------------
# Expression parsing and evaluation
# --------------------------------------------------------------------------------------
Series = list[float | None]
Values = dict[str, Series]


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
    elif isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in PARSED_CALLS:
            raise ExpressionError("only return/delay/mean/std/rank/neutralize are allowed")
        if node.keywords:
            raise ExpressionError("keyword arguments are not allowed")
        name = node.func.id
        if name == "rank":
            if len(node.args) != 1:
                raise ExpressionError("rank takes exactly one argument")
            _check(node.args[0], depth + 1, seen)
            return
        if name == "neutralize":
            if len(node.args) != 2:
                raise ExpressionError("neutralize takes an expression and a field")
            _check(node.args[0], depth + 1, seen)
            control = node.args[1]
            if not isinstance(control, ast.Name) or (
                control.id not in FIELDS and control.id not in CLASSIFICATION_CONTROLS
            ):
                raise ExpressionError("neutralize requires a known control field")
            return
        if len(node.args) != 2:
            raise ExpressionError(f"{name} takes a field and a window")
        field, window = node.args
        if not isinstance(field, ast.Name) or field.id not in FIELDS:
            raise ExpressionError(f"{name} requires a known field name")
        if not isinstance(window, ast.Constant) or not isinstance(window.value, int):
            raise ExpressionError(f"{name} requires an integer window")
        if not 1 <= window.value <= MAX_WINDOW:
            raise ExpressionError(f"window must be between 1 and {MAX_WINDOW}")
    else:
        raise ExpressionError(f"unsupported syntax: {type(node).__name__}")


def parse(expression: str) -> ast.Expression:
    try:
        tree = ast.parse(RETURN_CALL.sub("ret(", expression), mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"invalid syntax: {exc.msg}") from exc
    _check(tree, 0, [0])
    return tree


def max_window(tree: ast.Expression) -> int:
    windows = [
        node.args[1].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"ret", "delay", "mean", "std"}
    ]
    return max(windows, default=1)


def _binary(left: Values | float, right: Values | float, op: ast.operator) -> Values | float:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return _scalar_op(left, right, op)
    if isinstance(left, (int, float)):
        assets = list(right)  # type: ignore[arg-type]
        return {
            asset: [
                _scalar_op(left, value, op) if value is not None else None
                for value in right[asset]  # type: ignore[index]
            ]
            for asset in assets
        }
    if isinstance(right, (int, float)):
        return {
            asset: [_scalar_op(value, right, op) if value is not None else None for value in series]
            for asset, series in left.items()
        }
    assets = sorted(set(left) & set(right))
    output: Values = {}
    for asset in assets:
        output[asset] = [
            _scalar_op(a, b, op) if a is not None and b is not None else None
            for a, b in zip(left[asset], right[asset], strict=True)
        ]
    return output


def _scalar_op(a: float, b: float, op: ast.operator) -> float | None:
    try:
        if isinstance(op, ast.Add):
            return a + b
        if isinstance(op, ast.Sub):
            return a - b
        if isinstance(op, ast.Mult):
            return a * b
        if b == 0:
            return None
        return a / b
    except (OverflowError, ZeroDivisionError):
        return None


def _window_op(series: Series, window: int, kind: str) -> Series:
    output: Series = []
    for index in range(len(series)):
        if index + 1 < window:
            output.append(None)
            continue
        chunk = series[index + 1 - window : index + 1]
        if any(value is None for value in chunk):
            output.append(None)
            continue
        values = [value for value in chunk if value is not None]
        if kind == "mean":
            output.append(sum(values) / window)
        else:
            middle = sum(values) / window
            output.append(math.sqrt(sum((value - middle) ** 2 for value in values) / window))
    return output


def _lag(series: Series, lag: int) -> Series:
    return [None] * lag + series[:-lag] if lag else list(series)


def _pct_return(series: Series, window: int) -> Series:
    output: Series = []
    for index, value in enumerate(series):
        if index < window or value is None:
            output.append(None)
            continue
        previous = series[index - window]
        output.append(None if previous in (None, 0) else value / previous - 1)  # type: ignore[operator]
    return output


def _group_neutralize(values: Values, control: Values, length: int) -> Values:
    """Demean rank(expr) within each industry/sector group on each date."""
    output: Values = {asset: [None] * length for asset in values}
    for index in range(length):
        groups: dict[float, list[tuple[str, float]]] = {}
        for asset, series in values.items():
            code = control.get(asset, [None] * length)[index]
            if series[index] is None or code is None:
                continue
            groups.setdefault(float(code), []).append((asset, float(series[index])))
        for items in groups.values():
            if len(items) < 2:
                continue
            ranks = _average_ranks([value for _, value in items])
            mean = sum(ranks) / len(ranks)
            for (asset, _), rank in zip(items, ranks, strict=True):
                output[asset][index] = rank - mean
    return output


def _neutralize(values: Values, control: Values, length: int) -> Values:
    """Cross-sectional residual of rank(expr) on rank(control), with an intercept."""
    output: Values = {asset: [None] * length for asset in values}
    for index in range(length):
        pairs = [
            (asset, series[index], control.get(asset, [None] * length)[index])
            for asset, series in values.items()
            if series[index] is not None
            and control.get(asset) is not None
            and control[asset][index] is not None
        ]
        if len(pairs) < 3:
            continue
        ys = _average_ranks([float(item[1]) for item in pairs])
        xs = _average_ranks([float(item[2]) for item in pairs])
        mean_y = sum(ys) / len(ys)
        mean_x = sum(xs) / len(xs)
        centered_x = [value - mean_x for value in xs]
        var_x = sum(value * value for value in centered_x)
        if var_x <= 1e-12:
            residuals = [value - mean_y for value in ys]
        else:
            beta = sum((y - mean_y) * x for y, x in zip(ys, centered_x, strict=True)) / var_x
            residuals = [(y - mean_y) - beta * x for y, x in zip(ys, centered_x, strict=True)]
        for (asset, _, _), residual in zip(pairs, residuals, strict=True):
            output[asset][index] = residual
    return output


def _cross_section_rank(values: Values, length: int) -> Values:
    output: Values = {asset: [None] * length for asset in values}
    for index in range(length):
        pairs = [
            (asset, series[index]) for asset, series in values.items() if series[index] is not None
        ]
        pairs.sort(key=lambda item: item[1])  # type: ignore[arg-type,return-value]
        count = len(pairs)
        if count == 0:
            continue
        if count == 1:
            output[pairs[0][0]][index] = 0.5
            continue
        position = 0
        while position < count:
            end = position
            while end + 1 < count and pairs[end + 1][1] == pairs[position][1]:
                end += 1
            average_rank = (position + end) / 2
            percentile = average_rank / (count - 1)
            for offset in range(position, end + 1):
                output[pairs[offset][0]][index] = percentile
            position = end + 1
    return output


def evaluate(expression: str, fields: dict[str, Series], length: int) -> Values:
    tree = parse(expression)
    return _evaluate(tree.body, fields, length)


def _evaluate(node: ast.AST, fields: dict[str, Series], length: int) -> Values | float:
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        return fields[node.id]
    if isinstance(node, ast.UnaryOp):
        operand = _evaluate(node.operand, fields, length)
        if isinstance(operand, (int, float)):
            return -operand
        return {
            asset: [None if value is None else -value for value in series]
            for asset, series in operand.items()
        }
    if isinstance(node, ast.BinOp):
        left = _evaluate(node.left, fields, length)
        right = _evaluate(node.right, fields, length)
        return _binary(left, right, node.op)
    if isinstance(node, ast.Call):
        name = node.func.id  # type: ignore[attr-defined]
        if name == "rank":
            inner = _evaluate(node.args[0], fields, length)
            if isinstance(inner, (int, float)):
                raise ExpressionError("rank needs a series, not a constant")
            return _cross_section_rank(inner, length)
        if name == "neutralize":
            inner = _evaluate(node.args[0], fields, length)
            if isinstance(inner, (int, float)):
                raise ExpressionError("neutralize needs a series, not a constant")
            control_name = node.args[1].id  # type: ignore[attr-defined]
            control = fields[control_name]
            if control_name in CLASSIFICATION_CONTROLS:
                return _group_neutralize(inner, control, length)
            return _neutralize(inner, control, length)
        field_name = node.args[0].id  # type: ignore[attr-defined]
        window = node.args[1].value  # type: ignore[attr-defined]
        series = fields[field_name]
        if name in {"return", "ret"}:
            return {asset: _pct_return(values, window) for asset, values in series.items()}
        if name == "delay":
            return {asset: _lag(values, window) for asset, values in series.items()}
        return {asset: _window_op(values, window, name) for asset, values in series.items()}
    raise ExpressionError("unsupported node")


# --------------------------------------------------------------------------------------
# Panel loading
# --------------------------------------------------------------------------------------
@dataclass
class Panel:
    dates: list[date]
    fields: dict[str, dict[str, Series]]
    membership: dict[date, frozenset[str]]

    @property
    def length(self) -> int:
        return len(self.dates)


def _parse_yyyymmdd(text: str) -> date:
    return date(int(text[0:4]), int(text[4:6]), int(text[6:8]))


def _active_assets(path: Path, window: tuple[date, date]) -> set[str]:
    if not path.is_file():
        return set()
    start, end = window
    assets: set[str] = set()
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"permno", "start_date", "end_date"} <= set(
            reader.fieldnames
        ):
            return set()
        for row in reader:
            permno = (row.get("permno") or "").strip()
            if not permno:
                continue
            try:
                begin = date.fromisoformat((row.get("start_date") or "").strip())
            except ValueError:
                continue
            raw_end = (row.get("end_date") or "").strip()
            stop = date.fromisoformat(raw_end) if raw_end else None
            if begin <= end and (stop is None or stop >= start):
                assets.add(f"s{permno}" if permno.isdigit() else permno)
    return assets


def _trading_calendar(path: Path, start: date, end: date) -> list[date]:
    if not path.is_file():
        return []
    dates = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or "DlyCalDt" not in reader.fieldnames:
            return []
        for row in reader:
            try:
                day = date.fromisoformat((row.get("DlyCalDt") or "").strip())
            except ValueError:
                continue
            if start <= day <= end:
                dates.append(day)
    dates.sort()
    return dates


def load_panel(
    data_root: Path,
    start: date,
    end: date,
    *,
    lookback: int,
    holding: int,
    lag: int,
    max_assets: int | None = None,
) -> Panel:
    data_root = data_root.resolve(strict=True)
    buffer = timedelta(days=(lookback + holding + lag) * 2 + 30)
    calendar = _trading_calendar(data_root / SPY_FILE, start - buffer, end + buffer)
    if not calendar:
        raise ValueError("no trading calendar found for the requested window")
    assets = _active_assets(data_root / MEMBERSHIP_FILE, (start, end))
    if not assets:
        raise ValueError("membership file produced no assets; pass a US data root")
    if max_assets is not None:
        assets = set(sorted(assets)[:max_assets])
    fields: dict[str, dict[str, Series]] = {
        name: {asset: [None] * len(calendar) for asset in sorted(assets)} for name in FIELDS
    }
    positions = {day: index for index, day in enumerate(calendar)}
    for asset in sorted(assets):
        path = data_root / PRICE_DIR / f"{asset}.csv"
        if not path.is_file():
            continue
        with path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or not {"DATE", *FIELDS.values()} <= set(reader.fieldnames):
                continue
            for row in reader:
                try:
                    day = _parse_yyyymmdd((row.get("DATE") or "").strip())
                except (ValueError, IndexError):
                    continue
                index = positions.get(day)
                if index is None:
                    continue
                for name, column in FIELDS.items():
                    try:
                        fields[name][asset][index] = float(row[column])  # type: ignore[arg-type]
                    except (TypeError, ValueError):
                        pass
    fields.update(_classification_fields(data_root / SECURITY_FILE, assets, calendar))
    membership = _membership_by_day(data_root / MEMBERSHIP_FILE, calendar, assets)
    return Panel(dates=calendar, fields=fields, membership=membership)


def _classification_fields(
    path: Path, assets: set[str], calendar: list[date]
) -> dict[str, dict[str, Series]]:
    """PIT industry/sector codes from the provisional security master.

    `indfrom`/`indthru` define the interval. A missing classification is left as None so a
    neutralized factor loses that asset on those dates rather than joining a mixed "unknown"
    group.
    """
    if not path.is_file():
        return {}
    intervals: dict[str, list[tuple[date, date | None, str, str]]] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return {}
        for row in reader:
            permno = (row.get("permno") or "").strip()
            key = f"s{permno}" if permno.isdigit() else permno
            if key not in assets:
                continue
            try:
                begin = date.fromisoformat((row.get("indfrom") or "").strip())
            except ValueError:
                continue
            raw_end = (row.get("indthru") or "").strip()
            try:
                stop = date.fromisoformat(raw_end) if raw_end else None
            except ValueError:
                stop = None
            industry = (row.get("gind") or row.get("ggroup") or row.get("gsector") or "").strip()
            sector = (row.get("gsector") or "").strip()
            if not industry and not sector:
                continue
            intervals.setdefault(key, []).append((begin, stop, industry, sector))

    output = {
        name: {asset: [None] * len(calendar) for asset in sorted(assets)}
        for name in CLASSIFICATION_CONTROLS
    }
    code_maps: dict[str, dict[str, float]] = {name: {} for name in CLASSIFICATION_CONTROLS}
    for asset in sorted(assets):
        rows = sorted(intervals.get(asset, []), key=lambda item: item[0])
        if not rows:
            continue
        pointer = -1
        for index, day in enumerate(calendar):
            while pointer + 1 < len(rows) and rows[pointer + 1][0] <= day:
                pointer += 1
            if pointer < 0:
                continue
            begin, stop, industry, sector = rows[pointer]
            if stop is not None and day > stop:
                continue
            for name, raw in (("industry", industry), ("sector", sector)):
                if not raw:
                    continue
                mapping = code_maps[name]
                if raw not in mapping:
                    mapping[raw] = float(len(mapping))
                output[name][asset][index] = mapping[raw]
    return output


def _membership_by_day(
    path: Path, calendar: list[date], assets: set[str]
) -> dict[date, frozenset[str]]:
    if not path.is_file():
        return {}
    rows: list[tuple[str, date, date | None]] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"permno", "start_date", "end_date"} <= set(
            reader.fieldnames
        ):
            return {}
        for row in reader:
            permno = (row.get("permno") or "").strip()
            key = f"s{permno}" if permno.isdigit() else permno
            if key not in assets:
                continue
            try:
                begin = date.fromisoformat((row.get("start_date") or "").strip())
            except ValueError:
                continue
            raw_end = (row.get("end_date") or "").strip()
            stop = date.fromisoformat(raw_end) if raw_end else None
            rows.append((key, begin, stop))
    output: dict[date, frozenset[str]] = {}
    for day in calendar:
        output[day] = frozenset(
            asset for asset, begin, stop in rows if begin <= day and (stop is None or day <= stop)
        )
    return output


def forward_returns(panel: Panel, lag: int, holding: int) -> dict[date, dict[str, float]]:
    opens = panel.fields["open"]
    output: dict[date, dict[str, float]] = {}
    for index, day in enumerate(panel.dates):
        entry = index + lag
        exit_ = entry + holding
        if exit_ >= len(panel.dates):
            continue
        values: dict[str, float] = {}
        for asset, series in opens.items():
            start_value = series[entry]
            end_value = series[exit_]
            if start_value in (None, 0) or end_value is None:
                continue
            values[asset] = end_value / start_value - 1
        output[day] = values
    return output


# --------------------------------------------------------------------------------------
# Metrics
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


def spearman(left: list[float], right: list[float]) -> float | None:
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


def quantile_means(factors: list[float], labels: list[float], quantiles: int = 5) -> list[float]:
    order = sorted(range(len(factors)), key=lambda index: factors[index])
    groups: list[list[float]] = [[] for _ in range(quantiles)]
    for position, index in enumerate(order):
        bucket = min(quantiles - 1, position * quantiles // len(order))
        groups[bucket].append(labels[index])
    return [sum(group) / len(group) for group in groups if group]


def evaluate_window(
    panel: Panel,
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
    values = evaluate(expression, panel.fields, panel.length)
    labels = forward_returns(panel, lag, holding)
    sign = -1.0 if direction == "negative" else 1.0
    daily_ic: list[tuple[date, float]] = []
    quantile_rows: list[list[float]] = []
    coverage: list[float] = []
    spreads: list[float] = []
    for index, day in enumerate(panel.dates):
        if not start <= day <= end:
            continue
        # The label must exit inside the evaluated split; otherwise the last H+lag
        # signals would read prices from the validation/holdout buffer.
        exit_index = index + lag + holding
        if exit_index >= len(panel.dates) or panel.dates[exit_index] > end:
            continue
        day_labels = labels.get(day)
        if not day_labels:
            continue
        members = panel.membership.get(day) or frozenset(day_labels)
        paired = []
        for asset, label in day_labels.items():
            if asset not in members:
                continue
            series = values.get(asset)
            if series is None or series[index] is None:
                continue
            value = series[index] * sign
            if not math.isfinite(value) or not math.isfinite(label):
                continue
            paired.append((value, label))
        if len(paired) < max(5, quantiles):
            continue
        factors = [item[0] for item in paired]
        targets = [item[1] for item in paired]
        ic = spearman(factors, targets)
        if ic is not None:
            daily_ic.append((day, ic))
        if len(paired) >= quantiles:
            means = quantile_means(factors, targets, quantiles)
            if len(means) == quantiles:
                quantile_rows.append(means)
                spreads.append(means[-1] - means[0])
        universe = panel.membership.get(day)
        if universe:
            coverage.append(len(paired) / len(universe))
    ics = [value for _, value in daily_ic]
    mean_ic = sum(ics) / len(ics) if ics else None
    if len(ics) > 1:
        spread_std = math.sqrt(sum((value - mean_ic) ** 2 for value in ics) / (len(ics) - 1))
        ic_ir = mean_ic / spread_std if spread_std > 0 else None
    else:
        ic_ir = None
    yearly = {}
    for day, value in daily_ic:
        yearly.setdefault(day.year, []).append(value)
    yearly_ic = {year: sum(values) / len(values) for year, values in sorted(yearly.items())}
    means: list[float] = []
    if quantile_rows:
        means = [
            sum(row[index] for row in quantile_rows) / len(quantile_rows)
            for index in range(quantiles)
        ]
    monotonicity = spearman([float(i) for i in range(len(means))], means) if means else None
    raw_spread = sum(spreads) / len(spreads) if spreads else None
    net_spread = raw_spread - 2 * (cost_bps or 0) / 10000 if raw_spread is not None else None
    return {
        "expression": expression,
        "direction": direction,
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "lag": lag,
        "holding": holding,
        "n_signal_dates": len(daily_ic),
        "n_assets": len(panel.fields["close"]),
        "mean_coverage": sum(coverage) / len(coverage) if coverage else None,
        "metrics": {
            "rank_ic": mean_ic,
            "ic_ir": ic_ir,
            "quantile_spread": raw_spread,
            "net_quantile_spread": net_spread,
            "monotonicity": monotonicity,
        },
        "cost_bps": cost_bps,
        "yearly_rank_ic": {str(year): value for year, value in yearly_ic.items()},
        "quantile_mean_returns": means,
        "notes": (
            "Sandbox reference evaluation only. Non-overlapping quantile labels, simplified "
            "round-trip cost charged once per rebalance; not member B's engine, not a tradable "
            "portfolio, and not a holdout test."
        ),
    }
