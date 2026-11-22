# 因子研究领域词汇表

**开发候选（Development Candidate）**：在开发期满足其冻结准入协议及独立性要求、经批次筛选保留的因子；其身份不因最终测试结果被删除。

**测试期合格标记（Final-test Qualification Mark）**：对冻结候选在测试期是否满足该研究登记的准入条件的记录；计算不完整单独标记，合格的含义取决于协议版本。

**相对基准准入（Benchmark-relative Admission）**：依据候选平均 RankIC 在冻结可比基准集合中的百分位评价预测表现，并结合独立性等登记要求决定资格；不隐含绝对 RankIC 下限或盈利要求。

**基准百分位（Benchmark Percentile）**：同一评价协议及样本窗口下，候选平均 RankIC 相对于冻结可比基线集合的位置，并列按半数计入。

**基准严格胜出数（Strict Benchmark Wins）**：同一数据与评价窗口下，平均 RankIC 严格低于候选的可比基准因子数量；并列数量分别记录，与按半数计入并列的基准百分位区分。

**历史复核（Historical Review）**：在已经查看过的历史测试窗口上评价冻结候选的研究记录，不等同于全新未见窗口上的独立验证。

**行为相似度（Behavioral Similarity）**：两个因子在每日共同股票上的排序相关性绝对值，在指定训练窗口内的平均值。

**批次记忆快照（Batch Memory Snapshot）**：一批研究开始时冻结的可检索开发历史；包含此前批次的结果，不含当前批次的新结果或最终测试结果。

**关键改动对照（Key-change Ablation）**：预先登记一个移除关键修改的表达式，在相同评价协议下与完整因子比较。

本项目研究历史美股股票池中的横截面因子，区分研究假设、执行证据和最终研究裁决。

## Language

**横截面多空组合（Cross-sectional Long-short Portfolio）**：
在同一信号日，按因子方向调整后的信号对股票池内的有效股票排序，买入最高一组、做空最低一组，组内等权的组合。
_Avoid_: 纯多头组合、分层收益差（后者是统计量，不等同于记账后的组合收益）

**因子方向（Factor Direction）**：
关于原始因子值与预期收益关系的声明；正向表示较大值对应较高预期收益，负向表示较小值对应较高预期收益。

**组内等权（Within-leg Equal Weighting）**：
在组合构建或调仓时，同一多头组或空头组内的股票具有相同目标资金权重；该定义不规定多空两侧的总资金敞口。

**目标资金敞口（Target Capital Exposure）**：
组合构建或调仓时，多头或空头目标持仓市值相对于组合净资产的比例；该比例描述组合整体，而非每批持仓单独的资金配置。
_Avoid_: 选股比例

**选股比例（Selection Fraction）**：
参与排名的有效股票中，分别纳入多头组或空头组的股票数量比例，与资金敞口分别定义。

**总敞口（Gross Exposure）**：
多头持仓市值与空头持仓市值绝对值之和相对于组合净资产的比例。

**净敞口（Net Exposure）**：
多头持仓市值减去空头持仓市值绝对值后相对于组合净资产的比例；零净敞口不等于零市场风险。

**信号日（Signal Date）**：
用于确定因子排名的交易日，信号在该日收盘后、相关输入已可获得时形成。

**成交日（Execution Date）**：
从信号日起按计划指定的交易日延迟确定的交易日，首版按该日开盘价模拟成交。

**信号延迟（Signal Lag）**：
从信号日至成交日的交易日数量，至少为一个交易日。

**因子持有期（Factor Holding Horizon）**：
用于评价信号的未来收益标签跨度，以交易日计量；不等于某只股票连续实际持有的时长。
_Avoid_: 实际连续持仓时长

**实际连续持仓时长（Continuous Position Duration）**：
某只股票从建立一个方向的非零持仓至该方向持仓清零或反向之间的实际时间。

**调仓间隔（Rebalance Interval）**：
相邻计划调仓日之间的交易日数量，与持有期是分别声明的研究参数。

**单边交易成本（One-way Transaction Cost）**：
每次买入、卖出、卖空或回补按实际成交金额收取的成本；费率以基点表示，1 个基点等于 0.01%，借券持有费用另计。
_Avoid_: 往返成本、分层收益固定扣减

**借券费（Stock Borrow Fee）**：
为维持空头股票借入而发生的持有费用，与每次成交收取的单边交易成本分别计算；假设费率为零不代表真实股票可免费借入。

**权重漂移（Weight Drift）**：
持仓数量不变时，资产价格和组合净资产的变化使实际资金权重偏离调仓时目标权重的现象。

**组合净值收益（Portfolio NAV Return）**：
以组合净资产变化衡量、反映持仓盈亏和已计入费用的收益，与单只股票未来收益标签及分层收益差分别定义。

**未来收益标签（Forward Return Label）**：
从信号对应的计划入场时点至计划退出时点计算的单只股票收益，用于衡量因子值与随后收益的横截面关系。

**执行成功（Execution Success）**：
登记的计算流程完整完成的状态，本身不表示经济假设得到支持或研究目标达成。

**接受候选（Candidate Acceptance）**：
在登记的模型与假设下，满足研究目标、必需验证与审核要求后，由研究主席作出的候选资格裁决；不等同于实际可交易性认证。

**研究包（Research Package）**：
可交换的一组实验记录及其关联产物，携带冻结计划、执行配置、结果、版本身份和完整性清单，用于在研究库之间导入同一实验历史。
_Avoid_: 数据库文件、代码仓库、完整行情数据集

**复权价模拟单位（Adjusted-price Simulation Unit）**：
在研究账本中以登记的复权价格计量持仓的数量单位，其盈亏对应相同价格口径的变化，不代表真实成交股票股数。
_Avoid_: 真实股数、公司行为已审计持仓

**有效股票集合（Eligible Universe）**：
在信号日满足已登记股票池与因子可计算条件的股票集合；其成员资格由该时点可用信息确定，不以未来收益或价格是否完整筛选。

**差额调仓（Net-delta Rebalancing）**：
按同一成交时点的新目标持仓与当前持仓之差确定实际交易量的调仓方式；持续入选的头寸可续持，仅差额产生交易成本。

**受限卖空所得（Restricted Short Proceeds）**：
未平空头对应的卖空成交收入，属于账本现金但不属于可自由再投入的资金。

**保证金预留（Collateral Reserve）**：
为满足登记的持仓资金约束而锁定的自有现金；预留或释放本身不构成费用，也不改变净资产。

**可用现金（Available Cash）**：
扣除受限卖空所得与保证金预留后，账本现金中可以用于交易及支付费用的部分。

**预登记交易成本场景（Preregistered Transaction-cost Scenario）**：
在实验执行前固定并保存的一种模拟成交费率假设，用于计算该假设下的交易费用与净收益；同一实验可以预设多个场景分别评价。
_Avoid_: 登记费用、实际券商报价

**指标验收（Metric-based Assessment）**：
在登记的模型假设下，计算描述指标并对照预设门槛作出的研究证据判断；不包含统计显著性或实际可交易性认证。

**研究周期（Research Cycle）**：
从冻结实验计划、执行回测和指标验收，到研究主席审核执行证据的一轮研究尝试；执行反馈可触发新的研究周期。
_Avoid_: 辩论轮数、单次模型调用

**辩论轮（Debate Round）**：
围绕当前假设进行质疑、辩护和问题裁决的一轮讨论；一个研究周期可以包含多轮辩论。


## Latest completed relative-v2 study (2026-11-19)

Study `study-20261118-v2-001-retry06`: 15 initial candidates, 33 versions, 16 measured main/control pairs, 7 development-selected factors. Two meet the historical-review relative-quality mark on 2023-01-01 through 2026-09-30; five do not. The window was previously opened, so it is not an independent new holdout. One qualified candidate has negative net return, consistent with the removed profitability gate. All frozen identities and losses are retained. See `docs/ALPHA101_RELATIVE_V2_RESULTS_20261119.md`.

Evidence replay restores previously computed ledgers only after source/data/policy/signal and member-hash checks; exact model-request replay remains mandatory. It adds no new statistical trials. Source/protocol changes require a new registration.
