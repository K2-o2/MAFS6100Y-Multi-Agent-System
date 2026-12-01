"""Append-only C8 research records and immutable, phase-filtered batch snapshots."""

import json
import re
import sqlite3
from pathlib import Path

from execution_layer.protocol import canonical, digest

from .catalogue import OBSERVED, cards
from .evaluation import write_json


class Memory:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "discovery.sqlite3"
        with self.connect() as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )

    def connect(self):
        return sqlite3.connect(self.database)

    def append(self, body):
        key = "record-" + digest(body)
        with self.connect() as c:
            c.execute("INSERT OR IGNORE INTO records VALUES (?,?)", (key, canonical(body).decode()))
        return key

    def records(self):
        with self.connect() as c:
            result = []
            for key, payload in c.execute("SELECT id,payload FROM records ORDER BY id"):
                row = json.loads(payload)
                if key != "record-" + digest(row):
                    raise ValueError("memory record integrity failure")
                result.append(row)
            return result

    def snapshot(self, batch, initial=()):
        # Never include final-test records, even when a study is inspected after release.
        rows = [
            r
            for r in self.records()
            if r.get("phase") == "development" and r.get("batch", 0) < batch
        ]
        for row in initial:
            if row.get("phase", "development") != "development":
                continue
            clean = {
                k: row[k]
                for k in (
                    "expression",
                    "mechanism",
                    "status",
                    "research_as_of",
                    "entry_id",
                    "development_as_of",
                    "evaluation_policy_id",
                    "benchmark_id",
                    "control_expression",
                    "source_factor_ids",
                    "parent_factor_id",
                    "change_rationale",
                    "rationale",
                    "unresolved",
                    "error",
                    "challenge",
                    "defense",
                    "design_review",
                    "quality",
                    "benchmark_percentile",
                    "novelty_passed",
                    "benchmark_comparison",
                    "unsupported",
                )
                if k in row
            }
            clean["metrics"] = {
                k: v for k, v in row.get("metrics", {}).items() if k in {"train", "validation"}
            }
            if row.get("experience"):
                experience = row["experience"]
                clean["experience"] = {k: v for k, v in experience.items() if k != "effects"}
                clean["experience"]["effects"] = {
                    k: v
                    for k, v in experience.get("effects", {}).items()
                    if k in {"train", "validation"}
                }
            rows.append(clean)
        body = {"batch": batch, "records": rows, "test_visible": False}
        key = "memory-" + digest(body)
        path = self.root / "snapshots" / (key + ".json")
        if path.exists() and json.loads(path.read_bytes()) != body:
            raise ValueError("memory snapshot identity conflict")
        write_json(path, body)
        return key, body


def retrieve(seed, snapshot, benchmark):
    tokens = set(re.findall("[a-z]+", (seed["mechanism"] + " " + seed["theme"]).lower()))
    if benchmark.get("reference_set") == "target-controls-v1":
        available = [
            {
                **r,
                "number": index,
                "family": "price_level"
                if r["factor_id"] in {"ref-price", "ref-size"}
                else "price_path",
            }
            for index, r in enumerate(benchmark["rows"])
            if r["status"] == "included"
        ]
    else:
        available = cards(
            benchmark.get("data_profile", OBSERVED), benchmark.get("classification_fields")
        )

    def score(c):
        formula = (c["expression"] or c["original_formula"]).lower()
        tags = set(re.findall("[a-z]+", formula))
        if "volume" in tags:
            tags.update({"liquidity", "activity"})
        if tags & {"std", "stddev"}:
            tags.update({"volatility", "risk"})
        if tags & {"ret", "returns", "delta"}:
            tags.update({"reversal", "momentum", "returns"})
        return len(tokens & tags), c["status"] == "implemented"

    ordered = sorted(available, key=lambda c: (score(c), -c["number"]), reverse=True)
    related = ordered[0]
    different = next((c for c in ordered if c["family"] != related["family"]), ordered[-1])
    # Technical errors are tool feedback; they do not count as evidence against a mechanism.
    failures = [
        r
        for r in snapshot["records"]
        if r.get("status") in {"metric_rejected", "insufficient", "redundant"}
    ]
    failure = max(
        failures,
        key=lambda r: len(tokens & set(str(r.get("mechanism", "")).lower().split())),
        default=None,
    )
    training = {r["factor_id"]: r.get("metrics", {}).get("train") for r in benchmark["rows"]}
    refs = [
        {**c, "training_diagnostics": training.get(c["factor_id"])} for c in (related, different)
    ]
    successes = [r for r in snapshot["records"] if r.get("experience")]
    experience = max(
        successes,
        key=lambda r: len(tokens & set(r.get("mechanism", "").lower().split())),
        default=None,
    )
    return {
        "references": refs,
        "failure": failure,
        "experience": experience.get("experience") if experience else None,
        "snapshot_test_visible": False,
    }
