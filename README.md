# MAFS6100Y Multi-Agent System

成员 B 阶段一补充已加入 `src/execution_layer/`：服务协议、多成本情景交接、四类证据裁决和失败对象。阅读 [执行协议提案](docs/execution_protocol.md) 和 [B 验收记录](docs/member_b_phase1.md)。这是待 A/B 评审的增量提案，真实回测和 C6–C8 业务实现仍属阶段二。

假设驱动 → 对抗质疑 → 实验裁决。当前实现成员 A 的阶段 1、阶段 2：C1–C5、**带账本的辩论协议**、研究调度、Prompt、Pydantic/JSON 契约、离线 Mock、测试与研究报告。

Windows 环境验证（已安装 uv 时）：

```powershell
uv sync --frozen --all-extras
uv run pytest -q
uv run research demo --output runs/member-b-demo
uv run python tools/build_execution_examples.py
```

如 uv 安装在项目虚拟环境中，可用 `.\.venv\Scripts\uv.exe` 替代 `uv`。真实模型 key 用 `uv run research config set-key` 存入本地 `.local/env`（mode 600，已 gitignore），不写入仓库。

- 研究协议版本：`icap-1`（Issue-Centered Adversarial Protocol，A 内部协议）。
- A/B 公共契约为 **v0.1.0 待双方确认草案**；本轮只增加了 A 内部对象，`ExperimentPlan`、`EvidencePacket` 等跨成员对象未改变。
- 成员 B 的数据服务、DSL/AST、C6–C8、回测和指标计算通过接口接入。当前的 `plans_ready` 代表实验设计通过研究门槛，尚无实证收益结论。

## 快速运行

要求 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。在仓库根目录运行：

```bash
uv sync --frozen
uv run research demo --output runs/first-demo
uv run pytest -q
```

查看 `runs/first-demo/report.md`、`result.json`、`plans/*.json` 和 `calls/`。输出目录必须是新目录，避免覆盖历史研究记录。默认 Demo 使用合成元数据与确定性 Mock，无网络调用、无 API 费用。

六条确定性辩论路径，分别覆盖通过、修订后通过、拒绝、轮数耗尽、重复质疑稳定停止、辩护推翻质疑：

```bash
uv run research demo --scenario pass           --output runs/debate-pass
uv run research demo --scenario revise_once    --output runs/debate-revise
uv run research demo --scenario reject         --output runs/debate-reject
uv run research demo --scenario always_revise  --output runs/debate-round-limit
uv run research demo --scenario stable         --output runs/debate-stable
uv run research demo --scenario defense_wins   --output runs/debate-defense
```

## 辩论协议（A 内部）

每轮按 **C4 质疑 → C3 辩护 → C1 逐条裁定** 执行，修订后的候选进入下一轮：

```
候选人 ──► C4 提出 issue ──► C3 逐条 accept/contest ──► C1 逐条 sustained/overruled
   ▲                                                              │
   └──────────── 修订（revision+1，保留 ID）◄──────── revise ─────┘
                                                          advance ──► C5 实验设计
```

- **issue 账本**是唯一跨角色状态：未决 issue 保留全文，已裁定 issue 压缩成一行；跨轮按内容指纹去重，避免重复质疑撑爆上下文。
- **C1 逐条裁定**：有 sustained 的 blocking issue 不能 advance；只有 test_required/advisory 的 sustained issue 不阻塞，交由 C5 用预登记测试覆盖。
- **修订后的结案**：C4 未再提出的既有 sustained issue，C1 可在 `resolved_issue_ids` 中标记为已修复；账本保留全部历史。
- **Horizon tier**：C3 必须在 short=5 / medium=10 / long=20 个交易日中选择一个，`holding_period_days` 必须与档位一致；C4 可用 `horizon` issue 挑战，C1 要求 tier 与 holding 同时改变。
- **预检 data_readiness**：C4/C1 收到确定性 flags（复权、成分端点、退市、成本字段、benchmark schema、cutoff、行业分类），避免每个候选重复发现同一个数据缺口；C4 只有在候选依赖该缺口时才提 `blocker_kind=data` 的 issue。
- **中性化**：DSL 支持 `neutralize(expr, market_cap)` 与 `neutralize(expr, industry|sector)`，行业/行业分类按 `indfrom`/`indthru` 取 PIT，可嵌套。
- **Plan 闸门**：C5 计划必须包含重叠标签/序列相关检验，覆盖“日频 IC + 重叠前向收益”这一最常见的 C4 统计质疑。
- **停止条件**：没有候选需要修订（`converged`）、某轮没有新增 issue（`stable`）、达到轮数上限（`round_limit`）。
- **预算**：每候选每轮 issue 上限、累计账本上限、总调用数、总 token、单次输入/输出和运行超时均有限制；超限记为失败并保留 `failure.json`。

完整的对象、状态机、上下文压缩和失败语义见 [`docs/debate_protocol.md`](docs/debate_protocol.md)。

## 本地数据（美股）

`data/` 约 640 MB，包含 1,195 个 `s<PERMNO>.csv` 与 5 份参考文件，已被 `.gitignore` 排除。

```bash
uv run research inspect-data --data-root data --as-of 2021-12-01
uv run research demo --data-root data --scenario defense_wins --output runs/local-catalog-demo
```

此入口只读取文件元信息、一个个股 CSV 的表头和 PIT 成分区间，供研究层理解可用字段；不加载行情矩阵、不计算因子、不把原始价格行传给模型。`content-*` 快照对 5 份参考文件做内容哈希，个股文件按路径与大小登记，**仍不是 B 审核后的数据版本**。

以 2021-12-01 截止日实测：2,098 条成分区间、1,968 个 PERMNO、当日 505 个成员且全部有价格文件；年度成员数 2000 年 499 到 2021 年 505。这个结果只说明目录覆盖，不构成任何收益证据。

口径仍需 B 审核：`Adj_*` 复权方法、`Adj_MktCap` 单位（从 JAVA 2000 年市值看应为千美元）、成分区间端点含义、退市与缺价处理、行业分类可用时间、SPY 的原始 CRSP 字段。当前目录跨越研究截止日，执行层必须再次实施日期过滤。

### 研究窗口

默认拆分为 **2000-01-01 至 2019-12-01 训练/挖掘**（约 20 年）、**2020-01-01 至 2022-12-01 validation**（3 年）、**2023-01-01 至 2024-12-01 后验收/decay**（2 年，可选）；`research_as_of=2022-12-01`。2025–2026 数据保留为后续审计/延长窗口，默认不进入挖掘。旧 runs 的日期是历史窗口，不重新标注。

## 模型配置

默认 Mock。真实 DeepSeek 调用：

```bash
uv sync --frozen --extra openai
export DEEPSEEK_API_KEY='your-key'
uv run research run \
  --request examples/research_request.json \
  --data-root data --provider deepseek --output runs/live-deepseek
```

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | 无（必填） | 只在进程环境变量中读取 |
| `DEEPSEEK_MODEL` | `deepseek-flash` | **全部角色**使用的模型（DeepSeek-V4.1-Flash-1017） |
| `DEEPSEEK_REASONING_MODEL` | 空 | 可选：仅把 C1/C4 路由到其他模型；默认不设 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容端点 |

适配器使用 **Responses API + `text.format` JSON Schema**（DeepSeek 的 strict schema 只接受少数字符串 format，`date` 字段在发送前会归一化；本地 Pydantic 仍做最终校验）。**所有讨论角色默认都用 `deepseek-flash`（V4.1-Flash-1017）**；thinking 仍按角色开关：C1/C4 用 `reasoning.effort=high`，其余 `none`。`DEEPSEEK_REASONING_MODEL` 只是可选的实验性覆盖。全 flash 的 3 候选 3 轮运行约 30 万 token、**约 $0.06–0.10**；2 候选 2 轮更省。Mock 与 HTTP MockTransport 测试不产生费用。

### 真实运行观察（`runs/live-deepseek-07`）

- 3 个候选、3 轮、25 次调用、319,771 token、估算 $0.248，状态 `inconclusive`（H1/H2 未收敛），但 H3 成功推进并生成一份计划。
- 讨论质量：C4 抓到了 rank-difference 不等于残差化、`delay(market_cap,1)` 仍混入 5 日收益、regime 预测与公式不一致、成分区间端点、成本模型缺失、重叠标签推断等真实问题；C3 基本全部 accept 并给出具体修改。
- 收敛：H3 把公式从 `rank(-return(close,21)) * rank(volume/mean(volume,21))` 收窄为 `rank(-return(close,21))`，C4 明确把旧的 blocking issue 标为 resolved，C1 才推进；C5 生成的计划 revision=2、覆盖全部 7 条 sustained issue。
- 卡住：H1/H2 三轮里公式未变，但 C4 每轮都提出新的 data/membership/cost blocker，C1 持续要求修订，最终撞到轮数上限。这类“数据无法支撑的 claim”应由 C1 更早裁决为不可检验，或收窄 claim，而不是继续修订。
- Sandbox 评价该计划：2018–2021、150 只样本、H=21、L=1，965 个有效信号日，Rank IC **0.0269**、ICIR 0.127、15 bps 净价差 0.525%；2020 年 IC 为 −0.051、2021 年为 0.094，正好对应 C4 提出的子期稳定性问题。
- **3 轮全 flash 对照**（`runs/live-flash-3r-02`）：18 次调用、189,787 token、约 $0.050、0 计划。H1 在第 2 轮被 C1 按数据 blocker 判为不可检验并 reject；H2 第 3 轮仍在修订，撞到轮数上限。多一轮没有强行产生计划，说明瓶颈是数据/claim 而不是轮数。

OpenAI 适配器仍保留（Responses API + Structured Outputs），供通用性对照。

## Sandbox 参考执行器（开发用）

`sandbox/` 是美股单因子参考评价器，**不进 wheel、不进 A/B 契约**，只用于在 B 的 C6/C7 完成前演示“辩论 → 计划 → Rank IC”。装了 `polars` 时默认用 `sandbox/polars_engine.py`（与 Python 引擎数值对齐，约 2.4–5× 加速），没有时回退到纯 Python 引擎；`SANDBOX_ENGINE=python` 可强制回退。它实现 B 提案的 DSL（`return/delay/mean/std/rank`）并扩展了 `neutralize`，默认只评价 validation 区间：

```bash
uv sync --extra sandbox --extra openai
python -m sandbox.run --data-root data \
  --plan runs/debate-pass/plans/plan-h-1-r1.json \
  --max-assets 30 --output runs/sandbox-plan
```

可用 `--evidence-out evidence.json` 把 validation 观测写成 `EvidencePacket`，再用 `research run --evidence evidence.json` 进行第二轮带数据取证的辩论。这会引入 validation snooping 风险，报告与 `limitations` 中明确标注；正式证据仍必须来自 B。

实测示例：`-return(close, 5)` 在 2018–2021、30 只样本上 Rank IC **0.0193**、ICIR 0.070、981 个信号日、覆盖率 99.95%；这是样本受限的开发观测，不是因子有效性结论。

**边界口径**：信号使用 t 日及之前的 `Adj_Close`；标签使用 `Adj_Open[t+L] → Adj_Open[t+L+H]`，且只在 `t+L+H` 不晚于 evaluation end 时计入。最后 `H+L` 个信号日被剔除，避免读到 validation 之后的 buffer/holdout。完整口径与偏差见 [`sandbox/README.md`](sandbox/README.md)。

## C4 种子缺陷基准

```bash
python -m benchmarks.seed_defects --provider deepseek --output runs/bench-c4-01
```

8 个种子（未来函数、幸存者偏差、微盘暴露、多重检验、成本忽略、不可得字段、regime 错配、sound control），每个只调用一次 C4，命中率按“类别 + 关键词 + 是否 blocking”评分。全 flash 实测 **8/8**（7 个缺陷种子全部命中 blocking；sound control 0 blocking），21,519 in / 33,121 out token，约 **$0.023**。CI 可只用 `--provider mock` 跑通流程。

## 执行网关（阶段 3 接缝）

```bash
python -m research_layer execute --plan runs/live-flash-09/plans/<plan>.json \
  --data-root data --output runs/exec-01
python -m research_layer run ... --execute sandbox
```

`sandbox/gateway.py` 实现 `ExecutionGateway`，把参考评价结果包装成合法的 `ExecutionBundle`（`is_mock=True`、`inconclusive`），由 `validate_execution` 校验。它不替代 B 的 C6/C7；正式结果必须来自 B。

## 研究前端

```bash
npm --prefix web install
npm --prefix web run build
python -m research_layer config set-key   # 本地 .local/env，mode 600
python -m research_layer serve --port 8765
```

Launch 的 key 从本地 config 或环境读取，不写入请求、因子库、日志或页面。`config show` 只显示是否已设置，不打印 key。

打开 `http://127.0.0.1:8765`。

![Launch](docs/assets/launch.png)

![Research workbench](docs/assets/workbench.png)

![Factor library](docs/assets/factors.png)

左侧两个模块：**Launch**（经济 idea、研究周期、候选/轮数，全部可留空；最近 run 与 run 详情）和 **Factors**（已保存因子；报告页可在 **metrics** 与 **debate** 之间切换）。因子报告包含年度 IC、每日 IC、10 层、HAC、ACF、phase、月度、覆盖率；run 详情右侧是 **Debate pulse**（轮次动作、候选状态、blocking/resolved、open blockers、plan gate），因子指标在 Factors 报告里；Issues 默认折叠为一行摘要；点开后是逐 issue 的轮次轨迹（提出/辩护/裁定/解决/覆盖），按 round 对齐，并区分 blocking 与 test_required。Benchmark 保留为内部/CI 诊断，不再占一级导航。前端用 esbuild 构建（`web/build.mjs`），Vite 只用于 `npm run dev` 的 HMR；构建产物在 `web/dist`，被 Git 忽略。

## 因子库

```bash
python -m research_layer factor add --run runs/live-deepseek-07 \
  --plan-id us-reversal-debate-H3-r2-plan --name "21-day rank reversal" --status candidate
python -m research_layer factor list

# 500-name deterministic screen; writes a sandbox-screen factor entry
python -m research_layer factor screen \
  --expression "rank(-close) + 0.5 * rank(-mean(close,20)/mean(close,60))" \
  --name "low-price reversal composite (H20)" --holding 20 --max-assets 500
```

因子存在仓库根目录的 `factor_library.json`（约 0.5 MB、可入库），每条记录保留表达式、方向、horizon/tier、10 层指标、来源 run/plan、train/validation/decay 窗口和图表数据；不依赖 `runs/` 仍然存在。前端 **Factors** 页是列表 + 全宽报告：左侧目录可折叠（`?collapsed=1`），年度 Rank IC 按 train/validation/decay 着色并覆盖 2000–2024；另有每日 IC/20 日均值、HAC t/95% CI、正 IC 占比、10 层收益与超额、收益百分位、IC 分布、IC 自相关、非重叠 phase、月度 IC、月度分层稳定性、覆盖率。年度/分层配色沿用 Factor Lab 的 10 层方案。指标来自 sandbox 参考引擎（`engine=sandbox-reference`），不是 B 的 C7 结论。

旧窗口实测 `live-flash-20y-02`（历史 run，validation 2018–2019）：15 次调用、188,712 token、约 **$0.050**、1 份计划；计划用 `neutralize(..., market_cap)` 和 medium 10 日。validation（2018–2019）IC 0.0204，OOS（2020–2022）0.0013，decay（2023–2024）0.0056，净价差为负——报告把 decay 直接暴露出来，不把“validation 看起来还行”当成有效因子。

按放宽后的 train-first 规则（train IC ≥ 0.03，validation IC ≥ 0.02），可用的候选是 `rank(-close) + 0.5*rank(-mean(close,20)/mean(close,60))`（H20，500 只）：train 2000–2019 **0.0381**、validation 2020–2022 **0.0258**、validation 净价差 **1.52%**（30 bps）、10 层单调性 0.88、覆盖 99.7%。decay 2023–2024 为 −0.0193，按新流程不参与选择，但报告保留。`research factor screen` 默认强制执行 0.03/0.02，不通过不会写入因子库。

## 代码与文档

| 路径 | 内容 |
| --- | --- |
| `architecture.md` | 模块边界、辩论流程、效率与失败处理 |
| `interface_contract.md` | A/B 契约、约束、版本与接入步骤 |
| `docs/debate_protocol.md` | 辩论对象、状态机、预算与停止规则 |
| `docs/member_a_delivery.md` | 阶段验收、验证记录、待对接事项 |
| `src/research_layer/contracts.py` | Pydantic 契约唯一来源 |
| `src/research_layer/ledger.py` | issue 账本：去重、状态迁移、上下文压缩 |
| `src/research_layer/orchestrator.py` | 轮次、独立质疑、辩护、裁定、推进与修改的状态机 |
| `src/research_layer/prompts/` | C1–C5 角色 Prompt（含 defense） |
| `src/research_layer/runtime.py` | 模型预算、并发、超时、重试与审计 |
| `src/research_layer/providers.py` | DeepSeek 与 OpenAI 适配器、角色路由 |
| `src/research_layer/us_data.py` | 美股只读元数据与 PIT 成分证据 |
| `sandbox/` | 开发用美股参考执行器与 `ExecutionGateway` 适配器 |
| `benchmarks/seed_defects.py` | C4 种子缺陷基准 |
| `src/research_layer/factors.py` | 因子库的读写、去重、train-first screen 与 provenance |
| `src/research_layer/launcher.py` | Launch 表单 → ResearchRequest + 后台 run |
| `src/research_layer/feedback.py` | 把 sandbox train/validation 指标回灌给 C3/C4 |
| `sandbox/polars_engine.py` | DSL + Polars 参考评估；支持表达式窗口和计算型控制项 |
| `src/research_layer/local_config.py` | 本地 key 存储/读取（仓库外，mode 600） |
| `src/research_layer/preflight.py` | C4/C1 共享的 data readiness flags |
| `sandbox/polars_engine.py` | Polars 评价器（可选，Python 引擎回退） |
| `sandbox/diagnostics.py` | 因子报告的日度 IC、10 层、ACF、phase、HAC、月度与覆盖诊断 |
| `docs/debate_optimization.md` | benchmark 共同 issue 分析与框架改进 |
| `factor_library.json` | 本地因子库（小型、可入库） |
| `web/` | React + Plotly 研究前端（esbuild 构建） |
| `src/research_layer/web.py` | 只读 API 与静态站点 |
| `tools/analyze_run.py` | 单次运行的成本、账本与修订分析 |
| `src/research_layer/execution.py` | 成员 B 的 ExecutionGateway 与结果校验 |
| `examples/`、`schemas/` | 可验证的 JSON 示例及导出的 JSON Schema |

## 开发检查

```bash
uv sync --frozen --all-extras
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run research export-schemas
uv build
```

只修改契约时需同步导出 Schema、示例与文档，并与另一位成员确认。CI 不依赖本地 `data/` 或 API key。
