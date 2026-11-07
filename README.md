# MAFS6100Y Multi-Agent System

假设驱动 → 对抗质疑 → 实验裁决。当前实现成员 A 的阶段 1、阶段 2：C1–C5、**带账本的辩论协议**、研究调度、Prompt、Pydantic/JSON 契约、离线 Mock、测试与研究报告。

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
| `DEEPSEEK_MODEL` | `deepseek-flash` | C2/C3/C5 使用的低成本模型 |
| `DEEPSEEK_REASONING_MODEL` | `deepseek-v4-pro` | C1/C4 使用的推理模型 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容端点 |

适配器使用 **Responses API + `text.format` JSON Schema**（DeepSeek 的 strict schema 只接受少数字符串 format，`date` 字段在发送前会归一化；本地 Pydantic 仍做最终校验）。thinking 按角色显式开关：C1/C4 用 `reasoning.effort=high`，其余用 `none`。真实 3 候选、3 轮运行实测 25 次调用、约 32 万 token、**约 $0.25**、20 分钟出头；2 候选、2 轮约减半。Mock 与 HTTP MockTransport 测试不产生费用。

### 真实运行观察（`runs/live-deepseek-07`）

- 3 个候选、3 轮、25 次调用、319,771 token、估算 $0.248，状态 `inconclusive`（H1/H2 未收敛），但 H3 成功推进并生成一份计划。
- 讨论质量：C4 抓到了 rank-difference 不等于残差化、`delay(market_cap,1)` 仍混入 5 日收益、regime 预测与公式不一致、成分区间端点、成本模型缺失、重叠标签推断等真实问题；C3 基本全部 accept 并给出具体修改。
- 收敛：H3 把公式从 `rank(-return(close,21)) * rank(volume/mean(volume,21))` 收窄为 `rank(-return(close,21))`，C4 明确把旧的 blocking issue 标为 resolved，C1 才推进；C5 生成的计划 revision=2、覆盖全部 7 条 sustained issue。
- 卡住：H1/H2 三轮里公式未变，但 C4 每轮都提出新的 data/membership/cost blocker，C1 持续要求修订，最终撞到轮数上限。这类“数据无法支撑的 claim”应由 C1 更早裁决为不可检验，或收窄 claim，而不是继续修订。
- Sandbox 评价该计划：2018–2021、100 只样本、H=21，Rank IC 0.0286、ICIR 0.129、15 bps 净价差 0.64%，但 2020 年 IC 为 −0.0396，正好对应 C4 提出的子期稳定性问题。

OpenAI 适配器仍保留（Responses API + Structured Outputs），供通用性对照。

## Sandbox 参考执行器（开发用）

`sandbox/` 是纯标准库的美股单因子参考评价器，**不进 wheel、不进 A/B 契约**，只用于在 B 的 C6/C7 完成前演示“辩论 → 计划 → Rank IC”。它实现 B 提案的首版 DSL（`return/delay/mean/std/rank`），只评价 validation 区间，拒绝 holdout：

```bash
python -m sandbox.run --data-root data \
  --plan runs/debate-pass/plans/plan-h-1-r1.json \
  --max-assets 30 --output runs/sandbox-plan
```

可用 `--evidence-out evidence.json` 把 validation 观测写成 `EvidencePacket`，再用 `research run --evidence evidence.json` 进行第二轮带数据取证的辩论。这会引入 validation snooping 风险，报告与 `limitations` 中明确标注；正式证据仍必须来自 B。

实测示例：`-return(close, 5)` 在 2018–2021、30 只样本上 Rank IC 0.0197、ICIR 0.072、987 个信号日、覆盖率 99.95%；这是样本受限的开发观测，不是因子有效性结论。完整口径与偏差见 [`sandbox/README.md`](sandbox/README.md)。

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
| `sandbox/` | 开发用美股参考执行器（纯标准库，不进 wheel） |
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
