# 成员 A 阶段交付

本文件记录成员 A 在公共接口初稿之后的一轮交付：把“独立质疑”升级为**带账本的三阶段辩论**，接入 DeepSeek API，补全美股只读证据，并保留 B 已依赖的 A/B 契约不变。阶段 3 的真实量化执行与阶段 4 的人工实证验收仍不在本次范围内。

## 本次完成

### 1. 辩论协议 `icap-1`

- [x] 每轮 **C4 质疑 → C3 辩护 → C1 逐条裁定**，修订后进入下一轮。
- [x] 新增 `DefenseReport`、`IssueRuling`、`IssueRecord`、`HypothesisLedger`、`no_issue_justification`、`resolved_issue_ids`。
- [x] `ledger.py`：内容指纹去重、ID 冲突规范化、`open → answered → sustained/overruled → resolved` 状态校验、有界上下文视图。
- [x] 收敛规则：`converged` / `stable` / `round_limit`；只有重复质疑的轮次提前停止。
- [x] 修订后的结案：C4 未再提出且 revision>1 的既有 sustained issue 可由 C1 标记 `resolved`，历史保留。
- [x] C5 只强制覆盖 sustained issue，overruled 不强制。
- [x] 报告新增辩论记录表、账本摘要和停止原因。

### 2. 模型适配

- [x] `DeepSeekProvider`：Responses API + strict JSON Schema；发送前归一化 `format: date` 并补全 `required`。
- [x] **全部讨论角色默认 `deepseek-flash`（DeepSeek-V4.1-Flash-1017）**；C1/C4 thinking high，其余 disabled；`DEEPSEEK_REASONING_MODEL` 仅作可选覆盖。
- [x] empty/incomplete/截断/缺 usage/HTTP 429/5xx/401 分类处理；SDK 隐式重试关闭。
- [x] `--provider deepseek` 与 `DEEPSEEK_*` 环境变量；OpenAI Responses 适配器保留。
- [x] 用 HTTP MockTransport 验证真实 SDK 线格式、路由和完整 16 次调用的辩论流程。

### 3. 美股数据

- [x] `us_data.py`：参考文件内容哈希 + 个股文件名/大小生成 `content-*` 快照。
- [x] PIT 成分统计：2,098 条区间、1,968 个 PERMNO、2021-12-01 当日 505 个成员且全部有价格文件；年度成员数一并写入证据摘要。
- [x] 修正 PERMNO 与 `s<PERMNO>` 价格文件的连接（最初版本误报 0 覆盖）。
- [x] 不读取价格行、不计算收益；新增复权、单位、区间端点、退市、SPY schema 等局限说明。

### 4. Sandbox 参考执行器（开发用）

- [x] 不进 wheel、不进 A/B 契约；实现 B 提案 DSL 与 Rank IC/ICIR/分层/单调性；可选 Polars 引擎（默认，Python 回退）。
- [x] 只评价 validation，拒绝超过 validation 的窗口；`--max-assets` 取样并在限制中标注偏差。
- [x] `--evidence-out` 导出 `kind="observation"` 的 EvidencePacket，可交给 `research run --evidence` 做第二轮取证。
- [x] 实测 `-return(close, 5)`：2018–2021、30 只样本、Rank IC 0.0193、ICIR 0.070、981 个信号日；只保留标签退出日在 evaluation end 内的信号。

### 5. 文档与测试

- [x] `docs/debate_protocol.md`：对象、状态机、校验、停止规则、预算、失败语义、评估计划。
- [x] README、architecture、interface_contract、`sandbox/README.md` 同步；`.env.example` 增加 DeepSeek 变量。
- [x] 140 项测试；新增 ledger、辩论场景、DeepSeek Responses、美股证据、sandbox 数学、Polars 对齐、gateway 契约与 workbench API 测试。

### 6. 真实 API 运行与修复

用同一把 DeepSeek key 做了 7 轮真实运行，失败与修复如下：

| 现象 | 原因 | 修复 |
| --- | --- | --- |
| C2 省略 limitations | 模型改写 9 条限制，字符串比较失败 | 编排器从证据包确定性补齐缺失项并审计；prompt 要求逐条保留 |
| C4 空 content | Chat Completions JSON mode 的已知失败模式 | 切换到 Responses API + strict JSON Schema |
| Responses API 400 | Pydantic 生成 `format: date`，DeepSeek 不接受；strict 还要求所有属性在 `required` | 发送前归一化 schema，本地 Pydantic 仍做权威校验 |
| C4 截断 | 成功一次输出 7,926 / 8,192 token | live limits 提到 16,384，prompt 要求 issue 精简 |
| C1 误判修复 | 假设文本声称做了 per-date regression，公式却没变；C1 据此 resolved 了 blocking issue | 新增 `prior_issue_verdicts`（C4 必须逐条结案）与 `revision_delta`（公式是否真的变了）；C1 不得 resolve `still_open` |
| C1 因句号报错 | universe 末尾多一个句点导致严格相等失败 | scope 文本归一化（空白/大小写/尾标点），真实 scope 变更仍拒绝 |
| C5 revision 错位 | 计划写 revision 1，假设已是 2 | prompt 明确复制 revision；错误信息打印 expected/got |

全 flash 的 `runs/live-flash-09`（2 候选 × 2 轮）15 次调用、223,094 token、约 **$0.059**、约 8 分钟；C4 抓到 membership/leakage/动量混淆/统计功效/退市幸存等具体问题，但两个候选都在第 2 轮仍有 blocking issue，状态 `inconclusive`、0 计划。全 flash 的批评质量与 pro 接近，成本约为 pro 的 1/4，速度约 2 倍。

`runs/live-deepseek-07` 的最终结果：3 候选、3 轮、25 次调用、319,771 token、估算 $0.248、22 分钟；H3 收敛并生成 revision=2 的计划（8 个测试覆盖 7 条 sustained issue），H1/H2 撞到轮数上限，状态 `inconclusive`。

### 7. v3 协议规则

- [x] `ChallengeIssue.blocker_kind`（formula/design/data），C4 在 prompt 中标注。
- [x] 数据型 blocking issue 在公式未变的修订后仍 `still_open` → 编排器强制 reject，审计 `candidate_marked_untestable`。
- [x] 一轮只新增同类别 issue 且公式未变 → 提前 `stable`，审计 `debate_stable(reason=same_category)`。
- [x] mock 场景 `data_blocker` / `same_category` 与单测覆盖。

### 8. ExecutionGateway 接缝

- [x] `sandbox/gateway.py` 实现 `ExecutionGateway`，把 sandbox 结果包装成 `ExecutionBundle`（`is_mock=True`、`inconclusive`）。
- [x] `research execute --plan ...` 与 `research run --execute sandbox`；产物写入 `execution/<plan>.json`，通过 `validate_execution`。
- [x] `run --execute sandbox` 离线 demo 实测 2 份计划全部执行。

### 9. C4 种子缺陷基准

- [x] 8 个种子：未来函数、幸存者、微盘、多重检验、成本、不可得字段、regime 错配、sound control。
- [x] 类别 + 关键词 + blocking 评分；限流/无效输出有界重试与节流；输出 JSON + Markdown。
- [x] 全 flash 实测 **8/8**：7 个缺陷种子全部命中 blocking，sound control 0 blocking；21.5k in / 33.1k out，约 **$0.023**。

### 10. 研究前端

- [x] `web/`：React + TypeScript + Plotly，Factor Lab 风格；esbuild 构建（规避 Rollup native binding 的签名问题）。
- [x] Issues 矩阵（候选 × 轮次）、C1–C5 辩论时间线、公式 diff、裁决/辩护/计划卡片。
- [x] Factor 面板：公式、Rank IC/ICIR/净价差/覆盖率、年度 IC、分层收益；可一键调用 sandbox 评估。
- [x] `research serve` 只读 API + 静态站点；`/api/runs`、`/api/runs/<id>`、`/evaluate`、`/api/benchmarks`。
- [x] 截图 `docs/assets/workbench.png`；`web/README.md`。
- [x] Launch / Factors 两个模块；Launch 表单支持 economic idea、train/validation 日期、候选/轮数，全部可留空；run 详情仍在 Launch 下。Factor 报告有 metrics/debate tabs；Benchmark 降为内部/CI 诊断。
- [x] 因子库：`factors.py` + `factor_library.json` + `research factor add/list/remove` + `/api/factors`；Factor 面板 save。
- [x] 3 轮全 flash 对照 `live-flash-3r-02`：18 calls、189,787 token、$0.050、0 计划；H1 被 C1 判为不可检验（数据 blocker），H2 到第 3 轮仍待修订。

### 11. 20 年窗口、horizon 与中性化

- [x] 当前窗口：train 2000-01-01..2019-12-01（20 年），validation 2020-01-01..2022-12-01（3 年），2023-01-01..2024-12-01 作为可选后验收/decay；`research_as_of=2022-12-01`。旧 runs 保留历史日期。
- [x] `Hypothesis.horizon_tier`：short=5 / medium=10 / long=20；holding 必须等于 tier；C4 可提 `horizon` issue；C5 计划沿用 holding。
- [x] DSL `neutralize(expr, market_cap)` 与 `neutralize(expr, industry|sector)`；行业按 `indfrom`/`indthru` 取 PIT，可嵌套；sandbox 与 Polars 引擎数值一致。
- [x] 预检 `data_readiness`（复权/成分/退市/成本/benchmark/cutoff/行业）传给 C4/C1；C4 prompt 禁止把共享缺口当新 issue 重复发现。
- [x] C5 闸门：计划必须包含 overlapping-label/序列相关检验；C4 对重叠标签的质疑有确定性测试要求。
- [x] Polars 引擎 `sandbox/polars_engine.py`：默认在安装 `polars` 时启用，Python 引擎回退；与参考引擎逐项对齐，真实数据约 2.4–5×。
- [x] `live-flash-20y-02`：15 calls、188,712 token、约 $0.050、**1 plan**、`converged`；计划使用 `neutralize(..., market_cap)`、medium 10 日；validation IC 0.0204、OOS 0.0013、decay 0.0056，净价差为负。
- [x] 因子报告：全宽可折叠目录、10 层 + Factor Lab 配色、年度 IC（2000–2024，按窗口着色）、每日 IC/20 日均值、HAC t/95% CI、正 IC 占比、分层超额、收益百分位、IC 分布/ACF、phase、月度 IC/分层稳定性、覆盖率；`docs/debate_optimization.md` + `tools/benchmark_common.py`。
- [x] 放宽 train-first：train ≥ 0.03、validation ≥ 0.02；`rank(-close) + 0.5*rank(-mean(close,20)/mean(close,60))` H20 的 train 0.0381、validation 0.0258、net 1.52%、monotonicity 0.88；decay -0.0193 不参与选择。20/40 旧候选因 train 0.0182 归档。

## 验证记录

| 检查 | 结果 |
| --- | --- |
| `pytest -q` | 140 passed |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 通过 |
| 离线 Demo `pass` | 2 plans / 10 calls / `plans_ready` |
| 离线 Demo `revise_once` | 2 plans / 16 calls / `plans_ready` |
| 离线 Demo `reject` | 0 plans / 8 calls / `no_viable_hypothesis` |
| 离线 Demo `always_revise` | 0 plans / 14 calls / `inconclusive`（round_limit） |
| 离线 Demo `stable` | 0 plans / 12 calls / `inconclusive`（stable） |
| 离线 Demo `defense_wins` | 2 plans / 10 calls / `plans_ready`（blocking 被推翻） |
| 真实目录 `inspect-data --as-of 2021-12-01` | 0.16 s，无价格行进入 JSON |
| Sandbox `-return(close,5)`，2018–2021，30 只 | Rank IC 0.0193 / ICIR 0.070 / 981 信号日 / 覆盖率 99.95% |
| Sandbox 证据回灌 | `sandbox --evidence-out` → `research run --evidence` 成功 |
| 真实 DeepSeek 调用 | 已完成 `runs/live-deepseek-07`：25 次调用、319,771 token、约 $0.248、1 份计划、`inconclusive` |
| Sandbox 评价该计划 | Rank IC 0.0269（150 只，965 日）、ICIR 0.127、15 bps 净价差 0.525%、2020 年 IC 为负 |
| 全 flash `live-flash-09` | 15 calls / 223,094 token / 约 $0.059 / 0 plans / `inconclusive` |
| 全 flash 3 轮 `live-flash-3r-02` | 18 calls / 189,787 token / 约 $0.050 / 0 plans；H1 判不可检验，H2 round_limit |
| `run --execute sandbox` | 2 份计划全部生成 `ExecutionBundle`（`is_mock=True`） |
| C4 种子缺陷基准（8k） | **8/8**，约 $0.023；sound control 0 blocking |
| 全 flash 20 年窗口 `live-flash-20y-02` | 15 calls / 188,712 token / 约 $0.050 / **1 plan** / `converged` |
| 该计划 sandbox | validation 2018–2019 IC 0.0204、ICIR 0.135、净价差 −0.31%；OOS 2020–2022 IC 0.0013；decay 2023–2024 IC 0.0056 |
| Polars 对齐 | 965 日、IC/ICIR/分层与 Python 引擎逐项一致；评价约 2.4–5× |
| 前端构建 | `npm --prefix web run build`（esbuild）通过；`research serve` 托管 Launch/Factors 两个模块 |

## 未完成 / 限制

- 真实运行只覆盖 DeepSeek 一个账号/模型版本；错误码与限流行为仍以官方文档为准。
- 辩论默认只吃元数据证据；sandbox 的 validation 观测是可选回灌，存在 snooping 风险，正式实证裁决仍需 B 的 C7。
- `resolved` 依赖 C4 显式 `resolved` + `revision_delta`；仍可能低估沉默型缺陷，账本保留完整历史供人审。
- `content-*` 快照只对参考文件做内容哈希；个股文件内容变化但大小不变时无法察觉。正式快照仍由 B 的 `DataService` 提供。
- 没有自动断点恢复；失败后重新开新目录。
- 全 flash 的 2 候选 × 2 轮与 3 轮都可能 0 计划（`live-flash-09` / `live-flash-3r-02`）；瓶颈主要是数据 blocker 与 claim 范围，而不是轮数。20 年窗口的 `live-flash-20y-02` 在 2 轮内收敛出 1 份计划，但该计划 OOS/decay 接近 0，不能视为有效因子。
- 2025–2026 数据尚未进入默认窗口；decay 评价是显式的后验收步骤，不会自动触碰 holdout。
- `neutralize(expr, industry|sector)` 的 PIT 分类来自 provisional security master；B 尚未确认 C6 的行业字段与分类审计。
- 前端可以发起 run，但仍是本地单用户；没有认证、队列或成本上限提示。Model key 只从服务器环境读取，不写入请求/因子库。

## 交给成员 B

B 的分支 `feature/quant-phase1-contracts` 基于 A 的 `b93eaa8`，已提出五个 Protocol、ScenarioGateway 和 `daily-open-v1-draft`。A 本轮**没有修改** B 依赖的 `ExperimentPlan`、`EvidencePacket`、`ExecutionBundle` 等对象，因此 B 可以继续开发，但合并前需要共同确认：

- [ ] B 的 `DataCatalog`、`ExecutionOutcome`、`FinalResearchDecision` 是否纳入公共版本，以及版本号如何升级。
- [ ] `DataService.evidence()` 返回的 `EvidencePacket` 是否采用 A 的 `content-*` 命名，还是 B 自己的审计快照 ID。
- [ ] C5 的 `addresses_issue_ids` 只覆盖 sustained issue；B 的 handoff 是否需要读取账本（当前不需要）。
- [ ] 复权、`Adj_MktCap` 单位、成分区间端点、退市与缺股处理、行业可用时间。
- [ ] 阶段 3 的 gateway 调用顺序：C5 → B 执行 → C7 → 回到 C1 最终裁决。
- [ ] `TimeSplits.decay`（可选第四窗口）：B 的执行/校验是否需要读取 decay，还是只作为 A 侧后验收字段。
- [ ] `neutralize(expr, market_cap|industry|sector)` 是否进入 C6 的正式 DSL；当前只是 A 侧提案。
- [ ] `horizon_tier`（5/10/20）与 B 的 holding period 映射；计划仍以 `holding_period_days` 为准。

A 侧的下一步：做有/无辩护和 1/2/3 轮的消融，与 B 的真实 C6/C7 对接（M6）；新 validation 2020–2022 已用于当前筛选。
