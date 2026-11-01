# A 与 B 的接口契约

## 成员 B 阶段一补充提案

2026-11-01 增加 `execution_layer`，提案标识 `b-phase1-draft-1`；复用原 v0.1.0 对象，未改变原字段或自动接入研究调度。计算语义与待确认项见 [执行协议](docs/execution_protocol.md)。此提案尚未获得 A 的评审确认。

| 接口 | 输入 → 输出 | 用途 |
| --- | --- | --- |
| DataService.catalog/evidence/panel | 快照、截止日或区间 → DataCatalog/EvidencePacket/ArtifactRef | 字段与数据引用；原始大面板不送模型 |
| FactorEngineer.build | ExperimentPlan + DataCatalog → FactorSpec | C6 公式实现和冻结 |
| Evaluator.evaluate | 计划 + 公式 + split + cost → BacktestResult | 确定性评估 |
| StatisticalValidator.validate | 计划 + 公式 + 回测结果 → ValidationReport | 每次执行质量验证 |
| StatisticalValidator.assess | 全部 ScenarioResult → EvidenceDecision | 完整情景的证据判断 |
| KnowledgeStore.append/append_decision/search_development | ExecutionOutcome/FinalResearchDecision/查询 → ArtifactRef | 执行证据和最终决定分别追加归档；开发检索 |
| ScenarioGateway.execute | 计划 + train/validation → ExecutionOutcome | B 的多情景统一入口提案 |

`ExecutionOutcome.kind` 区分 completed 与 failed。completed 包含所有登记成本的 ScenarioResult（cost_bps、原 ExecutionBundle、附件引用）、切分和 C7 四类证据裁决；failed 在尚无因子 ID 时也能返回 stage/code/detail/retryable。两者均携带 run_id/research_id/plan_id/plan_sha256。既有 schema_version=0.1.0 只代表所复用模型；外层兼容性另由 proposal_version 标识，不能将其当作已批准的新公共版本。

调用 `OUTCOME_ADAPTER.validate_json` 完成结构校验，再调用 `validate_handoff(plan,outcome)` 核对计划哈希、全部成本、指标清单、数据版本、日期与默认样本外锁。哈希校验不证明实际工具遵守计划；时点、指标真实性、存储权限和审核记录在阶段二实现。旧 ExecutionBundle 仅代表单情景，禁止将多个成本的指标混放进去。

示例：`examples/execution/completed.json`、`failed.json`；Schema：`schemas/execution/`。运行 `python tools/build_execution_examples.py` 重建并验证，`pytest -q` 检查漂移和失败路径。合成成功示例仅表示交接完成，全部指标为 null，结论为 insufficient。

待 A/B 确认：首版单公式范围、多情景网关、C7 四状态及与 C1 最终决定的连接、交易和统计规则、正式数据审计与样本外审核记录。评审后再更新公共版本和真实调用链。

`FinalResearchDecision` 定义 C1 执行后决定，含 decision_id、run/research/plan 引用、action、rationale 和 review_record。`validate_final_decision` 检查归属，接受候选必须有 support 证据和审核记录引用；审核实体、权限及哈希须由阶段二服务校验。C8 用 append_decision 追加决定，不覆盖已保存的执行记录。

当前版本 **0.1.0，待双方确认**。这是一份可运行、可校验的接口提案，不表示成员 B 已接受字段。定义以 `src/research_layer/contracts.py` 为准，`schemas/*.schema.json` 由代码导出，`examples/*.json` 可直接验证。双向通过 UTF-8 JSON 交换；不依赖 Python 类实例或隐式共享状态。

## 通用规则

所有对象带 `schema_version: "0.1.0"`，拒绝未声明字段和非有限数字。日期为 ISO `YYYY-MM-DD`。ID 只允许字母、数字、点、下划线和连字符，最长 96 字符，避免被用作路径穿越。字段变更需要双方评审，并同步 Python、JSON Schema、示例和契约测试。破坏性修改必须升级版本，不就地改变已登记实验的含义。

对象以冻结 Pydantic 模型和 tuple 表示，减少跨 Agent 的意外修改。外部输入必须使用 `model_validate` / `model_validate_json`；Pydantic 的 `model_copy(update=...)` 不做校验，不应用于不可信外部内容。

## A 输出

| 对象 | 关键字段 | 约束 |
| --- | --- | --- |
| ResearchBrief | brief_id、research_id、objective、universe、research_as_of、constraints、success_criteria | 保留请求的 universe、截止日和约束 |
| Hypothesis | hypothesis_id、brief_id、revision、mechanism、prediction、conceptual_expression、required_fields、lookback_days、holding_period_days、direction、evidence_ids、assumptions、falsification | 同候选修改保持 ID；revision +1；字段和证据必须来自输入 |
| ChallengeReport | challenge_id、hypothesis_id、revision、verdict、issues、alternative_explanation | verdict=pass/revise/reject；blocking 不能 pass |
| ExperimentPlan | plan_id、research_id、hypothesis_id、revision、snapshot_id、universe、factor、splits、holding_period_days、signal_lag_days、rebalance_every_days、purge_calendar_days、costs_bps、metrics、tests、point_in_time_membership、holdout_policy、rejection_criteria | 不改假设与切分；覆盖所有质疑问题；留待 C6 编译 DSL |

辅助对象：`ResearchRequest` 确定问题、历史成分 universe、截止日和三个不重叠区间；`EvidenceAssessment` 保存 C2 的带证据 ID 判断；`HypothesisBatch` 和 `RoundDecision` 是内部批处理对象。

`direction` 表示概念表达式对应的预测符号，`positive` 是高表达式值对应更高预期前向收益，`negative` 相反。B 应仅施加一次方向，避免重复取负。

## B 提供的数据与证据

`EvidencePacket` 包含 `snapshot_id`、规范化字段名、有限数量的 `EvidenceItem` 和局限。标准字段：`open/high/low/close/volume/market_cap`。每个 EvidenceItem 必须提供 evidence_id、source、summary、available_at 和 kind（metadata/observation）。

B 的真实 observation 应由确定性数据服务产生，经过截止日过滤并记录来源；A 校验 available_at，不自行计算数值。packet 不能包含 holdout 观察结果、未过滤的大型 DataFrame 或无限量文本。CLI 的简易本地 inventory 只有元数据且所有关键金融口径待审。

正式接入时建议 B 使用内容校验和、调整规则及数据版本联合生成 snapshot_id；A 的 `metadata-*` 指纹只供开发，不可当作数据审计已通过。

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

`train.end < validation.start`，`validation.end < holdout.start`，`validation.end <= research_as_of < holdout.start`。示例使用缓冲区间；schema 还检查缓冲长度超过 purge_calendar_days。价格窗口、持有期、信号滞后和调仓频率以交易日计；purge_calendar_days 以自然日计，不能小于 holding_period_days，但这只是设计层下界。B 必须按真实交易日历和前向标签的结束时间实施 label-overlap purging，并确定是否需要额外 embargo。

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

接入前需双方确定：DSL 及参数表示、正式数据版本、历史成分日期边界、价格/成交量调整与市值单位、交易时点与滞后、标签与 purge/embargo、费用和指标定义、多情景结果结构、失败分类，以及样本外放行记录。
