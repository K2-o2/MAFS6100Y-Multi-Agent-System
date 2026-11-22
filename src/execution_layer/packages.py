"""Versioned ZIP exchange: verify all members, then commit one database transaction."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from research_layer.contracts import Contract, Identifier

from .contracts import Sha256
from .protocol import Registration, canonical
from .store import ArchivedRecord, LocalKnowledgeStore

MAX_FILES = 10000
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MEMBER_PATH = re.compile(
    r"(?:registration\.json|plan\.json|protocol\.json|"
    r"records/rec-[0-9a-f]{64}\.json|artifacts/[0-9a-f]{64})"
)


class PackageFile(Contract):
    path: str
    sha256: Sha256
    size: int = Field(ge=0, le=MAX_MEMBER_BYTES)


class IdempotencyLink(Contract):
    key: str = Field(min_length=1, max_length=256)
    record_id: Identifier


class PackageManifest(Contract):
    package_version: Literal["research-package-v1"] = "research-package-v1"
    registration_id: Identifier
    files: tuple[PackageFile, ...] = Field(min_length=3, max_length=MAX_FILES)
    idempotency_keys: tuple[IdempotencyLink, ...] = Field(default=(), max_length=MAX_FILES)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        paths = [f.path for f in self.files]
        if len(paths) != len(set(paths)) or any(not MEMBER_PATH.fullmatch(p) for p in paths):
            raise ValueError("duplicate or unsafe package member path")
        if not {"registration.json", "plan.json", "protocol.json"} <= set(paths):
            raise ValueError("package is missing registration, plan or protocol")
        if sum(f.size for f in self.files) > MAX_TOTAL_BYTES:
            raise ValueError("package exceeds total size limit")
        keys = [link.key for link in self.idempotency_keys]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate package idempotency key")
        return self


def _json(data: bytes):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    return json.loads(data.decode("utf-8"), object_pairs_hook=unique)


def export_package(store: LocalKnowledgeStore, registration_id: str, output: Path) -> Path:
    with store._connect() as con:
        con.execute("BEGIN")
        registration = store._registration(con, registration_id)
        records = store._records(con, registration_id)
        links = tuple(
            IdempotencyLink(key=row[0], record_id=row[1])
            for row in con.execute(
                "SELECT k.key,k.record_id FROM idempotency_keys k "
                "JOIN records r ON k.record_id=r.record_id "
                "WHERE r.registration_id=? ORDER BY k.key",
                (registration_id,),
            )
        )
        for record in records:
            store._validate_record(con, record)
    contents = {
        "registration.json": canonical(registration),
        "plan.json": canonical(registration.plan),
        "protocol.json": canonical(registration.protocol),
    }
    for record in records:
        contents[f"records/{record.record_id}.json"] = canonical(record)
        if record.kind == "artifact":
            ref = record.payload["ref"]
            contents[ref["uri"]] = store._read_blob(ref["sha256"])
    manifest = PackageManifest(
        registration_id=registration_id,
        files=tuple(
            PackageFile(path=name, sha256=hashlib.sha256(data).hexdigest(), size=len(data))
            for name, data in sorted(contents.items())
        ),
        idempotency_keys=links,
    )
    manifest_data = canonical(manifest)
    if len(manifest_data) > MAX_MANIFEST_BYTES:
        raise ValueError("package manifest exceeds size limit")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".research-package-", dir=output.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", manifest_data)
            for name, data in sorted(contents.items()):
                archive.writestr(name, data)
        # Exclusive publication: a pre-existing export is never overwritten.
        os.link(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return output


def import_package(store: LocalKnowledgeStore, source: Path) -> Registration:
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        names = [i.filename for i in infos]
        if len(infos) > MAX_FILES + 1 or len(names) != len(set(names)):
            raise ValueError("duplicate members or too many files in package")
        if "manifest.json" not in names:
            raise ValueError("package manifest missing")
        for info in infos:
            if info.filename != "manifest.json" and not MEMBER_PATH.fullmatch(info.filename):
                raise ValueError("unsafe package member path")
            mode = info.external_attr >> 16
            if info.is_dir() or stat.S_ISLNK(mode) or info.flag_bits & 1:
                raise ValueError("directories, symlinks and encrypted members are not supported")
            limit = MAX_MANIFEST_BYTES if info.filename == "manifest.json" else MAX_MEMBER_BYTES
            if info.file_size > limit:
                raise ValueError("package member exceeds size limit")
        if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES + MAX_MANIFEST_BYTES:
            raise ValueError("package exceeds total size limit")
        manifest = PackageManifest.model_validate(_json(archive.read("manifest.json")))
        if set(names) != {"manifest.json", *(f.path for f in manifest.files)}:
            raise ValueError("package file list does not match manifest")
        contents = {}
        for member in manifest.files:
            data = archive.read(member.path)
            if len(data) != member.size or hashlib.sha256(data).hexdigest() != member.sha256:
                raise ValueError("package member size or hash mismatch")
            contents[member.path] = data

    registration = Registration.model_validate(_json(contents["registration.json"]))
    if registration.registration_id != manifest.registration_id:
        raise ValueError("package registration identity mismatch")
    if canonical(_json(contents["plan.json"])) != canonical(registration.plan):
        raise ValueError("package plan mismatch")
    if canonical(_json(contents["protocol.json"])) != canonical(registration.protocol):
        raise ValueError("package protocol mismatch")
    records = []
    for name, data in contents.items():
        if name.startswith("records/"):
            record = ArchivedRecord.model_validate(_json(data))
            if (
                name != f"records/{record.record_id}.json"
                or record.registration_id != registration.registration_id
            ):
                raise ValueError("package record identity mismatch")
            records.append(record)
    expected_blobs = {r.payload.get("ref", {}).get("uri") for r in records if r.kind == "artifact"}
    if {name for name in contents if name.startswith("artifacts/")} != expected_blobs:
        raise ValueError("package has missing or unregistered artifacts")
    record_ids = {r.record_id for r in records}
    if any(link.record_id not in record_ids for link in manifest.idempotency_keys):
        raise ValueError("idempotency key references a missing package record")

    # No database mutation until all archive members and model identities are checked.
    with store._connect() as con:
        con.execute("BEGIN IMMEDIATE")
        store._insert_registration(con, registration)
        for name in sorted(expected_blobs):
            sha = store._put_blob(contents[name])
            if name != f"artifacts/{sha}":
                raise ValueError("artifact address mismatch")

        def order(record):
            priority = {"artifact": 0, "outcome": 1, "decision": 3}[record.kind]
            if (
                record.kind == "outcome"
                and record.payload.get("proposal_version") == "b-c7-metrics-v1"
            ):
                priority = 2
            return priority, record.record_id

        for record in sorted(records, key=order):
            store._validate_record(con, record)
            store._insert_record(con, record)
        by_id = {r.record_id: r for r in records}
        for link in manifest.idempotency_keys:
            store._insert_record(con, by_id[link.record_id], link.key)
    return registration
