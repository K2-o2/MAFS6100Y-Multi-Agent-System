# 成员 B 首版执行协议提案

版本 daily-open-v1-draft，2026-11-01。供 A/B 评审；参数是工程基线提案，不是数据实证结论。阶段一完成定义与结构检查，阶段二实现数值服务。真实执行必须先审核数据口径并登记采用的协议和统计门槛。

## 数据服务

主键为 (date, asset_id)，asset_id 使用 s<PERMNO>，ticker 仅用于展示。日期按美国市场交易日标签处理，不把自然日当交易日。面板必须唯一、排序，并记录缺失和异常；缺失不填零。字段对应 Adj_Open/High/Low/Close/Volume/MktCap → open/high/low/close/volume/market_cap。参考文件和原始列映射沿用 catalog.py。

DataCatalog 返回字段目录和 manifest 引用，EvidencePacket 继续作为 A 的输入。manifest 内容登记原始文件内容哈希、清洗配置、适配器版本和字段单位；snapshot_id 应绑定这些内容，不能采用当前 metadata 指纹作为审核通过的快照。大面板以 ArtifactRef 交接，不进入模型上下文。

待数据审核：Adj_* 复权及企业行动方法，成交量/市值单位，历史成员区间端点含义，退市收益与缺价处理，行业分类可用时间，SPY 的原始字段与交易日历。生产服务在关键口径未审核时返回 DATA_QUALITY_FAILED；合成测试可继续运行。

开发 DataService 只允许已登记开发区间；研究证据 available_at 不晚于 research_as_of。历史股票池逐信号日匹配，不能用当前成分股或未来标签完整性筛股票。窗口允许读取区间前的历史价格；标签退出时点必须落在对应切分内。

## 首版 C6 与 DSL 范围

首版每份计划一个冻结公式；多个实现需分别预登记计划，禁止自动搜索未登记参数。后续若需同计划多个变体，再共同升级协议。

概念表达式由 C6 翻译为受控表达式并检查与计划一致；禁止 eval、exec、属性访问、导入、下标和任意函数。建议首版白名单：常数、字段、+ - * /、负号，以及 return(field,n)、delay(field,n)、mean(field,n)、std(field,n)、rank(expr)。return 是 p[t]/p[t-n]-1；delay 的 n>=1；其他窗口为正整数。仅使用过去及当日可用值；时间序列窗口按统一交易日历计数。std 的 ddof=0；rank 为当日有效样本平均秩的百分位。除零、非有限值或历史不足返回缺失并记录原因。

AST 检查字段依赖、参数类型、窗口上界、复杂度和实际历史依赖。建议最大窗口 252、节点 64、深度 12；组合窗口可能需要更多历史，必须推导而不能直接相信 lookback_days。DSL 检查失败先返回 ExecutionFailure，不进入回测。首版阶段一只定义这些规则，不提供解析器。

## 交易与指标提案

signal_lag_days=L：t 日收盘后形成信号，最早 t+L 开盘成交。holding_period_days=H：标签为 open[t+L+H]/open[t+L]-1。首版要求 rebalance_every_days=H，以避免重叠持仓组合的未定义语义；其他配置先返回 CONTRACT_MISMATCH。所有这些数量均以交易日计。

每日使用当时可知的合格股票。方向仅施加一次：positive 为原因子，negative 取负。建议五分组，最高组多头 +0.5、最低组空头 -0.5，各组等权；不足五只股票不建仓。因子相同按 asset_id 稳定打破组合分组并列；统计相关使用平均秩。未成交订单留现金，已有持仓缺价不能假设成功退出，需记录无法估值并交 C7 判定实验有效性。

净值用开盘到开盘的逐日持仓收益形成：先结算旧持仓期间收益，再计算漂移权重并调仓，扣本次交易成本。每个 costs_bps 值代表单边综合费用（佣金和滑点的合计），成本为 sum(abs(w_target-w_drifted))*bps/10000。初始建仓和最终清仓均计成本。首版未计借券费用须进入 limitations。

| 指标 | 提议定义 |
| --- | --- |
| rank_ic | 每个有效信号日的方向调整因子与 H 日前向收益的 Spearman 相关，再取时间均值 |
| ic_ir | 有效日 rank_ic 均值除以样本标准差 ddof=1，默认不年化 |
| sharpe | 逐日净组合收益均值/样本标准差 × sqrt(252)，无风险利率暂设 0 |
| max_drawdown | 净值相对历史峰值的最大跌幅，存正数比例 |
| turnover | 每个交易日 sum(abs(w_target-w_drifted))，报告日均值，包含开平仓 |

零方差、样本不足等情况指标值为 null，原因进入 warnings/诊断文件；不得换成零或默认通过。必须保留逐日收益、IC、持仓、费用、日期、质量掩码与每次调仓流水的 ArtifactRef，供 C7 复算。首版因子方向、持有期、数据快照、时间切分必须与 A 的计划一致。

沿用计划中的切分日期，禁止 B 改动。purge_calendar_days 是自然日下界，不替代真实标签退出时间检查；所有跨界标签剔除，预处理参数仅在允许的训练窗口拟合。当前示例日期继续用于开发，正式研究区间待共同确认。

## C7 裁决与 C1 决策

C7 先核查数据时点、PIT 成分、DSL/参数一致性、完整成本情景、全部计划测试、数值复算和样本覆盖，再判断证据。建议默认最低 60 个有效信号日、成本后表现和分时期稳定性检查；统计方法、置信水平、多重试验范围和数值阈值必须在真实执行前登记。目前自由文本 tests/rejection_criteria 仍需转为版本化规则，不能由 C7 临时选阈值。

| evidence verdict | 语义 | 建议路由 |
| --- | --- | --- |
| support | 有效真实实验通过预登记门槛 | C1 审核候选；不自动接受 |
| against | 有效真实实验不支持假设 | C1 决定是否让 C3 修订 |
| insufficient | 样本、检查或证据不足，包括全部 Mock | C1 决定追加证据或停止 |
| invalid | 时点、执行或实验协议不成立 | 先修 C6/数据，不否定假设 |

ExecutionSuccess 的 completed 表示形成返回对象；其中回测 status 仍可能 failed，不能将完成传输当成实验成功。早期无 FactorSpec 的异常使用 ExecutionFailure。只对可能暂时性的 TOOL_TIMEOUT/TOOL_FAILED 标记 retryable；建议最多重试 2 次，独立记录 attempt、时间和预算。编译/数据错误必须修复后形成新请求。所有情景都返回，不能只选最佳费用结果。

## C8 追加归档与最终测试

C8 保存 request/evidence、计划及哈希、公式、所有情景结果、C7 裁决、C1 最终决定、失败事件和附件哈希。旧 KnowledgeRecord 作为每个情景的索引；外层 ExecutionOutcome 保留完整证据状态，不能把 invalid 映射成研究 rejected。

建议阶段二使用 SQLite 索引 + 不可变 JSON/Parquet 文件。以计划哈希、因子版本、split、费用和引擎版本构成执行身份；相同幂等键与相同内容返回旧记录，相同键不同内容报错。保存失败也要幂等；失败的归档写入保留本地事件以便恢复，不能返回伪造 artifact。ArtifactRef 读写必须限制在配置根目录并验证哈希。

C8 可先保存执行与验证记录，C1 裁决到达后追加决定事件，保留前后关系。最终接受须有真实有效证据及共同约定的人工审核记录。最终样本外只在参数、候选与规则冻结后由独立入口执行；本次 ScenarioGateway 不提供 holdout 参数。最终测试记录独立分区，search_development 必须过滤，不能把最终测试反馈送回 C2/C3。

## 依赖与阶段责任

阶段一只需要现有 Pydantic 和 pytest 等开发依赖，uv.lock 已覆盖，不添加尚未使用的数值依赖。阶段二拟采用 pandas/NumPy 做面板与算子，SciPy 做统计，PyArrow 做 Parquet，SQLite 使用标准库；实现相关模块时共同锁定版本。

src/execution_layer/contracts.py 定义外层协议，ports.py 定义服务边界，handoff.py 校验 A/B 交接。阶段二再创建 data/、dsl/、factor.py、backtest.py、validation.py、knowledge.py 的实际实现。阶段三连接真实网关和 C1 最终裁决。
