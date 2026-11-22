import asyncio
import json
from pathlib import Path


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
        if name == "run":
            p.add_argument("--model")
            p.add_argument("--design-json-mode", choices=("object", "schema"))
            p.add_argument("--history-index", type=Path)
            p.add_argument("--memory", type=Path, action="append", default=[])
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
        from .contracts import Challenge, Defense, Design, Knowledge, Proposal, Review, Scope, Seed

        args.output.mkdir(parents=True, exist_ok=True)
        for model in (
            DiscoveryPolicy,
            Challenge,
            Defense,
            Design,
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
        result = prepare_benchmark(args.data_root, args.output, policy)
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
        from research_layer.history import HistoryIndex
        from research_layer.hkust import DEFAULT_HKUST_MODEL, hkust_from_env, selected_model

        initial = HistoryIndex(args.history_index).query(limit=1000) if args.history_index else ()
        from .memory import Memory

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
            timeout_seconds=285,
        )

        async def run():
            try:
                await provider.prepare()
                return await run_study(
                    args.data_root, args.benchmark, args.output, provider, initial_history=initial
                )
            finally:
                await provider.aclose()

        result = asyncio.run(run())
    print(json.dumps(result, indent=2))
    return 0
