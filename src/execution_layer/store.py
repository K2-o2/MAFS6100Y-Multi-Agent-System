"""Immutable SQLite records and content-addressed files for a local C8 store.

Files are published before their referencing transaction commits. A failed transaction
can leave an unreferenced blob, but cannot expose a half-imported experiment.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from research_layer.contracts import Contract, ExperimentPlan, Identifier, Text

from .contracts import (
    OUTCOME_ADAPTER,
    ArtifactRef,
    ExecutionFailure,
    ExecutionOutcome,
    FinalResearchDecision,
)
from .handoff import validate_final_decision, validate_handoff
from .protocol import C6Protocol, ExecutionProtocol, Registration, canonical, digest

DEFAULT_STORE = Path(".local/research-store")
SCHEMA_VERSION = 1
APPLICATION_ID = 0x4D414653


class StoreConflict(ValueError):
    """An immutable identity or idempotency key was reused for different content."""


class ArchivedRecord(Contract):
    record_id: Identifier
    registration_id: Identifier
    kind: Literal["artifact", "outcome", "decision"]
    logical_key: Text
    payload: dict

    def identity(self) -> dict:
        return self.model_dump(mode="json", exclude={"record_id"})

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.record_id != "rec-" + digest(self.identity()):
            raise ValueError("record identity mismatch")
        return self

    @classmethod
    def create(cls, registration_id: str, kind: str, logical_key: str, payload: dict) -> Self:
        fields = {
            "schema_version": "0.1.0",
            "registration_id": registration_id,
            "kind": kind,
            "logical_key": logical_key,
            "payload": payload,
        }
        return cls.model_validate({"record_id": "rec-" + digest(fields), **fields})


def _name(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value):
        raise ValueError("artifact name must be a portable basename (1-96 characters)")
    return value


class LocalKnowledgeStore:
    def __init__(self, root: Path = DEFAULT_STORE):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.blobs = self.root / "artifacts"
        self.blobs.mkdir(exist_ok=True)
        if self.blobs.is_symlink():
            raise ValueError("artifact directory must not be a symlink")
        self.database = self.root / "research.sqlite3"
        with self._connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("BEGIN IMMEDIATE")
            version = con.execute("PRAGMA user_version").fetchone()[0]
            application = con.execute("PRAGMA application_id").fetchone()[0]
            if version == 0:
                tables = con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                if tables or application not in (0, APPLICATION_ID):
                    raise ValueError("refusing to initialize an unrelated database")
                sql = files("execution_layer").joinpath("migrations/001_initial.sql").read_text()
                for statement in sql.split(";"):
                    if statement.strip():
                        con.execute(statement)
                con.execute(f"PRAGMA application_id={APPLICATION_ID}")
                con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION or application != APPLICATION_ID:
                raise ValueError("unsupported store schema; upgrade the application first")

    @contextmanager
    def _connect(self):
        con = sqlite3.connect(self.database, timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA synchronous=FULL")
        try:
            with con:
                yield con
        finally:
            con.close()

    def _put_blob(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        target = self.blobs / sha
        if target.exists() or target.is_symlink():
            self._read_blob(sha)
            return sha
        fd, name = tempfile.mkstemp(prefix=".pending-", dir=self.blobs)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, target)
            except FileExistsError:
                self._read_blob(sha)
        finally:
            temporary.unlink(missing_ok=True)
        return sha

    def _read_blob(self, sha: str) -> bytes:
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise ValueError("invalid artifact hash")
        path = self.blobs / sha
        if path.is_symlink():
            raise ValueError("artifact must not be a symlink")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("stored artifact hash mismatch")
        return data

    @staticmethod
    def _insert_registration(con, registration: Registration):
        plan_key = (registration.plan.research_id, registration.plan.plan_id)
        previous = con.execute(
            "SELECT plan_sha256 FROM plans WHERE research_id=? AND plan_id=?", plan_key
        ).fetchone()
        if previous and previous[0] != registration.plan_sha256:
            raise StoreConflict("registered plan identity conflict; create a new plan revision")
        con.execute(
            "INSERT OR IGNORE INTO plans VALUES (?,?,?)", (*plan_key, registration.plan_sha256)
        )
        text = canonical(registration).decode()
        old = con.execute(
            "SELECT payload FROM registrations WHERE registration_id=?",
            (registration.registration_id,),
        ).fetchone()
        if old:
            if old["payload"] != text:
                raise StoreConflict("registration content conflict")
        else:
            con.execute(
                "INSERT INTO registrations(registration_id,payload) VALUES (?,?)",
                (registration.registration_id, text),
            )

    def register(
        self,
        plan: ExperimentPlan,
        protocol: ExecutionProtocol,
        *,
        code_commit: str,
        code_dirty: bool,
    ) -> Registration:
        registration = Registration.create(plan, protocol, code_commit, code_dirty)
        source_record = None
        manifest_path = self.root / "snapshots" / f"{plan.snapshot_id}.json"
        if isinstance(protocol, C6Protocol) and manifest_path.exists():
            from .data import DataManifest

            manifest = DataManifest.model_validate_json(manifest_path.read_bytes())
            if manifest.snapshot_id != plan.snapshot_id:
                raise ValueError("cached manifest differs from the registered snapshot")
            sha = self._put_blob(canonical(manifest))
            ref = ArtifactRef(uri=f"artifacts/{sha}", sha256=sha, media_type="application/json")
            source_record = ArchivedRecord.create(
                registration.registration_id,
                "artifact",
                "source-manifest.json",
                {"name": "source-manifest.json", "ref": ref.model_dump(mode="json")},
            )
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            self._insert_registration(con, registration)
            if source_record:
                self._insert_record(con, source_record)
        return registration

    @staticmethod
    def _registration(con, registration_id: str) -> Registration:
        row = con.execute(
            "SELECT payload FROM registrations WHERE registration_id=?", (registration_id,)
        ).fetchone()
        if row is None:
            raise ValueError("unknown registration")
        return Registration.model_validate_json(row["payload"])

    def get_registration(self, registration_id: str) -> Registration:
        with self._connect() as con:
            return self._registration(con, registration_id)

    @staticmethod
    def _records(con, registration_id: str) -> list[ArchivedRecord]:
        rows = con.execute(
            "SELECT payload FROM records WHERE registration_id=? ORDER BY record_id",
            (registration_id,),
        ).fetchall()
        return [ArchivedRecord.model_validate_json(row["payload"]) for row in rows]

    def records(self, registration_id: str) -> list[ArchivedRecord]:
        with self._connect() as con:
            self._registration(con, registration_id)
            return self._records(con, registration_id)

    def list_registrations(self) -> list[Registration]:
        with self._connect() as con:
            return [
                Registration.model_validate_json(row[0])
                for row in con.execute("SELECT payload FROM registrations ORDER BY registration_id")
            ]

    @staticmethod
    def _insert_record(con, record: ArchivedRecord, idempotency_key: str | None = None):
        if idempotency_key is not None:
            if not idempotency_key or len(idempotency_key) > 256:
                raise ValueError("idempotency key must contain 1-256 characters")
            old = con.execute(
                "SELECT record_id FROM idempotency_keys WHERE key=?", (idempotency_key,)
            ).fetchone()
            if old and old[0] != record.record_id:
                raise StoreConflict("idempotency key conflict")
        old = con.execute(
            "SELECT record_id FROM records WHERE registration_id=? AND kind=? AND logical_key=?",
            (record.registration_id, record.kind, record.logical_key),
        ).fetchone()
        if old and old[0] != record.record_id:
            raise StoreConflict("immutable record identity conflict")
        con.execute(
            "INSERT OR IGNORE INTO records VALUES (?,?,?,?,?,CURRENT_TIMESTAMP)",
            (
                record.record_id,
                record.registration_id,
                record.kind,
                record.logical_key,
                canonical(record).decode(),
            ),
        )
        if idempotency_key is not None:
            con.execute(
                "INSERT OR IGNORE INTO idempotency_keys VALUES (?,?)",
                (idempotency_key, record.record_id),
            )

    @staticmethod
    def record_ref(record: ArchivedRecord) -> ArtifactRef:
        return ArtifactRef(
            uri=f"record:{record.record_id}", sha256=digest(record), media_type="application/json"
        )

    def add_artifact(
        self, registration_id: str, path: Path, *, name: str, media_type: str
    ) -> ArtifactRef:
        self.get_registration(registration_id)
        return self.add_artifact_data(
            registration_id, path.read_bytes(), name=name, media_type=media_type
        )

    def add_artifact_data(
        self, registration_id: str, data: bytes, *, name: str, media_type: str
    ) -> ArtifactRef:
        name = _name(name)
        self.get_registration(registration_id)
        sha = self._put_blob(data)
        ref = ArtifactRef(uri=f"artifacts/{sha}", sha256=sha, media_type=media_type)
        record = ArchivedRecord.create(
            registration_id, "artifact", name, {"name": name, "ref": ref.model_dump(mode="json")}
        )
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            self._insert_record(con, record)
        return ref

    def _check_refs(self, con, registration_id: str, refs: list[ArtifactRef]):
        known = {
            canonical(row.payload["ref"])
            for row in self._records(con, registration_id)
            if row.kind == "artifact"
        }
        for ref in refs:
            if canonical(ref) not in known or ref.uri != f"artifacts/{ref.sha256}":
                raise ValueError("unregistered artifact reference")
            self._read_blob(ref.sha256)

    def _validate_record(self, con, record: ArchivedRecord):
        registration = self._registration(con, record.registration_id)
        if record.kind == "artifact":
            if set(record.payload) != {"name", "ref"}:
                raise ValueError("invalid artifact record")
            name = _name(record.payload["name"])
            ref = ArtifactRef.model_validate(record.payload["ref"])
            if record.logical_key != name or ref.uri != f"artifacts/{ref.sha256}":
                raise ValueError("invalid artifact identity")
            self._read_blob(ref.sha256)
        elif record.kind == "outcome":
            outcome = OUTCOME_ADAPTER.validate_python(record.payload)
            validate_handoff(registration.plan, outcome)
            if isinstance(registration.protocol, C6Protocol):
                if outcome.protocol_version != registration.protocol.protocol_version:
                    raise ValueError("outcome does not use the registered C6 protocol version")
                if not isinstance(outcome, ExecutionFailure):
                    for scenario in outcome.scenarios:
                        factor = scenario.bundle.factor
                        if (
                            factor.expression != registration.plan.factor.conceptual_expression
                            or factor.dsl_version != registration.protocol.dsl_version
                        ):
                            raise ValueError("factor source differs from the registered C6 plan")
            split = "failure" if isinstance(outcome, ExecutionFailure) else outcome.split
            if record.logical_key != f"{outcome.run_id}:{split}":
                raise ValueError("invalid outcome identity")
            if not isinstance(outcome, ExecutionFailure):
                self._check_refs(
                    con, record.registration_id, [r for s in outcome.scenarios for r in s.artifacts]
                )
                if outcome.proposal_version == "b-c7-metrics-v1":
                    from .metric_validation import verify_assessment_sources

                    verify_assessment_sources(self, con, registration, outcome)
        else:
            if set(record.payload) != {"outcome_record_id", "decision"}:
                raise ValueError("invalid decision record")
            decision = FinalResearchDecision.model_validate(record.payload["decision"])
            if record.logical_key != decision.decision_id:
                raise ValueError("invalid decision identity")
            row = con.execute(
                "SELECT payload FROM records WHERE record_id=? AND registration_id=? AND kind=?",
                (record.payload["outcome_record_id"], record.registration_id, "outcome"),
            ).fetchone()
            if row is None:
                raise ValueError("decision requires an archived outcome in this registration")
            outcome = OUTCOME_ADAPTER.validate_python(
                ArchivedRecord.model_validate_json(row[0]).payload
            )
            validate_final_decision(outcome, decision)
            if decision.review_record:
                self._check_refs(con, record.registration_id, [decision.review_record])

    def record_outcome(
        self, registration_id: str, outcome: ExecutionOutcome, *, idempotency_key: str
    ) -> ArtifactRef:
        split = "failure" if isinstance(outcome, ExecutionFailure) else outcome.split
        record = ArchivedRecord.create(
            registration_id, "outcome", f"{outcome.run_id}:{split}", outcome.model_dump(mode="json")
        )
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            self._validate_record(con, record)
            self._insert_record(con, record, idempotency_key)
        return self.record_ref(record)

    def record_decision(
        self,
        registration_id: str,
        decision: FinalResearchDecision,
        *,
        outcome_record_id: str,
        idempotency_key: str,
    ) -> ArtifactRef:
        record = ArchivedRecord.create(
            registration_id,
            "decision",
            decision.decision_id,
            {
                "outcome_record_id": outcome_record_id,
                "decision": decision.model_dump(mode="json"),
            },
        )
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            self._validate_record(con, record)
            self._insert_record(con, record, idempotency_key)
        return self.record_ref(record)

    async def append(self, outcome: ExecutionOutcome, *, idempotency_key: str) -> ArtifactRef:
        """Compatibility port; explicit registration IDs avoid ambiguous protocol versions."""
        matches = [r for r in self.list_registrations() if r.plan_sha256 == outcome.plan_sha256]
        if len(matches) != 1:
            raise ValueError("append requires one matching registration; use record_outcome")
        return self.record_outcome(
            matches[0].registration_id, outcome, idempotency_key=idempotency_key
        )

    async def append_decision(
        self, decision: FinalResearchDecision, *, idempotency_key: str
    ) -> ArtifactRef:
        matches = []
        for registration in self.list_registrations():
            for record in self.records(registration.registration_id):
                if record.kind == "outcome" and record.payload["run_id"] == decision.run_id:
                    matches.append(record)
        if len(matches) != 1:
            raise ValueError("ambiguous outcome; use record_decision with an outcome_record_id")
        record = matches[0]
        return self.record_decision(
            record.registration_id,
            decision,
            outcome_record_id=record.record_id,
            idempotency_key=idempotency_key,
        )

    async def search_development(self, query: str, limit: int = 10) -> tuple[ArtifactRef, ...]:
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        with self._connect() as con:
            # JSON bodies contain train/validation or failure evidence only: holdout is refused.
            rows = con.execute(
                "SELECT payload FROM records WHERE instr(lower(payload),lower(?)) > 0 "
                "ORDER BY record_id LIMIT ?",
                (query, limit),
            ).fetchall()
            return tuple(
                self.record_ref(ArchivedRecord.model_validate_json(row[0])) for row in rows
            )

    def read_ref(self, ref: ArtifactRef) -> bytes:
        if ref.uri.startswith("record:"):
            with self._connect() as con:
                row = con.execute(
                    "SELECT payload FROM records WHERE record_id=?", (ref.uri[7:],)
                ).fetchone()
            if row is None:
                raise ValueError("unknown record reference")
            data = row[0].encode()
        elif ref.uri == f"artifacts/{ref.sha256}":
            data = self._read_blob(ref.sha256)
        else:
            raise ValueError("unsupported local reference")
        if hashlib.sha256(data).hexdigest() != ref.sha256:
            raise ValueError("reference hash mismatch")
        return data
