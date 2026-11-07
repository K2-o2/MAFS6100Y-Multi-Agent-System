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

- [x] `DeepSeekProvider`：Chat Completions + JSON mode + system prompt 内嵌 JSON Schema。
- [x] 角色路由：C1/C4 → `deepseek-v4-pro` + thinking high；C2/C3/C5 → `deepseek-flash` + thinking disabled。
- [x] 空 content、截断、缺 usage、HTTP 429/5xx/401 分类处理；SDK 隐式重试关闭。
- [x] `--provider deepseek` 与 `DEEPSEEK_*` 环境变量；OpenAI Responses 适配器保留。
- [x] 用 HTTP MockTransport 验证真实 SDK 线格式、路由和完整 16 次调用的辩论流程。

### 3. 美股数据

- [x] `us_data.py`：参考文件内容哈希 + 个股文件名/大小生成 `content-*` 快照。
- [x] PIT 成分统计：2,098 条区间、1,968 个 PERMNO、2021-12-01 当日 505 个成员且全部有价格文件；年度成员数一并写入证据摘要。
- [x] 修正 PERMNO 与 `s<PERMNO>` 价格文件的连接（最初版本误报 0 覆盖）。
- [x] 不读取价格行、不计算收益；新增复权、单位、区间端点、退市、SPY schema 等局限说明。

### 4. Sandbox 参考执行器（开发用）

- [x] 纯标准库，不进 wheel、不进 A/B 契约；实现 B 提案首版 DSL 与 Rank IC/ICIR/分层/单调性。
- [x] 只评价 validation，拒绝超过 validation 的窗口；`--max-assets` 取样并在限制中标注偏差。
- [x] `--evidence-out` 导出 `kind="observation"` 的 EvidencePacket，可交给 `research run --evidence` 做第二轮取证。
- [x] 实测 `-return(close, 5)`：2018–2021、30 只样本、Rank IC 0.0197、ICIR 0.072、987 个信号日。

### 5. 文档与测试

- [x] `docs/debate_protocol.md`：对象、状态机、校验、停止规则、预算、失败语义、评估计划。
- [x] README、architecture、interface_contract、`sandbox/README.md` 同步；`.env.example` 增加 DeepSeek 变量。
- [x] 98 项测试；新增 ledger 单测、辩论场景、DeepSeek Responses 传输、美股证据和 sandbox 数学测试。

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

`runs/live-deepseek-07` 的最终结果：3 候选、3 轮、25 次调用、319,771 token、估算 $0.248、22 分钟；H3 收敛并生成 revision=2 的计划（8 个测试覆盖 7 条 sustained issue），H1/H2 撞到轮数上限，状态 `inconclusive`。

## 验证记录

| 检查 | 结果 |
| --- | --- |
| `pytest -q` | 98 passed |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 通过 |
| 离线 Demo `pass` | 2 plans / 10 calls / `plans_ready` |
| 离线 Demo `revise_once` | 2 plans / 16 calls / `plans_ready` |
| 离线 Demo `reject` | 0 plans / 8 calls / `no_viable_hypothesis` |
| 离线 Demo `always_revise` | 0 plans / 14 calls / `inconclusive`（round_limit） |
| 离线 Demo `stable` | 0 plans / 12 calls / `inconclusive`（stable） |
| 离线 Demo `defense_wins` | 2 plans / 10 calls / `plans_ready`（blocking 被推翻） |
| 真实目录 `inspect-data --as-of 2021-12-01` | 0.16 s，无价格行进入 JSON |
| Sandbox `-return(close,5)`，2018–2021，30 只 | Rank IC 0.0197 / ICIR 0.072 / 987 信号日 / 覆盖率 99.95% |
| Sandbox 证据回灌 | `sandbox --evidence-out` → `research run --evidence` 成功 |
| 真实 DeepSeek 调用 | 已完成 `runs/live-deepseek-07`：25 次调用、319,771 token、约 $0.248、1 份计划、`inconclusive` |
| Sandbox 评价该计划 | Rank IC 0.0286、ICIR 0.129、15 bps 净价差 0.64%、2020 年 IC −0.0396 |

## 未完成 / 限制

- 真实运行只覆盖 DeepSeek 一个账号/模型版本；错误码与限流行为仍以官方文档为准。
- 辩论默认只吃元数据证据；sandbox 的 validation 观测是可选回灌，存在 snooping 风险，正式实证裁决仍需 B 的 C7。
- `resolved` 依赖“C4 未再提出”的信号，存在沉默型缺陷风险；账本保留全部历史供人审。
- `content-*` 快照只对参考文件做内容哈希；个股文件内容变化但大小不变时无法察觉。正式快照仍由 B 的 `DataService` 提供。
- 没有自动断点恢复；失败后重新开新目录。
- 前端回放页未做（已确认为后续可选项）。
- H1/H2 在真实运行中撞到轮数上限；数据型 blocker 目前只靠 prompt 引导，缺少确定性的“不可检验”裁决。

## 交给成员 B

B 的分支 `feature/quant-phase1-contracts` 基于 A 的 `b93eaa8`，已提出五个 Protocol、ScenarioGateway 和 `daily-open-v1-draft`。A 本轮**没有修改** B 依赖的 `ExperimentPlan`、`EvidencePacket`、`ExecutionBundle` 等对象，因此 B 可以继续开发，但合并前需要共同确认：

- [ ] B 的 `DataCatalog`、`ExecutionOutcome`、`FinalResearchDecision` 是否纳入公共版本，以及版本号如何升级。
- [ ] `DataService.evidence()` 返回的 `EvidencePacket` 是否采用 A 的 `content-*` 命名，还是 B 自己的审计快照 ID。
- [ ] C5 的 `addresses_issue_ids` 只覆盖 sustained issue；B 的 handoff 是否需要读取账本（当前不需要）。
- [ ] 复权、`Adj_MktCap` 单位、成分区间端点、退市与缺股处理、行业可用时间。
- [ ] 阶段 3 的 gateway 调用顺序：C5 → B 执行 → C7 → 回到 C1 最终裁决。

A 侧的下一步：种子缺陷基准与消融（M4）→ 可选前端回放（M5）→ 与 B 的 ExecutionGateway 集成（M6）。
