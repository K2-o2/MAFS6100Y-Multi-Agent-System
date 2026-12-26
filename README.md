# MAFS6100Y 多智能体因子研究工作台

**中文** | [English](README.en.md) · [快速开始（中文）](QUICKSTART.md) | [Quick Start (English)](QUICKSTART.en.md)

一个面向美股横截面因子的多智能体研究工作台：C1–C8 角色从研究范围、证据检索、假设提出与质疑，走到预登记实验、C6 回测、C7 指标验收、C1 复核和 C8 归档。系统保留成功、失败、修订和被复核淘汰的记录，区分探索性结果与冻结协议下的正式证据。

## 老师检查：一键启动

| 系统 | 操作 |
| --- | --- |
| macOS | 双击 `start.command`（或在终端运行 `bash start.sh`） |
| Windows | 双击 `start.bat` |
| Linux / 终端 | 运行 `bash start.sh` |

脚本会同步 Python 依赖、启动本地服务并自动打开浏览器，默认进入 **Factor Library**。不需要 API key、行情数据或 Node.js；仓库已带构建好的前端。首次启动只需联网安装 Python 依赖，并预先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)。

想直接进入其他页面，可运行 `bash start.sh <view>`（Windows 为 `start.bat <view>`）：

| `<view>` | 页面 | 内容 |
| --- | --- | --- |
| `factors`（默认） | Factor Library | **先看这里**：19 条已保存因子记录，其中 12 条通过当前 Alpha101 准入；默认打开验证期百分位最高的一个。 |
| `workflows` | Research Workflow | 点击 **Open factor walkthrough**：用预设角色、合成行情和真实 C6/C7 计算看完整 C1–C8 流程，无需 API。 |
| `improvements` | Research Improvements | 解读新加入的五类诊断、配对对照和批次反馈。 |
| `discovery` | Knowledge & Benchmark | Alpha101 知识卡、研究流程、基准、历史榜单和存档。完整榜单/存档需要本地 `artifacts/discovery/`（不随 Git 分发）。 |
| `pipeline` | Mining Pipeline | 并行 GLM 挖掘的批次、候选与辩论记录；需要本地 `artifacts/discovery/`。 |
| `launch` | Launch | 发起 live research；需要行情与模型 key。 |

如果默认端口 8765 已被占用，脚本会自动使用后续空闲端口，并在终端打印实际访问地址。老师检查路线和排错见 [QUICKSTART.md](QUICKSTART.md)，英文步骤见 [QUICKSTART.en.md](QUICKSTART.en.md)。

页面为什么可能为空、每类页面分别需要哪些数据 / API key / 本地 artifacts，以及 Agent 接手检查清单，见 [CONFIGURATION.md](CONFIGURATION.md)。

## 截至 2026-12-16 的进展

本轮已同步远端默认分支 `codex/research-layer`（`449ed9a`，2026-12-16 合并 PR #4）的最新代码、因子库和看板。

- **Alpha101 知识辅助发现**：101 张源公式卡同时作为知识来源和冻结基准；C1–C8 流程会先提出机制，再检索参考，提交主公式与一个关键改动对照，做配对回测、验证期诊断和批次反馈。验证期诊断包括五组分数、回看窗口敏感性、持有期、市值分组和简单基线。详见 [Alpha101 discovery](docs/ALPHA101_DISCOVERY.md)。
- **当前因子准入**：在完整 101 因子 Alpha101 基准下，validation RankIC 的基准百分位须 **≥ 50**，且最大可比训练相似度须 **< 0.60**。成本后表现、消融、C1 裁决和后续窗口结果仍作为研究证据展示；它们不是这套准入的门槛。历史 study 保留自己冻结时的政策（v1/v2），不会追溯改写。详见 [Alpha101 discovery](docs/ALPHA101_DISCOVERY.md)。
- **因子库**：共 **19** 条记录，**12** 条带 `Alpha101 admission` 标记。默认打开的是 **Higher-low streak persistence**（`f-876116e71771`）：验证期 RankIC **0.01519**，击败 **85/101** 个基准，百分位 **84.16**，最大训练相似度 **0.5486**，扣 1 bps 单边成本后的验证净收益 **+0.61%**。因子库也保留了扣费后为负的通过因子：准入依据是相对基准的 RankIC 与训练期新颖性，不是盈利能力认证。
- **绝对 RankIC 0.05 里程碑**：20 日持有期的 **Residual drawdown reversion within subindustry peer groups** 在 2020–2022 validation 达到 RankIC **0.058381**（train **0.032865**，匹配对照 validation **0.043143**，配对覆盖率 100%）。但冻结的 2023–2026 历史复核 RankIC 为 **−0.009449**、扣费净收益 **−2.2522%**，记录为 `not_qualified`。**这是开发期达标、后续复核未通过，不能写成目标已达成。**
- **研究流程升级**：C1–C8 的完整工作流、固定单边 1 bps 的 C7 验收、C6 单位账本、C8 本地研究库和研究包交换、C1 自动修订闭环仍全部保留；网页还提供与 Alpha101 研究对应的 Mining Pipeline 和 Research Improvements 视图。

以上均为历史研究证据，不是投资建议，也不构成可交易性认证。

## 目录

| 路径 | 内容 |
| --- | --- |
| `src/research_layer/` | C1–C8 研究编排、发现、因子库、网页/CLI 服务 |
| `src/execution_layer/` | 内容哈希快照、DSL、C6 回测账本与 C7 指标协议 |
| `web/src/`、`web/dist/` | React + TypeScript + Plotly 前端源码与**已构建**页面 |
| `factor_library.json` | 已提交的 19 条因子结果（含 12 条 Alpha101 准入） |
| `tests/`、`docs/`、`configs/`、`tools/` | 测试、研究记录与说明、配置模板、辅助工具 |

## 文档索引

- [CONFIGURATION.md](CONFIGURATION.md)：Agent 接手与配置指引（数据目录、API key、artifacts / runs、常见报错对照）。
- [QUICKSTART.md](QUICKSTART.md)（中文） / [QUICKSTART.en.md](QUICKSTART.en.md)（English）：从零启动、老师检查路线、离线演示、live 运行和排错。
- [docs/ALPHA101_DISCOVERY.md](docs/ALPHA101_DISCOVERY.md)：当前研究协议、基准构建、验证结果与完整命令。
- [docs/ALPHA101_WEB_SHOWCASE.md](docs/ALPHA101_WEB_SHOWCASE.md)：网页历史案例与 C1–C8 流程说明。
- [docs/GUIDE.md](docs/GUIDE.md)：C1–C8 / C6–C8 研究和本地研究库的详细命令与口径（网页入口章节早于当前多页面工作台，以 README / QUICKSTART 为准）。
- [docs/DATA_REPAIR.md](docs/DATA_REPAIR.md)：原始行情缺口与数据准备。 [CONTEXT.md](CONTEXT.md)：术语表。

## 技术栈

Python 3.11+、Pydantic v2、uv、pytest / ruff；React 19 + TypeScript + Plotly（esbuild 构建）；支持 DeepSeek 官方 API 与港科 HKUST 学校网关，离线 Mock 不需要 key。

## 开发检查

```bash
uv sync --frozen --all-extras
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
npm --prefix web run check
npm --prefix web run test:showcase
npm --prefix web run build
```

修改 `web/src/` 后请运行最后一条 `npm --prefix web run build` 并提交 `web/dist/`，让一键启动继续免构建。`npm --prefix web ci` 只在需要重装前端依赖时运行（需要 Node.js 20+）。

## 数据与安全

- `data/`（约 640 MB 行情数据）、`runs/`、`artifacts/`、`.local/` 不入库；需要从组内共享位置获取或本地生成。干净 clone 可完整查看 Factor Library 的已提交结果，并运行 Research Workflow 的离线 walkthrough；依赖本地 artifacts 的榜单/流水线页面需要另行准备。
- API key 保存在本机 `.local/env`（mode 600，已 gitignore）。不要写进请求、页面、日志或 Git。
- 提交前不要放入真实 key、个人路径、行情数据或 run 产物。
