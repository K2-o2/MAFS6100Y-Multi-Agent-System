import asyncio
import json
from pathlib import Path

from .policy import DATA_PROFILES, DEFAULT_DISCOVERY_MODEL, OBSERVED, glm_discovery_limits


def add_parser(sub):
    parser = sub.add_parser("discovery", help="Alpha101 benchmark and batch discovery")
    actions = parser.add_subparsers(dest="discovery_command", required=True)
    for name in ("benchmark", "run", "test"):
        p = actions.add_parser(name)
        p.add_argument("--data-root", type=Path, required=True)
        if name != "benchmark":
            p.add_argument("--benchmark", type=Path, required=True)
        if name == "test":
            p.add_argument("--study", type=Path, required=True)
        else:
            p.add_argument("--output", type=Path, required=True)
        if name == "benchmark":
            p.add_argument("--policy", type=Path)
            p.add_argument("--data-profile", choices=DATA_PROFILES, default=OBSERVED)
            p.add_argument(
                "--no-rank-ic-coverage",
                action="store_true",
                help="Disable daily coverage and valid RankIC day-rate gates",
            )
            p.add_argument("--reuse-measurements", type=Path)
        if name == "run":
            p.add_argument("--model", default=DEFAULT_DISCOVERY_MODEL)
            p.add_argument(
                "--pilot", action="store_true", help="Run one candidate with bounded revisions"
            )
            p.add_argument("--design-json-mode", choices=("object", "schema"))
            p.add_argument("--history-index", type=Path)
            p.add_argument("--memory", type=Path, action="append", default=[])
            p.add_argument("--training-shortlist", type=Path)
            p.add_argument("--stop-on-target", action="store_true")
    compare = actions.add_parser("compare-study", help="Compare archived factors on validation")
    for name in ("data-root", "benchmark", "study", "output"):
        compare.add_argument(f"--{name}", type=Path, required=True)
    diagnostics = actions.add_parser(
        "candidate-diagnostics", help="Add retrospective validation diagnostics to a frozen study"
    )
    for name in ("data-root", "study"):
        diagnostics.add_argument(f"--{name}", type=Path, required=True)
    target = actions.add_parser(
        "target-benchmark", help="Freeze controls for absolute RankIC research"
    )
    target.add_argument("--data-root", type=Path, required=True)
    target.add_argument("--output", type=Path, required=True)
    target.add_argument("--horizon", type=int, choices=(5, 10, 20), default=20)
    progress = actions.add_parser("progress", help="Summarize a discovery run from local records")
    progress.add_argument("--study", type=Path, required=True)
    freeze = actions.add_parser("freeze-threshold")
    freeze.add_argument("--benchmark", type=Path, required=True)
    freeze.add_argument("--limit", type=float, required=True)
    derive = actions.add_parser(
        "derive-benchmark", help="Reuse baseline results with new admission gates"
    )
    derive.add_argument("--source", type=Path, required=True)
    derive.add_argument("--output", type=Path, required=True)
    derive.add_argument("--policy", type=Path, required=True)
    derive.add_argument("--limit", type=float, required=True)
    actions.add_parser("policy")
    imp = actions.add_parser("import-evidence")
    imp.add_argument("--archive", type=Path, required=True)
    imp.add_argument("--memory", type=Path, required=True)
    schemas = actions.add_parser("schemas")
    schemas.add_argument("--output", type=Path, default=Path("schemas/discovery"))


def execute(args):
    from .evaluation import prepare_benchmark
    from .policy import DiscoveryPolicy
    from .study import final_test, freeze_threshold, run_study

    if args.discovery_command == "import-evidence":
        from .exchange import import_evidence

        result = import_evidence(args.archive, args.memory)
    elif args.discovery_command == "schemas":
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

        args.output.mkdir(parents=True, exist_ok=True)
        for model in (
            DiscoveryPolicy,
            Challenge,
            Defense,
            Design,
            IndependentSeed,
            Knowledge,
            Proposal,
            Review,
            Scope,
            Seed,
        ):
            (args.output / (model.__name__ + ".schema.json")).write_text(
                json.dumps(model.model_json_schema(), indent=2) + "\n", encoding="utf-8"
            )
        result = {"schemas": str(args.output)}
    elif args.discovery_command == "policy":
        result = DiscoveryPolicy().model_dump(mode="json")
    elif args.discovery_command == "benchmark":
        policy = (
            DiscoveryPolicy.model_validate_json(args.policy.read_bytes())
            if args.policy
            else DiscoveryPolicy()
        )
        if args.no_rank_ic_coverage:
            policy = DiscoveryPolicy.model_validate(
                {**policy.model_dump(mode="json"), "require_rank_ic_coverage": False}
            )
        result = prepare_benchmark(
            args.data_root,
            args.output,
            policy,
            profile=args.data_profile,
            reuse_measurements=args.reuse_measurements,
        )
    elif args.discovery_command == "compare-study":
        from .compare_study import compare_study

        result = compare_study(args.data_root, args.benchmark, args.study, args.output)
    elif args.discovery_command == "candidate-diagnostics":
        from .compare_study import supplement_candidate_diagnostics

        result = supplement_candidate_diagnostics(args.data_root, args.study)
    elif args.discovery_command == "target-benchmark":
        from .target import prepare_target_benchmark

        result = prepare_target_benchmark(args.data_root, args.output, horizon=args.horizon)
    elif args.discovery_command == "progress":
        from .target import target_progress

        result = target_progress(args.study)
    elif args.discovery_command == "freeze-threshold":
        result = freeze_threshold(args.benchmark, args.limit).model_dump(mode="json")
    elif args.discovery_command == "derive-benchmark":
        from .benchmark_revision import derive_benchmark

        result = derive_benchmark(
            args.source,
            args.output,
            DiscoveryPolicy.model_validate_json(args.policy.read_bytes()),
            args.limit,
        )
    elif args.discovery_command == "test":
        result = final_test(args.data_root, args.benchmark, args.study)
    else:
        from research_layer.runtime import ResearchError

        policy = DiscoveryPolicy.model_validate_json((args.benchmark / "policy.json").read_bytes())
        if policy.similarity_limit is None or not (args.benchmark / "threshold.json").is_file():
            raise ResearchError(
                "Freeze the training-calibrated similarity threshold before model research."
            )
        if args.stop_on_target and policy.min_rank_ic is None:
            raise ResearchError("--stop-on-target requires a frozen absolute RankIC target")
        from research_layer.history import HistoryIndex
        from research_layer.hkust import DEFAULT_HKUST_MODEL, hkust_from_env, selected_model

        initial = HistoryIndex(args.history_index).query(limit=1000) if args.history_index else ()
        from .memory import Memory
        from .target import read_training_shortlist

        shortlist = (
            read_training_shortlist(args.training_shortlist, policy)
            if args.training_shortlist
            else ()
        )

        initial = list(initial)
        for memory_root in args.memory:
            if not (memory_root / "discovery.sqlite3").is_file():
                raise ValueError("previous study memory does not exist")
            initial.extend(Memory(memory_root).records())
        design_mode = args.design_json_mode
        if design_mode is None and selected_model(args.model) == DEFAULT_HKUST_MODEL:
            design_mode = "schema"
        provider = hkust_from_env(
            args.model,
            operation_json_modes={"discovery_design": design_mode} if design_mode else None,
            timeout_seconds=75 if args.model == DEFAULT_DISCOVERY_MODEL else 285,
        )
        limits = (
            glm_discovery_limits(pilot=args.pilot)
            if args.model == DEFAULT_DISCOVERY_MODEL or args.pilot
            else None
        )

        async def run():
            try:
                await provider.prepare()
                return await run_study(
                    args.data_root,
                    args.benchmark,
                    args.output,
                    provider,
                    initial_history=initial,
                    model_limits=limits,
                    pilot=args.pilot,
                    training_shortlist=shortlist,
                    stop_on_target=args.stop_on_target,
                    study_context={
                        "final_window_kind": "historical_review",
                        "independent_final_test": False,
                    },
                )
            finally:
                await provider.aclose()

        result = asyncio.run(run())
    print(json.dumps(result, indent=2))
    return 0
