import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    return subprocess.run(
        [sys.executable, "-m", "research_layer", "store", *map(str, args)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_cli_exchanges_failed_execution_between_two_workspaces(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    protocol = tmp_path / "protocol.json"
    assert run("protocol", "--output", protocol).returncode == 0
    registered = run(
        "register",
        "--store",
        a,
        "--plan",
        ROOT / "examples/experiment_plan.json",
        "--protocol",
        protocol,
        "--code-commit",
        "a" * 40,
        "--code-state",
        "dirty",
    )
    assert registered.returncode == 0, registered.stderr
    reg = json.loads(registered.stdout)["registration_id"]
    recorded = run(
        "outcome",
        "--store",
        a,
        "--registration",
        reg,
        "--file",
        ROOT / "examples/execution/failed.json",
        "--idempotency-key",
        "cli-failure",
    )
    assert recorded.returncode == 0, recorded.stderr
    package = tmp_path / "research.zip"
    assert run("export", "--store", a, "--registration", reg, "--output", package).returncode == 0
    assert run("import", "--store", b, "--file", package).returncode == 0
    assert run("import", "--store", b, "--file", package).returncode == 0
    shown = run("show", "--store", b, "--registration", reg)
    assert shown.returncode == 0, shown.stderr
    data = json.loads(shown.stdout)
    assert data["registration"]["code_dirty"] is True
    assert len(data["records"]) == 1
    assert data["records"][0]["payload"]["code"] == "DSL_INVALID"
    assert json.loads(run("list", "--store", b).stdout)[0]["registration_id"] == reg
    assert len(json.loads(run("search", "--store", b, "--query", "DSL_INVALID").stdout)) == 1


def test_protocol_export_is_exclusive_and_store_schema_export_is_available(tmp_path):
    protocol = tmp_path / "protocol.json"
    assert run("protocol", "--output", protocol).returncode == 0
    original = protocol.read_bytes()
    assert run("protocol", "--output", protocol).returncode == 1
    assert protocol.read_bytes() == original
    output = tmp_path / "schemas"
    result = run("schemas", "--output", output)
    assert result.returncode == 0, result.stderr
    assert {p.stem for p in output.glob("*.json")} == {
        "ExecutionProtocol.schema",
        "C6Protocol.schema",
        "MetricsProtocol.schema",
        "MetricAssessment.schema",
        "DataManifest.schema",
        "ImputationPolicy.schema",
        "Registration.schema",
        "ArchivedRecord.schema",
        "PackageManifest.schema",
    }
