"""Rebuildable cross-run index. Original stores are opened read-only and never migrated."""

from __future__ import annotations

import ast
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from execution_layer.data import PROCESSING_FILE, DataManifest, ImputationPolicy
from execution_layer.dsl import ExpressionError, compile_formula
from execution_layer.protocol import canonical, digest
from execution_layer.store import APPLICATION_ID, SCHEMA_VERSION, LocalKnowledgeStore

from .contracts import (
    ChallengeReport,
    DefenseReport,
    HypothesisBatch,
    ResearchRequest,
    RoundDecision,
)

DEFAULT_INDEX = Path(".local/history/index.sqlite3")
INDEX_APPLICATION = 0x4D414648


class ReadOnlyStore(LocalKnowledgeStore):
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        self.database = self.root / "research.sqlite3"
        self.blobs = self.root / "artifacts"
        if self.database.is_symlink() or self.blobs.is_symlink():
            raise ValueError("history source must not use symlink database/artifacts")
        with self._connect() as con:
            if (
                con.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                or con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION
            ):
                raise ValueError("unsupported C8 source database")

    @contextmanager
    def _connect(self):
        con = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True, timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        try:
            yield con
        finally:
            con.close()


def expression_key(expression):
    try:
        normalized = ast.dump(compile_formula(expression).tree, include_attributes=False)
        return digest(normalized), True
    except (ExpressionError, ValueError, TypeError):
        return digest(expression), False


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class HistoryIndex:
    def __init__(self, path=DEFAULT_INDEX):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            application = con.execute("PRAGMA application_id").fetchone()[0]
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if (
                    application != 0
                    or con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone()
                ):
                    raise ValueError("refusing an unrelated history database")
                con.executescript("""
                    CREATE TABLE entries (
                        entry_id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
                        expression TEXT NOT NULL, expression_key TEXT NOT NULL,
                        source_kind TEXT NOT NULL, payload TEXT NOT NULL);
                    CREATE TABLE locations (
                        entry_id TEXT NOT NULL REFERENCES entries(entry_id), locator TEXT NOT NULL,
                        PRIMARY KEY(entry_id, locator));
                    CREATE INDEX by_status ON entries(status);
                    CREATE INDEX by_expression ON entries(expression_key);
                """)
                con.execute(f"PRAGMA application_id={INDEX_APPLICATION}")
                con.execute("PRAGMA user_version=1")
            elif application != INDEX_APPLICATION or version != 1:
                raise ValueError("unsupported history index schema")

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            with con:
                yield con
        finally:
            con.close()

    def put(self, entry_id, body, locator):
        body = dict(body)
        body["expression_key"], body["core_dsl_supported"] = expression_key(
            body.get("expression", "")
        )
        body["entry_id"] = entry_id
        # The index is a materialized view; raw evidence and source records remain immutable.
        serialized = canonical(body).decode()
        with self.connect() as con:
            previous = con.execute(
                "SELECT payload FROM entries WHERE entry_id=?", (entry_id,)
            ).fetchone()
            con.execute(
                """INSERT INTO entries VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(entry_id) DO UPDATE SET kind=excluded.kind,status=excluded.status,
                expression=excluded.expression,expression_key=excluded.expression_key,
                source_kind=excluded.source_kind,payload=excluded.payload""",
                (
                    entry_id,
                    body["kind"],
                    body["status"],
                    body.get("expression", ""),
                    body["expression_key"],
                    body.get("source_kind", "unknown"),
                    serialized,
                ),
            )
            con.execute("INSERT OR IGNORE INTO locations VALUES(?,?)", (entry_id, str(locator)))
        return (
            "inserted"
            if previous is None
            else "unchanged"
            if previous[0] == serialized
            else "updated"
        )

    def index_store(self, root):
        store = ReadOnlyStore(root)
        changes = []
        for reg in store.list_registrations():
            with store._connect() as con:
                records = store._records(con, reg.registration_id)
                for record in records:
                    store._validate_record(con, record)
            manifests = []
            for record in records:
                if record.kind == "artifact" and record.logical_key == "source-manifest.json":
                    from execution_layer.contracts import ArtifactRef

                    manifests.append(
                        DataManifest.model_validate_json(
                            store.read_ref(ArtifactRef.model_validate(record.payload["ref"]))
                        )
                    )
            source_kind = manifests[0].source_kind if manifests else "unknown"
            if any(m.snapshot_id != reg.plan.snapshot_id for m in manifests):
                raise ValueError("source manifest differs from registration")
            processing = None
            processing_refs = [
                r
                for r in records
                if r.kind == "artifact" and r.logical_key == "source-processing.json"
            ]
            processing_inputs = [f for m in manifests for f in m.files if f.path == PROCESSING_FILE]
            if processing_inputs:
                if len(processing_refs) != 1:
                    raise ValueError("imputed input requires its archived processing policy")
                from execution_layer.contracts import ArtifactRef

                ref = ArtifactRef.model_validate(processing_refs[0].payload["ref"])
                if any(f.sha256 != ref.sha256 for f in processing_inputs):
                    raise ValueError("processing policy differs from frozen input")
                processing = ImputationPolicy.model_validate_json(store.read_ref(ref))
            outcomes = [r for r in records if r.kind == "outcome"]
            for record in outcomes or [None]:
                output = record.payload if record else {}
                decisions = [
                    r.payload["decision"]
                    for r in records
                    if r.kind == "decision"
                    and record
                    and r.payload["outcome_record_id"] == record.record_id
                ]
                status, metrics = "registered", {}
                failure = None
                if output.get("kind") == "failed":
                    status = "execution_failed"
                    failure = {k: output[k] for k in ("stage", "code", "detail", "retryable")}
                elif output:
                    status = "execution_completed"
                    if output["proposal_version"] == "b-c7-metrics-v1":
                        verdict = output["evidence_decision"]["verdict"]
                        status = {
                            "against": "metric_rejected",
                            "insufficient": "insufficient",
                            "support": "metric_supported",
                        }[verdict]
                        if (
                            verdict == "support"
                            and source_kind == "market"
                            and processing is None
                            and any(d["action"] == "accept_candidate" for d in decisions)
                        ):
                            status = "accepted"
                        for scenario in output["scenarios"]:
                            uri = scenario["bundle"]["knowledge"]["artifact_uri"]
                            from execution_layer.contracts import ArtifactRef

                            ref = next(r for r in scenario["artifacts"] if r["uri"] == uri)
                            report = json.loads(store.read_ref(ArtifactRef.model_validate(ref)))
                            metrics = {
                                k: v
                                for k, v in report["metrics"].items()
                                if k in {"train", "validation"}
                            }
                # Holdout outcomes are never returned as development-memory metrics.
                if output.get("split") == "holdout":
                    continue
                plan = reg.plan
                body = {
                    "kind": "formal_experiment",
                    "status": status,
                    "source_kind": source_kind,
                    "verification": "C8_record_and_artifact_checks",
                    "source_kind_authenticated": False,
                    "use_scope": (
                        "workflow_integration"
                        if processing
                        else "development_only"
                        if source_kind == "market"
                        else "technical_only"
                    ),
                    "source_processing": processing.model_dump(mode="json") if processing else None,
                    "registration_id": reg.registration_id,
                    "record_id": record.record_id if record else None,
                    "research_id": plan.research_id,
                    "hypothesis_id": plan.hypothesis_id,
                    "revision": plan.revision,
                    "expression": plan.factor.conceptual_expression,
                    "direction": plan.factor.direction,
                    "required_fields": plan.factor.required_fields,
                    "lookback_days": plan.factor.lookback_days,
                    "holding_period_days": plan.holding_period_days,
                    "signal_lag_days": plan.signal_lag_days,
                    "rebalance_every_days": plan.rebalance_every_days,
                    "costs_bps": plan.costs_bps,
                    "snapshot_id": plan.snapshot_id,
                    "universe": plan.universe,
                    "samples": {
                        name: getattr(plan.splits, name).model_dump(mode="json")
                        for name in ("train", "validation")
                    },
                    "protocol": reg.protocol.model_dump(mode="json"),
                    "code_commit": reg.code_commit,
                    "code_dirty": reg.code_dirty,
                    "metrics": metrics,
                    "failure": failure,
                    "decisions": decisions,
                    "evidence_is_economic_rejection": status == "metric_rejected",
                }
                identity = record.record_id if record else reg.registration_id
                changes.append(self.put("formal:" + identity, body, store.database))
        return changes

    def index_run(self, run):
        request_path = run / "request.json"
        if not request_path.is_file():
            return []
        request = ResearchRequest.model_validate(read_json(request_path))
        state = read_json(run / "workflow.json") if (run / "workflow.json").is_file() else {}
        changes, hypotheses, rejections, debates = [], [], set(), []
        for output in sorted((run / "calls").glob("*-output.json")):
            if output.is_symlink():
                raise ValueError("run output must not be a symlink")
            incoming = output.with_name(output.name.replace("-output", "-input"))
            if not incoming.is_file():
                continue
            operation = read_json(incoming).get("operation")
            raw = read_json(output)
            if operation == "hypotheses":
                hypotheses.extend(
                    (h.model_dump(mode="json"), output.name)
                    for h in HypothesisBatch.model_validate(raw).hypotheses
                )
            elif operation == "chair_decision":
                parsed = RoundDecision.model_validate(raw)
                rejections.update(
                    (d.hypothesis_id, d.revision) for d in parsed.decisions if d.action == "reject"
                )
                debates.extend(
                    {"operation": operation, "record": d.model_dump(mode="json")}
                    for d in parsed.decisions
                )
            elif operation in {"challenge", "defense"}:
                model = ChallengeReport if operation == "challenge" else DefenseReport
                debates.append(
                    {
                        "operation": operation,
                        "record": model.model_validate(raw).model_dump(mode="json"),
                    }
                )
        for hypothesis, filename in hypotheses or [({}, "workflow.json")]:
            rejected = (hypothesis.get("hypothesis_id"), hypothesis.get("revision")) in rejections
            status = (
                "research_rejected"
                if rejected
                else {
                    "failed": "technical_failure",
                    "interrupted": "interrupted",
                }.get(state.get("status"), "proposed" if state.get("attempts") else "unexecuted")
            )
            if state.get("stop_reason") == "data_not_ready":
                status = "data_blocked"
            elif not rejected and state.get("stop_reason") == "research_inconclusive":
                status = "discussion_inconclusive"
            body = {
                "kind": "research_attempt",
                "status": status,
                "source_kind": "unknown",
                "verification": "unverified_research_log",
                "use_scope": "technical_only",
                "research_id": request.research_id,
                "workflow_id": state.get("workflow_id"),
                "expression": hypothesis.get("conceptual_expression", ""),
                "hypothesis": hypothesis,
                "output_record": filename,
                "debate_records": [
                    d
                    for d in debates
                    if d["record"]["hypothesis_id"] == hypothesis.get("hypothesis_id")
                    and d["record"]["revision"] == hypothesis.get("revision")
                ],
                "stop_reason": state.get("stop_reason"),
                "research_as_of": request.research_as_of.isoformat(),
                "metrics": {},
                "evidence_is_economic_rejection": False,
            }
            identity = digest(
                {
                    "research": request.research_id,
                    "workflow": state.get("workflow_id"),
                    "hypothesis": hypothesis,
                }
            )
            changes.append(self.put("attempt:" + identity, body, run / "workflow.json"))
        return changes

    def index_library(self, path):
        changes = []
        for item in read_json(path)["factors"]:
            # Legacy sandbox labels never promote a record to formal acceptance.
            body = {
                "kind": "legacy_factor",
                "status": "legacy_exploratory",
                "source_kind": "unknown",
                "verification": "unverified_legacy_library",
                "use_scope": "technical_only",
                "expression": item["expression"],
                "name": item.get("name"),
                "factor_id": item["factor_id"],
                "direction": item.get("direction"),
                "holding_period_days": item.get("horizon_days"),
                "research_id": item.get("research_id"),
                "snapshot_id": item.get("snapshot_id"),
                "original_label": item.get("status"),
                "metrics": {},
                "holdout_exposure_unknown": True,
                "evidence_is_economic_rejection": False,
            }
            changes.append(
                self.put(
                    "legacy:" + digest({"file": str(path.resolve()), "factor": item["factor_id"]}),
                    body,
                    path,
                )
            )
        return changes

    def refresh(self, roots, *, library=None):
        from collections import Counter

        counts, errors = Counter(), []
        seen = set()
        for root in roots:
            root = Path(root).resolve(strict=True)
            paths = [(p, "store") for p in root.rglob("research.sqlite3")]
            paths += [(p, "run") for p in root.rglob("workflow.json")]
            paths += [
                (p.parent / "workflow.json", "run")
                for p in root.rglob("events.jsonl")
                if (p.parent / "request.json").is_file() and (p.parent / "calls").is_dir()
            ]
            if (root / "calls").is_dir() and (root / "request.json").is_file():
                paths.append((root / "workflow.json", "run"))
            for path, kind in paths:
                if (str(path), kind) in seen:
                    continue
                seen.add((str(path), kind))
                try:
                    if path.is_symlink() or not path.resolve().is_relative_to(root):
                        raise ValueError("source escapes scan root")
                    if kind == "store":
                        counts.update(self.index_store(path.parent))
                    elif path.is_file() or (path.parent / "request.json").is_file():
                        counts.update(self.index_run(path.parent))
                except (ValueError, OSError, sqlite3.Error, KeyError) as exc:
                    self.quarantine(path, type(exc).__name__)
                    errors.append({"source": str(path), "error_type": type(exc).__name__})
        if library is not None:
            library = Path(library).resolve()
            try:
                counts.update(self.index_library(library))
            except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
                self.quarantine(library, type(exc).__name__)
                errors.append({"source": str(library), "error_type": type(exc).__name__})
        return {"changes": dict(counts), "errors": errors, "summary": self.summary()}

    def quarantine(self, locator, error_type):
        """Never leave previously verified results usable after a failed source refresh."""
        with self.connect() as con:
            rows = con.execute(
                """SELECT e.entry_id,e.payload FROM entries e
                JOIN locations l ON e.entry_id=l.entry_id WHERE l.locator=?""",
                (str(locator),),
            ).fetchall()
        for row in rows:
            body = json.loads(row["payload"])
            if body["status"] != "source_invalid":
                body["quarantined_from_status"] = body["status"]
            body.update(
                status="source_invalid",
                source_error_type=error_type,
                evidence_is_economic_rejection=False,
            )
            self.put(row["entry_id"], body, locator)

    def summary(self):
        with self.connect() as con:
            rows = con.execute(
                "SELECT status,COUNT(*) AS n FROM entries GROUP BY status"
            ).fetchall()
            return {row["status"]: row["n"] for row in rows}

    def query(self, *, status=None, expression=None, limit=50):
        if not 1 <= limit <= 1000:
            raise ValueError("history limit must be between 1 and 1000")
        clauses, values = [], []
        if status:
            clauses.append("status=?")
            values.append(status)
        if expression is not None:
            clauses.append("expression_key=?")
            values.append(expression_key(expression)[0])
        sql = "SELECT entry_id,payload FROM entries"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        with self.connect() as con:
            rows = con.execute(sql + " ORDER BY entry_id LIMIT ?", (*values, limit)).fetchall()
            return [
                {
                    **json.loads(row["payload"]),
                    "locations": [
                        r[0]
                        for r in con.execute(
                            "SELECT locator FROM locations WHERE entry_id=? ORDER BY locator",
                            (row["entry_id"],),
                        )
                    ],
                }
                for row in rows
            ]
