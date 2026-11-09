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

- **Launch**：经济 idea、研究周期、候选/轮数；也支持全部留空。
- **Debate**：C1 主席、C2 证据、C3 假设/辩护、C4 质疑、C5 实验设计；单 H 迭代，指标反馈驱动下一轮。
- **Issues**：默认折叠；展开后是按 round 对齐的 issue 轨迹，区分 blocking / test_required / covered。
- **Factors**：已保存因子目录；报告可在 metrics 与 debate 之间切换。
- **Sandbox**：开发用 Polars 参考评价器；**不是** B 的 C6/C7 正式结论。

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
