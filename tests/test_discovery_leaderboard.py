import pytest

from research_layer.discovery.evaluation import percentile, write_json
from research_layer.discovery.leaderboard import build_leaderboard, comparison
from research_layer.discovery.policy import DiscoveryPolicy


def test_strict_wins_and_ties_are_not_conflated_with_percentile():
    baseline = [("a", 1), ("b", 2), ("c", 2), ("d", 4)]
    result = comparison(2, baseline)
    assert result["beats"] == 1 and result["ties"] == 2
    assert result["beaten_factor_ids"] == ["a"]
    assert result["percentile"] == percentile(2, [1, 2, 2, 4]) == 50


@pytest.mark.parametrize(
    "score,baseline", [(float("nan"), [("a", 1)]), (2, [("a", 1), ("b", None)]), (1, [])]
)
def test_incomplete_comparisons_do_not_silently_drop_baselines(score, baseline):
    result = comparison(score, baseline)
    assert result["comparable"] is False and result["beats"] is None


def test_restored_attempts_are_deduplicated_and_legacy_test_ids_resolved(tmp_path):
    artifacts = tmp_path / "artifacts"
    policy = DiscoveryPolicy().model_dump(mode="json")
    baselines = [
        {
            "factor_id": f"alpha00{i}",
            "expression": f"close+{i}",
            "status": "included",
            "metrics": {p: {"rank_ic": score, "comparable": True} for p in ("train", "validation")},
        }
        for i, score in [(1, 0.01), (2, 0.03)]
    ]

    def factor(candidate, score):
        return {
            "candidate_id": candidate,
            "expression": "close",
            "control_expression": "open",
            "status": "eligible",
            "mechanism": "Synthetic hypothesis.",
            "metrics": {
                p: {"rank_ic": score, "net_return": -0.02, "comparable": True}
                for p in ("train", "validation")
            },
            "similarity": {"alpha001": {"value": 0.2, "comparable": True}},
        }

    for name in ("a", "b"):
        directory = artifacts / "discovery/studies" / name
        write_json(directory / "benchmark.json", {"rows": baselines})
        write_json(directory / "results/b1-c1-r1.json", factor("b1-c1-r1", 0.02))
    write_json(artifacts / "discovery/studies/b/results/b1-c2-r1.json", factor("b1-c2-r1", 0.04))
    test = {
        "study_context": {"independent_final_test": False},
        "baselines": [
            {
                "expression": b["expression"],
                "metrics": {
                    "test": {"rank_ic": b["metrics"]["train"]["rank_ic"], "comparable": True}
                },
            }
            for b in baselines
        ],
        "candidates": [
            {
                "candidate_id": "b1-c2-r1",
                "test_mark": "qualified",
                "metrics": {"test": {"rank_ic": 0.03, "net_return": -0.01, "comparable": True}},
            }
        ],
    }
    studies = [
        {"study_id": "a", "policy": policy, "state": {"accepted": []}},
        {
            "study_id": "b",
            "policy": policy,
            "continuation": {"source_study": "a"},
            "state": {"accepted": [{"candidate_id": "b1-c2-r1"}]},
            "test": test,
        },
    ]
    review = {
        "original_study": "a",
        "new_policy": policy,
        "development_numeric_screen": [{"candidate_id": "b1-c1-r1", "new_numeric_eligible": True}],
    }
    result = build_leaderboard(artifacts, studies, [review])
    assert len(result["rows"]) == 2
    selected, pending = result["rows"]
    assert selected["candidate_id"] == "b1-c2-r1"
    assert selected["development_status"] == "development_selected"
    assert selected["comparison"]["validation"]["beats"] == 2
    assert selected["comparison"]["test"]["beats"] == 1
    assert selected["comparison"]["test"]["ties"] == 1
    assert selected["comparison"]["test"]["percentile"] == 75
    assert selected["evaluation_context"]["independent_final_test"] is False
    assert pending["retrospective_screen"]["numeric_eligible"] is True
    assert pending["development_status"] == "numeric_eligible"
    assert pending["test_mark"] == "not_evaluated"
