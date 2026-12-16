import json
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from execution_layer.protocol import digest
from research_layer import factors
from research_layer.discovery.evaluation import file_sha256, write_json
from research_layer.discovery.pipeline_web import list_studies, study_detail
from research_layer.discovery.policy import DiscoveryPolicy
from research_layer.discovery.study import screen_shortlist
from research_layer.mining_admission import MAX_EXPRESSION_CHARS, admit


def release_study(
    tmp_path,
    *,
    validation=0.06,
    later=0.051,
    expression="rank(close/mean(close,20))",
    reviewed_floor=None,
):
    study = tmp_path / "study-example"
    policy = DiscoveryPolicy(
        horizon=20, min_rank_ic=reviewed_floor or 0.05, require_positive_net_return=True
    ).model_dump(mode="json")
    metrics = {
        "rank_ic": validation,
        "net_return": 0.02,
        "ic_ir": 0.3,
        "coverage": 1.0,
        "comparable": True,
        "ic_observations": 1,
        "annual_rank_ic": {"2020": validation},
    }
    candidate = {
        "candidate_id": "b1-c1-r1",
        "expression": expression,
        "control_expression": "rank(close)",
        "direction": 1,
        "theme": "Test theme",
        "benchmark_percentile": 75,
        "novelty_passed": True,
        "metrics": {"train": metrics, "validation": metrics},
    }
    checkout = {
        "policy": policy,
        "candidates": [candidate],
        "snapshot_id": "development-snapshot",
        "benchmark_id": "development-benchmark",
        "study_context": {"reviewed_rank_ic_floor": reviewed_floor} if reviewed_floor else {},
    }
    freeze_id = "release-" + digest(checkout)
    write_json(study / "release.json", {**checkout, "freeze_id": freeze_id})
    write_json(
        study / "final-test/report.json",
        {
            "freeze_id": freeze_id,
            "test_period": policy["test"],
            "study_context": {},
            "candidates": [
                {
                    "candidate_id": candidate["candidate_id"],
                    "expression": expression,
                    "direction": 1,
                    "snapshot_id": "later-snapshot",
                    "test_mark": "qualified",
                    "percentile": 75,
                    "metrics": {
                        "test": {**metrics, "rank_ic": later, "annual_rank_ic": {"2023": later}}
                    },
                }
            ],
        },
    )
    write_json(
        study / "execution/ledgers/b1-c1-r1/validation/ic.json",
        [
            {"date": "2020-01-02", "eligible": 500, "paired": 498, "rank_ic": validation},
        ],
    )
    write_json(study / "study.json", {"status": "development_complete"})
    write_json(study / "policy.json", policy)
    return study


def test_reviewed_admission_preserves_retention_and_marks_report(tmp_path):
    study = release_study(tmp_path, validation=0.04, later=0.028, reviewed_floor=0.025)
    library = tmp_path / "library.json"
    result = admit(study, library)
    assert len(result["admitted"]) == 1
    assert factors.load(library)["factors"][0]["provenance"]["reviewed_rank_ic_floor"] == 0.025

    other = tmp_path / "decayed"
    study = release_study(other, validation=0.062, later=0.027, reviewed_floor=0.025)
    result = admit(study, other / "library.json")
    assert not result["admitted"]
    assert "50%" in result["withheld"][0]["reason"]


def test_shortlist_screen_filters_measured_weak_signals():
    class Evaluator:
        def mask(self, phase):
            return None

        def signal(self, expression):
            return float(expression)

        def diagnostics(self, values, phase):
            return {"rank_ic": values if phase == "validation" else 0.02, "comparable": True}

    rows = [
        {"theme": "Weak", "expression": "0.01"},
        {"theme": "Strong", "expression": "0.04"},
    ]
    selected, checked = screen_shortlist(
        rows, Evaluator(), DiscoveryPolicy(min_rank_ic=0.025), {}, {}
    )
    assert selected == [rows[1]]
    assert [row["status"] for row in checked] == ["metric_rejected", "eligible"]
    selected, checked = screen_shortlist(
        rows,
        Evaluator(),
        DiscoveryPolicy(min_rank_ic=0.025, min_percentile=50),
        {},
        {},
        validation_baselines=[0.02, 0.05, 0.06],
    )
    assert not selected
    assert checked[1]["benchmark_percentile"] == pytest.approx(100 / 3)
    assert "benchmark percentile" in checked[1]["reason"]


def test_market_cap_scope_has_separate_policy_and_factor_identity():
    baseline = DiscoveryPolicy(horizon=20)
    restricted = DiscoveryPolicy(horizon=20, market_cap_min_rank=0.4)
    assert "market_cap_min_rank" not in baseline.model_dump(mode="json")
    assert restricted.model_dump(mode="json")["market_cap_min_rank"] == 0.4
    assert restricted.policy_id != baseline.policy_id
    broad = factors.factor_id("rank(close)", "positive", 20)
    subset = factors.factor_id("rank(close)", "positive", 20, market_cap_min_rank=0.4)
    assert broad != subset


def test_admit_generates_existing_factor_report_with_audit_and_is_idempotent(tmp_path):
    study = release_study(tmp_path)
    library = tmp_path / "factors.json"
    admission = admit(study, library)
    assert len(admission["admitted"]) == 1
    assert not admission["withheld"]
    saved = factors.load(library)["factors"][0]
    before = library.read_bytes()
    assert admit(study, library) == admission
    assert library.read_bytes() == before
    assert saved["metrics"]["rank_ic"] == 0.06
    assert saved["windows"]["decay"]["rank_ic"] == 0.051
    assert saved["provenance"]["engine"] == "discovery-c6-c7"
    assert saved["diagnostics"]["monthly_ic"][0]["rank_ic"] == 0.06
    assert saved["quantile_mean_returns"] is None
    projected = study_detail(tmp_path, study.name)["candidates"][0]
    assert projected["decision"] == "admitted"
    assert projected["factor_id"] == saved["factor_id"]


def test_full_alpha101_admits_unretained_versions_using_only_two_thresholds(tmp_path):
    study = release_study(tmp_path)
    library = tmp_path / "factors.json"
    release = json.loads((study / "release.json").read_bytes())
    release.pop("freeze_id")
    candidate = release["candidates"].pop()
    benchmark = {
        "benchmark_id": release["benchmark_id"],
        "rows": [
            {
                "factor_id": f"alpha{i:03}",
                "status": "included",
                "metrics": {"validation": {"rank_ic": i / 10_000}},
            }
            for i in range(1, 102)
        ],
    }
    write_json(study / "benchmark.json", benchmark)
    release["benchmark_sha256"] = file_sha256(study / "benchmark.json")
    write_json(study / "release.json", {**release, "freeze_id": "release-" + digest(release)})
    hashes = {}
    for index, (score, similarity) in enumerate(
        [(0.0051, 0.5999), (0.0051, 0.60), (0.0050, 0.20)], 1
    ):
        key = f"b1-c{index}-r1"
        row = {
            **candidate,
            "candidate_id": key,
            "expression": f"rank(close+{index})",
            "benchmark_id": release["benchmark_id"],
            "snapshot_id": release["snapshot_id"],
            "quality": {"passed": False},
            "metrics": {"validation": {"rank_ic": score, "net_return": -0.02, "comparable": False}},
            "similarity": {"alpha001": {"value": similarity, "comparable": True}},
        }
        filename = f"results/{key}.json"
        write_json(study / filename, row)
        hashes[filename] = file_sha256(study / filename)
    with zipfile.ZipFile(study / "research-evidence.zip", "w") as archive:
        archive.writestr("manifest.json", json.dumps(hashes))

    result = admit(study, library)
    assert [row["candidate_id"] for row in result["admitted"]] == ["b1-c1-r1"]
    assert len(result["withheld"]) == 2
    saved = factors.load(library)["factors"][0]
    assert saved["metrics"]["net_return"] == -0.02
    assert saved["provenance"]["alpha101_admission"]["validation_percentile"] == 50.0
    assert "decay" not in saved["windows"]
    assert admit(study, library) == result
    projected = study_detail(tmp_path, study.name, library)
    assert projected["candidates"][0]["decision"] == "admitted"
    assert projected["batch_progress"]["qualified"] == 1


@pytest.mark.parametrize(
    ("validation", "later", "expression", "reason"),
    [
        (0.12, 0.055, "rank(close)", "50%"),
        (0.06, -0.01, "rank(close)", "zero or below"),
        (0.06, 0.06, "x" * (MAX_EXPRESSION_CHARS + 1), "429 characters"),
        (0.06, 0.04, "rank(close)", "frozen study gates"),
    ],
)
def test_admission_enforces_decay_formula_and_frozen_gates(
    tmp_path, validation, later, expression, reason
):
    study = release_study(tmp_path, validation=validation, later=later, expression=expression)
    library = tmp_path / "factors.json"
    result = admit(study, library)
    assert not result["admitted"] and reason in result["withheld"][0]["reason"]
    assert not library.exists()


def test_parallel_selector_includes_queued_lanes_before_artifacts_exist(tmp_path):
    root = tmp_path / "studies"
    for i in (1, 2):
        identity = f"study-lane-{i}"
        write_json(
            tmp_path / "jobs" / f"{identity}.json",
            {
                "id": identity,
                "campaign": "trial",
                "lane": f"lane-{i}",
                "status": "queued",
                "target": 0.05,
                "horizon": 20,
            },
        )
    assert len(list_studies(root)["studies"]) == 2
    detail = study_detail(root, "study-lane-1")
    assert detail["status"] == "queued" and detail["horizon"] == 20
    assert not detail["candidates"]


def test_parallel_library_writes_keep_distinct_factors(tmp_path):
    library = tmp_path / "factors.json"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda i: factors.add(library, {"factor_id": str(i)}), range(12)))
    assert all(created for _, created in results)
    assert len(factors.load(library)["factors"]) == 12
