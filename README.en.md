# MAFS6100Y Multi-Agent Factor Research Workbench

**English** | [中文](README.md) · [Quick Start](QUICKSTART.en.md) | [快速开始](QUICKSTART.md)

A multi-agent research workbench for cross-sectional US equity factors. C1–C8 roles cover research scope, evidence retrieval, hypothesis and challenge, a preregistered experiment, C6 backtests, C7 metric assessment, C1 review and C8 archiving. Successful results, failures, revisions and later-window rejections all remain on record, with exploratory results separated from evidence under frozen protocols.

## Teacher check: start with one click

| System | Action |
| --- | --- |
| macOS | Double-click `start.command` (or run `bash start.sh` in a terminal) |
| Windows | Double-click `start.bat` |
| Linux / terminal | Run `bash start.sh` |

The script syncs the Python dependencies, starts the local server and opens a browser. It lands on **Factor Library** by default. No API key, market data or Node.js is needed: the built frontend is in the repository. The first start only needs network access to install Python dependencies; install [uv](https://docs.astral.sh/uv/getting-started/installation/) first.

To open another page directly, run `bash start.sh <view>` (on Windows, `start.bat <view>`):

| `<view>` | Page | What is there |
| --- | --- | --- |
| `factors` (default) | Factor Library | **Start here**: 19 saved factor records, 12 admitted under the current Alpha101 rule; the highest validation-percentile factor opens by default. |
| `workflows` | Research Workflow | Click **Open factor walkthrough** for the complete C1–C8 flow with scripted roles, synthetic prices and real C6/C7 calculations. No API required. |
| `improvements` | Research Improvements | Explains five new validation diagnostics, paired controls and batch feedback. |
| `discovery` | Knowledge & Benchmark | Alpha101 knowledge cards, research process, benchmarks, leaderboard and study archive. The complete leaderboard/archive needs local `artifacts/discovery/` (not distributed through Git). |
| `pipeline` | Mining Pipeline | Batches, candidates and debate records from parallel GLM mining; needs local `artifacts/discovery/`. |
| `launch` | Launch | Starts live research; needs market data and a model key. |

If the default port 8765 is occupied, the script uses the next free port and prints the actual address. See [QUICKSTART.en.md](QUICKSTART.en.md) for the teacher route and troubleshooting, or [QUICKSTART.md](QUICKSTART.md) for the Chinese steps.

For why a page may be empty and which data / API key / local artifacts each page needs, plus the agent handoff checklist, see [CONFIGURATION.md](CONFIGURATION.md) (Chinese with an English quick reference).

## Progress as of 2026-12-16

This update is synced to the remote default branch `codex/research-layer` (`449ed9a`, PR #4 merged on 2026-12-16), including its latest code, factor library and dashboards.

- **Alpha101 knowledge-assisted discovery**: 101 source formula cards serve as both knowledge and a frozen benchmark. C1–C8 first propose a mechanism, retrieve references, submit a primary formula and a one-change control, then run paired backtests, validation diagnostics and batch feedback. Validation diagnostics include five score groups, lookback sensitivity, holding period, market-cap groups and a simple baseline. See [Alpha101 discovery](docs/ALPHA101_DISCOVERY.md).
- **Current factor admission**: under the full 101-factor Alpha101 benchmark, validation RankIC must be at or above the **50th percentile** and maximum comparable training similarity must be **below 0.60**. Cost-adjusted performance, ablations, C1 decisions and later-window results remain on display as research evidence; they are not gates for this admission rule. Earlier studies retain the policy frozen at their time (v1/v2); it is not rewritten retroactively. See [Alpha101 discovery](docs/ALPHA101_DISCOVERY.md).
- **Factor Library**: **19** records, of which **12** carry the `Alpha101 admission` mark. The default is **Higher-low streak persistence** (`f-876116e71771`): validation RankIC **0.01519**, **85/101** baselines beaten, percentile **84.16**, maximum training similarity **0.5486**, and validation net return **+0.61%** after a 1 bps one-way cost. The library also keeps admitted factors with a negative net return: admission is based on benchmark-relative RankIC and training-period novelty, not a profitability certification.
- **Absolute RankIC 0.05 milestone**: the 20-session **Residual drawdown reversion within subindustry peer groups** candidate reached validation RankIC **0.058381** on 2020–2022 (train **0.032865**, matched control validation **0.043143**, 100% paired coverage). Its frozen 2023–2026 historical review returned RankIC **−0.009449** and net return **−2.2522%**, recorded as `not_qualified`. **It met the development target but failed the later review; do not present the target as achieved.**
- **Research-flow upgrades**: the complete C1–C8 workflow, the fixed 1 bps one-way C7 assessment, the C6 unit ledger, the C8 local research store and research-package exchange, and the bounded C1 revision loop all remain. The web workbench also provides Mining Pipeline and Research Improvements views for the Alpha101 work.

All of this is historical research evidence, not investment advice or a tradability certification.

## Layout

| Path | Contents |
| --- | --- |
| `src/research_layer/` | C1–C8 orchestration, discovery, factor library, web/CLI server |
| `src/execution_layer/` | Content-hashed snapshots, DSL, C6 backtest ledger and C7 metric protocol |
| `web/src/`, `web/dist/` | React + TypeScript + Plotly source and the **built** page |
| `factor_library.json` | 19 committed factor results (12 Alpha101 admissions) |
| `tests/`, `docs/`, `configs/`, `tools/` | Tests, research notes, config templates, helper tools |

## Documentation

- [CONFIGURATION.md](CONFIGURATION.md): configuration and agent handoff guide (data directory, API keys, artifacts/runs and common messages).
- [QUICKSTART.en.md](QUICKSTART.en.md) (English) / [QUICKSTART.md](QUICKSTART.md) (中文): first start, teacher route, offline demos, live runs and troubleshooting.
- [docs/ALPHA101_DISCOVERY.md](docs/ALPHA101_DISCOVERY.md): current research policy, benchmark construction, validation results and full commands.
- [docs/ALPHA101_WEB_SHOWCASE.md](docs/ALPHA101_WEB_SHOWCASE.md): the web historical examples and C1–C8 process (Chinese).
- [docs/GUIDE.md](docs/GUIDE.md): detailed C1–C8 / C6–C8 and local-study-store commands and definitions (Chinese; its web navigation section predates the current multi-page workbench, so use this README / QUICKSTART for the pages).
- [docs/DATA_REPAIR.md](docs/DATA_REPAIR.md): source price gaps and data preparation. [CONTEXT.md](CONTEXT.md): glossary (Chinese).

## Stack

Python 3.11+, Pydantic v2, uv, pytest / ruff; React 19 + TypeScript + Plotly (esbuild build); DeepSeek official API and the HKUST school gateway, with offline mocks that need no key.

## Development checks

```bash
uv sync --frozen --all-extras
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
npm --prefix web run check
npm --prefix web run test:showcase
npm --prefix web run build
```

After editing `web/src/`, run the last build command and commit `web/dist/` so the one-click start stays build-free. Run `npm --prefix web ci` only when frontend dependencies need reinstalling (Node.js 20+ required).

## Data and security

- `data/` (about 640 MB of market data), `runs/`, `artifacts/` and `.local/` are not committed; obtain or generate them locally. A clean clone can still show the complete committed Factor Library and run the offline Research Workflow walkthrough. Leaderboard/pipeline pages that depend on local artifacts need those artifacts prepared separately.
- API keys live in the local `.local/env` (mode 600, gitignored). Never put them in requests, pages, logs or Git.
- Do not commit real keys, personal paths, market data or run artifacts.
