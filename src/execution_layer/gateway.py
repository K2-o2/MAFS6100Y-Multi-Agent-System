"""Registered C6 execution and C8 archival; C7 remains explicitly inconclusive."""

from __future__ import annotations

import asyncio
import csv
import io
from itertools import groupby

from pydantic import TypeAdapter

from research_layer.contracts import (
    ExecutionBundle,
    Identifier,
    KnowledgeRecord,
    ValidationCheck,
    ValidationReport,
)
from research_layer.orchestrator import plan_digest

from .backtest import BacktestError, C6Evaluator, result_from_report
from .contracts import EvidenceDecision, ExecutionFailure, ExecutionSuccess, ScenarioResult
from .data import CsvDataService, DataError, DataManifest
from .dsl import ExpressionError, compile_formula, evaluate
from .factor_engineer import CoreFactorEngineer, FieldUnavailable
from .protocol import C6Protocol, canonical, digest


def csv_bytes(rows: list[dict]) -> bytes:
    stream = io.StringIO(newline="")
    if rows:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


class LocalExecutionGateway:
    name = "local-c6"

    def __init__(self, store, data_root):
        self.store, self.data_root = store, data_root

    def _artifact(self, reg, name, data, media="application/json"):
        return self.store.add_artifact_data(reg, data, name=name, media_type=media)

    def _rows(self, reg, prefix, kind, rows):
        refs = []
        for year, values in groupby(rows, lambda row: row["date"][:4]):
            refs.append(
                self._artifact(
                    reg, f"{prefix}-{kind}-{year}.csv", csv_bytes(list(values)), "text/csv"
                )
            )
        return refs

    def _report_artifacts(self, reg, prefix, run_id, report, *, complete):
        refs = []
        for kind in ("daily", "trades", "positions", "ic"):
            refs += self._rows(reg, prefix, kind, getattr(report, kind))
        refs.append(
            self._artifact(
                reg,
                prefix + "-summary.json",
                canonical(
                    {
                        "run_id": run_id,
                        "complete": complete,
                        **report.summary(),
                        "files": [r.model_dump(mode="json") for r in refs],
                    }
                ),
            )
        )
        return refs

    def execute_registered(self, registration_id: str, *, split: str, run_id: str):
        TypeAdapter(Identifier).validate_python(run_id)
        registration = self.store.get_registration(registration_id)
        plan, protocol = registration.plan, registration.protocol
        if not isinstance(protocol, C6Protocol):
            raise ValueError(
                "C6 requires a v2 registration; create it with store protocol --version 2"
            )
        prefix = "c6-" + digest({"reg": registration_id, "run": run_id, "split": split})[:24]
        envelope = {
            "proposal_version": "b-c6-v1",
            "protocol_version": protocol.protocol_version,
            "run_id": run_id,
            "research_id": plan.research_id,
            "plan_id": plan.plan_id,
            "plan_sha256": plan_digest(plan),
        }
        scenarios = []
        diagnostic = None
        stage = "data"
        try:
            if split not in {"train", "validation"}:
                outcome = ExecutionFailure(
                    **envelope,
                    stage="data",
                    code="HOLDOUT_LOCKED",
                    detail="C6 does not release holdout",
                    retryable=False,
                )
                self.store.record_outcome(
                    registration_id, outcome, idempotency_key=f"{registration_id}:{run_id}:holdout"
                )
                return outcome
            service = CsvDataService(self.data_root, self.store.root / "snapshots")
            # Imported packages carry their manifest as an ordinary verified C8 artifact.
            if not (service.cache / f"{plan.snapshot_id}.json").exists():
                for record in self.store.records(registration_id):
                    if record.kind == "artifact" and record.logical_key == "source-manifest.json":
                        from .contracts import ArtifactRef

                        raw = self.store.read_ref(ArtifactRef.model_validate(record.payload["ref"]))
                        manifest = DataManifest.model_validate_json(raw)
                        if manifest.snapshot_id != plan.snapshot_id:
                            raise DataError("imported manifest differs from registered snapshot")
                        with (service.cache / f"{manifest.snapshot_id}.json").open("xb") as stream:
                            stream.write(canonical(manifest))
                        break
            manifest = service.manifest(plan.snapshot_id)
            if (
                not plan.splits.validation.end
                <= manifest.research_as_of
                < plan.splits.holdout.start
            ):
                raise DataError("snapshot cutoff must include validation and precede holdout")
            manifest_ref = self._artifact(
                registration_id, "source-manifest.json", canonical(manifest)
            )
            processing = service.processing_policy(plan.snapshot_id)
            processing_ref = (
                self._artifact(registration_id, "source-processing.json", canonical(processing))
                if processing is not None
                else None
            )
            catalog = service.catalog(plan.snapshot_id)
            stage = "compile"
            factor = CoreFactorEngineer(protocol).build_spec(plan, catalog)
            formula = compile_formula(factor.expression)
            stage = "data"
            period = getattr(plan.splits, split)
            panel = service.load_panel(
                plan.snapshot_id,
                period.start,
                period.end,
                warmup=plan.factor.lookback_days,
                classification_fields=tuple(
                    f for f in plan.factor.required_fields if f in {"industry", "sector"}
                ),
            )
            stage = "compile"
            factors = evaluate(formula, panel)
            assets = panel.assets
            factor_rows = (
                {"date": day.isoformat(), "asset": asset, "factor": factors[asset][i]}
                for i, day in enumerate(panel.dates)
                if period.start <= day <= period.end
                for asset in assets
                if factors[asset][i] is not None
            )
            common = [manifest_ref, *self._rows(registration_id, prefix, "factor", factor_rows)]
            if processing_ref is not None:
                common.append(processing_ref)
            common.append(
                self._artifact(
                    registration_id,
                    prefix + "-field-audit.json",
                    canonical(
                        {
                            "kind": "c6-field-audit-v1",
                            "snapshot_id": plan.snapshot_id,
                            "available_fields": catalog.available_fields,
                            "used_fields": plan.factor.required_fields,
                            "limitations": catalog.limitations,
                        }
                    ),
                )
            )
            common.append(
                self._artifact(
                    registration_id,
                    prefix + "-calendar.json",
                    canonical(
                        {
                            "kind": "c6-calendar-v1",
                            "snapshot_id": plan.snapshot_id,
                            "split": split,
                            "period": period.model_dump(mode="json"),
                            "dates": [
                                d.isoformat()
                                for d in panel.dates
                                if period.start <= d <= period.end
                            ],
                            "pre_sample_observations": sum(d < period.start for d in panel.dates),
                            "formula_lookback": formula.lookback,
                            "signal_lag_days": plan.signal_lag_days,
                            "holding_period_days": plan.holding_period_days,
                        }
                    ),
                )
            )
            del factor_rows
            evaluator = C6Evaluator(protocol, panel, formula, factors)
            for cost in plan.costs_bps:
                stage = "backtest"
                cost_prefix = prefix + "-" + digest(float(cost))[:10]
                report = evaluator.evaluate_report(plan, factor, split=split, cost_bps=cost)
                refs = common + self._report_artifacts(
                    registration_id, cost_prefix, run_id, report, complete=True
                )
                result = result_from_report(
                    plan, factor, report, is_mock=manifest.source_kind == "synthetic"
                )
                validation_id = "validation-" + digest(result.model_dump(mode="json"))[:32]
                validation = ValidationReport(
                    validation_id=validation_id,
                    result_id=result.result_id,
                    decision="inconclusive",
                    checks=(
                        ValidationCheck(
                            name="c6_accounting_completed",
                            passed=True,
                            detail="Complete cycles, final exit, independent cost accounting.",
                        ),
                        ValidationCheck(
                            name="formal_c7_pending",
                            passed=False,
                            detail="This C6 outcome still requires separate formal C7 assessment.",
                        ),
                    ),
                    limitations=catalog.limitations + ("No formal C7 verdict.",),
                    is_mock=result.is_mock,
                )
                knowledge = KnowledgeRecord(
                    record_id="knowledge-" + digest(result.model_dump(mode="json"))[:32],
                    research_id=plan.research_id,
                    plan_id=plan.plan_id,
                    result_id=result.result_id,
                    validation_id=validation_id,
                    disposition="inconclusive",
                    artifact_uri=refs[-1].uri,
                )
                scenarios.append(
                    ScenarioResult(
                        cost_bps=cost,
                        bundle=ExecutionBundle(
                            factor=factor,
                            result=result,
                            validation=validation,
                            knowledge=knowledge,
                        ),
                        artifacts=tuple(refs),
                    )
                )
                del report
            outcome = ExecutionSuccess(
                **envelope,
                split=split,
                scenarios=tuple(scenarios),
                evidence_decision=EvidenceDecision(
                    verdict="insufficient",
                    next_action="more_evidence",
                    rationale=(
                        "C6 executed all costs; formal C7 validation is pending. "
                        "Synthetic inputs remain mock."
                    ),
                ),
            )
        except (DataError, ExpressionError, BacktestError, FileNotFoundError) as exc:
            if isinstance(exc, BacktestError):
                code = exc.code
                cost_prefix = prefix + "-" + digest(float(exc.report.cost_bps))[:10]
                diagnostic = self._report_artifacts(
                    registration_id, cost_prefix, run_id, exc.report, complete=False
                )[-1]
            elif isinstance(exc, FieldUnavailable):
                code = "FIELD_UNAVAILABLE"
            elif isinstance(exc, ExpressionError):
                code = "DSL_INVALID"
            else:
                code = "DATA_QUALITY_FAILED"
            detail = (
                str(exc)
                if not isinstance(exc, FileNotFoundError)
                else "dataset root or registered input is missing"
            )
            if diagnostic:
                detail += f"; partial diagnostics: {diagnostic.uri}"
            outcome = ExecutionFailure(
                **envelope, stage=stage, code=code, detail=detail[:12000], retryable=False
            )
        self.store.record_outcome(
            registration_id, outcome, idempotency_key=f"{registration_id}:{run_id}:{split}:outcome"
        )
        return outcome

    async def execute(self, plan, *, split="validation", run_id=None):
        matches = [
            r
            for r in self.store.list_registrations()
            if r.plan_sha256 == plan_digest(plan) and isinstance(r.protocol, C6Protocol)
        ]
        if len(matches) != 1:
            raise ValueError(
                "explicit registration is required when C6 registrations are ambiguous"
            )
        if run_id is None:
            run_id = (
                "exec-" + digest({"registration": matches[0].registration_id, "split": split})[:24]
            )
        return await asyncio.to_thread(
            self.execute_registered, matches[0].registration_id, split=split, run_id=run_id
        )
