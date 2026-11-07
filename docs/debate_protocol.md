# 辩论协议 `icap-1` 规范

Issue-Centered Adversarial Protocol。目标不是让模型“多聊几轮”，而是让每一条质疑都有 ID、有立场、有裁定、有归宿，并且讨论成本随**不同缺陷数量**增长，而不是随对话长度增长。

## 1. 角色与操作

| 操作 | 角色 | 输入 | 输出 |
| --- | --- | --- | --- |
| `chair_brief` | C1 | ResearchRequest | ResearchBrief |
| `evidence` | C2 | brief、evidence | EvidenceAssessment |
| `hypotheses` | C3 | brief、evidence、assessment；修订时加 revisions | HypothesisBatch |
| `challenge` | C4 | brief、evidence、assessment、当前假设、账本视图、轮次 | ChallengeReport |
| `defense` | C3 | brief、evidence、当前假设、本轮 open issue | DefenseReport |
| `chair_decision` | C1 | brief、每个候选的 case（假设、质疑、新 issue ID、账本、辩护） | RoundDecision |
| `design` | C5 | request、brief、evidence、假设、质疑、sustained issue | ExperimentPlan |

C3 的辩护与修订是两次独立调用：先对**现有**假设逐条回应，再由 C1 决定是否需要改。

## 2. 对象

```text
ChallengeIssue   issue_id, category(6 类), severity(blocking|test_required|advisory),
                 concern, required_test, evidence_ids
ChallengeReport  challenge_id, hypothesis_id, revision, verdict(pass|revise|reject),
                 issues, alternative_explanation, no_issue_justification
DefenseStatement issue_id, stance(accept|contest), argument, evidence_ids, proposed_change
DefenseReport    hypothesis_id, revision, defenses
IssueRuling      issue_id, ruling(sustained|overruled), rationale
HypothesisDecision hypothesis_id, revision, action(advance|revise|reject), rationale,
                 rulings, resolved_issue_ids
IssueRecord      issue, status, defense, ruling, first_round, last_round, repeats
HypothesisLedger hypothesis_id, issues
```

`ChallengeIssue.evidence_ids` 只能引用输入证据包里的 ID；未引用的质疑按“推测”措辞处理，不能包装成观测结果。`no_issue_justification` 在质疑者一条 issue 都不提时必填。

## 3. 状态机

```text
            add_challenge                apply_defense
   (new) ───────────────► open ───────────────► answered
                            │                      │
                            │      apply_rulings   │
                            │   ┌──────────────────┘
                            │   ▼
                            │ sustained ──apply_resolutions──► resolved
                            │   │
                            └──► overruled

重复质疑（指纹相同）不新建行：last_round 更新、repeats+1，状态不变。
```

合法迁移：

| 迁移 | 触发 | 非法时 |
| --- | --- | --- |
| 新建 → open | C4 提出且指纹未出现 | 超出每轮/累计上限 → InvalidResponse |
| open → answered | C3 覆盖**全部** open issue 各一次 | 缺失、多余、重复 → InvalidResponse |
| answered → sustained/overruled | C1 裁定**本轮新增** issue 各一次 | 漏裁、多裁、重裁 → InvalidResponse |
| sustained → resolved | C1 在修订后标记修复 | 非 sustained、未知 ID → InvalidResponse |

## 4. 每轮校验

编排器在接受模型输出前完成以下检查，任一失败即视为结构化输出违约（有界重试）：

1. C4 的 `hypothesis_id/revision` 与当前候选一致；引用的 evidence ID 必须存在。
2. C4 每轮 issue 数 ≤ `max_issues_per_candidate`（默认 6）；账本累计 ≤ `max_total_issues`（默认 16）。
3. C3 辩护覆盖当前 open issue 集合，不能多、不能少。
4. C1 的 decisions 与当前候选一一对应；每条 decision 的 `rulings` 恰好覆盖本轮新 issue。
5. C4 的 reject 不可被 C1 覆盖。
6. `advance` 要求没有 sustained 的 blocking issue。
7. `revise` 要求至少存在一条 sustained issue 可修。
8. `resolved_issue_ids` 不能与 `rulings` 重叠，且只能用于 revision > 1。
9. C5 的 `tests[].addresses_issue_ids` 必须覆盖全部 sustained issue，且不得引用未知 issue。

## 5. 停止规则

| 条件 | `stop_reason` | 研究状态 |
| --- | --- | --- |
| 没有候选需要修订 | `converged` | 有推进计划则 `plans_ready`，全部拒绝则 `no_viable_hypothesis` |
| 本轮所有待修订候选都没有新增 issue（只有重复） | `stable` | `inconclusive` |
| 达到 `max_rounds` 仍有待修订候选 | `round_limit` | `inconclusive` |
| 预算/超时/接口违约 | 抛异常 | 失败，保留 `failure.json` |

`stable` 是重要的成本控制：如果 C4 只是在重复旧 issue，下一轮不会产生新信息，继续调用只会烧 token。

## 6. 上下文预算

| 项 | 默认值 | 说明 |
| --- | --- | --- |
| 每候选每轮新增 issue | 6 | 超出即违约 |
| 每候选累计 issue | 16 | 超出即违约 |
| 单次输入 | 120 KB | 字节估算，含 schema |
| 单次输出 | 4096 token | 超限判失败 |
| 总调用 | 40 | 含重试 |
| 总 token | 250,000 | 预留 + 结算 |
| 讨论轮数 | 2（可到 5） | 每轮 3 个模型阶段 |
| 并发 | 3 | C4/C3/C5 同轮并行 |

账本视图压缩规则：

- `open` / `answered`：concern 全文（≤600 字符）+ required_test（≤240 字符）。
- `sustained`：保留 concern 和 required_test，供 C5 设计测试。
- `overruled` / `resolved`：concern 压到 ≤240 字符，去掉 required_test。
- 已裁定 issue 附带一行 `ruling_reason`（≤200 字符）。

默认运行的 token 规模：3 候选 × 2 轮约 18–28 次调用，输入 15–25 万 token，输出 3–5 万 token。DeepSeek flash 与 pro 混用时约 $0.1–0.3。

## 7. 模型路由

| 角色 | 默认模型 | thinking |
| --- | --- | --- |
| C1 主席 | `deepseek-v4-pro` | high |
| C4 质疑 | `deepseek-v4-pro` | high |
| C2 / C3 / C5 | `deepseek-flash` | disabled |

模型与档位由 `DEEPSEEK_MODEL`、`DEEPSEEK_REASONING_MODEL` 配置；Mock 路径不受影响。同一模型家族扮演正反方仍然存在相关盲点，因此协议用独立上下文、对立目标、逐条裁定和审计记录来降低（而不是消除）合谋与空转风险。

## 8. 失败语义

| 异常 | 含义 | 处理 |
| --- | --- | --- |
| `InvalidResponse` | 结构化输出或协议校验失败 | 有界重试；最终失败保留 `failure.json` |
| `TransientProviderError` | 连接、429、5xx、超时 | 有界指数退避重试，计入预算 |
| `ProviderError` | 认证、拒绝、截断、缺 usage | 直接失败，不重试，避免重复付费 |
| `BudgetExceeded` | 调用数或 token 超限 | 终止运行，保留已完成步骤 |
| `TimeoutError` | 单次或整轮超时 | 取消同组任务后失败 |

## 9. 有效性评估（M4 计划）

辩论“有效”需要可测量的定义，后续基准包括：

- **种子缺陷集**：6–8 条已知有问题的假设（未来函数、幸存者偏差、微盘暴露、多重检验、成本忽略、字段不可得），测 C4 命中率与误杀率。
- **覆盖率**：sustained issue 被 C5 测试覆盖的比例（当前由编排器强制为 100%）。
- **收敛成本**：达到稳定所需的轮数、调用数、token 与美元成本。
- **消融**：有/无辩护环节、1 轮/2 轮、同模型/异构模型的对比。
- **人工复核**：对真实 DeepSeek 运行的 issue 质量做小样本评分，记录在 `runs/` 审计目录之外。

## 10. 已知限制

- 尚未用真实 DeepSeek API 做付费端到端验证；当前证据来自 Mock 和 HTTP MockTransport 测试。
- 辩论默认只使用 `EvidencePacket` 中的元数据。可选的 `sandbox/` 参考评价器能把 validation 上的 Rank IC 导出为 `kind="observation"` 证据，供第二轮研究使用；这不等于 B 的实证裁决，且有 validation snooping 风险。
- `resolved` 依赖“C4 未再提出”这一信号，可能低估沉默型缺陷；报告保留完整账本供人审。
- 没有自动从失败节点恢复；每次研究重新开新目录。
