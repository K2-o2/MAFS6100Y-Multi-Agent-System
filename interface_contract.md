# A 与 B 的接口契约

当前版本 **0.1.0，待双方确认**。这是一份可运行、可校验的接口提案，不表示成员 B 已接受字段。定义以 `src/research_layer/contracts.py` 为准，`schemas/*.schema.json` 由代码导出，`examples/*.json` 可直接验证。双向通过 UTF-8 JSON 交换；不依赖 Python 类实例或隐式共享状态。

本轮 A 新增的 `DefenseReport`、`IssueRuling`、`HypothesisLedger` 等**辩论内部对象不进入 A/B 线格式**：B 只消费 `ExperimentPlan`、`EvidencePacket` 和 B 自己的执行契约，这些对象的字段没有变化。因此公共版本仍为 0.1.0；等双方评审 B 的 ScenarioGateway 提案后再统一升级。

## 通用规则

所有对象带 `schema_version: "0.1.0"`，拒绝未声明字段和非有限数字。日期为 ISO `YYYY-MM-DD`。ID 只允许字母、数字、点、下划线和连字符，最长 96 字符，避免被用作路径穿越。字段变更需要双方评审，并同步 Python、JSON Schema、示例和契约测试。破坏性修改必须升级版本，不就地改变已登记实验的含义。

对象以冻结 Pydantic 模型和 tuple 表示，减少跨 Agent 的意外修改。外部输入必须使用 `model_validate` / `model_validate_json`；Pydantic 的 `model_copy(update=...)` 不做校验，不应用于不可信外部内容。

## A 输出

| 对象 | 关键字段 | 约束 |
| --- | --- | --- |
| ResearchBrief | brief_id、research_id、objective、universe、research_as_of、constraints、success_criteria | 保留请求的 universe、截止日和约束 |
| Hypothesis | hypothesis_id、brief_id、revision、mechanism、prediction、conceptual_expression、required_fields、lookback_days、horizon_tier、holding_period_days、direction、evidence_ids、assumptions、falsification | 同候选修改保持 ID；revision +1；horizon_tier=short/medium/long（5/10/20 交易日），holding 必须匹配；字段和证据必须来自输入 |
| ChallengeReport | challenge_id、hypothesis_id、revision、verdict、issues、alternative_explanation、no_issue_justification | verdict=pass/revise/reject；blocking 不能 pass；无 issue 必须解释 |
| ExperimentPlan | plan_id、research_id、hypothesis_id、revision、snapshot_id、universe、factor、splits、holding_period_days、signal_lag_days、rebalance_every_days、purge_calendar_days、costs_bps、metrics、tests、point_in_time_membership、holdout_policy、rejection_criteria | 不改假设与切分；覆盖所有 **sustained** issue；必须含重叠标签/序列相关检验；留待 C6 编译 DSL |

## A 内部辩论对象（不进入 A/B 线格式）

| 对象 | 关键字段 | 说明 |
| --- | --- | --- |
| DefenseStatement | issue_id、stance(accept/contest)、argument、evidence_ids、proposed_change | C3 逐条回应；accept 必须给出修改方案 |
| PriorIssueVerdict | issue_id、status(resolved/still_open)、rationale | C4 必须逐条结案上轮 sustained blocking issue |
| DefenseReport | hypothesis_id、revision、defenses | 必须覆盖当前全部 open issue |
| IssueRuling | issue_id、ruling(sustained/overruled)、rationale | C1 逐条裁定，只针对本轮新增 issue |
| HypothesisDecision | hypothesis_id、revision、action、rationale、rulings、resolved_issue_ids | 修订后可将既有 sustained issue 标为 resolved |
| HypothesisLedger | hypothesis_id、issues(IssueRecord) | 完整账本，随 `result.json` 保存 |

`conceptual_expression` 现在是 `Formula`：单行、≤300 字符、≤24 词，禁止把方法学段落写进公式；C6 仍负责 DSL 语义。

`sustained_issue_ids` 通过 C5 的 `PlannedTest.addresses_issue_ids` 连接到执行层：B 不需要理解辩论，只需要确认每条计划测试都指向一个有效 issue，并保留 `plan_digest`。


辅助对象：`ResearchRequest` 确定问题、历史成分 universe、截止日和三个不重叠区间；`EvidenceAssessment` 保存 C2 的带证据 ID 判断；`HypothesisBatch` 和 `RoundDecision` 是内部批处理对象。

`direction` 表示概念表达式对应的预测符号，`positive` 是高表达式值对应更高预期前向收益，`negative` 相反。B 应仅施加一次方向，避免重复取负。

## B 提供的数据与证据

`EvidencePacket` 包含 `snapshot_id`、规范化字段名、有限数量的 `EvidenceItem` 和局限。标准字段：`open/high/low/close/volume/market_cap`。每个 EvidenceItem 必须提供 evidence_id、source、summary、available_at 和 kind（metadata/observation）。

B 的真实 observation 应由确定性数据服务产生，经过截止日过滤并记录来源；A 校验 available_at，不自行计算数值。packet 不能包含 holdout 观察结果、未过滤的大型 DataFrame 或无限量文本。CLI 的简易本地 inventory 只有元数据且所有关键金融口径待审。

正式接入时建议 B 使用内容校验和、调整规则及数据版本联合生成 snapshot_id；A 的 `content-*` 快照只对 5 份参考文件做内容哈希、个股文件按路径和大小登记，只供开发，不可当作数据审计已通过。

## B 输出

| 对象 | 关键字段 | 约束 |
| --- | --- | --- |
| FactorSpec | factor_id、plan_id、expression、dsl_version、factor_version、data_version、parameters_frozen、signal_lag_days | C6 负责受控 DSL/AST 和公式校验；parameters_frozen 必须为 true |
| BacktestResult | result_id、plan_id、factor_id、factor_version、data_version、split、period、status、metrics、warnings、failure_reason、is_mock | status=succeeded/failed；失败必须有原因；指标缺失用 null，不用 NaN |
| ValidationReport | validation_id、result_id、decision、checks、limitations、is_mock | decision=pass/fail/inconclusive；pass 不能含失败检查 |
| KnowledgeRecord | record_id、research_id、plan_id、result_id、validation_id、disposition、artifact_uri | accepted/rejected/inconclusive；关联完整并保留失败 |
| ExecutionBundle | factor、result、validation、knowledge | 联合校验计划、结果、因子/数据版本及 Mock 标记 |

`MetricValue` 是 `{name, value, unit}`，`value` 可为空。实验计划暂定指标名 rank_ic、ic_ir、sharpe、max_drawdown、turnover；计算定义、年化口径、费用是一侧还是往返、交易规模和缺失值处理由双方在集成前确认，A 不预设回测实现。

初版结果是“每个切分一份 bundle”。成本情景、分组和稳健性多维结果将由 B 提议最终扩展结构，在版本更新前不要把不同口径混入同名指标。`is_mock=true` 的结果永远不能 accepted；真实 accepted 至少要求成功且 C7 pass。代码只做一致性门槛，不替代 C7 的统计标准或人的最终审核。

## 时间与泄漏规则

`train.end < validation.start`，`validation.end < holdout.start`，`validation.end <= research_as_of < holdout.start`；可选的 `decay` 必须满足 `holdout.end < decay.start <= decay.end`，只用于后验收/衰减评估，不进入挖掘或修订。示例使用缓冲区间；schema 还检查缓冲长度超过 purge_calendar_days。价格窗口、持有期、信号滞后和调仓频率以交易日计；purge_calendar_days 以自然日计，不能小于 holding_period_days，但这只是设计层下界。B 必须按真实交易日历和前向标签的结束时间实施 label-overlap purging，并确定是否需要额外 embargo。

`point_in_time_membership=true` 表示 B 必须按每个信号日期匹配历史成分区间，不能使用静态成分集合。调整后的股票数据、SPY 原始字段与 provisional 行业分类必须先审计。`holdout_policy` 固定为 locked_until_spec_and_parameters_frozen；接收结果的入口也默认锁定 holdout，不能自动拿它修改假设。

## 接入示例

```python
from pathlib import Path
from research_layer.contracts import ExecutionBundle, ExperimentPlan
from research_layer.execution import execution_summary, validate_execution

plan = ExperimentPlan.model_validate_json(Path("examples/experiment_plan.json").read_text())
bundle = ExecutionBundle.model_validate_json(Path("examples/execution_bundle.json").read_text())
validate_execution(plan, bundle)
print(execution_summary(plan, bundle))
```

该 bundle 明确标记为 Mock，指标为 null，不能用于实证结论。B 可实现异步 `ExecutionGateway`，接收同一 plan 并返回符合 schema 的 bundle；无需导入 Prompt 或改写调度器。A 的研究调度尚未自动执行该 gateway，留待阶段 3 集成。

接入前需双方确定：DSL 及参数表示（A 侧新增 `neutralize(expr, market_cap|industry|sector)` 提案）、正式数据版本、历史成分日期边界、价格/成交量调整与市值单位、行业分类 PIT、交易时点与滞后、标签与 purge/embargo、费用和指标定义、多情景结果结构、失败分类，以及样本外/decay 放行记录。
