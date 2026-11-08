# Sandbox 参考执行器（开发用，非交付件）

这个目录**不是**成员 B 的执行层，不进 wheel、不进 A/B 契约、不产生正式实证结论。它存在的唯一目的：

1. 让研究层的辩论能用真实美股数据算出一个 Rank IC，而不是只谈机制；
2. 在 B 的 C6/C7 完成前，能独立演示“假设 → 辩论 → 计划 → 单因子评价”的闭环；
3. 用纯标准库实现，方便对照 B 的正式定义，不引入 A 不需要的数值依赖。

正式实现、口径冻结、成本/组合/统计检验一律以 B 的 `ExecutionGateway` 和 `daily-open-v1-draft` 为准。

## 用法

```bash
# 评价一份研究计划（自动使用计划里的 validation 区间）
python -m sandbox.run --data-root data \
  --plan runs/debate-pass/plans/plan-h-1-r1.json \
  --max-assets 30 --output runs/sandbox-plan

# 直接评价一个概念公式
python -m sandbox.run --data-root data \
  --expression "-return(close, 5)" \
  --start 2018-01-01 --end 2021-12-01 \
  --lag 1 --holding 5 --cost-bps 10 \
  --max-assets 50 --output runs/sandbox-formula
```

输出 `sandbox_report.json` 与 `report.md`。`runs/` 已被 Git 忽略。

## DSL

首版与 B 的提案一致：

```
常量、字段 (open/high/low/close/volume/market_cap)、+ - * /、一元负号
return(field, n)   p[t]/p[t-n] - 1
delay(field, n)    p[t-n]
mean(field, n)     最近 n 期均值
std(field, n)      最近 n 期总体标准差 (ddof=0)
rank(expr)         当日截面百分位，(平均名次)/(N-1)，单只股票为 0.5
neutralize(expr, market_cap)   对 rank(expr) 做当日 rank(market_cap) 回归残差
neutralize(expr, industry)     按 PIT gind 分组，对 rank(expr) 组内去均值
neutralize(expr, sector)       按 PIT gsector 分组，对 rank(expr) 组内去均值
```

窗口 1–252 个交易日；节点 ≤64、深度 ≤12；禁止属性访问、下标、导入、条件表达式和任意函数。`return` 是 Python 关键字，解析前会规范化为内部名。`neutralize` 可以嵌套（先市值、再行业）。行业/行业代码来自 `security_master_with_provisional_classifications.csv` 的 `indfrom`/`indthru`/`gind`/`gsector`，按信号日取当时有效的分类；分类本身仍是 provisional。B 的首版 DSL 尚未包含 `neutralize`，这是 A 侧提交的扩展提案。

## 指标口径

| 指标 | 实现 |
| --- | --- |
| 前向收益 | `open[t+lag+H] / open[t+lag] - 1`；仅当 `t+lag+H` 不晚于 evaluation end 时计入 |
| Rank IC | 每个信号日，因子（按 direction 取一次符号）与 H 日前向收益在 PIT 成员交集上的 Spearman 相关；再取时间均值。因子用 `Adj_Close`，标签用 `Adj_Open` |
| ICIR | 日度 IC 均值 / 样本标准差（ddof=1），不年化 |
| 分层 | 当日因子排序后分 5 组，组内等权，取 H 日收益均值 |
| 分位价差 | 最高组减最低组；净价差再扣一次往返成本 `2 × bps`（简化） |
| 单调性 | 分层序号与组均值的 Spearman |
| 覆盖 | 每个信号日有效配对数 / PIT 成员数 |

## 边界与已知偏差

- 默认只评价 **validation** 区间；`--plan` 会拒绝超过 validation 的结束日，holdout 不可访问。decay 需要显式的窗口参数/计划扩展，当前未自动评价。
- `--max-assets` 取按 PERMNO 排序的前 N 只，**不是随机样本**，会偏向老股票/大盘股；默认 150。
- 分层是重叠持有的非重叠抽样，不做逐日持仓漂移、借券费、整手和停牌撮合；成本只做一次往返近似。
- 缺失值不填补；历史窗口不足或除零返回空值。
- 不校验复权、市值单位、退市和成分区间端点，这些仍需 B 审计。
- 报告中的数字只用于研究讨论，不构成因子有效性结论。

## ExecutionGateway 适配器

`sandbox/gateway.py` 把同一套评价包装成 `ExecutionBundle`，走 B 的 `ExecutionGateway` 接缝：

```bash
python -m research_layer execute --plan runs/live-flash-09/plans/<plan>.json \
  --data-root data --output runs/exec-01
# 或在研究运行时直接执行所有计划
python -m research_layer run ... --execute sandbox
```

产物 `result.is_mock=True`、`validation.decision=inconclusive`、`knowledge.disposition=inconclusive`，通过 `validate_execution`；因此它可以驱动 UI 和阶段 3 的接口演练，但**不能被 accepted**，正式数字仍必须由 B 的 C6/C7 产生。
