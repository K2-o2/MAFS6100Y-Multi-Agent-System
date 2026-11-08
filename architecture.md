# 研究层架构

成员 B 阶段一增补见 [执行协议提案](docs/execution_protocol.md) 与 [B 验收记录](docs/member_b_phase1.md)。以下原研究层行为继续成立；新增接口处于双方评审阶段。

## B 执行层设计与交接

新增 `execution_layer` 包，将数据目录/证据、C6 公式构建、确定性回测、C7 证据判断、C8 追加归档拆为 `ports.py` 中的服务协议。阶段一交付可解析对象、交接检查和合成示例，数值实现留待阶段二。

设计流程：登记计划与内容哈希 → C6 构建冻结公式 → DSL/数据检查 → 完整成本情景回测 → C7 验证 → C8 保存执行证据 → C1 最终裁决 → C8 追加裁决。实现问题返回 C6，假设问题经 C1 返回 C3，证据不足由 C1 决定追加实验或停止。任何阶段失败同样归档。

现有 `ExecutionGateway` 继续表示单 bundle 接口。B 新提案 `ScenarioGateway` 显式选择开发切分，返回带成本维度的 `ExecutionOutcome`，不会自动替换现有调度器。一个计划首版只对应一个冻结公式，外层包含该切分所有成本情景。公开接口新增或升级需同步模型、Schema、示例与消费者，并由 A/B 共同评审。

本仓库采用“假设驱动—对抗质疑—实验裁决”架构。阶段 2 的终点是可交给执行层的实验计划；阶段 3 接入真实执行与验证后，才形成完整实证研究闭环。C1–C5 是五个逻辑 Agent，不等于五个模型进程：它们由同一个无状态 provider 以隔离上下文驱动，必要时按角色路由到不同模型。

## 职责边界

| 逻辑 Agent | 成员 | 本阶段实现 |
| --- | --- | --- |
| C1 研究主席 | A | 研究简报、逐条 issue 裁定、候选裁决、确定性汇总报告 |
| C2 证据分析员 | A | 带来源 ID 的证据评估与局限保留 |
| C3 假设提出者 | A | 可证伪机制、概念公式、受控修订；对每条质疑辩护 |
| C4 独立质疑者 | A | 六类检查、带证据的 issue、替代解释 |
| C5 实验设计师 | A | 固定切分、滞后、成本、稳健性；覆盖全部 sustained issue |
| C6 因子工程师 | B | DSL/AST、公式检查与回测执行 |
| C7 统计和风险验证 | B | 确定性指标、统计验证 |
| C8 知识与因子库 | B | 实验登记、版本及失败归档 |

`ResearchAgents` 将角色绑定至独立 Prompt 和输出类型，业务流程集中在 `ResearchOrchestrator`。角色无需各维护一套重试、日志和模型连接。`ModelProvider` 是唯一模型边界；DeepSeek 适配器按角色选择模型和 thinking 档位，但**同一模型家族扮演正反方仍有相关盲点**，这一点写入报告的局限，不宣称模型间的独立验证。

## 研究状态流

```mermaid
flowchart TD
    R[ResearchRequest + EvidencePacket] --> C1[C1 ResearchBrief]
    C1 --> C2[C2 EvidenceAssessment]
    C2 --> C3[C3 HypothesisBatch]
    C3 --> C4[C4 每候选独立质疑]
    C4 --> C3D[C3 逐条辩护 accept/contest]
    C3D --> A[C1 逐条裁定 sustained/overruled]
    A -->|advance| C5[C5 ExperimentPlan]
    A -->|revise 且未超轮数| C3R[C3 修订 revision+1]
    C3R --> C4
    A -->|reject| X[保留拒绝记录]
    A -->|轮数上限| U[inconclusive]
    C5 --> O[研究报告、计划 JSON、调用审计]
    O -.阶段 3.-> B[C6 执行 → C7 验证 → C8 归档]
```

初始候选批次最多 8 个，默认 3 个；确定性 Demo 固定 2 个。C4 每轮对每个候选独立调用，可并发；C1 每轮一次批量裁决。修订只针对需要修改的候选，保持 ID，revision 恰好加 1。已推进或已拒绝的候选不再进入下一轮。

### issue 账本

每候选一份 `IssueLedger`，是**唯一跨角色状态**。一轮的生命周期：

1. C4 提出 issue（≤6 条），必须覆盖 leakage / selection / economic / statistical / cost / data 六类检查；无 issue 时必须给出 `no_issue_justification`。
2. 账本按 `(category, normalized concern)` 的指纹去重：重复质疑不新增行，只累计 `repeats`，因此“换一个 ID 再问一遍”不会撑大上下文。
3. C3 只对仍 `open` 的 issue 逐条 `accept`（必须给出修改方案）或 `contest`（必须给出理由和证据）。不接受静默丢弃。
4. C1 只裁定本轮**新增**的 issue，逐条 `sustained`/`overruled`，并给出理由；历史裁定不可被重开。
5. 每轮 C4 必须对全部既有 sustained blocking issue 给出 `PriorIssueVerdict`（`resolved`/`still_open`），不能靠沉默关闭；C1 只能把 C4 明确标为 `resolved` 的 issue 列入 `resolved_issue_ids`，并同时看到 `revision_delta`（公式/机制/预测是否真的改变）。账本保留 `resolved` 历史。
6. 每条 issue 带 `blocker_kind`（`formula`/`design`/`data`）。数据型 blocking issue 在公式未变的修订后仍 `still_open` 时，编排器直接把候选标为不可检验并 reject，不再消耗第三轮。
7. 若一轮只新增与既有 issue 同类别、且公式未变，系统提前以 `stable` 停止，不再付一轮修订成本。

状态只有 `open → answered → sustained|overruled → resolved` 这些合法迁移；非法迁移直接判为接口违约，不猜测模型意图。

### 上下文与 token 治理

- 角色只拿到 brief、证据摘要、当前假设、账本视图、必要的 `revision_delta` 和本轮需要回答的 issue；**没有任何聊天历史**。真实运行中 3 候选 × 8 issue 的 C1 输入约 81 KB，已接近 120 KB 的实用上限。
- 账本视图有界：open/answered 保留全文（≤600 字符），overruled 压缩到 ≤240 字符并去掉 required_test，sustained 保留测试要求供 C5 使用。
- 每候选每轮新增 issue ≤6，累计账本 ≤16；超过即判失败，不静默截断。
- 固定前缀（角色 Prompt + JSON Schema + 公共规则）在同一操作内稳定，便于供应商的自动 KV cache；变化内容只放 user message。
- 单次输入上限 120 KB、输出 4096 token；一次运行默认 ≤40 次调用、≤25 万 token。重试计入调用数和预算。
- 修订轮只在存在新增 issue 时继续；仅重复旧 issue 的轮次会触发 `stable` 停止，避免无信息量的循环。

## 数据与实证边界

研究层只消费受限 `EvidencePacket`。当前 A 侧提供开发用的 `us_data` 只读证据：遍历 1,195 个 `s<PERMNO>.csv` 的文件元信息、读取一个表头、解析 PIT 成分区间并统计成员数；不加载行情矩阵、不计算因子或收益、不把价格行传给模型。

以 2021-12-01 截止日实测：2,098 条成分区间、1,968 个 PERMNO、当日 505 个成员且全部有价格文件。`content-*` 快照对 5 份参考文件做内容哈希，个股文件按路径与大小登记；**它不是经审核的数据版本**。成员 B 接入时必须提供内容登记、复权规则、清洗配置和审计通过的 `snapshot_id`。

来源的 `available_at` 必须不晚于研究截止日；本地 inventory 的该字段只表示这份研究目录说明的逻辑截止日，不证明底层原始数据在当时已经可得。目录包含研究截止日之后的数据，执行层必须再次过滤。

当前研究窗口：训练/挖掘 2000-01-01 至 2019-12-01（约 20 年），validation 2020-01-01 至 2022-12-01（3 年），2023-01-01 至 2024-12-01 保留为后验收/decay（可选），研究截止 `research_as_of=2022-12-01`；2025–2026 的数据保留为后续审计/延长窗口。旧 runs 的日期是历史窗口。上述日期和成本配置是可运行的开发示例，尚未形成项目最终研究协议。

概念公式始终是字符串。A 不使用 `eval`、`exec` 或自建因子执行器。C6 负责将它转换为受控 DSL、检查字段与窗口合法性、冻结 Factor Spec 和参数，再执行工具。指标必须来自 C6/C7。元数据只能支持“字段存在”等判断；对机制和收益的语言内容仍需人审。

## 预算与效率

- 一个研究运行独占一个 Runtime，`asyncio.Semaphore` 控制在途模型请求，锁保护调用数和 token 预留，避免并发超配。
- 调用前以 UTF-8 字节数、Schema、额外开销和最大输出估计保守 token 预留。成功后按供应商 usage 结算；不确定计费的失败调用按预留扣减。它是研究资源预算，不是精确货币账单。
- 运行总超时、单次超时、总调用数、总 token、输入字节数、候选数、讨论轮数和 issue 数量均有限制。
- 只重试暂时错误、超时和结构化输出错误，使用有界指数退避。认证错误、拒绝、截断或缺少 usage 直接失败，避免重复付费。
- 并发任务由 TaskGroup 管理，任一失败会取消并等待同组任务，防止孤立调用在研究失败后继续运行。
- 报告由已有对象确定性生成，不额外调用模型。

默认一次运行（3 候选、2 轮）约 18–28 次调用、15–25 万输入 token。DeepSeek `deepseek-flash` 负责 C2/C3/C5，`deepseek-v4-pro` 负责 C1/C4；按 2026-11 价格估算约 $0.1–0.3。预算上限与估算都不是供应商账单保证。

## 追溯与重现

每个新运行目录保存 request、evidence、limits、完整已使用的 Prompt/Schema/结构化输入、每次调用的输出、usage、request ID、结果、每份计划与 Markdown 报告。`events.jsonl` 保存有序事件、Prompt 哈希和每轮 issue 统计；不含密钥、原始行情行或供应商错误正文。

`result.json` 额外保存每候选的最终 issue 账本（`ledgers`），报告展示每条 issue 的严重度、C3 立场、最终状态和 C1 理由。计划内容具有 SHA-256，供 B 后续登记。每次研究使用新目录，不覆盖历史。Mock 路径是确定性的，可以完全离线复现；真实 API 模型可能非确定性，因此保存真实响应用于审计。

## 执行层接入

`ExecutionGateway.execute(plan) -> ExecutionBundle` 为阶段 3 的注入点，阶段 2 调度器不自动调用它。`validate_execution` 检查计划、research、因子版本、数据版本、信号滞后与切分区间；默认拒绝任何 holdout 结果。`plan_digest` 与 B 的 `validate_handoff` 使用同一内容地址。

B 在当前分支提出了 `DataService`、`FactorEngineer`、`Evaluator`、`StatisticalValidator`、`KnowledgeStore` 五个 Protocol 和 ScenarioGateway；A 需在合并前评审其外层契约。C5 的 `tests[].addresses_issue_ids` 是辩论与执行层之间的关键连接：每条 sustained issue 必须有对应测试，sustained 之外的 overruled issue 不强制覆盖。

`sandbox/` 是 A 的开发用参考评价器：只读美股面板、默认只评价 validation（decay 需显式窗口），实现 B 提案的 DSL 与 Rank IC/ICIR/分层指标，并可导出带 `kind="observation"` 的 EvidencePacket 供第二轮研究使用。安装 `polars` 时默认使用 `sandbox/polars_engine.py`，否则回退到纯 Python 引擎；两者数值对齐。DSL 额外支持 `neutralize(expr, market_cap|industry|sector)`，行业分类按 `indfrom`/`indthru` 取 PIT。它不进入 wheel 或 A/B 契约；正式数字必须由 B 的 C7 复算。`sandbox/gateway.py` 把同一评价包装成合法的 `ExecutionBundle`（`is_mock=True`、`inconclusive`），通过 `research execute` 或 `research run --execute sandbox` 调用；它验证的只是 A/B 交接契约，不替代 B 的 C6/C7。

## 工作台

`src/research_layer/web.py` 是本地 API + 静态服务器：列出 run、把 `calls/` 与 `events.jsonl` 归一化成 C1–C5 辩论时间线、计算每个候选 × 每轮的 issue 矩阵、聚合 token 成本，并可在请求时调用 sandbox 评价一个计划（写入 `sandbox/` 与 `execution/`）；`/api/factors` 读取因子库并支持保存/移除，`/api/launch` 从表单构造 `ResearchRequest` 并启动后台 run（key 只来自服务器环境）。前端 `web/` 用 React + Plotly，esbuild 构建，`web/dist` 由 `research serve` 托管；一级导航是 Launch 与 Factors，run 详情在 Launch 下，因子报告有 metrics/debate tabs。Benchmark 保留为内部/CI 诊断。
