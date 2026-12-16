"""Run a bounded set of independent discovery pipelines and admit tested results."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import UTC, datetime
from multiprocessing import get_context
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from .discovery.policy import DEFAULT_DISCOVERY_MODEL, glm_discovery_limits
from .discovery.study_records import STUDIES_ROOT
from .factor_admission import ALPHA101_ADMISSION_RULE, full_alpha101
from .factors import DEFAULT_PATH
from .hkust import hkust_from_env

Name = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,47}$")]


class Lane(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    theme: str = Field(min_length=1, max_length=500)
    benchmark: Path
    max_calls: int = Field(default=240, ge=9, le=500)
    max_tokens: int = Field(default=600_000, ge=20_000, le=1_200_000)
    training_shortlist: Path | None = None
    allow_validation_informed: bool = False
    reviewed_rank_ic_floor: float | None = Field(default=None, ge=0.025, lt=0.05)
    max_output_tokens: int = Field(default=2048, ge=512, le=4096)


class Campaign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    data_root: Path
    review_data_root: Path | None = None
    parallelism: int = Field(default=2, ge=1, le=8)
    memory: list[Path] = Field(default_factory=list)
    lanes: list[Lane] = Field(min_length=1)


def add_parser(sub):
    actions = sub.add_parser(
        "mining", help="Supervise parallel GLM discovery, review and factor reports"
    ).add_subparsers(dest="mining_action", required=True)
    run = actions.add_parser("run")
    run.add_argument("--config", type=Path, required=True)
    run.add_argument("--library", type=Path, default=DEFAULT_PATH)
    review = actions.add_parser("admit")
    review.add_argument("--study", type=Path, required=True)
    review.add_argument("--library", type=Path, default=DEFAULT_PATH)


def _status(path: Path, metadata: dict, status: str, **fields) -> None:
    from .discovery.evaluation import write_json

    write_json(
        path,
        {
            **metadata,
            **fields,
            "status": status,
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )


async def _develop(plan: Campaign, lane: Lane, study: Path, history: list[dict]) -> dict:
    from .discovery.study import run_study
    from .mining_admission import MAX_EXPRESSION_CHARS
    from .runtime import TransientProviderError

    shortlist = _shortlist(lane)
    modes = {"discovery_knowledge": "schema", "discovery_review": "schema"}
    if shortlist:
        modes["discovery_challenge"] = "schema"
    provider = hkust_from_env(
        DEFAULT_DISCOVERY_MODEL,
        timeout_seconds=75,
        operation_json_modes=modes,
    )
    provider.audit_settings["response_mode"] = "live"
    limits = glm_discovery_limits().model_copy(
        update={
            "max_calls": lane.max_calls,
            "max_total_tokens": lane.max_tokens,
            "max_output_tokens": lane.max_output_tokens,
        }
    )

    async def prepare():
        for attempt, delay in enumerate((0, 2, 8)):
            if delay:
                await asyncio.sleep(delay)
            try:
                await provider.prepare()
                break
            except TransientProviderError:
                if attempt == 2:
                    raise

    try:
        return await run_study(
            plan.data_root,
            lane.benchmark,
            study,
            provider,
            model_limits=limits,
            initial_history=history,
            prepare_provider=prepare,
            training_shortlist=shortlist,
            study_context={
                "final_window_kind": "historical_review",
                "independent_final_test": False,
                "research_theme": lane.theme,
                "max_expression_chars": MAX_EXPRESSION_CHARS,
                "campaign": plan.name,
                "lane": lane.name,
                "shortlist_only": bool(shortlist),
                "prescreen_shortlist": bool(shortlist),
                "constrain_reference_ids": True,
                **(
                    {"reviewed_rank_ic_floor": lane.reviewed_rank_ic_floor}
                    if lane.reviewed_rank_ic_floor is not None
                    else {}
                ),
            },
        )
    finally:
        await provider.aclose()


def _run_lane(
    plan: Campaign, lane: Lane, study: Path, job: Path, metadata: dict, library: Path
) -> dict:
    from .discovery.memory import Memory
    from .discovery.study import final_test
    from .mining_admission import admit

    try:
        _status(job, metadata, "running")
        history = [row for root in plan.memory for row in Memory(root).records()]
        release = asyncio.run(_develop(plan, lane, study, history))
        rule = release.get("study_context", {}).get("admission_rule")
        if release["candidates"] and rule != ALPHA101_ADMISSION_RULE:
            _status(job, metadata, "reviewing")
            final_test(plan.review_data_root, lane.benchmark, study)
        summary = admit(study, library)
        _status(
            job,
            metadata,
            "admitted" if summary["admitted"] else "no_admission",
            admitted=summary["admitted"],
        )
        return summary
    except Exception as exc:
        # Keep provider diagnostics in the local run logs and expose a safe status to the UI.
        _status(job, metadata, "failed", error_type=type(exc).__name__)
        raise


def supervise(plan: Campaign, root: Path, library: Path) -> dict:
    from .discovery.study import load_benchmark
    from .mining_admission import MIN_VALIDATION_RANK_IC

    if len({lane.name for lane in plan.lanes}) != len(plan.lanes):
        raise ValueError("lane names must be unique")
    if not plan.data_root.is_dir():
        raise ValueError(f"missing market data directory: {plan.data_root}")
    if any(not (directory / "discovery.sqlite3").is_file() for directory in plan.memory):
        raise ValueError("prior discovery memory is missing")
    jobs = root.parent / "jobs"
    # Reserve the campaign name before writing any jobs or starting paid calls.
    manifest = root.parent / "campaigns" / f"{plan.name}.json"
    queued = []
    for lane in plan.lanes:
        identity = f"study-{plan.name}-{lane.name}"
        study, job = root / identity, jobs / f"{identity}.json"
        if study.exists() or job.exists():
            raise ValueError(f"study already exists: {identity}")
        benchmark, policy = load_benchmark(lane.benchmark)
        numeric = full_alpha101(benchmark)
        floor = lane.reviewed_rank_ic_floor
        if not numeric:
            if plan.review_data_root is None or not plan.review_data_root.is_dir():
                raise ValueError(f"missing review market data directory: {plan.review_data_root}")
            if floor is not None and (
                not lane.training_shortlist
                or policy.min_rank_ic != floor
                or policy.min_percentile < 50
            ):
                raise ValueError(
                    "reviewed admission requires a fixed shortlist and matching rank gates"
                )
            if (policy.min_rank_ic or 0) < (
                floor if floor is not None else MIN_VALIDATION_RANK_IC
            ) or not policy.require_positive_net_return:
                raise ValueError(
                    "each legacy lane must freeze RankIC and positive net return gates"
                )
        _shortlist(lane, policy)
        queued.append(
            (
                lane,
                study,
                job,
                {
                    "id": identity,
                    "campaign": plan.name,
                    "lane": lane.name,
                    "theme": lane.theme,
                    "model": DEFAULT_DISCOVERY_MODEL,
                    "horizon": policy.horizon,
                    "target": None if numeric else policy.min_rank_ic,
                    "reviewed_rank_ic_floor": None if numeric else floor,
                    "max_calls": lane.max_calls,
                    "max_tokens": lane.max_tokens,
                },
            )
        )
    manifest.parent.mkdir(parents=True, exist_ok=True)
    with manifest.open("x", encoding="utf-8") as stream:
        stream.write(plan.model_dump_json(indent=2) + "\n")
    for _, _, job, metadata in queued:
        _status(job, metadata, "queued")

    results = {}
    with ProcessPoolExecutor(
        max_workers=min(plan.parallelism, len(queued)),
        mp_context=get_context("spawn"),
    ) as pool:
        pending = {
            pool.submit(_run_lane, plan, lane, study, job, meta, library): (study.name, job, meta)
            for lane, study, job, meta in queued
        }
        for future in as_completed(pending):
            name, job, meta = pending[future]
            try:
                results[name] = future.result()
            except Exception as exc:
                _status(job, meta, "failed", error_type=type(exc).__name__)
                results[name] = {"error_type": type(exc).__name__}
            print(json.dumps({"study": name, **results[name]}), flush=True)
    return {"campaign": plan.name, "jobs": results}


def _shortlist(lane: Lane, policy=None):
    if lane.training_shortlist is None:
        return ()
    from .discovery.policy import DiscoveryPolicy
    from .discovery.target import read_training_shortlist
    from .mining_admission import MAX_EXPRESSION_CHARS

    if policy is None:
        policy = DiscoveryPolicy.model_validate_json((lane.benchmark / "policy.json").read_bytes())
    rows = read_training_shortlist(lane.training_shortlist, policy)
    for row in rows:
        if row.get("validation_informed_round") and not lane.allow_validation_informed:
            raise ValueError(
                "parallel training shortlists must be selected without validation results"
            )
        if (
            max(len(row["expression"].strip()), len(row["control_expression"].strip()))
            > MAX_EXPRESSION_CHARS
        ):
            raise ValueError("shortlist formulas exceed the mining character limit")
    return rows


def execute(args) -> int:
    if args.mining_action == "admit":
        from .mining_admission import admit

        print(json.dumps(admit(args.study, args.library), ensure_ascii=False, indent=2))
        return 0
    plan = Campaign.model_validate_json(args.config.read_bytes())
    result = supervise(plan, STUDIES_ROOT, args.library)
    return int(all("error_type" in job for job in result["jobs"].values()))
