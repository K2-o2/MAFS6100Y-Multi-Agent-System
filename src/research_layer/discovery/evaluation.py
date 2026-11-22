"""C6 ledger reuse and C7 common-sample, direction-frozen benchmark comparisons."""

import ast
import gc
import hashlib
import json
import math
import statistics
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import numpy as np

from execution_layer.backtest import run_backtest
from execution_layer.data import CsvDataService
from execution_layer.dsl import CompiledFormula
from execution_layer.metric_validation import metric_tests
from execution_layer.protocol import C6Protocol, digest
from research_layer.contracts import DateRange, ExperimentPlan, FactorProposal, TimeSplits

from .catalogue import cards, suite_id
from .engine import OPERATOR_VERSION, compile_expression, evaluate, pearson_rows, ranks, rolling_sum


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, indent=2, allow_nan=False) + "\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(data, encoding="utf-8")
    temporary.replace(path)


def number(value):
    return float(value) if np.isfinite(value) else None


def percentile(score, baseline):
    if score is None or not baseline or any(v is None for v in baseline):
        return None
    return (
        100
        * (sum(score > v for v in baseline) + 0.5 * sum(score == v for v in baseline))
        / len(baseline)
    )


def quality(metrics, position, policy):
    flags = {
        "percentile": position is not None and position >= policy.min_percentile,
    }
    if policy.min_rank_ic is not None:
        flags["rank_ic"] = (
            metrics.get("rank_ic") is not None and metrics["rank_ic"] >= policy.min_rank_ic
        )
    if policy.require_positive_net_return:
        flags["net_return"] = metrics.get("net_return") is not None and metrics["net_return"] > 0
    return {"passed": all(flags.values()), "checks": flags}


class Evaluator:
    def __init__(self, data_root, output, policy, *, final_test=False):
        self.output, self.policy = Path(output), policy
        self.output.mkdir(parents=True, exist_ok=True)
        self.service = CsvDataService(Path(data_root), self.output / "snapshots")
        cutoff = policy.test.end if final_test else policy.validation.end
        self.manifest = self.service.freeze(research_as_of=cutoff, source_kind="market")
        self.evidence = self.service.evidence(self.manifest.snapshot_id, cutoff).model_dump(
            mode="json"
        )
        # Fail closed if the processed dataset has not been prepared through the requested cutoff.
        processing = self.service.processing_policy(self.manifest.snapshot_id)
        write_json(self.output / "source-manifest.json", self.manifest.model_dump(mode="json"))
        if processing is not None:
            write_json(self.output / "source-processing.json", processing.model_dump(mode="json"))
        self.panel = self.service.load_panel(
            self.manifest.snapshot_id,
            policy.train.start,
            cutoff,
            warmup=policy.warmup_sessions,
            classification_fields=(),
        )
        self.dates, self.assets = self.panel.dates, self.panel.assets
        self.fields = {
            f: np.array([self.panel.fields[f][a] for a in self.assets], dtype=float).T
            for f in self.panel.fields
        }
        member = np.array(
            [[a in self.panel.membership[d] for a in self.assets] for d in self.dates]
        )
        self.membership = member
        available = np.logical_and.reduce([np.isfinite(v) for v in self.fields.values()])
        self.common = member & (
            rolling_sum(available.astype(float), policy.warmup_sessions) == policy.warmup_sessions
        )
        self.final_test = final_test
        prefix = np.array([d <= policy.validation.end for d in self.dates])
        columns = member[prefix].any(axis=0)
        hasher = hashlib.sha256()
        hasher.update(
            json.dumps([a for a, c in zip(self.assets, columns, strict=True) if c]).encode()
        )
        hasher.update(json.dumps([d.isoformat() for d in np.array(self.dates)[prefix]]).encode())
        hasher.update(member[prefix][:, columns].tobytes())
        for name in sorted(self.fields):
            hasher.update(name.encode())
            hasher.update(self.fields[name][prefix][:, columns].tobytes())
        self.development_fingerprint = hasher.hexdigest()
        # Formula inputs live in arrays; the unchanged portfolio ledger only needs these prices.
        self.panel = replace(
            self.panel, fields={name: self.panel.fields[name] for name in ("open", "close")}
        )

    def mask(self, phase):
        period = getattr(self.policy, phase)
        return np.array(
            [
                period.start <= d <= period.end and i >= self.policy.warmup_sessions
                for i, d in enumerate(self.dates)
            ]
        )

    def signal(self, expression):
        formula = compile_expression(expression)
        if formula.lookback > self.policy.warmup_sessions:
            raise ValueError("formula history exceeds the frozen common warmup")
        values = evaluate(formula, self.fields, self.membership)
        return np.where(self.common, values, np.nan)

    def diagnostics(self, values, phase):
        mask = self.mask(phase)
        last = np.flatnonzero(mask)[-1]
        scores, labels = [], []
        days, coverage = [], []
        for i in np.flatnonzero(mask):
            entry, exit_ = (
                i + self.policy.signal_lag,
                i + self.policy.signal_lag + self.policy.horizon,
            )
            if exit_ > last:
                continue
            if not self.common[i].any():
                continue
            y = self.fields["open"][exit_] / self.fields["open"][entry] - 1
            paired = self.common[i] & np.isfinite(values[i]) & np.isfinite(y)
            coverage.append(paired.sum() / self.common[i].sum())
            scores.append(np.where(paired, values[i], np.nan))
            labels.append(np.where(paired, y, np.nan))
            days.append(self.dates[i].isoformat())
        if not scores:
            raise ValueError("no common evaluation observations")
        x, y = np.array(scores), np.array(labels)
        rank_ic, ic = pearson_rows(ranks(x), ranks(y)), pearson_rows(x, y)

        def summary(v):
            v = v[np.isfinite(v)]
            mean = float(np.mean(v)) if len(v) else None
            sd = float(np.std(v, ddof=1)) if len(v) > 1 else 0
            return mean, mean / sd if mean is not None and sd > 0 else None

        rank_mean, rank_ir = summary(rank_ic)
        ic_mean, ic_ir = summary(ic)
        annual = {}
        for year in sorted({d[:4] for d in days}):
            a = rank_ic[np.array([d.startswith(year) for d in days])]
            annual[year] = number(np.nanmean(a)) if np.isfinite(a).any() else None
        comparable = (
            min(coverage) >= self.policy.min_daily_coverage
            and np.isfinite(rank_ic).mean() >= self.policy.min_similarity_overlap
        )
        return {
            "rank_ic": rank_mean,
            "rank_ic_ir": rank_ir,
            "ic": ic_mean,
            "ic_ir": ic_ir,
            "coverage": float(min(coverage)),
            "comparable": bool(comparable),
            "ic_observations": int(np.isfinite(rank_ic).sum()),
            "annual_rank_ic": annual,
        }

    def assess(
        self, expression, *, direction=None, phases=("train", "validation"), identity="candidate"
    ):
        values = self.signal(expression)
        raw = self.diagnostics(values, "train")
        if direction is None:
            if raw["rank_ic"] is None:
                raise ValueError(
                    "cannot calibrate direction from constant/unavailable training signal"
                )
            direction = 1 if raw["rank_ic"] >= 0 else -1
        if direction not in (-1, 1):
            raise ValueError("invalid frozen direction")
        oriented = values * direction
        results = {}
        for phase in phases:
            if phase == "test" and not self.final_test:
                raise ValueError("final test is locked")
            period = getattr(self.policy, phase)
            # The legacy ledger is unchanged. The release gate controls this explicit test adapter.
            splits = TimeSplits(
                train=self.policy.train,
                validation=period if phase != "train" else self.policy.validation,
                holdout=DateRange(
                    start=max(self.policy.validation.end, period.end) + timedelta(days=31),
                    end=max(self.policy.validation.end, period.end) + timedelta(days=32),
                ),
            )
            plan = ExperimentPlan(
                research_id="discovery",
                plan_id="plan-" + digest([expression, phase, direction])[:32],
                hypothesis_id="candidate",
                revision=1,
                snapshot_id=self.manifest.snapshot_id,
                universe="Point-in-time membership with frozen causal common-input history",
                factor=FactorProposal(
                    conceptual_expression=expression,
                    required_fields=tuple(sorted(compile_expression(expression).required_fields)),
                    lookback_days=self.policy.warmup_sessions,
                    direction="positive" if direction == 1 else "negative",
                ),
                splits=splits,
                holding_period_days=5,
                signal_lag_days=1,
                rebalance_every_days=5,
                purge_calendar_days=10,
                costs_bps=(1.0,),
                metrics=("rank_ic", "ic_ir", "sharpe", "max_drawdown", "turnover"),
                tests=metric_tests(),
                rejection_criteria=("Discovery policy gates apply.",),
                point_in_time_membership=True,
                holdout_policy="locked_until_spec_and_parameters_frozen",
            )
            panel = replace(self.panel, requested_start=period.start, requested_end=period.end)
            formula = CompiledFormula(
                expression,
                ast.parse("close", mode="eval"),
                frozenset(),
                self.policy.warmup_sessions,
            )
            factors = {
                a: [float(v) if np.isfinite(v) else None for v in values[:, j]]
                for j, a in enumerate(self.assets)
            }
            report = run_backtest(
                plan,
                C6Protocol(),
                panel,
                formula,
                factors,
                split="train" if phase == "train" else "validation",
                cost_bps=1.0,
            )
            diagnostic = self.diagnostics(oriented, phase)
            expected = report.metrics["rank_ic"]
            if expected is None or diagnostic["rank_ic"] is None:
                if expected != diagnostic["rank_ic"]:
                    raise ValueError("C6/C7 RankIC availability mismatch")
            elif not math.isclose(expected, diagnostic["rank_ic"], rel_tol=1e-9, abs_tol=1e-12):
                raise ValueError("C6/C7 RankIC mismatch")
            metrics = {**report.metrics, **diagnostic}
            annual = {}
            for year in sorted({row["date"][:4] for row in report.daily}):
                rows = [row for row in report.daily if row["date"].startswith(year)]
                nav = peak = 1.0
                drawdown = 0.0
                returns = [r["return"] for r in rows]
                for value in returns:
                    nav *= 1 + value
                    peak = max(peak, nav)
                    drawdown = max(drawdown, 1 - nav / peak)
                std = statistics.stdev(returns) if len(returns) > 1 else 0
                annual[year] = {
                    "rank_ic": diagnostic["annual_rank_ic"].get(year),
                    "net_return": nav - 1,
                    "max_drawdown": drawdown,
                    "sharpe": statistics.mean(returns) / std * math.sqrt(252) if std else None,
                    "turnover": statistics.mean(r["turnover"] for r in rows),
                }
            metrics["annual"] = annual
            prefix = self.output / "ledgers" / identity / phase
            write_json(prefix / "daily.json", report.daily)
            write_json(prefix / "trades.json", report.trades)
            write_json(prefix / "ic.json", report.ic)
            results[phase] = metrics
        return {
            "expression": expression,
            "direction": direction,
            "original_train_rank_ic": raw["rank_ic"],
            "metrics": results,
            "snapshot_id": self.manifest.snapshot_id,
        }, values


def similarity(left, right, mask, policy, left_rank=None, right_rank=None):
    x, y = left[mask], right[mask]
    finite = np.isfinite(x) & np.isfinite(y)
    union = np.isfinite(x) | np.isfinite(y)
    days = union.sum(axis=1) > 0
    coverage = np.divide(finite.sum(axis=1), union.sum(axis=1), out=np.zeros(len(x)), where=days)
    # Rank only the pair's common stocks, never compare ranks computed on different universes.
    if left_rank is None or right_rank is None:
        rx, ry = ranks(np.where(finite, x, np.nan)), ranks(np.where(finite, y, np.nan))
    else:
        rx, ry = np.array(left_rank), np.array(right_rank)
        different = (np.isfinite(x) != np.isfinite(y)).any(axis=1)
        rx[different] = ranks(np.where(finite[different], x[different], np.nan))
        ry[different] = ranks(np.where(finite[different], y[different], np.nan))
    rho = pearson_rows(rx, ry)
    valid = days & np.isfinite(rho) & (coverage >= policy.min_similarity_overlap)
    enough = (
        valid.sum() >= policy.min_similarity_days
        and valid.sum() >= days.sum() * policy.min_similarity_overlap
    )
    return {
        "comparable": bool(enough),
        "value": float(np.mean(np.abs(rho[valid]))) if enough else None,
        "days": int(valid.sum()),
        "min_overlap": float(coverage[valid].min()) if valid.any() else 0,
    }


def prepare_benchmark(data_root, output, policy):
    output = Path(output)
    if (output / "benchmark.json").exists():
        raise ValueError("benchmark already frozen; use a new output directory")
    evaluator = Evaluator(data_root, output, policy)
    write_json(output / "policy.json", policy.model_dump(mode="json"))
    write_json(output / "catalogue.json", cards())
    rows = []
    for card in cards():
        row = {
            "factor_id": card["factor_id"],
            "expression": card["expression"],
            "status": card["status"],
            "exclusion_reasons": card["exclusion_reasons"],
        }
        if card["status"] == "implemented":
            print("Benchmark", card["factor_id"], flush=True)
            try:
                result, values = evaluator.assess(card["expression"], identity=card["factor_id"])
                row.update(result)
                row["status"] = (
                    "included"
                    if all(m["comparable"] for m in result["metrics"].values())
                    else "coverage_excluded"
                )
                np.save(output / (card["factor_id"] + ".npy"), values, allow_pickle=False)
            except (ValueError, ArithmeticError) as exc:
                row.update(status="execution_failed", error=str(exc)[:500])
        rows.append(row)
        write_json(output / "progress.json", rows)
    included = [r for r in rows if r["status"] == "included"]
    if len(included) < 3:
        raise ValueError("fewer than three comparable baselines; inspect progress.json")
    fingerprint = {
        "suite_id": suite_id(),
        "snapshot_id": evaluator.manifest.snapshot_id,
        "policy_id": policy.policy_id,
        "operator_version": OPERATOR_VERSION,
        "evaluation_version": "discovery-evaluation-v2",
        "included": [r["factor_id"] for r in included],
    }
    benchmark = {
        **fingerprint,
        "benchmark_id": "benchmark-" + digest(fingerprint),
        "rows": rows,
        "status": "awaiting_similarity_threshold",
        "K": len(included),
        "development_fingerprint": evaluator.development_fingerprint,
    }
    benchmark["integrity_sha256"] = digest(benchmark)
    write_json(output / "benchmark.json", benchmark)
    # Calibration uses training signals only. Validation returns never choose the threshold.
    pairs = []
    train_mask = evaluator.mask("train")
    del evaluator
    gc.collect()
    for row in included:
        values = np.load(output / (row["factor_id"] + ".npy"), mmap_mode="r", allow_pickle=False)
        np.save(
            output / (row["factor_id"] + "-rank.npy"), ranks(values[train_mask]), allow_pickle=False
        )
    for i, a in enumerate(included):
        x = np.load(output / (a["factor_id"] + ".npy"), mmap_mode="r", allow_pickle=False)
        xr = np.load(output / (a["factor_id"] + "-rank.npy"), mmap_mode="r", allow_pickle=False)
        for b in included[:i]:
            y = np.load(output / (b["factor_id"] + ".npy"), mmap_mode="r", allow_pickle=False)
            yr = np.load(output / (b["factor_id"] + "-rank.npy"), mmap_mode="r", allow_pickle=False)
            pairs.append(
                {
                    "left": a["factor_id"],
                    "right": b["factor_id"],
                    **similarity(x, y, train_mask, policy, xr, yr),
                }
            )
        print("Similarity", i + 1, "/", len(included), flush=True)
        write_json(output / "calibration-progress.json", pairs)
    values = [p["value"] for p in pairs if p["value"] is not None]
    write_json(
        output / "calibration.json",
        {
            "window": "train",
            "pairs": pairs,
            "quantiles": {
                str(q): float(np.quantile(values, q)) for q in (0.25, 0.5, 0.75, 0.9, 0.95, 0.99)
            },
            "threshold": None,
            "requires_explicit_threshold_freeze": True,
        },
    )
    # Every source signal is hashed before any model can use the suite.
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in output.glob("*.npy")}
    write_json(output / "signal-hashes.json", hashes)
    return benchmark
