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
                    "candidate_id",
                    "study_id",
                    "mechanism",
                    "theme",
                    "status",
                    "horizon",
                    "research_as_of",
                    "entry_id",
                    "development_as_of",
                    "evaluation_policy_id",
                    "benchmark_id",
                    "control_expression",
                    "source_factor_ids",
                    "parent_factor_id",
                    "change_rationale",
                    "falsification",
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
                    "batch_redundancy",
                    "unsupported",
                    "research_feedback",
                )
                if k in row
            }
            clean["metrics"] = {
                k: v for k, v in row.get("metrics", {}).items() if k in {"train", "validation"}
            }
            if pair := row.get("paired_rank_ic"):
                clean["paired_rank_ic"] = {
                    k: pair[k] for k in ("direction", "direction_source", "validation") if k in pair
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


def research_feedback(row, *, min_coverage=0.95, min_date_fraction=0.90):
    """Summarize development evidence by outcome and its observed restrictions."""
    context = row.get("experience", {}).get("context", {})
    pair = row.get("paired_rank_ic", {}).get("validation", {})
    tags = []
    result = {"horizon": row.get("horizon") or context.get("horizon"), "tags": tags}
    status = row.get("status")
    observed = row.get("novelty_observation", {})
    if (
        status == "redundant"
        or row.get("novelty_passed") is False
        or observed.get("status") == "would_block"
    ):
        tags.append("redundant")
        nearest = row.get("benchmark_comparison", {})
        result["reference_id"] = (
            row.get("batch_redundancy", {}).get("peer")
            or nearest.get("nearest_reference_id")
            or observed.get("reference_id")
        )
    if row.get("quality", {}).get("passed") is False or status == "metric_rejected":
        tags.append("metric_rejected")
    if status == "insufficient":
        tags.append("insufficient_evidence")
    if not pair:
        delta = row.get("experience", {}).get("effects", {}).get("validation", {}).get("rank_ic")
        if delta is not None:
            result["independent_delta_rank_ic"] = delta
            if delta < -1e-12:
                tags.append("independent_control_better")
            elif delta > 1e-12:
                tags.append("independent_primary_better")
        return result

    years = {
        year: values["delta_rank_ic"]
        for year, values in pair.get("annual", {}).items()
        if values.get("delta_rank_ic") is not None
    }
    delta = pair.get("delta_rank_ic")
    result.update(paired_delta_rank_ic=delta, annual_delta_rank_ic=years)
    coverage = pair.get("min_coverage")
    adequate = (
        delta is not None
        and coverage is not None
        and coverage >= min_coverage
        and pair["observations"] >= pair["eligible_dates"] * min_date_fraction
    )
    if not adequate:
        tags.append("insufficient_paired_coverage")
    elif delta < -1e-12:
        tags.append("control_better")
    elif delta > 1e-12:
        tags.append("positive_increment")
    else:
        tags.append("no_increment")
    positive_years = {year: score for year, score in years.items() if score > 1e-12}
    if len(years) > 1 and positive_years:
        strongest = max(positive_years, key=positive_years.get)
        if positive_years[strongest] >= 0.75 * sum(positive_years.values()):
            tags.append("increment_concentrated")
            result["strongest_year"] = strongest
    return result


def research_question(tags):
    questions = (
        ("redundant", "What different input or mechanism could change which stocks rank highest?"),
        ("insufficient_paired_coverage", "Which input or condition reduces the shared sample?"),
        ("insufficient_evidence", "Which evidence or capability must be repaired before testing?"),
        ("control_better", "Can the added term be removed or justified by a testable condition?"),
        ("no_increment", "Which single change could add information beyond the simple control?"),
        ("increment_concentrated", "What mechanism could persist outside the strongest year?"),
        ("metric_rejected", "Which change could improve validation against the benchmark?"),
        ("positive_increment", "Which part of the observed increment could transfer to this idea?"),
        ("independent_control_better", "Does the control still win at one shared direction?"),
        ("independent_primary_better", "Does the advantage persist at one shared direction?"),
    )
    return next((question for tag, question in questions if tag in tags), None)


def history_case(row):
    if not row:
        return None
    facts = row["research_feedback"]
    comparison = row.get("benchmark_comparison") or {}
    pair = row.get("paired_rank_ic") or {}
    # A batch peer can differ from the nearest reference used during C7 evaluation.
    if row.get("batch_redundancy"):
        similarity = row["batch_redundancy"].get("value")
    elif facts.get("reference_id") == comparison.get("nearest_reference_id"):
        similarity = (comparison.get("nearest_training_similarity") or {}).get("value")
    else:
        similarity = None
    body = {
        key: row[key]
        for key in (
            "study_id",
            "candidate_id",
            "entry_id",
            "expression",
            "control_expression",
            "mechanism",
            "status",
            "change_rationale",
        )
        if key in row
    }
    body["research_feedback"] = {
        **{
            key: facts[key]
            for key in (
                "tags",
                "horizon",
                "reference_id",
                "paired_delta_rank_ic",
                "annual_delta_rank_ic",
                "strongest_year",
                "independent_delta_rank_ic",
            )
            if key in facts
        },
        "paired_direction": pair.get("direction"),
        "paired_direction_source": pair.get("direction_source"),
        "paired_dates": (pair.get("validation") or {}).get("observations"),
        "reference_similarity": similarity,
    }
    body["next_question"] = research_question(facts["tags"])
    return {"evidence_id": "evidence-" + digest(body)[:24], **body}


def retrieve(seed, snapshot, benchmark, *, horizon=None):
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
    stopwords = {"a", "an", "and", "by", "for", "in", "of", "on", "that", "the", "to", "with"}
    ranked = []
    for row in snapshot["records"]:
        if (
            row.get("phase", "development") != "development"
            or row.get("status") == "technical_failure"
        ):
            continue
        evidence = row.get("research_feedback")
        if not isinstance(evidence, dict) or not isinstance(evidence.get("tags"), list):
            evidence = research_feedback(row)
        tags = evidence["tags"]
        term_overlap = (tokens - stopwords) & set(
            re.findall("[a-z]+", f"{row.get('mechanism', '')} {row.get('theme', '')}".lower())
        )
        measured_horizon = evidence.get("horizon")
        if (
            not tags
            or not term_overlap
            or (horizon is not None and measured_horizon not in (None, horizon))
        ):
            continue
        rank = (
            measured_horizon is not None and measured_horizon == horizon,
            len(term_overlap),
            "redundant" in tags,
        )
        ranked.append((rank, {**row, "research_feedback": evidence}))
    ranked.sort(key=lambda item: item[0], reverse=True)
    positive_tags = {"positive_increment", "independent_primary_better"}
    better = next(
        (
            row
            for tag in ("positive_increment", "independent_primary_better")
            for _, row in ranked
            if tag in row["research_feedback"]["tags"]
            and not (
                set(row["research_feedback"]["tags"]) - positive_tags - {"increment_concentrated"}
            )
        ),
        None,
    )
    failure = next(
        (
            row
            for _, row in ranked
            if set(row["research_feedback"]["tags"]) - positive_tags and row is not better
        ),
        None,
    )
    training = {r["factor_id"]: r.get("metrics", {}).get("train") for r in benchmark["rows"]}
    refs = [
        {**c, "training_diagnostics": training.get(c["factor_id"])} for c in (related, different)
    ]
    return {
        "references": refs,
        "failure": failure,
        "experience": better,
        "snapshot_test_visible": False,
    }
