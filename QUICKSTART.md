# 快速开始（中文）

[English](QUICKSTART.en.md) · [README（中文）](README.md) · [README (English)](README.en.md)

目标：拿到仓库后，**不需要 API key 和行情数据**，用几分钟打开老师最该看的界面并跑通离线演示；之后再看如何接入真实数据与模型。

需要配齐什么才能让某类页面 / 命令正常工作（数据目录、API key、artifacts / runs）以及常见报错对照，见 [CONFIGURATION.md](CONFIGURATION.md)。

## 0. 准备

- 已安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)（它会安装项目所需的 Python 3.11+ 和依赖）。
- 首次启动需要网络来下载 Python 依赖。
- **不需要 Node.js**：仓库已带构建好的 `web/dist/`。只有修改前端源码并重建时才需要 Node.js 20+。
- 可选：组内共享的 `data/`（约 640 MB）以及模型 key，仅 live research 需要。

获取代码或更新到最新版（截至 2026-12-16，远端默认分支为 `codex/research-layer`）：

```bash
git clone https://github.com/K2-o2/MAFS6100Y-Multi-Agent-System.git
cd MAFS6100Y-Multi-Agent-System

# 已经 clone 过时：
git fetch origin
git switch codex/research-layer
git pull --ff-only
```

## 1. 一键启动

- **macOS**：在 Finder 中双击 `start.command`（或在终端运行 `bash start.sh`）。
- **Windows**：双击 `start.bat`。
- **Linux / 终端**：运行 `bash start.sh`。

脚本会依次执行 `uv sync --frozen --all-extras`、检查 `web/dist/index.html`、启动本地服务，并在服务就绪后打开浏览器，默认进入 **Factor Library**（因子库）。它会自动避开已被占用的 8765 端口，并把实际地址打印在终端。保持终端窗口打开；按 `Ctrl+C` 停止。

要直接打开其他页面：

```bash
bash start.sh factors        # 默认，因子库
bash start.sh workflows      # Research Workflow（离线 walkthrough）
bash start.sh improvements   # Research Improvements
bash start.sh discovery      # Knowledge & Benchmark
bash start.sh pipeline       # Mining Pipeline
bash start.sh launch         # Launch
```

Windows 下把命令换成 `start.bat workflows` 等。已经启动服务后，也可以点击左侧导航，或直接访问 `http://127.0.0.1:8765/?view=workflows` 这类地址（以终端打印的端口为准）。

## 2. 老师检查：5 分钟看什么（不需要 key、不需要行情）

1. **Factor Library（默认页）**。顶部应有 `19 factors` 和 `Alpha101 admission · 12 factors`。默认选中的是 **Higher-low streak persistence**（`f-876116e71771`）：验证期 RankIC 0.01519，击败 85/101 个 Alpha101 基准，百分位 84.16，最大训练相似度 0.5486；页面同时展示 train / validation 指标、年度图、分组收益和覆盖。左侧可以切换到其余 18 条记录。
2. **Research Workflow → Open factor walkthrough**。点击这个按钮，等几秒到几十秒即可看到完整 C1–C8 案例。它使用预设角色、20 只合成股票和真实 C6/C7 数值计算，不调用任何模型。流程会以 `Stopped · insufficient evidence` 结束——合成数据不能产生真实研究结论，这是设计使然，不是运行失败；点 C1–C8 的卡片和 Next 可查看输入、输出和计算指标。
3. **Research Improvements**。读一读当前版本新增的五类验证诊断、主公式/对照的配对评估和跨批次反馈；页面上的链接可跳到 Mining Pipeline。
4. **Knowledge & Benchmark / Mining Pipeline**。若有组内共享的 `artifacts/discovery/`，这里还能看到 Alpha101 基准表、历史因子卡片、完整 leaderboard、研究存档和并行挖掘各批次的辩论。**这些本地 artifacts 不随 Git 分发**；干净 clone 中可能只显示流程说明和公式目录。只看已经提交的成果请用第 1 步的 Factor Library。
5. **Launch / Market data 模式**会调用真实模型，可能产生费用；老师检查不需要点。

如果默认页顶部显示的不是 19 factors / 12 admissions，先确认你在 `codex/research-layer` 的最新提交上并重新运行 `bash start.sh`。

## 3. 手动启动（与一键脚本等价）

```bash
uv sync --frozen --all-extras
uv run research serve --host 127.0.0.1 --port 8765
```

然后在浏览器打开 `http://127.0.0.1:8765/`。`research serve` 不会自动打开浏览器。端口被占用时改用 `--port 8766`。

`web/dist/` 已随仓库提供，不需要首次构建。如果它缺失，或你修改了 `web/src/`：

```bash
npm --prefix web ci        # 仅在需要重装依赖时
npm --prefix web run build
```

这需要 Node.js 20+。构建后请重启 `serve`。没有 `web/dist/index.html` 时，服务会返回 503 / “web build missing”；白屏最常见的原因就是没有构建或还在用旧构建。

开发检查：

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
npm --prefix web run check
npm --prefix web run test:showcase
```

## 4. 可选：不打开网页的离线演示

两条命令都不调用模型、不需要 key 和行情，输出目录必须是不存在的新目录。

```bash
# C1–C5 研究设计辩论（产物只有研究设计，不回测）
uv run research demo --output runs/quickstart-demo

# C1–C8 完整合成演示：预登记 → C6 回测 → C7 指标 → C1 复核 → C8 归档
uv run research workflow-demo \
  --output artifacts/workflow-demo \
  --code-commit "$(git rev-parse HEAD)" \
  --code-state dirty
```

`research demo` 的输出在 `runs/quickstart-demo/report.md`、`result.json` 和 `plans/`。`workflow-demo` 的结果在 `artifacts/workflow-demo/run/workflow.json`，`run/cycles/` 保存各轮历史，`run/packages/` 保存研究包；它的合成证据同样会以 `insufficient_evidence` 停止。PowerShell 写法：

```powershell
$commit = git rev-parse HEAD
uv run research workflow-demo --output artifacts/workflow-demo --code-commit $commit --code-state dirty
```

网页版对应 **Research Workflow** 的按钮 **Open factor walkthrough**；重复打开会复用同一个任务。

## 5. 可选：接入真实数据与模型

**先准备数据，再配置 key。** 组内共享的 `data/` 放到仓库根目录，结构包括 `OHLCVolumeMktCap/s*.csv`、`MASTER_UNIVERSE_*.csv`、`security_master_*.csv` 和 `SPY_*.csv`。仓库不提交行情数据。

```bash
# 先做数据就绪检查；--output 必须使用新目录
uv run research data-check \
  --data-root data \
  --request examples/research_request.json \
  --output artifacts/data-check-first
```

检查通过时退出码为 0，数据缺口或无效输入为 1；输出目录下的 `coverage/report.json` 是报告，`coverage/gaps.csv` 是缺口明细。当前真实数据的已知缺口与处理约定见 [docs/DATA_REPAIR.md](docs/DATA_REPAIR.md)，不要用填充或删股票绕过检查。

推荐用本机配置命令保存 key（不要写进文件、命令行参数或 Git）：

```bash
uv run research config set-key                      # DeepSeek
uv run research config set-key --provider hkust     # 港科 HKUST
uv run research config show
```

HKUST 还可用 `uv run research hkust models` 查看可用模型；设置 key 后需要重启 `research serve`。然后在 `Research Workflow` 选择 **Market data · HKUST**（或 **Market data · DeepSeek**）并填写研究请求；也可以运行：

```bash
uv run research serve --data-root data --port 8765
```

live 流程、C6 账本与 C7 的固定 1 bps 验收、C8 本地研究库/研究包和研究包导入导出，详见 [docs/GUIDE.md](docs/GUIDE.md) 第 10–15 节。Alpha101 discovery 的 benchmark 构建、阈值冻结、模型运行与最终评估命令见 [docs/ALPHA101_DISCOVERY.md](docs/ALPHA101_DISCOVERY.md)。重跑 discovery/mining 会消耗真实模型额度，老师检查不需要执行。

## 6. 常见问题

- **`uv: command not found`**：按上面的链接安装 uv，然后重新打开终端。
- **`research: command not found`**：使用 `uv run research ...`，不要依赖全局安装。
- **网页 404 / 白屏 / `web build missing`**：确认 `web/dist/index.html` 存在；运行 `npm --prefix web ci && npm --prefix web run build`，再重启服务。
- **端口被占用**：一键脚本会自动换到空闲端口；手动启动时改用 `--port 8766`。也可以 `PORT=8899 bash start.sh`（Windows 为 `set PORT=8899` 后运行 `start.bat`）。
- **Knowledge & Benchmark 的榜单或 Mining Pipeline 是空的**：先确认本地存在 `artifacts/discovery/`（不随 Git 分发）；这不是一键启动失败。Factor Library 和离线 walkthrough 不受影响。
- **walkthrough 最后是 Stopped / insufficient evidence**：这是合成数据演示的预期结果，不是错误；它仍然展示完整的 C1–C8 输入输出和 C6/C7 计算结果。
- **不想产生 API 费用**：只使用 `research demo`、`workflow-demo`、Research Workflow 的 **Open factor walkthrough**；不要在 Launch 或 Market data 模式下发起研究。
- **Windows**：PowerShell 同样使用 `uv run ...`；若 uv 不在 PATH，可用 `.\.venv\Scripts\python.exe -m research_layer ...`。在资源管理器双击 `start.bat`，命令行选择页面则运行 `start.bat workflows`。
- **macOS 双击 `start.command` 没反应**：在终端进入仓库运行 `bash start.sh`；必要时先执行 `chmod +x start.sh start.command`。
- **`start.sh` 首次执行要多久**：主要是下载 Python 依赖，通常几十秒；以后启动很快。若 `web/dist/` 被删掉，脚本会要求本机有 Node.js 并自动重建前端。

## 7. 安全规则

- 不提交 `.local/`、`.env`、`data/`、`runs/`、`artifacts/`。
- 不把 key 粘贴到聊天、文档、截图或命令行历史；key 只存在本机 `.local/env`。
- 提交前检查：

```bash
git status --short
git grep -nE 'sk-[A-Za-z0-9]{16,}|API_KEY *= *[^ ]+' || true
```

更完整的研究协议与当前结果见 [README.md](README.md) 和 [docs/ALPHA101_DISCOVERY.md](docs/ALPHA101_DISCOVERY.md)。
