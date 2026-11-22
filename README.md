# MAFS6100Y Research Workbench

一个面向美股因子研究的研究工作台：C1–C5 多角色辩论 → 预登记实验计划 → sandbox 参考评价 → 因子库与前端报告。

## 先看这里

- [Quick Start](QUICKSTART.md)：从零安装、离线跑通、启动网页、跑第一个 live run。
- [使用说明](docs/GUIDE.md)：网页怎么用、Issues 颜色怎么读、因子报告和指标含义。

## 当前状态

研究目标定义为 **train RankIC ≥ 0.05、validation RankIC ≥ 0.03**（2000–2019 / 2020–2022，500 只美股）。当前尚未达到该目标；最新保存的 validation-best 候选是：

```text
supervised low-price x trend/range H20
train RankIC      0.0397
validation RankIC 0.0361
```

它作为 **research checkpoint** 入库，不冒充目标达成。详见 [使用说明](docs/GUIDE.md)。

## 主要能力

- **数据就绪检查**：`research data-check` 离线检查冻结快照中的训练／验证成分覆盖，输出股票、日期、字段级缺口。完整研究在模型生成前运行检查，未通过以 `data_not_ready` 停止；基础覆盖通过后仍需 C6 检查公式输入、预热与实际持仓。
- **统一历史索引**：`research history refresh/list/summary` 汇总 C8 实验、C1–C5 未执行假设与旧因子库。保存表达式、样本／成本口径、指标、失败原因及证据位置，区分探索与正式记录。索引是本机可重建视图，目前尚未接入 C2/C3 的历史检索提示，见使用说明第 15 节。
- **Launch**：经济 idea、研究周期、候选/轮数；也支持全部留空。
- **Debate**：C1 主席、C2 证据、C3 假设/辩护、C4 质疑、C5 实验设计；单 H 迭代，指标反馈驱动下一轮。
- **Issues**：默认折叠；展开后是按 round 对齐的 issue 轨迹，区分 blocking / test_required / covered。
- **Factors**：已保存因子目录；报告可在 metrics 与 debate 之间切换。
- **Sandbox**：开发用 Polars 参考评价器；**不是** B 的 C6/C7 正式结论。
- **Local C8**：`research store` 提供冻结配置、SQLite 登记、产物与裁决归档、研究包导入／导出；双方本地库可按需交换实验，见使用说明第 10 节。
- **Local C6 / C7 / C8**：内容哈希数据快照、核心 DSL、复权价模拟单位账本、日度净值与持仓交易明细、指标验收及研究包交换。C7 使用固定单边 1 bps，只计算描述指标并检查已冻结门槛，不做统计显著性检验，见使用说明第 11–12 节。
- **完整研究**：网页新入口及 `research workflow` 串联 C1–C8；C1 审核执行证据，允许初始研究加最多两次修订，跨周期共享预算并保存全部历史。`research workflow-demo` 无需行情或 API。2026-11-15 的真实学校模型研究在两轮辩论后按上限停止，未生成 C5 计划；独立真实行情工程检查因必要价格缺失而停止，尚无完整样本的有效研究结论，见使用说明第 13–14 节。
- **港科 HKUST**：学校网关独立鉴权、模型清单和结构化连接检查，CLI 与网页均可选择学校模型。已完成真实账号连接、复杂契约调用与执行失败后的真实 C1 审核；固定模型默认采用已实测的 low 推理配置。C8 已验证失败证据的研究包导出、导入和重复导入，见使用说明第 14 节。

## 技术栈

Python 3.11+、Pydantic v2、uv、pytest/ruff；React 19 + TypeScript + Plotly（esbuild 构建）；DeepSeek Responses API（离线 Mock 不需要 key）。

## 数据与安全

- `data/`（约 640 MB 行情数据）和 `runs/` 不入库，需要从组内共享位置获取或生成。
- API key 存在本机 `.local/env`（mode 600，已 gitignore），不会出现在请求、页面、日志或 Git 中。
- 提交前不要放入真实 key、个人路径、行情数据或 run 产物。

## 开发检查

```bash
uv sync --frozen --all-extras
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
cd web && npm ci && npm run build
```

更细的安装和排错见 [Quick Start](QUICKSTART.md)。
