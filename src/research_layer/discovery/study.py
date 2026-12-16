"""Three-batch C1--C8 discovery; a separate immutable release controls final evaluation."""

import ast
import asyncio
import hashlib
import json
import zipfile
from pathlib import Path

import numpy as np

from execution_layer.protocol import digest
from research_layer.factor_admission import (
    ALPHA101_ADMISSION_RULE,
    ALPHA101_MAX_SIMILARITY,
    ALPHA101_MIN_PERCENTILE,
    alpha101_checks,
    full_alpha101,
    maximum_training_similarity,
)
from research_layer.runtime import (
    AgentRuntime,
    AuditLog,
    BudgetExceeded,
    InvalidResponse,
    RunLimits,
    TransientProviderError,
    TruncatedResponse,
)

from .agents import DiscoveryAgents, unresolved_design_issues
from .contracts import (
    Challenge,
    Defense,
    Design,
    IndependentSeed,
    Knowledge,
    Proposal,
    Review,
    Scope,
    Seed,
)
from .diagnostics import (
    SIMPLE_BASELINES,
    candidate_diagnostics,
    parameter_neighbors,
    simple_baseline_for,
)
from .engine import ARITY, FIELDS, compile_expression, ranks
from .evaluation import (
    Evaluator,
    compare_validation_portfolios,
    file_sha256,
    observe_training_duplicates,
    percentile,
    quality,
    similarity,
    write_json,
)
from .memory import Memory, research_feedback, retrieve
from .policy import CAPABILITIES, OHLC4_FLAT_ZERO, OHLC4_PROFILES, DiscoveryPolicy

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION_VERSION = "discovery-routing-v7"


def load_benchmark(root, *, require_threshold=True):
    root = Path(root)
    b = json.loads((root / "benchmark.json").read_bytes())
    body = {k: v for k, v in b.items() if k != "integrity_sha256"}
    if b.get("integrity_sha256") != digest(body):
        raise ValueError("benchmark result integrity failure")
    p = DiscoveryPolicy.model_validate_json((root / "policy.json").read_bytes())
    if p.model_copy(update={"similarity_limit": None}).policy_id != b["policy_id"]:
        raise ValueError("benchmark evaluation policy changed")
    if require_threshold and (
        not (root / "threshold.json").is_file() or p.similarity_limit is None
    ):
        raise ValueError("freeze similarity threshold after reviewing training calibration")
    if require_threshold:
        threshold = json.loads((root / "threshold.json").read_bytes())
        if (
            threshold["similarity_limit"] != p.similarity_limit
            or threshold["benchmark_id"] != b["benchmark_id"]
        ):
            raise ValueError("threshold freeze changed")
        if (
            threshold["calibration_sha256"]
            != hashlib.sha256((root / "calibration.json").read_bytes()).hexdigest()
        ):
            raise ValueError("training calibration changed")
    for name, sha in json.loads((root / "signal-hashes.json").read_bytes()).items():
        if file_sha256(root / name) != sha:
            raise ValueError("benchmark signal integrity failure")
    return b, p


def freeze_threshold(root, limit):
    root = Path(root)
    b, p = load_benchmark(root, require_threshold=False)
    if not (root / "calibration.json").is_file() or (root / "threshold.json").exists():
        raise ValueError("calibration required; threshold freeze is exclusive")
    frozen = p.model_copy(update={"similarity_limit": limit})
    frozen = DiscoveryPolicy.model_validate(frozen.model_dump())
    write_json(
        root / "threshold.json",
        {
            "benchmark_id": b["benchmark_id"],
            "similarity_limit": limit,
            "calibration_sha256": hashlib.sha256(
                (root / "calibration.json").read_bytes()
            ).hexdigest(),
        },
    )
    write_json(root / "policy.json", frozen.model_dump(mode="json"))
    return frozen


def fingerprint(expression):
    return digest(ast.dump(compile_expression(expression).tree, include_attributes=False))


def select_batch(candidates, accepted, load_signal, train_mask, policy):
    chosen, decisions = [], []
    for item in sorted(
        candidates, key=lambda c: (-c["metrics"]["validation"]["rank_ic"], c["candidate_id"])
    ):
        blocked = None
        for peer in [*accepted, *chosen]:
            relation = similarity(load_signal(item), load_signal(peer), train_mask, policy)
            if not relation["comparable"] or relation["value"] >= policy.similarity_limit:
                blocked = {"peer": peer["candidate_id"], **relation}
                break
        if blocked is None:
            chosen.append(item)
        decisions.append(
            {
                "candidate_id": item["candidate_id"],
                "selected": blocked is None,
                "redundancy": blocked,
            }
        )
    return chosen, decisions


def record_paired_evidence(row, registration, proposal, values, control_values, evaluator):
    key = row["candidate_id"]
    control = row["ablation"]
    direction = registration["direction"] or row["direction"]
    row["paired_rank_ic"] = {
        **registration,
        "direction": direction,
        "primary_strategy_direction": row["direction"],
        "control_strategy_direction": control["direction"],
        **{
            phase: evaluator.paired_rank_ic(
                values, control_values, direction=direction, phase=phase
            )
            for phase in ("train", "validation")
        },
    }
    row["paired_portfolio"] = compare_validation_portfolios(
        evaluator, (row, values), (control, control_values), direction=direction, identity=key
    )
    effects = {}
    for phase in ("train", "validation"):
        effects[phase] = {}
        for metric in ("rank_ic", "net_return", "turnover"):
            primary = row["metrics"][phase].get(metric)
            ablation = control["metrics"][phase].get(metric)
            effects[phase][metric] = (
                primary - ablation if primary is not None and ablation is not None else None
            )
    row["experience"] = {
        "context": {
            "snapshot_id": row["snapshot_id"],
            "horizon": evaluator.policy.horizon,
            "cost_bps": evaluator.policy.cost_bps,
        },
        "problem": proposal.expected_improvement,
        "intervention": proposal.change_rationale,
        "evidence_run_ids": [key, key + "-control"],
        "confidence": "single_paired_comparison",
        "limitations": ["Descriptive comparison; not a causal mechanism test."],
        "effects": effects,
    }


def screen_shortlist(
    shortlist,
    evaluator,
    policy,
    references,
    reference_ranks,
    *,
    validation_baselines=None,
    optional_similarity_refs=frozenset(),
    alpha101=False,
):
    """Measure the fixed primary signals before spending model calls on their designs."""
    selected, decisions = [], []
    train_mask = evaluator.mask("train")
    for slot, proposal in enumerate(shortlist, 1):
        row = {"slot": slot, "theme": proposal["theme"], "status": "insufficient"}
        try:
            values = evaluator.signal(proposal["expression"])
            train = evaluator.diagnostics(values, "train")
            score = train["rank_ic"]
            row.update(
                train_rank_ic=abs(score) if score is not None else None,
                train_coverage=train.get("coverage"),
                train_observations=train.get("ic_observations"),
            )
            if score is None or (not alpha101 and not train["comparable"]):
                row["reason"] = "Training coverage or finite RankIC observations are insufficient."
                decisions.append(row)
                continue
            validation = evaluator.diagnostics(values if score >= 0 else -values, "validation")
            rank_ic = validation["rank_ic"]
            row.update(
                validation_rank_ic=rank_ic,
                validation_coverage=validation.get("coverage"),
                validation_observations=validation.get("ic_observations"),
            )
            if rank_ic is not None and (alpha101 or validation["comparable"]):
                row["status"] = "metric_rejected"
                rank_passed = policy.min_rank_ic is None or rank_ic >= policy.min_rank_ic
                position = (
                    percentile(rank_ic, validation_baselines)
                    if validation_baselines is not None
                    else None
                )
                if validation_baselines is not None:
                    row["benchmark_percentile"] = position
                percentile_passed = validation_baselines is None or (
                    position is not None and position >= policy.min_percentile
                )
                if not rank_passed:
                    row["reason"] = "Validation RankIC is below the frozen floor."
                elif not percentile_passed:
                    row["reason"] = "Validation RankIC is below the frozen benchmark percentile."
                else:
                    candidate_ranks = ranks(values[train_mask]) if reference_ranks else None
                    has_similarity = not optional_similarity_refs
                    for name, signal in references.items():
                        measured = similarity(
                            values,
                            signal,
                            train_mask,
                            policy,
                            candidate_ranks,
                            reference_ranks.get(name),
                        )
                        if not measured["comparable"] and name in optional_similarity_refs:
                            continue
                        has_similarity |= measured["comparable"]
                        if (
                            not measured["comparable"]
                            or measured["value"] >= policy.similarity_limit
                        ):
                            row.update(status="redundant", reference=name, similarity=measured)
                            break
                    else:
                        if has_similarity:
                            row["status"] = "eligible"
                            selected.append(proposal)
                        else:
                            row.update(
                                status="insufficient",
                                reason="No comparable training similarity was available.",
                            )
            else:
                row["reason"] = (
                    "Validation coverage or finite RankIC observations are insufficient."
                )
        except (ValueError, ArithmeticError) as exc:
            row.update(status="technical_failure", error=str(exc))
        decisions.append(row)
    return selected, decisions


async def run_study(
    data_root,
    benchmark_root,
    output,
    provider,
    *,
    model_limits=None,
    initial_history=(),
    study_context=None,
    pilot=False,
    training_shortlist=(),
    stop_on_target=False,
    prepare_provider=None,
):
    limits = model_limits or RunLimits(
        max_calls=500,
        max_total_tokens=6000000,
        max_output_tokens=32000,
        run_timeout_seconds=7200,
        call_timeout_seconds=300,
    )
    async with asyncio.timeout(limits.run_timeout_seconds):
        return await _run_study(
            data_root,
            benchmark_root,
            output,
            provider,
            model_limits=limits,
            initial_history=initial_history,
            study_context=study_context,
            pilot=pilot,
            training_shortlist=training_shortlist,
            stop_on_target=stop_on_target,
            prepare_provider=prepare_provider,
        )


async def _run_study(
    data_root,
    benchmark_root,
    output,
    provider,
    *,
    model_limits=None,
    initial_history=(),
    study_context=None,
    pilot=False,
    training_shortlist=(),
    stop_on_target=False,
    prepare_provider=None,
):
    output, benchmark_root = Path(output), Path(benchmark_root)
    if output.exists():
        raise ValueError("use a new study directory; archived attempts are immutable")
    b, p = load_benchmark(benchmark_root)
    alpha101 = full_alpha101(b)
    screening_policy = (
        p.model_copy(
            update={
                "version": "alpha101-discovery-v2",
                "min_percentile": ALPHA101_MIN_PERCENTILE,
                "similarity_limit": ALPHA101_MAX_SIMILARITY,
                "min_rank_ic": None,
                "require_positive_net_return": False,
                "require_rank_ic_coverage": False,
            }
        )
        if alpha101
        else p
    )
    # External memories need a dated development scope; an unknown scope is not evidence.
    initial_history = tuple(
        r
        for r in initial_history
        if r.get("phase", "development") == "development"
        and (r.get("development_as_of") or r.get("research_as_of"))
        and (r.get("development_as_of") or r.get("research_as_of")) <= p.validation.end.isoformat()
    )
    output.mkdir(parents=True)
    batches, candidates_per_batch = (1, 1) if pilot else (p.batches, p.candidates_per_batch)
    proposal_quota = candidates_per_batch == 15 and not training_shortlist
    independent_per_batch = 5 if proposal_quota else 0
    shortlist_only = bool(training_shortlist and (study_context or {}).get("shortlist_only"))
    if shortlist_only:
        batches = min(
            batches, (len(training_shortlist) + candidates_per_batch - 1) // candidates_per_batch
        )
    study_context = {
        **(study_context or {}),
        "schedule": {"batches": batches, "candidates_per_batch": candidates_per_batch},
        "pilot": pilot,
        "study_id": (study_context or {}).get("study_id", output.name),
        **({"admission_rule": ALPHA101_ADMISSION_RULE} if alpha101 else {}),
        **({"independent_candidates_per_batch": independent_per_batch} if proposal_quota else {}),
        **({"training_shortlist_hash": digest(training_shortlist)} if training_shortlist else {}),
        **(
            {"validation_informed_development": True}
            if any(r.get("validation_informed_round") for r in training_shortlist)
            else {}
        ),
    }
    write_json(output / "study-context.json", study_context)
    if training_shortlist:
        write_json(output / "training-shortlist.json", training_shortlist)
    classification_args = (
        {"classifications": tuple(b["classification_fields"])}
        if "classification_fields" in b
        else {}
    )
    evaluator = Evaluator(data_root, output / "execution", p, **classification_args)
    if evaluator.manifest.snapshot_id != b["snapshot_id"]:
        write_json(output / "study.json", {"status": "failed", "error_type": "dataset_mismatch"})
        raise ValueError("development dataset differs from the benchmark snapshot")
    audit = AuditLog(output / "events.jsonl")
    runtime = AgentRuntime(
        provider,
        model_limits
        or RunLimits(
            max_calls=500,
            max_total_tokens=6000000,
            max_output_tokens=32000,
            run_timeout_seconds=7200,
            call_timeout_seconds=300,
        ),
        audit,
    )
    agents = DiscoveryAgents(runtime)
    write_json(output / "limits.json", runtime.limits.model_dump(mode="json"))
    memory = Memory(output / "memory")
    write_json(output / "policy.json", p.model_dump(mode="json"))
    write_json(output / "benchmark.json", b)
    write_json(output / "simple-baselines.json", SIMPLE_BASELINES)
    package = PACKAGE_ROOT
    implementation_files = [
        *Path(__file__).parent.glob("*.py"),
        *Path(__file__).parent.glob("*.json"),
        *package.joinpath("prompts").glob("discovery_*.md"),
        package / "agents.py",
        package / "runtime.py",
        package / "hkust.py",
        package / "factor_admission.py",
        package.parent / "execution_layer/backtest.py",
        package.parent / "execution_layer/data.py",
    ]
    write_json(
        output / "implementation.json",
        {
            "provider": getattr(provider, "name", "unknown"),
            "orchestration_version": ORCHESTRATION_VERSION,
            "model": getattr(provider, "model", None),
            "files": {
                path.relative_to(package.parent).as_posix(): hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
                for path in implementation_files
            },
        },
    )
    classification_fields = frozenset(b.get("classification_fields", ()))
    allowed_fields = FIELDS | classification_fields
    evidence = {
        **evaluator.evidence,
        "available_fields": sorted(allowed_fields),
    }
    if b.get("data_profile") in OHLC4_PROFILES:
        evidence["benchmark_proxy_inputs"] = {
            "data_profile": b["data_profile"],
            "estimated_vwap": "(open+high+low+close)/4",
            "estimated_amount": "((open+high+low+close)/4)*volume",
            "advN": "N-session trailing mean of estimated daily amount",
        }
        if b["data_profile"] == OHLC4_FLAT_ZERO:
            evidence["benchmark_proxy_inputs"]["alpha096"] = (
                "Internal correlation is zero for complete windows with a constant input."
            )
    operators = set(ARITY)
    if not classification_fields:
        operators.discard("indneutralize")
    if b.get("data_profile") != OHLC4_FLAT_ZERO:
        operators.discard("correlation_flat_zero")
    base = {
        "policy": screening_policy.model_dump(mode="json"),
        **({"admission_rule": study_context["admission_rule"]} if alpha101 else {}),
        "capabilities": CAPABILITIES,
        "operators": sorted(operators),
        "execution_profile": "benchmark-discovery",
        "data_evidence": evidence,
        **{
            key: study_context[key]
            for key in ("research_theme", "max_expression_chars", "constrain_reference_ids")
            if key in study_context
        },
    }
    accepted = []
    existing = [
        r
        for r in initial_history
        if r.get("status") in {"accepted", "development_candidate"}
        and r.get("expression")
        and r.get("phase", "development") == "development"
        and r.get("research_as_of", p.validation.end.isoformat()) <= p.validation.end.isoformat()
    ]
    train_mask = evaluator.mask("train")
    reference_signals = {
        r["factor_id"]: np.load(
            benchmark_root / (r["factor_id"] + ".npy"), mmap_mode="r", allow_pickle=False
        )
        for r in b["rows"]
        if r["status"] == "included"
    }
    optional_similarity_refs = (
        frozenset(reference_signals)
        if not screening_policy.require_rank_ic_coverage
        else frozenset()
    )
    reference_ranks = {}
    for name in reference_signals:
        cached = benchmark_root / f"{name}-rank.npy"
        if cached.is_file():
            reference_ranks[name] = np.load(cached, mmap_mode="r", allow_pickle=False)
    reference_fingerprints = {
        fingerprint(row["expression"]) for row in b["rows"] if row["status"] == "included"
    }
    for row in existing:
        key = "history-" + digest(row)[:16]
        reference_signals[key] = evaluator.signal(row["expression"])
        reference_fingerprints.add(fingerprint(row["expression"]))
    validation_baselines = [
        r["metrics"]["validation"]["rank_ic"] for r in b["rows"] if r["status"] == "included"
    ]
    strong = max(
        (r for r in b["rows"] if r["status"] == "included"),
        key=lambda r: r["metrics"]["train"]["rank_ic"],
    )
    primary_owners = {}
    seen_proposals = set()
    measured_designs = set()
    proposed_slots = set()
    positive_increment_slots = set()
    completed_pairs = 0
    novelty_observations = {}
    simple_baseline_signals = {}

    def remember(row):
        row["research_feedback"] = research_feedback(
            row,
            min_coverage=p.min_daily_coverage,
            min_date_fraction=p.min_similarity_overlap,
        )
        if row["status"] == "eligible" and "positive_increment" in row["research_feedback"]["tags"]:
            positive_increment_slots.add(row["candidate_id"].rsplit("-r", 1)[0])
        memory.append(row)

    def load_signal(item):
        return np.load(output / item["signal_file"], mmap_mode="r", allow_pickle=False)

    def progress(**fields):
        if proposal_quota:
            fields["initial_candidates"] = len(proposed_slots)
        write_json(
            output / "study.json",
            {
                "status": "running",
                "accepted": accepted,
                "calls": runtime.calls,
                "completed_pairs": completed_pairs,
                "observed_tokens": runtime.observed_tokens,
                "charged_tokens": runtime.charged_tokens,
                **fields,
            },
        )

    async def explore_candidate(batch, slot, scope, snap_id, snapshot, batch_themes, idea_source):
        nonlocal completed_pairs
        candidate = f"b{batch}-c{slot}"
        key, revision = candidate, 0
        index = (batch - 1) * candidates_per_batch + slot - 1
        prior = training_shortlist[index] if index < len(training_shortlist) else None
        independent = idea_source == "independent"
        try:
            seed_payload = {
                **base,
                "scope": scope.model_dump(mode="json"),
                "slot": candidate,
                "idea_source": idea_source,
                **({"training_theme": prior["theme"]} if prior else {}),
            }
            if not independent:
                seed_payload.update(
                    prior_themes=list(
                        dict.fromkeys(
                            (r.get("theme") or r["mechanism"])[:90]
                            for r in snapshot["records"]
                            if r.get("theme") or r.get("mechanism")
                        )
                    )[-12:],
                    current_batch_themes=batch_themes,
                )
            seed = await agents.invoke(
                "discovery_seed", seed_payload, IndependentSeed if independent else Seed
            )
            hypothesis = seed.model_dump(mode="json")
            if independent:
                write_json(
                    output / "seeds" / f"{candidate}.json",
                    {"candidate_slot": candidate, "idea_source": idea_source, "seed": hypothesis},
                )
            batch_themes.append(seed.theme)
            context = retrieve(hypothesis, snapshot, b, horizon=p.horizon)
            knowledge = await agents.invoke(
                "discovery_knowledge",
                {
                    **base,
                    "candidate_slot": candidate,
                    "seed": hypothesis,
                    "idea_source": idea_source,
                    "retrieved": context,
                    "simple_baselines": SIMPLE_BASELINES,
                    "memory_snapshot_id": snap_id,
                    **({"training_prior": prior} if prior else {}),
                },
                Knowledge,
            )
            known = {r["factor_id"] for r in context["references"]}
            if not set(knowledge.reference_ids) <= known:
                raise ValueError("C2 cited an unretrieved reference")
            selected_baseline = knowledge.simple_baseline_id or simple_baseline_for(
                f"{seed.theme} {seed.mechanism}", p.horizon
            )
            source_limits = evaluator.evidence.get("limitations", [])
            missing = tuple(x for x in source_limits if x not in knowledge.limitations)
            if missing:
                audit.emit("discovery_source_limits_restored", count=len(missing))
                knowledge = knowledge.model_copy(
                    update={"limitations": (*knowledge.limitations, *missing)}
                )
            feedback = None
            revisions = 1 if prior else p.max_revisions + 1
            for revision in range(1, revisions + 1):
                key = f"{candidate}-r{revision}"
                version_context = {
                    **base,
                    "candidate_id": key,
                    "idea_source": idea_source,
                    "revision": revision,
                    "remaining_revisions": revisions - revision,
                }
                progress(batch=batch, slot=slot, revision=revision, phase="proposal")
                proposal = await agents.invoke(
                    "discovery_propose",
                    {
                        **version_context,
                        "seed": hypothesis,
                        "knowledge": knowledge.model_dump(mode="json"),
                        "retrieved": context,
                        "feedback": feedback,
                        **({"training_prior": prior} if prior else {}),
                    },
                    Proposal,
                )
                row = {
                    "candidate_id": key,
                    "study_id": study_context["study_id"],
                    "batch": batch,
                    "idea_source": idea_source,
                    "revision": revision,
                    "phase": "development",
                    "development_as_of": p.validation.end.isoformat(),
                    "evaluation_policy_id": p.policy_id,
                    "benchmark_id": b["benchmark_id"],
                    "memory_snapshot_id": snap_id,
                    "source_factor_ids": list(proposal.source_factor_ids),
                    "development_evidence_id": proposal.development_evidence_id,
                    "parent_factor_id": feedback.get("candidate_id") if feedback else None,
                    "mechanism": proposal.mechanism,
                    "theme": seed.theme,
                    "horizon": p.horizon,
                    "change_rationale": proposal.change_rationale,
                    "falsification": proposal.falsification or seed.falsification,
                    "expression": proposal.expression,
                    "control_expression": proposal.control_expression,
                    **({"training_prior": prior} if prior else {}),
                }
                try:
                    limit = base.get("max_expression_chars")
                    if (
                        limit is not None
                        and max(
                            len(proposal.expression.strip()),
                            len(proposal.control_expression.strip()),
                        )
                        > limit
                    ):
                        raise ValueError(
                            f"primary and control expressions must each fit {limit} characters"
                        )
                    if not set(proposal.source_factor_ids) <= known:
                        raise ValueError("proposal cited an unretrieved source")
                    primary = compile_expression(proposal.expression)
                    control = compile_expression(proposal.control_expression)
                    if primary.lookback > p.warmup_sessions or control.lookback > p.warmup_sessions:
                        raise ValueError("lookback exceeds frozen common evaluation history")
                    missing = (primary.required_fields | control.required_fields) - allowed_fields
                    if missing:
                        raise ValueError("unavailable fields: " + ", ".join(sorted(missing)))
                    fp = fingerprint(proposal.expression)
                    if fp in reference_fingerprints:
                        raise ValueError(
                            "primary is identical to an archived baseline or incumbent"
                        )
                    control_fp = fingerprint(proposal.control_expression)
                    design_pair = (fp, control_fp)
                    proposal_id = digest(proposal.model_dump(mode="json"))
                    if fp == control_fp:
                        raise ValueError("identical primary and ablation")
                    if primary_owners.get(fp, candidate) != candidate:
                        raise ValueError("duplicate primary in a different initial candidate")
                    if proposal_id in seen_proposals or design_pair in measured_designs:
                        raise ValueError("duplicate proposal or already measured design")
                    # A pre-measurement revision may repair only its control or explanation.
                    # A different slot cannot reuse the primary expression.
                    primary_owners[fp] = candidate
                    seen_proposals.add(proposal_id)
                    proposed_slots.add(slot)
                except ValueError as exc:
                    row.update(status="technical_failure", error=str(exc))
                    remember(row)
                    feedback = row
                    continue
                values = None
                try:
                    values = evaluator.signal(proposal.expression)
                    observation = observe_training_duplicates(
                        values, reference_signals, train_mask, screening_policy
                    )
                except (ValueError, ArithmeticError):
                    observation = {"status": "needs_full_check"}
                novelty_observations[key] = observation
                row["novelty_observation"] = observation
                if proposal_quota:
                    progress(batch=batch, slot=slot, revision=revision, phase="debate")
                challenge = await agents.invoke(
                    "discovery_challenge",
                    {
                        **version_context,
                        "proposal": proposal.model_dump(mode="json"),
                        "knowledge": knowledge.model_dump(mode="json"),
                        **({"frozen_hypothesis": hypothesis} if independent else {}),
                        **({"training_prior": prior} if prior else {}),
                    },
                    Challenge,
                )
                if not challenge.issues:
                    defense = Defense(answers={}, accepted_issue_ids=())
                    audit.emit("discovery_empty_challenge", candidate_id=key)
                else:
                    defense = await agents.invoke(
                        "discovery_defense",
                        {
                            **version_context,
                            "proposal": proposal.model_dump(mode="json"),
                            "challenge": challenge.model_dump(mode="json"),
                            "knowledge": knowledge.model_dump(mode="json"),
                            **({"training_prior": prior} if prior else {}),
                        },
                        Defense,
                    )
                issues = {i.issue_id for i in challenge.issues}
                if set(defense.answers) != issues or not set(defense.accepted_issue_ids) <= issues:
                    raise ValueError("defense must answer exactly the challenged issues")
                ruling = await agents.invoke(
                    "discovery_review",
                    {
                        **version_context,
                        "stage": "design",
                        "challenge": challenge.model_dump(mode="json"),
                        "defense": defense.model_dump(mode="json"),
                        "proposal": proposal.model_dump(mode="json"),
                        **({"training_prior": prior} if prior else {}),
                    },
                    Review,
                )
                unresolved = unresolved_design_issues(
                    challenge.model_dump(mode="json"),
                    defense.model_dump(mode="json"),
                    ruling.overruled_issue_ids,
                )
                if not set(ruling.overruled_issue_ids) <= issues:
                    raise ValueError("C1 overruled an unknown issue")
                if unresolved or ruling.action in {"revise", "stop"}:
                    row.update(
                        status="insufficient",
                        unresolved=unresolved,
                        rationale=ruling.rationale,
                        challenge=challenge.model_dump(mode="json"),
                        defense=defense.model_dump(mode="json"),
                        design_review=ruling.model_dump(mode="json"),
                    )
                    remember(row)
                    feedback = row
                    if ruling.action == "stop":
                        break
                    continue
                diagnostic_registration = {
                    "simple_baseline_id": selected_baseline,
                    "simple_baseline_source": (
                        "c2" if knowledge.simple_baseline_id else "mechanism_default"
                    ),
                    "parameters": parameter_neighbors(proposal.expression, p.warmup_sessions),
                }
                design = await agents.invoke(
                    "discovery_design",
                    {
                        **version_context,
                        "proposal": proposal.model_dump(mode="json"),
                        "ruling": ruling.model_dump(mode="json"),
                        "diagnostic_registration": diagnostic_registration,
                        **({"training_prior": prior} if prior else {}),
                    },
                    Design,
                )
                if (
                    design.expression != proposal.expression
                    or design.control_expression != proposal.control_expression
                ):
                    raise ValueError("C5 changed the registered expressions")
                unsupported = [
                    c
                    for c in design.extra_required_capabilities
                    if c not in CAPABILITIES or c == "unsupported"
                ]
                registration = {
                    "direction": proposal.comparison_direction,
                    "direction_source": (
                        "proposal"
                        if proposal.comparison_direction is not None
                        else "primary_training"
                    ),
                    "change": proposal.change_rationale,
                    "falsification": row["falsification"],
                }
                write_json(
                    output / "plans" / (key + ".json"),
                    {
                        "proposal": proposal.model_dump(mode="json"),
                        "design": design.model_dump(mode="json"),
                        "paired_registration": registration,
                        "diagnostic_registration": diagnostic_registration,
                        "policy_id": p.policy_id,
                        "benchmark_id": b["benchmark_id"],
                    },
                )
                progress(batch=batch, slot=slot, revision=revision, phase="backtest")
                try:
                    if unsupported:
                        row.update(status="insufficient", unsupported=unsupported)
                    else:
                        measured_designs.add(design_pair)
                        rank_only = {"allow_rank_only": True} if alpha101 else {}
                        result, values = evaluator.assess(
                            proposal.expression, identity=key, values=values, **rank_only
                        )
                        ablation, control_values = {}, None
                        try:
                            ablation, control_values = evaluator.assess(
                                proposal.control_expression, identity=key + "-control", **rank_only
                            )
                            completed_pairs += 1
                        except (ValueError, ArithmeticError) as exc:
                            if not alpha101:
                                raise
                            row["control_error"] = str(exc)
                        np.save(output / (key + ".npy"), values, allow_pickle=False)
                        candidate_rank = ranks(values[train_mask]) if reference_ranks else None
                        relations = {
                            name: similarity(
                                values,
                                signal,
                                train_mask,
                                p,
                                candidate_rank,
                                reference_ranks.get(name),
                            )
                            for name, signal in reference_signals.items()
                        }
                        has_similarity = any(v["comparable"] for v in relations.values())
                        novelty = has_similarity and all(
                            v["value"] < p.similarity_limit
                            if v["comparable"]
                            else name in optional_similarity_refs
                            for name, v in relations.items()
                        )
                        position = percentile(
                            result["metrics"]["validation"]["rank_ic"], validation_baselines
                        )
                        nearest = max(
                            relations,
                            key=lambda k: (
                                relations[k]["value"] if relations[k]["value"] is not None else -1
                            ),
                        )
                        if alpha101:
                            maximum = maximum_training_similarity(relations)
                            flags = alpha101_checks(position, maximum)
                            novelty = flags["checks"]["training_similarity"]
                            comparable = position is not None and maximum is not None
                        else:
                            flags = quality(result["metrics"]["validation"], position, p)
                            comparable = all(
                                metrics["comparable"]
                                for report in (result, ablation)
                                for metrics in report["metrics"].values()
                            )
                        observation["full_novelty_passed"] = novelty
                        row.update(
                            **{k: v for k, v in result.items() if k != "expression"},
                            signal_file=key + ".npy",
                            status="eligible"
                            if flags["passed"] and novelty and comparable
                            else "insufficient"
                            if not comparable or (optional_similarity_refs and not has_similarity)
                            else "redundant"
                            if not novelty
                            else "metric_rejected",
                            benchmark_percentile=position,
                            quality=flags,
                            novelty_passed=novelty,
                            similarity=relations,
                            unsupported=unsupported,
                            ablation=ablation,
                            formula_hash=fp,
                            benchmark_comparison={
                                "strong_baseline_id": strong["factor_id"],
                                "strong_baseline_selected_on": "train",
                                "delta_validation_rank_ic": result["metrics"]["validation"][
                                    "rank_ic"
                                ]
                                - strong["metrics"]["validation"]["rank_ic"]
                                if result["metrics"]["validation"]["rank_ic"] is not None
                                else None,
                                "nearest_reference_id": nearest,
                                "nearest_training_similarity": relations[nearest],
                            },
                        )
                        if control_values is not None and result["direction"] in (-1, 1):
                            record_paired_evidence(
                                row,
                                registration,
                                proposal,
                                values,
                                control_values,
                                evaluator,
                            )
                except (ValueError, ArithmeticError) as exc:
                    if alpha101 and row.get("metrics"):
                        row["paired_diagnostics_error"] = str(exc)
                    else:
                        row.update(status="technical_failure", error=str(exc))
                if row.get("direction") in (-1, 1) and row["status"] != "technical_failure":
                    try:
                        row["candidate_diagnostics"] = candidate_diagnostics(
                            evaluator,
                            values,
                            direction=row["direction"],
                            baseline_id=selected_baseline,
                            parameters=diagnostic_registration["parameters"]
                            if row["status"] == "eligible"
                            else None,
                            baseline_signals=simple_baseline_signals,
                        )
                    except (ValueError, ArithmeticError) as exc:
                        row["candidate_diagnostics"] = {"status": "unavailable", "reason": str(exc)}
                remember(row)
                write_json(output / "results" / (key + ".json"), row)
                review = await agents.invoke(
                    "discovery_review",
                    {
                        **version_context,
                        "stage": "execution",
                        "result": row,
                    },
                    Review,
                )
                memory.append(
                    {
                        "phase": "development",
                        "batch": batch,
                        "candidate_id": key,
                        "kind": "decision",
                        "review": review.model_dump(mode="json"),
                    }
                )
                if row["status"] == "eligible" and review.action == "retain":
                    return row
                if review.action != "revise" or revision == revisions:
                    break
                feedback = {**row, "c1_rationale": review.rationale}
        except (InvalidResponse, TransientProviderError, TruncatedResponse, TimeoutError) as exc:
            row = {
                "candidate_id": key,
                "study_id": study_context["study_id"],
                "batch": batch,
                "idea_source": idea_source,
                "revision": revision,
                "phase": "development",
                "development_as_of": p.validation.end.isoformat(),
                "memory_snapshot_id": snap_id,
                "status": "technical_failure",
                "error": str(exc),
            }
            remember(row)
            audit.emit("discovery_slot_failed", candidate_id=key, error_type=type(exc).__name__)

    try:
        if shortlist_only and study_context.get("prescreen_shortlist"):
            progress(phase="screening")
            training_shortlist, decisions = screen_shortlist(
                training_shortlist,
                evaluator,
                screening_policy,
                reference_signals,
                reference_ranks,
                validation_baselines=validation_baselines,
                optional_similarity_refs=optional_similarity_refs,
                alpha101=alpha101,
            )
            write_json(output / "prescreen.json", decisions)
            batches = (len(training_shortlist) + candidates_per_batch - 1) // candidates_per_batch
            study_context["schedule"]["batches"] = batches
            study_context["prescreen"] = {
                "registered": len(decisions),
                "eligible": len(training_shortlist),
            }
            write_json(output / "study-context.json", study_context)
            audit.emit("discovery_prescreen_completed", **study_context["prescreen"])
        if batches and prepare_provider is not None:
            await prepare_provider()
        scope = await agents.invoke("discovery_scope", base, Scope) if batches else None
        for batch in range(1, batches + 1):
            proposed_slots.clear()
            positive_increment_slots.clear()
            snap_id, snapshot = memory.snapshot(batch, initial_history)
            progress(batch=batch, phase="research", memory_snapshot_id=snap_id)
            retained = []
            batch_themes = []
            slots = candidates_per_batch
            if shortlist_only:
                slots = min(slots, len(training_shortlist) - (batch - 1) * candidates_per_batch)
            slot = 1
            idea_sources = {}
            while slot <= slots or (proposal_quota and len(proposed_slots) < slots):
                if proposal_quota:
                    progress(batch=batch, slot=slot, phase="seed")
                # Rotate the independent slot through each group of three between batches.
                # An attempt without a valid proposal does not consume either group's quota.
                idea_source = (
                    "independent"
                    if independent_per_batch
                    and (len(proposed_slots) + batch - 1) % (slots // independent_per_batch) == 0
                    else "standard"
                )
                idea_sources[slot] = idea_source
                candidate = await explore_candidate(
                    batch, slot, scope, snap_id, snapshot, batch_themes, idea_source
                )
                if candidate is not None:
                    retained.append(candidate)
                slot += 1
            chosen, decisions = select_batch(
                retained, accepted, load_signal, train_mask, screening_policy
            )
            for row in chosen:
                row = {**row, "status": "development_candidate"}
                accepted.append(row)
                memory.append(row)
                reference_signals[row["candidate_id"]] = load_signal(row)
                reference_fingerprints.add(row["formula_hash"])
            arm_counts = {}
            if proposal_quota:
                for source in ("independent", "standard"):
                    arm_slots = [slot for slot, mode in idea_sources.items() if mode == source]
                    arm_counts[source] = {
                        "attempted_slots": len(arm_slots),
                        "initial_candidates": sum(slot in proposed_slots for slot in arm_slots),
                        "eligible_with_positive_increment": sum(
                            f"b{batch}-c{slot}" in positive_increment_slots for slot in arm_slots
                        ),
                        "selected": sum(row["idea_source"] == source for row in chosen),
                    }
            write_json(
                output / f"batch-{batch}.json",
                {
                    "memory_snapshot_id": snap_id,
                    "selection": decisions,
                    "selected": [r["candidate_id"] for r in chosen],
                    **(
                        {
                            "initial_candidates": len(proposed_slots),
                            "attempted_slots": slot - 1,
                            "idea_source_counts": arm_counts,
                        }
                        if proposal_quota
                        else {}
                    ),
                },
            )
            retained_by_id = {row["candidate_id"]: row for row in retained}
            for decision in decisions:
                if not decision["selected"]:
                    remember(
                        {
                            **retained_by_id[decision["candidate_id"]],
                            "status": "redundant",
                            "batch_redundancy": decision["redundancy"],
                        }
                    )
            if stop_on_target and chosen:
                audit.emit("discovery_target_reached", batch=batch, candidates=len(accepted))
                break
        freeze = {
            "study_context": study_context,
            "policy": p.model_dump(mode="json"),
            "benchmark_id": b["benchmark_id"],
            "benchmark_sha256": hashlib.sha256(
                (benchmark_root / "benchmark.json").read_bytes()
            ).hexdigest(),
            "snapshot_id": evaluator.manifest.snapshot_id,
            "candidates": accepted,
            "implementation_sha256": hashlib.sha256(
                (output / "implementation.json").read_bytes()
            ).hexdigest(),
        }
        freeze["freeze_id"] = "release-" + digest(freeze)
        write_json(output / "release.json", freeze)
        write_json(
            output / "study.json",
            {
                "status": "development_complete",
                "calls": runtime.calls,
                "completed_pairs": completed_pairs,
                "observed_tokens": runtime.observed_tokens,
                "charged_tokens": runtime.charged_tokens,
                "accepted": accepted,
                "freeze_id": freeze["freeze_id"],
                "test_status": "locked_until_explicit_test_command",
            },
        )
        return freeze
    except BaseException as exc:
        write_json(
            output / "study.json",
            {
                "status": "stopped" if isinstance(exc, BudgetExceeded) else "failed",
                "stop_reason": "budget_exhausted" if isinstance(exc, BudgetExceeded) else None,
                "error_type": type(exc).__name__,
                "calls": runtime.calls,
                "completed_pairs": completed_pairs,
                "observed_tokens": runtime.observed_tokens,
                "charged_tokens": runtime.charged_tokens,
                "accepted": accepted,
            },
        )
        raise
    finally:
        audit.close()
        observations = novelty_observations.values()
        write_json(
            output / "novelty-screen.json",
            {
                "mode": "observe",
                "screened": len(novelty_observations),
                "would_block": sum(r["status"] == "would_block" for r in observations),
                "would_block_measured": sum(
                    r["status"] == "would_block" and "full_novelty_passed" in r
                    for r in observations
                ),
                "full_novelty_failed_without_early_flag": sum(
                    r["status"] != "would_block" and r.get("full_novelty_passed") is False
                    for r in observations
                ),
                "candidates": novelty_observations,
            },
        )
        write_json(output / "memory-records.json", memory.records())
        with zipfile.ZipFile(
            output / "research-evidence.zip", "w", zipfile.ZIP_DEFLATED
        ) as archive:
            paths = [
                *output.glob("*.json"),
                *(output / "plans").glob("*.json"),
                *(output / "seeds").glob("*.json"),
                *(output / "results").glob("*.json"),
                *(output / "calls").glob("*.json"),
                *(output / "memory/snapshots").glob("*.json"),
                *(output / "execution/ledgers").rglob("*.json"),
                *(output / "execution").glob("source-*.json"),
            ]
            manifest = {}
            for path in paths:
                archive.write(path, path.relative_to(output).as_posix())
                manifest[path.relative_to(output).as_posix()] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
            archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True))


def final_test(data_root, benchmark_root, study_root):
    study_root, benchmark_root = Path(study_root), Path(benchmark_root)
    release = json.loads((study_root / "release.json").read_bytes())
    key = release.pop("freeze_id")
    if key != "release-" + digest(release):
        raise ValueError("release manifest was modified")
    implementation = study_root / "implementation.json"
    if release["implementation_sha256"] != hashlib.sha256(implementation.read_bytes()).hexdigest():
        raise ValueError("frozen implementation manifest was modified")
    for name, expected in json.loads(implementation.read_bytes())["files"].items():
        path = PACKAGE_ROOT.parent / name
        if (
            not path.resolve().is_relative_to(PACKAGE_ROOT.parent)
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected
        ):
            raise ValueError("use the frozen implementation for final evaluation")
    b, p = load_benchmark(benchmark_root)
    if release["benchmark_id"] != b["benchmark_id"] or release["policy"] != p.model_dump(
        mode="json"
    ):
        raise ValueError("release policy or benchmark changed")
    if (
        release["benchmark_sha256"]
        != hashlib.sha256((benchmark_root / "benchmark.json").read_bytes()).hexdigest()
    ):
        raise ValueError("benchmark was modified after candidate freeze")
    target = study_root / "final-test"
    processing = Path(data_root) / ".imputation-policy.json"
    if processing.exists():
        if json.loads(processing.read_bytes())["cutoff"] < p.test.end.isoformat():
            raise ValueError("prepare the dataset through the final test cutoff before release")
    if target.exists():
        raise ValueError(
            "final test already released or attempted; results cannot feed development"
        )
    target.mkdir()
    # Guard and freeze precede any load of test prices or evaluation of test baselines.
    write_json(
        target / "release-proof.json",
        {"freeze_id": key, "candidate_ids": [r["candidate_id"] for r in release["candidates"]]},
    )
    classification_args = (
        {"classifications": tuple(b["classification_fields"])}
        if "classification_fields" in b
        else {}
    )
    evaluator = Evaluator(data_root, target, p, final_test=True, **classification_args)
    if evaluator.development_fingerprint != b["development_fingerprint"]:
        raise ValueError("test dataset changed the frozen development observations")
    baseline = []
    rank_only = {"allow_rank_only": True} if not p.require_rank_ic_coverage else {}
    for row in b["rows"]:
        if row["status"] == "included":
            try:
                result, _ = evaluator.assess(
                    row["expression"],
                    direction=row["direction"],
                    phases=("test",),
                    identity=row["factor_id"],
                    **rank_only,
                )
            except (ValueError, ArithmeticError) as exc:
                result = {
                    "factor_id": row["factor_id"],
                    "error": str(exc),
                    "metrics": {"test": {"rank_ic": None, "comparable": False}},
                }
            baseline.append({"factor_id": row["factor_id"], **result})
    scoring_baselines = (
        baseline
        if p.require_rank_ic_coverage
        else [row for row in baseline if row["metrics"]["test"]["comparable"]]
    )
    scores = [r["metrics"]["test"]["rank_ic"] for r in scoring_baselines]
    results = []
    for row in release["candidates"]:
        try:
            result, _ = evaluator.assess(
                row["expression"],
                direction=row["direction"],
                phases=("test",),
                identity=row["candidate_id"],
            )
            position = percentile(result["metrics"]["test"]["rank_ic"], scores)
            mark = quality(result["metrics"]["test"], position, p)
            complete = (
                bool(scores)
                and result["metrics"]["test"]["comparable"]
                and all(r["metrics"]["test"]["comparable"] for r in scoring_baselines)
            )
            results.append(
                {
                    **result,
                    "candidate_id": row["candidate_id"],
                    "development_status": "development_candidate",
                    "percentile": position,
                    "test_mark": "qualified"
                    if complete and mark["passed"]
                    else "not_qualified"
                    if complete
                    else "incomplete",
                    "checks": mark,
                }
            )
        except (ValueError, ArithmeticError) as exc:
            results.append(
                {"candidate_id": row["candidate_id"], "test_mark": "incomplete", "error": str(exc)}
            )
    report = {
        "study_context": release.get("study_context", {}),
        "freeze_id": key,
        "benchmark_K": len(scoring_baselines),
        "baselines": baseline,
        "candidates": results,
        "test_period": p.test.model_dump(mode="json"),
        "feeds_development": False,
    }
    write_json(target / "report.json", report)
    Memory(study_root / "memory").append({"phase": "test", "report": report})
    return report
