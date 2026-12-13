"""Bounded role handoffs derived from complete, separately archived research evidence."""

from .memory import history_case, research_question

POLICY_KEYS = (
    "horizon",
    "signal_lag",
    "cost_bps",
    "warmup_sessions",
    "market_cap_min_rank",
    "min_percentile",
    "min_rank_ic",
    "require_positive_net_return",
    "similarity_limit",
    "min_daily_coverage",
    "require_rank_ic_coverage",
)
METRIC_KEYS = ("rank_ic", "net_return", "turnover", "coverage", "comparable")
DESIGN_KEYS = (
    "expression",
    "control_expression",
    "mechanism",
    "change_rationale",
    "expected_improvement",
    "comparison_direction",
    "falsification",
    "source_factor_ids",
)


def select(source, keys):
    return {key: source[key] for key in keys if key in source}


def measured_summary(row):
    result = select(
        row,
        (
            "candidate_id",
            "parent_factor_id",
            "status",
            "error",
            *DESIGN_KEYS,
            "quality",
            "benchmark_percentile",
            "novelty_passed",
            "unsupported",
            "c1_rationale",
            "unresolved",
            "challenge",
            "defense",
            "design_review",
        ),
    )
    for label, report in (("primary", row), ("control", row.get("ablation", {}))):
        metrics = report.get("metrics", {})
        if metrics:
            result[label] = {
                phase: select(metrics[phase], METRIC_KEYS)
                for phase in ("train", "validation")
                if phase in metrics
            }
    comparison = row.get("benchmark_comparison")
    if comparison:
        result["validation_rank_ic_comparison"] = {
            "train_selected_baseline_id": comparison["strong_baseline_id"],
            "primary_minus_baseline": comparison["delta_validation_rank_ic"],
        }
        result["nearest_training_reference"] = {
            "reference_id": comparison["nearest_reference_id"],
            **comparison["nearest_training_similarity"],
        }
    effects = row.get("experience", {}).get("effects")
    if effects:
        result["independently_oriented_primary_minus_control"] = effects
    pair = row.get("paired_rank_ic")
    if pair:
        result["matched_rank_ic"] = select(
            pair,
            (
                "direction",
                "direction_source",
                "primary_strategy_direction",
                "control_strategy_direction",
                "validation",
            ),
        )
        result["matched_rank_ic"]["strategy_direction_alignment"] = {
            leg: pair["direction"] == pair[f"{leg}_strategy_direction"]
            if pair.get(f"{leg}_strategy_direction") is not None
            else None
            for leg in ("primary", "control")
        }
    if feedback := row.get("research_feedback"):
        result["research_feedback"] = feedback
        result["next_question"] = research_question(feedback["tags"])
    diagnostic = row.get("candidate_diagnostics", {})
    if diagnostic.get("status") == "measured":
        result["candidate_diagnostics"] = {
            "strategy_direction": diagnostic["direction"],
            "quintile_excess_returns": [
                group["mean_excess"] for group in diagnostic["quintiles"]["groups"]
            ],
            "quintile_dates_by_group_count": diagnostic["quintiles"]["dates_by_group_count"],
            "horizon_rank_ic": diagnostic["holding_periods"]["periods"],
            "size_rank_ic": {
                group["group"]: group["rank_ic"] for group in diagnostic["market_cap"]
            },
            "simple_baseline": select(
                diagnostic["simple_baseline"], ("id", "delta_rank_ic", "observations")
            ),
            "parameter_rank_ic": {
                str(variant["window"]): variant["rank_ic"]
                for variant in (diagnostic["parameter_sensitivity"] or {}).get("variants", ())
            },
        }
    return result


def retrieved_summary(retrieved):
    references = []
    for ref in retrieved["references"]:
        card = select(ref, ("factor_id", "status", "exclusion_reasons", "input_basis"))
        card["formula"] = ref.get("expression") or ref.get("original_formula")
        if ref.get("training_diagnostics"):
            card["train"] = select(ref["training_diagnostics"], METRIC_KEYS)
        references.append(card)
    failure = retrieved.get("failure")
    experience = retrieved.get("experience")
    return {
        "references": references,
        "failure": history_case(failure),
        "experience": history_case(experience),
    }


def compact_payload(operation, payload):
    suffix = operation.removeprefix("discovery_")
    shared = select(
        payload,
        (
            "candidate_id",
            "candidate_slot",
            "slot",
            "stage",
            "revision",
            "remaining_revisions",
            "idea_source",
        ),
    )
    if suffix in {"scope", "seed", "propose", "challenge", "design"}:
        shared.update(select(payload, ("research_theme", "max_expression_chars")))
    if suffix == "propose" and "max_expression_chars" in shared:
        shared["formula_requirements"] = (
            "Use a few interpretable terms. Apply the character limit to each formula."
        )
    if "policy" in payload and suffix in {
        "scope",
        "seed",
        "propose",
        "challenge",
        "design",
        "review",
    }:
        shared["policy"] = select(payload["policy"], POLICY_KEYS)
    design_review = suffix == "review" and payload.get("stage") == "design"
    if suffix in {"scope", "seed", "propose", "challenge", "design"} or design_review:
        evidence = payload.get("data_evidence", {})
        shared["available_fields"] = evidence.get("available_fields", [])
        if suffix in {"scope", "propose", "challenge"}:
            shared["data_limitations"] = evidence.get("limitations", [])
    if suffix in {"propose", "challenge", "design"}:
        shared.update(select(payload, ("operators", "capabilities")))
    if design_review and "capabilities" in payload:
        shared["capability_ids"] = list(payload["capabilities"])
    if suffix == "scope" and "policy" in payload:
        shared["windows"] = {
            phase: select(payload["policy"][phase], ("start", "end"))
            for phase in ("train", "validation")
        }
    role_keys = {
        "scope": (),
        "seed": ("scope", "prior_themes", "current_batch_themes", "training_theme"),
        "knowledge": ("seed", "simple_baselines"),
        "propose": ("seed", "knowledge"),
        "challenge": ("knowledge", "frozen_hypothesis"),
        "defense": ("challenge", "knowledge"),
        "design": ("ruling", "diagnostic_registration"),
        "review": ("challenge", "defense"),
    }
    shared.update(select(payload, role_keys[suffix]))
    if "proposal" in payload:
        shared["proposal"] = select(payload["proposal"], DESIGN_KEYS)
    if suffix in {"knowledge", "propose"} and payload.get("training_prior"):
        shared["training_prior"] = select(
            payload["training_prior"],
            (
                "theme",
                "expression",
                "control_expression",
                "training_fold_rank_ic",
                "forward_training_fold_rank_ic",
                "historical_reference",
                "validation_informed_round",
                "mechanism",
                "ablation",
            ),
        )
    if suffix in {"challenge", "defense", "design"} or design_review:
        if payload.get("training_prior"):
            shared["registration_frozen"] = True
    if suffix == "design" and "mechanism" in payload.get("training_prior", {}):
        shared["registration_preapproved"] = True
    if suffix == "challenge" and "mechanism" in payload.get("training_prior", {}):
        shared["issue_limit"] = 2
    if suffix == "knowledge":
        shared["retrieved"] = retrieved_summary(payload["retrieved"])
    if suffix == "propose":
        refs = retrieved_summary(payload["retrieved"])
        shared["allowed_source_factor_ids"] = [ref["factor_id"] for ref in refs["references"]]
        cited = set(payload["knowledge"]["reference_ids"])
        for ref in refs["references"]:
            if ref["factor_id"] not in cited:
                ref.pop("train", None)
        shared["retrieved"] = refs
        shared["feedback"] = (
            measured_summary(payload["feedback"]) if payload.get("feedback") else None
        )
    if suffix == "review" and "result" in payload:
        shared["result"] = measured_summary(payload["result"])
    return shared
