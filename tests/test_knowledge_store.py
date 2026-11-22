import asyncio
import hashlib
import json
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pydantic import ValidationError

from execution_layer.contracts import OUTCOME_ADAPTER, FinalResearchDecision
from execution_layer.packages import export_package, import_package
from execution_layer.protocol import ExecutionProtocol, canonical
from execution_layer.store import ArchivedRecord, LocalKnowledgeStore, StoreConflict
from research_layer.contracts import ExperimentPlan
from research_layer.runtime import InvalidResponse

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "a" * 40


def plan():
    return ExperimentPlan.model_validate_json((ROOT / "examples/experiment_plan.json").read_text())


def outcome(name="completed"):
    return OUTCOME_ADAPTER.validate_json((ROOT / f"examples/execution/{name}.json").read_text())


def register(store, *, commit=COMMIT):
    return store.register(plan(), ExecutionProtocol(), code_commit=commit, code_dirty=False)


def populate(tmp_path):
    store = LocalKnowledgeStore(tmp_path / "a")
    reg = register(store)
    path = tmp_path / "daily.csv"
    path.write_text("date,nav\n2020-01-01,100\n", encoding="utf-8")
    artifact = store.add_artifact(
        reg.registration_id, path, name="daily.csv", media_type="text/csv"
    )
    result = outcome()
    values = result.model_dump(mode="json")
    values["scenarios"][0]["artifacts"] = [artifact.model_dump(mode="json")]
    result = OUTCOME_ADAPTER.validate_python(values)
    ref = store.record_outcome(reg.registration_id, result, idempotency_key="execution-1")
    decision = FinalResearchDecision(
        decision_id="decision-1",
        run_id=result.run_id,
        research_id=result.research_id,
        plan_id=result.plan_id,
        action="stop",
        rationale="Synthetic evidence only.",
        review_record=None,
    )
    store.record_decision(
        reg.registration_id,
        decision,
        outcome_record_id=ref.uri[7:],
        idempotency_key="decision-1",
    )
    return store, reg, artifact


def rewrite(source, target, change, *, rehash=False):
    with zipfile.ZipFile(source) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    change(members)
    if rehash:
        manifest = json.loads(members["manifest.json"])
        manifest["files"] = [
            {
                "schema_version": "0.1.0",
                "path": name,
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
            for name, data in sorted(members.items())
            if name != "manifest.json"
        ]
        members["manifest.json"] = canonical(manifest)
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)


def test_registration_freezes_protocol_and_detects_changed_plan(tmp_path):
    store = LocalKnowledgeStore(tmp_path)
    reg = register(store)
    assert register(store) == reg
    assert len(store.list_registrations()) == 1
    with pytest.raises(ValidationError):
        reg.protocol.long_exposure = 0.5
    with pytest.raises(ValidationError):
        ExecutionProtocol(long_exposure=0.5)
    changed = plan().model_copy(update={"holding_period_days": 10, "rebalance_every_days": 10})
    with pytest.raises(StoreConflict, match="plan identity"):
        store.register(changed, ExecutionProtocol(), code_commit=COMMIT, code_dirty=False)
    assert len(store.list_registrations()) == 1


def test_unsupported_schedule_never_registers(tmp_path):
    store = LocalKnowledgeStore(tmp_path)
    changed = plan().model_copy(update={"rebalance_every_days": 1})
    with pytest.raises(ValueError, match="holding_period_days"):
        store.register(changed, ExecutionProtocol(), code_commit=COMMIT, code_dirty=True)
    assert store.list_registrations() == []


def test_two_local_libraries_exchange_artifacts_results_and_decisions(tmp_path):
    a, reg, artifact = populate(tmp_path)
    package = export_package(a, reg.registration_id, tmp_path / "research.zip")
    b = LocalKnowledgeStore(tmp_path / "b")
    assert import_package(b, package) == reg
    assert b.records(reg.registration_id) == a.records(reg.registration_id)
    assert b.read_ref(artifact) == a.read_ref(artifact)
    assert import_package(b, package) == reg
    assert len(b.records(reg.registration_id)) == 3
    result = next(r for r in b.records(reg.registration_id) if r.kind == "outcome")
    assert result.payload["scenarios"][0]["bundle"]["result"]["is_mock"] is True
    assert result.payload["evidence_decision"]["verdict"] == "insufficient"
    assert (
        b.record_outcome(
            reg.registration_id,
            OUTCOME_ADAPTER.validate_python(result.payload),
            idempotency_key="execution-1",
        ).uri
        == "record:" + result.record_id
    )
    exported_again = export_package(b, reg.registration_id, tmp_path / "again.zip")
    with zipfile.ZipFile(package) as first, zipfile.ZipFile(exported_again) as second:
        assert {n: first.read(n) for n in first.namelist()} == {
            n: second.read(n) for n in second.namelist()
        }


def test_registered_only_package_can_be_extended_later(tmp_path):
    a = LocalKnowledgeStore(tmp_path / "a")
    reg = register(a)
    b = LocalKnowledgeStore(tmp_path / "b")
    import_package(b, export_package(a, reg.registration_id, tmp_path / "initial.zip"))
    a.record_outcome(reg.registration_id, outcome("failed"), idempotency_key="failure")
    import_package(b, export_package(a, reg.registration_id, tmp_path / "updated.zip"))
    assert len(b.records(reg.registration_id)) == 1


def test_invalid_package_hash_has_no_visible_database_changes(tmp_path):
    a, reg, _ = populate(tmp_path)
    package = export_package(a, reg.registration_id, tmp_path / "good.zip")
    bad = tmp_path / "bad.zip"
    rewrite(package, bad, lambda m: m.update({"plan.json": b"{}"}))
    b = LocalKnowledgeStore(tmp_path / "b")
    with pytest.raises(ValueError, match="hash mismatch"):
        import_package(b, bad)
    assert b.list_registrations() == []


def test_idempotency_conflict_rolls_back_entire_import(tmp_path):
    a, reg, _ = populate(tmp_path)
    package = export_package(a, reg.registration_id, tmp_path / "research.zip")
    b = LocalKnowledgeStore(tmp_path / "b")
    other = register(b, commit="b" * 40)
    b.record_outcome(other.registration_id, outcome("failed"), idempotency_key="execution-1")
    with pytest.raises(StoreConflict, match="idempotency"):
        import_package(b, package)
    assert b.list_registrations() == [other]
    assert len(b.records(other.registration_id)) == 1
    with pytest.raises(ValueError, match="unknown registration"):
        b.records(reg.registration_id)


def test_same_artifact_name_cannot_replace_history(tmp_path):
    a, reg, artifact = populate(tmp_path)
    path = tmp_path / "different.csv"
    path.write_bytes(b"changed")
    with pytest.raises(StoreConflict):
        a.add_artifact(reg.registration_id, path, name="daily.csv", media_type="text/csv")
    assert a.read_ref(artifact).startswith(b"date,nav")


@pytest.mark.parametrize("member", ["../escape", "C:/escape", "artifacts/../escape", "x\\y"])
def test_package_cannot_escape_store(tmp_path, member):
    a = LocalKnowledgeStore(tmp_path / "a")
    reg = register(a)
    package = export_package(a, reg.registration_id, tmp_path / "good.zip")
    bad = tmp_path / "bad.zip"
    rewrite(package, bad, lambda m: m.update({member: b"unsafe"}))
    b = LocalKnowledgeStore(tmp_path / "b")
    with pytest.raises(ValueError, match="unsafe"):
        import_package(b, bad)
    assert not (tmp_path / "escape").exists()
    assert b.list_registrations() == []


def test_unsupported_package_version_and_missing_files_are_rejected(tmp_path):
    a = LocalKnowledgeStore(tmp_path / "a")
    reg = register(a)
    package = export_package(a, reg.registration_id, tmp_path / "good.zip")

    def change(members):
        manifest = json.loads(members["manifest.json"])
        manifest["package_version"] = "future-v99"
        members["manifest.json"] = canonical(manifest)

    bad = tmp_path / "version.zip"
    rewrite(package, bad, change)
    b = LocalKnowledgeStore(tmp_path / "b")
    with pytest.raises(ValidationError):
        import_package(b, bad)
    missing = tmp_path / "missing.zip"
    rewrite(package, missing, lambda m: m.pop("plan.json"))
    with pytest.raises(ValueError, match="file list"):
        import_package(b, missing)
    assert b.list_registrations() == []


def test_valid_hashes_do_not_bypass_handoff_validation(tmp_path):
    a = LocalKnowledgeStore(tmp_path / "a")
    reg = register(a)
    a.record_outcome(reg.registration_id, outcome("failed"), idempotency_key="failure")
    package = export_package(a, reg.registration_id, tmp_path / "good.zip")

    def change(members):
        name = next(n for n in members if n.startswith("records/"))
        data = json.loads(members.pop(name))
        data["payload"]["plan_sha256"] = "0" * 64
        record = ArchivedRecord.create(
            reg.registration_id, data["kind"], data["logical_key"], data["payload"]
        )
        members[f"records/{record.record_id}.json"] = canonical(record)
        manifest = json.loads(members["manifest.json"])
        manifest["idempotency_keys"][0]["record_id"] = record.record_id
        members["manifest.json"] = canonical(manifest)

    bad = tmp_path / "semantic.zip"
    rewrite(package, bad, change, rehash=True)
    b = LocalKnowledgeStore(tmp_path / "b")
    with pytest.raises(InvalidResponse, match="registered plan"):
        import_package(b, bad)
    assert b.list_registrations() == []


def test_holdout_and_mock_acceptance_remain_locked(tmp_path):
    store = LocalKnowledgeStore(tmp_path)
    reg = register(store)
    data = outcome().model_dump(mode="json")
    data["split"] = "holdout"
    for scenario in data["scenarios"]:
        scenario["bundle"]["result"].update(
            split="holdout", period=plan().splits.holdout.model_dump(mode="json")
        )
    with pytest.raises(InvalidResponse, match="holdout is locked"):
        store.record_outcome(
            reg.registration_id, OUTCOME_ADAPTER.validate_python(data), idempotency_key="holdout"
        )
    result = outcome()
    ref = store.record_outcome(reg.registration_id, result, idempotency_key="valid-mock")
    decision = FinalResearchDecision(
        decision_id="accept",
        run_id=result.run_id,
        research_id=result.research_id,
        plan_id=result.plan_id,
        action="accept_candidate",
        rationale="Cannot accept mock.",
        review_record=None,
    )
    with pytest.raises(InvalidResponse, match="acceptance"):
        store.record_decision(
            reg.registration_id, decision, outcome_record_id=ref.uri[7:], idempotency_key="accept"
        )
    assert len(store.records(reg.registration_id)) == 1


def test_existing_export_is_not_overwritten_and_corrupt_blob_is_detected(tmp_path):
    a, reg, artifact = populate(tmp_path)
    output = tmp_path / "out.zip"
    output.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        export_package(a, reg.registration_id, output)
    assert output.read_bytes() == b"existing"
    (a.blobs / artifact.sha256).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="hash mismatch"):
        export_package(a, reg.registration_id, tmp_path / "corrupt.zip")
    assert not (tmp_path / "corrupt.zip").exists()


def test_concurrent_registration_and_writes_are_not_lost(tmp_path):
    a = LocalKnowledgeStore(tmp_path)
    b = LocalKnowledgeStore(tmp_path)

    def write(index):
        store = a if index % 2 else b
        reg = register(store)
        result = outcome("failed").model_copy(update={"run_id": f"attempt-{index}"})
        return store.record_outcome(
            reg.registration_id, result, idempotency_key=f"execution-{index}"
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        refs = list(executor.map(write, range(8)))
    reg = register(a)
    assert len(a.list_registrations()) == 1
    assert len(b.records(reg.registration_id)) == len(refs) == 8
    assert len(asyncio.run(a.search_development("DSL_INVALID"))) == 8
    assert a.read_ref(refs[0])


def test_future_database_schema_is_not_silently_reinitialized(tmp_path):
    store = LocalKnowledgeStore(tmp_path)
    register(store)
    with sqlite3.connect(store.database) as con:
        con.execute("PRAGMA user_version=99")
    with pytest.raises(ValueError, match="unsupported store schema"):
        LocalKnowledgeStore(tmp_path)


def test_duplicate_archive_members_and_symlinks_are_rejected(tmp_path):
    a = LocalKnowledgeStore(tmp_path / "a")
    reg = register(a)
    package = export_package(a, reg.registration_id, tmp_path / "good.zip")
    duplicate = tmp_path / "duplicate.zip"
    duplicate.write_bytes(package.read_bytes())
    with zipfile.ZipFile(duplicate, "a") as archive, pytest.warns(UserWarning):
        archive.writestr("plan.json", b"{}")
    b = LocalKnowledgeStore(tmp_path / "b")
    with pytest.raises(ValueError, match="duplicate"):
        import_package(b, duplicate)
    link = tmp_path / "link.zip"
    with zipfile.ZipFile(package) as original, zipfile.ZipFile(link, "w") as modified:
        for item in original.infolist():
            if item.filename == "plan.json":
                item.create_system = 3
                item.external_attr = 0o120777 << 16
            modified.writestr(item, original.read(item.filename))
    with pytest.raises(ValueError, match="symlinks"):
        import_package(b, link)
    assert b.list_registrations() == []


def test_declared_oversized_archive_is_rejected_before_read(tmp_path, monkeypatch):
    from execution_layer import packages

    a = LocalKnowledgeStore(tmp_path / "a")
    reg = register(a)
    package = export_package(a, reg.registration_id, tmp_path / "good.zip")
    monkeypatch.setattr(packages, "MAX_MEMBER_BYTES", 10)
    b = LocalKnowledgeStore(tmp_path / "b")
    with pytest.raises(ValueError, match="size limit"):
        import_package(b, package)
    assert b.list_registrations() == []
