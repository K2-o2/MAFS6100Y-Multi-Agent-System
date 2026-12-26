# 配置与 Agent 接手指引

这份文档回答一个问题：**接手这个仓库时，要配齐什么，才能让对应页面/命令正常运行？** 先看 [README.md](README.md) 和 [QUICKSTART.md](QUICKSTART.md)；本文说明数据、密钥、本地 artifacts 和常见报错的来源。

基线：远端 `codex/research-layer` 的 `449ed9a`（2026-12-16）加上本次一键启动与文档更新。

## 1. 先选场景

| 要做什么 | 需要配齐 | 不需要 | 入口 |
| --- | --- | --- | --- |
| 给老师演示：Factor Library、Research Improvements、流程图 | 本仓库 + `uv` + 一个 Git checkout | 行情、API key、本地 artifacts、Node.js | 双击 `start.command` / `start.bat`，或 `bash start.sh` |
| 离线 walkthrough / CLI demo | 同上 | 同上 | `bash start.sh workflows`，或 `research demo`、`research workflow-demo` |
| Launch 发起 live 研究 | DeepSeek key + 数据目录 | 本地 artifacts | `Launch` 页面 |
| Research Workflow · Market data | 数据目录 + 对应 provider 的 key | 本地 artifacts | `Research Workflow` 页面 |
| 看完整 Knowledge & Benchmark 榜单 / Mining Pipeline | 本地 `artifacts/discovery/`（外加 benchmark 目录） | API key | 页面会读本地文件，不需要重算 |
| 重跑 discovery / mining | 准备好的数据快照、冻结 benchmark / 阈值、HKUST key 与额度 | — | 见 [ALPHA101 discovery](docs/ALPHA101_DISCOVERY.md) |

最短路径：`uv sync --frozen --all-extras` → `bash start.sh`。干净 checkout 默认不需要配置任何密钥或数据。

> 工作流会记录代码版本，**从源码 ZIP 解压而没有 `.git` 时的 workflow 启动会被拒绝**（“A Git checkout is required…”）。请用 `git clone`，不要只下载 ZIP。

## 2. 四种目录不要混淆

| 路径 | 是什么 | 从哪里来 | 是否入库 |
| --- | --- | --- | --- |
| `data/` | 行情**输入**：OHLCV、市值、成分区间、SPY 等 | 组内共享位置复制 | 否，`.gitignore` 排除 |
| `runs/` | 网页 run 历史、`.workflows/` 任务、`.launch/` 启动日志 | 页面或 CLI 运行时生成 | 否 |
| `artifacts/` | 发现研究、基准、comparison、最终评估等**输出** | CLI / 团队共享的本地产物 | 否 |
| `factor_library.json` | 已审阅保存的因子摘要（当前 19 条，12 条 Alpha101 准入） | 已提交在仓库中 | **是** |
| `.local/` | 本机 key、history 索引、C8 本地 store 等 | 本机生成 | 否，绝不外传 |
| `web/dist/` | 已构建前端，一键启动直接使用 | 本次更新已纳入仓库 | **是** |

`data/` 是输入；`artifacts/`、`runs/` 是本地输出；`factor_library.json` 是已提交的摘要。页面是空的还是有内容，大多取决于后两者是否存在，而不是有没有 key。

## 3. 数据目录

### 3.1 默认位置与结构

`serve`、`run`、`data-check` 等命令默认使用仓库根目录的 `data/`（`--data-root data`）。当前交接数据约 642 MB，结构如下，**文件名是代码中的固定常量**：

```text
data/
├── OHLCVolumeMktCap/s<digits>.csv
├── MASTER_UNIVERSE_sp500_membership_extended_asOf20260930_v2.csv
├── SPY_OHLCVolume_upTo20260930.csv
├── security_master_with_provisional_classifications.csv
├── permno_to_ticker_mapping.csv
└── sp500_stocks_universe_20000101_20260930.csv
```

- `src/execution_layer/data.py` 硬性读取 `OHLCVolumeMktCap/s*.csv`、membership 和 SPY；`src/research_layer/us_data.py` 的 `REQUIRED_FILES` 还列出 security master、mapping 和 universe 文件。不要只在别的目录放一个重命名后的快照。
- 价格文件表头包含 `DATE, Adj_Open, Adj_High, Adj_Low, Adj_Close, Adj_Volume, Adj_MktCap`；成分文件用 PERMNO/日期区间。样例见现有 `data/` 文件。
- `data/` **不随 Git 分发**。请向组内要完整目录并放到仓库根目录，或启动时显式指定：

```bash
uv run research serve --data-root /absolute/path/to/data --port 8765
```

一键脚本 `start.sh` 不接收 `--data-root`，它使用默认的 `data/`。数据在别处时请用手动命令启动。`PORT` 或 `--port` 可用于避让已被占用的端口。

### 3.2 先检查，再 live

```bash
uv run research data-check \
  --data-root data \
  --request examples/research_request.json \
  --output artifacts/data-check-first
```

`--output` 必须是新目录；退出码 0 表示通过，1 表示发现缺口或无效输入（**不一定表示程序坏了**）。输出目录下的 `coverage/report.json` 是报告，`coverage/gaps.csv` 是明细。当前真实数据存在已知缺口，修复与约定见 [docs/DATA_REPAIR.md](docs/DATA_REPAIR.md)；不要自行填补或删股票来绕过检查。

数据不完整时，live 研究会在模型生成前或 C6/C7 处以 `data_not_ready` / “Required source data is incomplete or invalid” 停止。这是研究门槛，不是可以通过 key 解决的错误。

### 3.3 discovery 的“数据”另算

Alpha101 discovery/mining 用的是**预先准备、带日期覆盖和修复记录的行情快照**（例如原工作区的 `artifacts/alpha101-data-causal-*`、`artifacts/alpha101-data-causal-fullspan-*`），不是所有子命令都直接吃 `data/`。具体路径由每次命令的 `--data-root` 显式给出；完整步骤和已知缺失见 [ALPHA101 discovery](docs/ALPHA101_DISCOVERY.md) 与 [docs/DATA_REPAIR.md](docs/DATA_REPAIR.md)。

## 4. API key 与模型配置

### 4.1 共通的规则

- **首选** `research config set-key`，它在终端隐藏输入并写本机文件，不出现在命令历史里。
- DeepSeek 与 HKUST 的 key 完全分开：环境变量分别是 `DEEPSEEK_API_KEY`、`HKUST_API_KEY`；默认文件分别是 `.local/env`、`.local/hkust.env`。
- 对应的**环境变量优先于** `.local/` 文件。文件权限由命令设为 600，`.local/` 已 gitignore。
- **`.env` 不会自动加载**；`.env.example` 只是说明模板。不要以为把 key 写在 `.env` 里就生效。
- 改完 key 后**重启 `research serve`**；用新的 key 的 CLI 命令直接重新运行即可。
- 不要把任何 key 写进代码、文档、命令行参数、截图或 Git 历史。

常用命令：

```bash
uv run research config set-key                      # DeepSeek → .local/env
uv run research config set-key --provider hkust     # HKUST → .local/hkust.env
uv run research config show                         # 只看是否已设置，不显示值
uv run research config show --provider hkust
uv run research config clear --provider hkust       # 清除本机文件
uv run research hkust status                        # 只检查本机配置，不联网
```

### 4.2 DeepSeek

- 必填：`DEEPSEEK_API_KEY`。
- 可选：`DEEPSEEK_MODEL`（默认 `deepseek-flash`）、`DEEPSEEK_BASE_URL`（默认 `https://api.deepseek.com`）、`DEEPSEEK_REASONING_MODEL`（把 C1/C4 路由到另一个模型）。
- 使用位置：**Launch** 页面（只走 DeepSeek，要求 key 已在**启动服务时**存在）；**Research Workflow → Market data · DeepSeek**。
- 看到 `DEEPSEEK_API_KEY is not set in the server environment` 或 `Configure the DeepSeek API key and restart the server.`：执行 `config set-key`，然后重启服务。
- 需要 `uv sync --frozen --all-extras` 安装 `openai` extra。

### 4.3 港科 HKUST

```bash
uv run research config set-key --provider hkust
uv run research hkust status
uv run research hkust models               # 查询学校当前可用模型
uv run research hkust check --probe        # 发一次小生成，会消耗学校额度
```

- 必填：`HKUST_API_KEY`，只存在 `.local/hkust.env`；不要和 DeepSeek key 混用。
- 可选：`HKUST_MODEL`（网页/常规工作流默认 `deepseek/deepseek-v4-flash-0731`；discovery 默认 `z-ai/glm-5.3-flash`）、`HKUST_REASONING_EFFORT`（`none` / `low` / `medium` / `high`；两个默认模型为 `low`）、`HKUST_JSON_MODE`（`object` 或 `schema`，默认 `object`）。
- 使用位置：**Research Workflow → Market data · HKUST**，以及 `research discovery` / `research mining`。Launch 页面不使用 HKUST。
- 页面提示 `HKUST API key is not configured…`：配置后重启服务。`HKUST HTTP 401/402/403/404` 分别对应拒绝、权限、余额、模型或端点问题；用 `hkust models` 刷新模型清单，不要静态写死模型列表。
- `check --probe` 只验证一次结构化小调用，费用/额度和较长研究仍受学校网关与预算约束。

### 4.4 其他可选 provider

`research workflow --provider openai` 是遗留可选项，需要 `OPENAI_API_KEY` 和显式 `OPENAI_MODEL`；不需要它的离线演示与默认 DeepSeek/HKUST 流程可以忽略。

## 5. artifacts 与 runs：为什么页面会有空/提示

页面访问的 artifacts **不从 Git 下载**，路径也不是通过 CLI/环境变量配置的：它们固定从**仓库根目录的 `artifacts/`** 读取（`discovery/` 及其 benchmark 目录）。把组内共享的这一层放到仓库根目录，刷新页面即可，不需要重跑研究。

```
artifacts/
├── alpha101-benchmark-*/             # Knowledge & Benchmark 基准（含 benchmark.json / policy.json / threshold.json）
├── alpha101-dated-*/
└── discovery/
    ├── studies/<study-id>/            # 每个研究：study.json、policy.json、study-context.json、
    │                                   # benchmark.json、results/、release.json、final-test/report.json
    ├── jobs/<study-id>.json           # 并行挖掘 supervisor 的 lane 状态（Mining Pipeline）
    ├── comparisons/<name>/comparison.json
    └── policy-reviews/*.json
```

| 页面/内容 | 读取什么 | 缺失时是什么样 |
| --- | --- | --- |
| Factor Library（19 条、12 条准入） | `factor_library.json` | 已提交，**不受影响** |
| Knowledge & Benchmark：流程、101 张公式卡 | 代码内置 catalogue | 不受影响 |
| Historical factor showcase / Factor leaderboard / study archive | `artifacts/discovery/studies` + benchmark 目录 | 0 条历史案例、0 个 measured versions（“— comparable factors”只是没有基准数据） |
| Mining Pipeline 的批次、候选、辩论 | `artifacts/discovery/studies`、`jobs` | “No study artifacts / Awaiting study”，0 studies |
| 旧因子的 `debate` 标签 | 对应 `runs/<run_id>/` | 显示“not in this checkout”的说明，不再是 `unknown run` 红字 |

`runs/` 是第三类本地数据：网页 Launch 和旧 C1–C5 run 的历史、`.workflows/` 中网页 walkthrough（`runs/.workflows/<job-id>/`）都存在这里。全新 clone 的 `runs/` 为空是正常的；`Factor Library` 默认的 12 条 Alpha101 因子用 Mining Pipeline 链接，不依赖旧 `runs/`。

**建议**：给老师检查只需默认的 Factor Library + Research Workflow 按钮；完整榜单/流水线要一起移交 `artifacts/`（还有可选 `runs/`），不要把这些当成需要 API key 才能修复的问题。

## 6. 常见提示/报错对照

| 页面提示 / 现象 | 缺少什么 | 怎么处理 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY is not set in the server environment` | DeepSeek key 未设置，或设置后没重启 | `config set-key` → 重启 `research serve` |
| `Configure the DeepSeek API key and restart the server.` | 同上 | 同上 |
| `HKUST API key is not configured…` | HKUST key 未设置，或没重启 | `config set-key --provider hkust` → 重启 |
| `Market data directory is unavailable… --data-root` | `--data-root` 指向的目录不存在 | 放好 `data/`，或 `--data-root /绝对路径` 重启 |
| `data_not_ready`、`Required source data is incomplete or invalid` | 行情缺价格/开盘价/成分区间 | 先 `research data-check`；按 `docs/DATA_REPAIR.md` 准备快照 |
| `No study artifacts`、`0 historical examples`、`— comparable factors` | `artifacts/discovery/` 或 benchmark 产物不在本机 | 复制对应 `artifacts/`，刷新；不是 HTTP 故障 |
| `Study records are temporarily unavailable. Retrying automatically.` 持续出现 | 后端请求失败（服务/端口/网络），或 artifacts 目录读取异常 | 确认服务进程和端口后刷新；若 URL 带旧的 `?study=`，先去 `?view=pipeline`；确认 `artifacts/discovery/studies/<id>/study.json` 齐全 |
| 旧因子 debate 显示 “not in this checkout” | 该 run 是历史 run，`runs/` 未随 Git 分发 | 正常；选 12 条 Alpha101 准入因子，或向组内要 `runs/` |
| `web build missing; run npm --prefix web run build` / 白屏 | `web/dist/index.html` 缺失或旧构建 | `npm --prefix web ci && npm --prefix web run build`（Node 20+）；仓库已带构建，通常不会遇到 |
| `A Git checkout is required to record the workflow code version` | 从 ZIP 解压、没有 `.git` | 用 `git clone`；在 Git checkout 内运行 |
| `No module named 'openai'` / `polars` / `numpy` | 只装了基础依赖 | `uv sync --frozen --all-extras`（或 `--extra openai` 等） |
| `HKUST HTTP 401/402/403/404`、`HKUST model … unavailable` | key 无效、无额度、模型不可用 | `research hkust status` / `models`，重设 key 或显式选可用模型 |
| `insufficient_evidence`、`not_qualified` | **不是错误**：合成演示或未通过冻结门槛 | 保留记录即可；这是研究结论 |
| `data-check` 退出码 1 | 数据缺口（按设计返回） | 看 `coverage/report.json` 与 `gaps.csv` |

> 端口 8765 被占用不是错误：`start.sh` 会自动换到下一个空闲端口。想指定端口：`PORT=8899 bash start.sh`，或手动 `--port`。

## 7. 路径与覆盖项（高级）

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `serve --runs` | `runs` | 网页 run 根目录 |
| `serve --data-root` | `data` | live 研究/数据检查的数据目录 |
| `serve --factor-library` | `factor_library.json` | 网页读取的因子库 |
| `serve --web-dist` | `web/dist` | 已构建前端 |
| `MAFS_CONFIG_DIR` | `<repo>/.local` | key 文件所在目录（不要把它提交或分享） |
| `MAFS_HISTORY_INDEX` | `.local/history/index.sqlite3` | 统一历史索引 |
| `RESEARCH_FACTOR_LIBRARY` | `factor_library.json` | `research factor ...` 子命令的默认库路径 |
| `--store` | `.local/research-store` | C8 本地研究库 |
| `artifacts/` | `<repo>/artifacts` | **硬编码**；网页没有 artifacts 路径参数 |

## 8. 接手清单

1. `git clone` 后进入仓库，确认 `git log -1` 是预期版本；工作区有改动时先不要覆盖别人的修改。
2. `uv sync --frozen --all-extras`；`uv run pytest -q`（当前 560 passed）。
3. `bash start.sh`：Factor Library 顶部应显示 `19 factors` 和 `Alpha101 admission · 12 factors`；默认因子是 **Higher-low streak persistence**。
4. `Research Workflow → Open factor walkthrough`：等它完成，预期停在 `Stopped · insufficient evidence`（合成演示，不是报错）。
5. 要 live：按第 3 节放好 `data/` 并 `data-check`；按第 4 节设置 key 并重启；HKUST 先 `hkust status` → `models` → `check --probe`。
6. 要完整看板：复制 `artifacts/`（以及可选的 `runs/`）到仓库根目录，刷新页面；`?view=pipeline` 没有 study 时先看 plain URL。
7. 不要提交 `.local/`、`.env`、`data/`、`runs/`、`artifacts/`、个人路径或真实 key；构建前端源码后要同步提交 `web/dist/`。
8. 需要重跑 discovery/mining 前先读 [docs/ALPHA101_DISCOVERY.md](docs/ALPHA101_DISCOVERY.md)；那会消耗真实模型额度。

## English quick reference

- **Zero-config**: a Git checkout plus `uv`; run `bash start.sh` (macOS double-click `start.command`, Windows `start.bat`). No market data, API key, artifacts or Node.js are needed for Factor Library and the offline walkthrough. (Node 20+ is only for rebuilding `web/src/`.)
- **Data**: default `data/`; required files are `OHLCVolumeMktCap/s*.csv`, `MASTER_UNIVERSE_sp500_membership_extended_asOf20260930_v2.csv`, `SPY_OHLCVolume_upTo20260930.csv` and the reference CSVs listed in `src/research_layer/us_data.py`. Use `--data-root` for another location and run `research data-check` first.
- **Keys**: DeepSeek → `DEEPSEEK_API_KEY` or `.local/env`; HKUST → `HKUST_API_KEY` or `.local/hkust.env`. Configure with `uv run research config set-key [--provider hkust]`, then restart `research serve`. `.env` is not loaded automatically. Keys are separate and must never be committed.
- **Artifacts/runs**: the full Knowledge & Benchmark leaderboard and Mining Pipeline read `artifacts/discovery/` (plus `artifacts/alpha101-benchmark-*`); legacy factor debate details read `runs/`. Neither is in Git, so empty pages are expected until those directories are copied in. Paths are relative to the repository root; there is no artifacts CLI flag.
- **Common non-errors**: `insufficient_evidence` after the walkthrough, `data-check` exit code 1 for real data gaps, and port 8765 being occupied (the launcher chooses the next free port).
