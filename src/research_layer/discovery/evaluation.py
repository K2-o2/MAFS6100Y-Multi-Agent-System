"""C6 ledger reuse and C7 common-sample, direction-frozen benchmark comparisons."""

import ast
import copy
import gc
import hashlib
import json
import math
import os
import shutil
import statistics
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import numpy as np

from execution_layer.backtest import BacktestError, run_backtest
from execution_layer.data import CLASSIFICATIONS, CsvDataService
from execution_layer.dsl import CompiledFormula
from execution_layer.metric_validation import metric_tests
from execution_layer.protocol import C6Protocol, digest
from research_layer.contracts import DateRange, TimeSplits

from .calibration import calibrate_training
from .catalogue import OBSERVED, cards, suite_id
from .contracts import DiscoveryFactorProposal, DiscoveryPlan
from .engine import OPERATOR_VERSION, compile_expression, evaluate, pearson_rows, ranks, rolling_sum
from .policy import OHLC4, OHLC4_FLAT_ZERO, OHLC4_PROFILES


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, indent=2, allow_nan=False) + "\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(data, encoding="utf-8")
    temporary.replace(path)


def file_sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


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
    def __init__(self, data_root, output, policy, *, final_test=False, classifications=()):
        self.output, self.policy = Path(output), policy
        self.output.mkdir(parents=True, exist_ok=True)
        self.service = CsvDataService(Path(data_root), self.output / "snapshots")
        cutoff = policy.test.end if final_test else policy.validation.end
        self.manifest = self.service.freeze(research_as_of=cutoff, source_kind="market")
        self.evidence = self.service.evidence(self.manifest.snapshot_id, cutoff).model_dump(
            mode="json"
        )
        available_groups = CLASSIFICATIONS & set(self.evidence["available_fields"])
        if classifications is None:
            classifications = tuple(sorted(available_groups))
        if not set(classifications) <= available_groups:
            raise ValueError("frozen benchmark classifications unavailable in the supplied dataset")
        self.classification_fields = tuple(classifications)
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
            classification_fields=self.classification_fields,
        )
        self.dates, self.assets = self.panel.dates, self.panel.assets
        self.fields = {
            f: np.array([self.panel.fields[f][a] for a in self.assets], dtype=float).T
            for f in self.panel.fields
        }
        member = np.array(
            [[a in self.panel.membership[d] for a in self.assets] for d in self.dates]
        )
        if policy.market_cap_min_rank is not None:
            cap = np.where(member, self.fields["market_cap"], np.nan)
            member &= ranks(cap) >= policy.market_cap_min_rank
        self.membership = member
        self.final_test = final_test
        available = np.logical_and.reduce([np.isfinite(v) for v in self.fields.values()])
        self.common = member & (
            rolling_sum(available.astype(float), policy.warmup_sessions) == policy.warmup_sessions
        )
        for name, series in self.panel.classifications.items():
            # Dated GICS strings are categorical. Codes stay stable when later dates are added.
            labels = set().union(*(set(v) for v in series.values())) - {None}
            codes = {
                label: int(hashlib.sha256(label.encode()).hexdigest()[:13], 16) for label in labels
            }
            if len(set(codes.values())) != len(codes):
                raise ValueError("classification encoding collision")
            self.fields[name] = np.array(
                [[codes.get(code, np.nan) for code in series[a]] for a in self.assets],
                dtype=float,
            ).T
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
            self.panel,
            fields={name: self.panel.fields[name] for name in ("open", "close")},
            classifications={},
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
        missing = formula.required_fields - self.fields.keys()
        if missing:
            raise ValueError("formula fields unavailable: " + ", ".join(sorted(missing)))
        values = evaluate(formula, self.fields, self.membership, eligibility=self.common)
        return np.where(self.common, values, np.nan)

    def forward_returns(self, indices, horizon):
        entry = indices + self.policy.signal_lag
        opens = self.fields["open"]
        return opens[entry + horizon] / opens[entry] - 1

    def labeled_sessions(self, phase, *, horizon=None):
        horizon = self.policy.horizon if horizon is None else horizon
        indices = np.flatnonzero(self.mask(phase))
        if not len(indices):
            raise ValueError("no common evaluation observations")
        last = indices[-1]
        for i in indices:
            if i + self.policy.signal_lag + horizon > last:
                continue
            if not self.common[i].any():
                continue
            yield i, self.forward_returns(i, horizon)

    def diagnostics(self, values, phase):
        scores, labels = [], []
        days, coverage = [], []
        for i, y in self.labeled_sessions(phase):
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
        comparable = rank_mean is not None and (
            not self.policy.require_rank_ic_coverage
            or (
                min(coverage) >= self.policy.min_daily_coverage
                and np.isfinite(rank_ic).mean() >= self.policy.min_similarity_overlap
            )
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

    def paired_rank_ic(self, primary, control, *, direction, phase):
        """Rerank both signals and labels on the same stock intersection each day."""
        if phase not in {"train", "validation"} or direction not in {-1, 1}:
            raise ValueError("paired discovery evidence requires a development phase and direction")
        years, coverage, left, right, labels = [], [], [], [], []
        for i, y in self.labeled_sessions(phase):
            common = (
                self.common[i] & np.isfinite(y) & np.isfinite(primary[i]) & np.isfinite(control[i])
            )
            years.append(self.dates[i].year)
            coverage.append(common.sum() / self.common[i].sum())
            left.append(np.where(common, primary[i], np.nan))
            right.append(np.where(common, control[i], np.nan))
            labels.append(np.where(common, y, np.nan))
        if not years:
            return {"observations": 0, "eligible_dates": 0, "min_coverage": None, "annual": {}}

        target = ranks(np.array(labels))
        a = direction * pearson_rows(ranks(np.array(left)), target)
        b = direction * pearson_rows(ranks(np.array(right)), target)
        valid = np.isfinite(a) & np.isfinite(b)
        years = np.array(years)

        def measure(mask):
            paired = valid & mask
            count = int(paired.sum())
            return {
                "observations": count,
                "eligible_dates": int(mask.sum()),
                "min_coverage": float(np.min(np.array(coverage)[mask])),
                "primary_rank_ic": float(a[paired].mean()) if count else None,
                "control_rank_ic": float(b[paired].mean()) if count else None,
                "delta_rank_ic": float((a[paired] - b[paired]).mean()) if count else None,
            }

        return {
            **measure(np.ones(len(valid), dtype=bool)),
            "annual": {str(year): measure(years == year) for year in np.unique(years)},
        }

    def assess(
        self,
        expression,
        *,
        direction=None,
        phases=("train", "validation"),
        identity="candidate",
        allow_rank_only=False,
        values=None,
    ):
        if "test" in phases and not self.final_test:
            raise ValueError("final test is locked")
        if values is None:
            values = self.signal(expression)
        raw = self.diagnostics(values, "train")
        if direction is None:
            if raw["rank_ic"] is None:
                if allow_rank_only:
                    metrics = {
                        phase: {
                            **self.diagnostics(values, phase),
                            "rank_ic": None,
                            "rank_ic_ir": None,
                            "comparable": False,
                        }
                        for phase in phases
                    }
                    return {
                        "expression": expression,
                        "direction": None,
                        "original_train_rank_ic": None,
                        "metrics": metrics,
                        "snapshot_id": self.manifest.snapshot_id,
                        "error": "No finite training RankIC to determine direction.",
                    }, values
                raise ValueError(
                    "cannot calibrate direction from constant/unavailable training signal"
                )
            direction = 1 if raw["rank_ic"] >= 0 else -1
        if direction not in (-1, 1):
            raise ValueError("invalid frozen direction")
        oriented = values * direction
        formula_fields = tuple(sorted(compile_expression(expression).required_fields))
        factors = dict(
            zip(self.assets, np.where(np.isfinite(values), values, None).T.tolist(), strict=True)
        )
        results = {}
        for phase in phases:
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
            plan = DiscoveryPlan(
                research_id="discovery",
                plan_id="plan-" + digest([expression, phase, direction, self.policy.horizon])[:32],
                hypothesis_id="candidate",
                revision=1,
                snapshot_id=self.manifest.snapshot_id,
                universe=(
                    f"Point-in-time S&P 500, market-cap rank ≥ {self.policy.market_cap_min_rank:g}"
                    if self.policy.market_cap_min_rank is not None
                    else "Point-in-time membership with frozen causal common-input history"
                ),
                factor=DiscoveryFactorProposal(
                    conceptual_expression=expression,
                    required_fields=formula_fields,
                    lookback_days=self.policy.warmup_sessions,
                    direction="positive" if direction == 1 else "negative",
                ),
                splits=splits,
                holding_period_days=self.policy.horizon,
                signal_lag_days=self.policy.signal_lag,
                rebalance_every_days=self.policy.horizon,
                purge_calendar_days=max(10, self.policy.horizon),
                costs_bps=(self.policy.cost_bps,),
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
            diagnostic = self.diagnostics(oriented, phase)
            try:
                report = run_backtest(
                    plan,
                    C6Protocol(),
                    panel,
                    formula,
                    factors,
                    split="train" if phase == "train" else "validation",
                    cost_bps=self.policy.cost_bps,
                )
            except BacktestError as exc:
                if not allow_rank_only or exc.code != "INSUFFICIENT_DATA":
                    raise
                results[phase] = {**diagnostic, "portfolio_error": str(exc)}
                continue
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


def observe_training_duplicates(values, references, train_mask, policy):
    """Sample evenly across training and exactly verify any proposed early rejection."""
    dates = np.flatnonzero(train_mask)
    size = min(64, len(dates))
    if size < 3 or not references:
        return {"status": "needs_full_check", "sampled_dates": size}
    sample = np.zeros_like(train_mask)
    sample[dates[np.linspace(0, len(dates) - 1, size, dtype=int)]] = True
    full_sample = size == len(dates)
    screening_policy = policy.model_copy(
        update={
            "min_similarity_days": max(
                3, math.ceil(policy.min_similarity_days * size / len(dates))
            )
        }
    )
    best = None
    uncertain = False
    for name, reference in references.items():
        relation = similarity(values, reference, sample, screening_policy)
        if not relation["comparable"]:
            uncertain = True
            continue
        score = relation["value"]
        if not full_sample and abs(score - policy.similarity_limit) <= 0.05:
            uncertain = True
        # Confirm clear sampled exceedances. Borderline cases go to normal C7.
        if score >= policy.similarity_limit + (0 if full_sample else 0.05):
            if best is None or score > best[1]["value"]:
                best = (name, relation)
    result = {"sampled_dates": size, "references": len(references)}
    if best is not None:
        name, sampled = best
        exact = sampled if full_sample else similarity(values, references[name], train_mask, policy)
        if exact["comparable"] and exact["value"] >= policy.similarity_limit:
            return {**result, "status": "would_block", "reference_id": name, "exact": exact}
        uncertain = True
    return {**result, "status": "needs_full_check" if uncertain else "no_duplicate_detected"}


def compare_validation_portfolios(evaluator, primary, control, *, direction, identity):
    """Compare books on shared signal availability and direction using the C6 ledger."""
    positions = np.isfinite(primary[1]) & np.isfinite(control[1])

    def portfolio(leg, assessment):
        result, values = assessment
        metrics = result["metrics"]["validation"]
        if result["direction"] == direction and np.array_equal(positions, np.isfinite(values)):
            return metrics
        try:
            report, _ = evaluator.assess(
                result["expression"],
                direction=direction,
                phases=("validation",),
                identity=f"{identity}-matched-{leg}",
                values=np.where(positions, values, np.nan),
            )
            return report["metrics"]["validation"]
        except (ValueError, ArithmeticError) as exc:
            return {"portfolio_error": str(exc)}

    a, b = portfolio("primary", primary), portfolio("control", control)

    def differences(left, right):
        out = {}
        for metric in ("net_return", "turnover"):
            x, y = left.get(metric), right.get(metric)
            out[f"primary_{metric}"] = x
            out[f"control_{metric}"] = y
            out[f"delta_{metric}"] = x - y if x is not None and y is not None else None
        return out

    left_years, right_years = a.get("annual", {}), b.get("annual", {})
    return {
        **differences(a, b),
        "annual": {
            year: differences(left_years[year], right_years[year])
            for year in sorted(left_years.keys() & right_years.keys())
        },
        "errors": {
            leg: result["portfolio_error"]
            for leg, result in (("primary", a), ("control", b))
            if result.get("portfolio_error")
        },
    }


def prepare_benchmark(
    data_root, output, policy, *, profile=OBSERVED, references=None, reuse_measurements=None
):
    output = Path(output)
    if output.exists():
        raise ValueError("use a new output directory for each benchmark attempt")
    saved = {}
    retained_pairs = None
    if reuse_measurements is not None:
        from .study import load_benchmark

        reuse_measurements = Path(reuse_measurements)
        archive, archived_policy = load_benchmark(reuse_measurements)
        expected = archived_policy.model_copy(
            update={"require_rank_ic_coverage": False, "similarity_limit": None}
        )
        extending = archive.get("data_profile") == OHLC4 and profile == OHLC4_FLAT_ZERO
        if (
            policy.require_rank_ic_coverage
            or references is not None
            or policy != expected
            or (archive.get("data_profile") != profile and not extending)
            or archive["operator_version"] != OPERATOR_VERSION
        ):
            raise ValueError("reuse requires the same evaluation with RankIC coverage disabled")
        saved = {r["factor_id"]: r for r in archive["rows"] if r.get("metrics")}
        if extending:
            saved.pop("alpha096", None)
            retained_ids = {key for key, row in saved.items() if row["status"] == "included"}
            calibration = json.loads((reuse_measurements / "calibration.json").read_bytes())
            retained_pairs = {
                (pair["left"], pair["right"]): pair
                for pair in calibration["pairs"]
                if {pair["left"], pair["right"]} <= retained_ids
            }
    evaluator = Evaluator(data_root, output, policy, classifications=None)
    write_json(output / "policy.json", policy.model_dump(mode="json"))
    catalogue = (
        cards(profile, evaluator.classification_fields) if references is None else references
    )
    if reuse_measurements is not None and (
        archive["snapshot_id"] != evaluator.manifest.snapshot_id
        or archive["development_fingerprint"] != evaluator.development_fingerprint
        or archive["suite_id"]
        != suite_id(cards(archive["data_profile"], evaluator.classification_fields))
        or any(
            saved[c["factor_id"]]["expression"] != c["expression"]
            for c in catalogue
            if c["factor_id"] in saved
        )
    ):
        raise ValueError("saved measurements require the same snapshot and formulas")
    write_json(output / "catalogue.json", catalogue)
    coverage = {}
    for phase in ("train", "validation"):
        membership = evaluator.membership[evaluator.mask(phase)]
        population = membership.sum(axis=1)
        active = population > 0
        coverage[phase] = {
            name: {
                "member_days_defined": int(defined.sum()),
                "member_days_total": int(population.sum()),
                "min_daily_coverage": float((defined[active] / population[active]).min())
                if active.any()
                else None,
            }
            for name in evaluator.classification_fields
            for defined in (
                (membership & np.isfinite(evaluator.fields[name][evaluator.mask(phase)])).sum(
                    axis=1
                ),
            )
        }
    write_json(output / "classification-coverage.json", coverage)
    rows = []
    for card in catalogue:
        row = {
            "factor_id": card["factor_id"],
            "expression": card["expression"],
            "status": card["status"],
            "exclusion_reasons": card["exclusion_reasons"],
            "input_basis": card["input_basis"],
        }
        if card["status"] == "implemented":
            print("Benchmark", card["factor_id"], flush=True)
            try:
                signal_path = output / (card["factor_id"] + ".npy")
                if card["factor_id"] in saved:
                    result = copy.deepcopy(saved[card["factor_id"]])
                    for metrics in result["metrics"].values():
                        metrics["comparable"] = metrics["rank_ic"] is not None
                    existing = reuse_measurements / signal_path.name
                    try:
                        os.link(existing, signal_path)
                    except OSError:
                        shutil.copyfile(existing, signal_path)
                else:
                    result, values = evaluator.assess(
                        card["expression"],
                        identity=card["factor_id"],
                        allow_rank_only=not policy.require_rank_ic_coverage,
                    )
                    np.save(signal_path, values, allow_pickle=False)
                row.update(result)
                row["status"] = (
                    "included"
                    if all(m["comparable"] for m in result["metrics"].values())
                    else "rank_ic_unavailable"
                    if not policy.require_rank_ic_coverage
                    else "coverage_excluded"
                )
            except (ValueError, ArithmeticError) as exc:
                row.update(status="execution_failed", error=str(exc)[:500])
        rows.append(row)
        write_json(output / "progress.json", rows)
    benchmark = _benchmark_results(evaluator, policy, profile, catalogue, rows, references)
    train_mask = evaluator.mask("train")
    del evaluator
    gc.collect()
    return _freeze_signals(output, benchmark, train_mask, policy, retained_pairs)


def _benchmark_results(evaluator, policy, profile, catalogue, rows, references):
    included = [r for r in rows if r["status"] == "included"]
    if len(included) < 3:
        raise ValueError("fewer than three comparable baselines; inspect progress.json")
    fingerprint = {
        "suite_id": suite_id(catalogue) if references is None else "controls-" + digest(catalogue),
        "data_profile": profile,
        "classification_fields": list(evaluator.classification_fields),
        "snapshot_id": evaluator.manifest.snapshot_id,
        "policy_id": policy.policy_id,
        "operator_version": OPERATOR_VERSION,
        "evaluation_version": "discovery-evaluation-v2",
        **({"reference_set": "target-controls-v1"} if references is not None else {}),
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
    return benchmark


def _legacy_calibration(output, included, train_mask, policy):
    pairs = []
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
    return pairs


def _freeze_signals(output, benchmark, train_mask, policy, retained_pairs=None):
    included = [r for r in benchmark["rows"] if r["status"] == "included"]
    if benchmark["data_profile"] in OHLC4_PROFILES:
        signals = {
            row["factor_id"]: np.load(
                output / (row["factor_id"] + ".npy"), mmap_mode="r", allow_pickle=False
            )
            for row in included
        }
        if retained_pairs:
            pairs = []
            names = list(signals)
            for index, left in enumerate(names):
                for right in names[:index]:
                    pair = retained_pairs.get((left, right))
                    if pair is None:
                        pair = {
                            "left": left,
                            "right": right,
                            **similarity(signals[left], signals[right], train_mask, policy),
                        }
                    pairs.append(pair)
        else:
            pairs = calibrate_training(signals, train_mask, policy)
    else:
        pairs = _legacy_calibration(output, included, train_mask, policy)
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
    hashes = {p.name: file_sha256(p) for p in sorted(output.glob("*.npy"))}
    write_json(output / "signal-hashes.json", hashes)
    write_json(output / "benchmark.json", benchmark)
    return benchmark
