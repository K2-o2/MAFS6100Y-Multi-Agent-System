# Quick Start (English)

[中文](QUICKSTART.md) · [README (English)](README.en.md) · [README（中文）](README.md)

Goal: after getting the repository, open the pages your teacher should see and run an offline demonstration within minutes — **with no API key and no market data**. Live data and model setup come afterwards.

For what each type of page or command needs (data directory, API keys, artifacts/runs) and a map of common messages, see [CONFIGURATION.md](CONFIGURATION.md) (Chinese, with an English quick reference).

## 0. Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/) is installed (it installs the project's required Python 3.11+ and dependencies).
- The first start needs network access to download Python dependencies.
- **Node.js is not required**: the built `web/dist/` is in the repository. Node.js 20+ is only needed when editing the frontend source and rebuilding it.
- Optional: the shared `data/` directory (about 640 MB) and model keys, needed only for live research.

Get the code or update to the latest version (the remote default branch was `codex/research-layer` as of 2026-12-16):

```bash
git clone https://github.com/K2-o2/MAFS6100Y-Multi-Agent-System.git
cd MAFS6100Y-Multi-Agent-System

# If already cloned:
git fetch origin
git switch codex/research-layer
git pull --ff-only
```

## 1. One-click start

- **macOS**: double-click `start.command` in Finder (or run `bash start.sh` in a terminal).
- **Windows**: double-click `start.bat`.
- **Linux / terminal**: run `bash start.sh`.

The script runs `uv sync --frozen --all-extras`, checks `web/dist/index.html`, starts the local server and opens a browser once the server is ready. It lands on **Factor Library** by default. It automatically avoids an occupied port 8765 and prints the actual address in the terminal. Keep the terminal window open; press `Ctrl+C` to stop.

To open another page directly:

```bash
bash start.sh factors        # default, Factor Library
bash start.sh workflows      # Research Workflow (offline walkthrough)
bash start.sh improvements   # Research Improvements
bash start.sh discovery      # Knowledge & Benchmark
bash start.sh pipeline       # Mining Pipeline
bash start.sh launch         # Launch
```

On Windows use `start.bat workflows` and so on. Once the server is running, you can also click the sidebar or go directly to an address such as `http://127.0.0.1:8765/?view=workflows` (use the port printed in the terminal).

## 2. Teacher check: what to see in 5 minutes (no key, no market data)

1. **Factor Library (default page)**. The top should show `19 factors` and `Alpha101 admission · 12 factors`. The default selection is **Higher-low streak persistence** (`f-876116e71771`): validation RankIC 0.01519, 85/101 Alpha101 baselines beaten, percentile 84.16, maximum training similarity 0.5486. The page also shows train / validation metrics, yearly bars, grouped returns and coverage. Use the list on the left to browse the other 18 records.
2. **Research Workflow → Open factor walkthrough**. Click the button; after a few seconds you should see the complete C1–C8 example. It uses scripted roles, 20 synthetic stocks and real C6/C7 numerical calculations, with no model calls. It ends as `Stopped · insufficient evidence` — synthetic data cannot produce a real research conclusion, so this is by design rather than a failure. Click the C1–C8 cards and Next to inspect inputs, outputs and computed metrics.
3. **Research Improvements**. Read about the five new validation diagnostics, paired primary/control assessment and cross-batch feedback; links open Mining Pipeline.
4. **Knowledge & Benchmark / Mining Pipeline**. If you have the shared `artifacts/discovery/`, these pages also show Alpha101 benchmark tables, historical factor cards, the full leaderboard, the study archive and debate records from parallel mining batches. **These local artifacts are not distributed through Git**, so a clean clone may only show the process explanation and formula catalogue. To see the submitted results, use the Factor Library from step 1.
5. **Launch / the Market data modes** call real models and may incur fees; a teacher review does not need them.

If the default page does not show 19 factors / 12 admissions, confirm you are on the latest commit of `codex/research-layer` and run `bash start.sh` again.

## 3. Manual start (equivalent to the one-click script)

```bash
uv sync --frozen --all-extras
uv run research serve --host 127.0.0.1 --port 8765
```

Then open `http://127.0.0.1:8765/` in a browser. `research serve` does not open a browser automatically. If the port is occupied, use `--port 8766`.

`web/dist/` ships with the repository, so no first build is needed. If it is missing, or after editing `web/src/`:

```bash
npm --prefix web ci        # only when dependencies need reinstalling
npm --prefix web run build
```

This requires Node.js 20+. Restart `serve` after building. Without `web/dist/index.html`, the server returns 503 / “web build missing”; a missing or stale build is the usual cause of a blank page.

Development checks:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
npm --prefix web run check
npm --prefix web run test:showcase
```

## 4. Optional: offline demos without opening a browser

Neither command calls a model or needs a key or market data. The output directory must be a new one that does not exist yet.

```bash
# C1–C5 research-design debate (design only, no backtest)
uv run research demo --output runs/quickstart-demo

# Complete synthetic C1–C8 demo: preregistered plan → C6 backtest → C7 metrics → C1 review → C8 archive
uv run research workflow-demo \
  --output artifacts/workflow-demo \
  --code-commit "$(git rev-parse HEAD)" \
  --code-state dirty
```

`research demo` writes `runs/quickstart-demo/report.md`, `result.json` and `plans/`. For `workflow-demo`, the state is in `artifacts/workflow-demo/run/workflow.json`, `run/cycles/` keeps each cycle's history and `run/packages/` holds the research packages. Its synthetic evidence also stops with `insufficient_evidence`. PowerShell form:

```powershell
$commit = git rev-parse HEAD
uv run research workflow-demo --output artifacts/workflow-demo --code-commit $commit --code-state dirty
```

The web equivalent is the **Open factor walkthrough** button on **Research Workflow**; opening it again reuses the same job.

## 5. Optional: connect real data and models

**Prepare the data first, then configure the key.** Put the shared `data/` in the repository root. It includes `OHLCVolumeMktCap/s*.csv`, `MASTER_UNIVERSE_*.csv`, `security_master_*.csv` and `SPY_*.csv`. Market data is not committed.

```bash
# Data readiness check first; --output must be a new directory
uv run research data-check \
  --data-root data \
  --request examples/research_request.json \
  --output artifacts/data-check-first
```

The exit code is 0 when the check passes, 1 for data gaps or invalid input. Under the output directory, `coverage/report.json` is the report and `coverage/gaps.csv` holds the gap details. Known gaps and preparation conventions for the real data are documented in [docs/DATA_REPAIR.md](docs/DATA_REPAIR.md). Do not bypass the checks by filling or dropping stocks.

The recommended way to store keys is the local configuration command (never write keys into files, command-line arguments or Git):

```bash
uv run research config set-key                      # DeepSeek
uv run research config set-key --provider hkust     # HKUST
uv run research config show
```

For HKUST you can also use `uv run research hkust models` to see the available models. Restart `research serve` after setting a key, then choose **Market data · HKUST** (or **Market data · DeepSeek**) on `Research Workflow` and enter a request. You can also run:

```bash
uv run research serve --data-root data --port 8765
```

For the live workflow, C6 ledger, C7's fixed 1 bps assessment, C8 local research store / packages and package import-export, see sections 10–15 of [docs/GUIDE.md](docs/GUIDE.md) (Chinese). For Alpha101 discovery — benchmark construction, threshold freezing, model runs and final evaluation — see [docs/ALPHA101_DISCOVERY.md](docs/ALPHA101_DISCOVERY.md). Re-running discovery/mining spends real model quota; a teacher check does not need it.

## 6. Troubleshooting

- **`uv: command not found`**: install uv from the link above, then reopen the terminal.
- **`research: command not found`**: use `uv run research ...`; do not rely on a global install.
- **404 / blank page / `web build missing`**: make sure `web/dist/index.html` exists; run `npm --prefix web ci && npm --prefix web run build`, then restart the server.
- **Port in use**: the one-click script picks a free port automatically; for a manual start use `--port 8766`. You can also run `PORT=8899 bash start.sh` (on Windows, `set PORT=8899`, then `start.bat`).
- **The Knowledge & Benchmark leaderboard or Mining Pipeline is empty**: check whether local `artifacts/discovery/` exists (it is not distributed through Git). This is not a one-click failure. Factor Library and the offline walkthrough are unaffected.
- **The walkthrough ends in Stopped / insufficient evidence**: that is the expected result for a synthetic demo, not an error; it still shows the complete C1–C8 inputs/outputs and C6/C7 calculations.
- **Avoiding API fees**: use only `research demo`, `workflow-demo` and Research Workflow's **Open factor walkthrough**; do not start research from Launch or Market data modes.
- **Windows**: PowerShell also uses `uv run ...`. If uv is not on PATH, use `.\.venv\Scripts\python.exe -m research_layer ...`. Double-click `start.bat` in Explorer; to select a page from cmd, run `start.bat workflows`.
- **Double-clicking `start.command` on macOS does nothing**: run `bash start.sh` from a terminal in the repository; if needed, run `chmod +x start.sh start.command` first.
- **How long does the first `start.sh` take?**: mostly downloading Python dependencies, usually a few dozen seconds; later starts are fast. If `web/dist/` is missing, the script needs Node.js installed and automatically rebuilds the frontend.

## 7. Security

- Do not commit `.local/`, `.env`, `data/`, `runs/` or `artifacts/`.
- Never paste a key into a chat, document, screenshot or shell history; it belongs only in the local `.local/env`.
- Before committing:

```bash
git status --short
git grep -nE 'sk-[A-Za-z0-9]{16,}|API_KEY *= *[^ ]+' || true
```

For the full current protocol and results, see [README.en.md](README.en.md) and [docs/ALPHA101_DISCOVERY.md](docs/ALPHA101_DISCOVERY.md).
