# Research Workbench（前端）

React + TypeScript + Plotly，风格对齐 Factor Lab：米白背景、绿色强调、面板化布局、表格数字。侧栏三个视图：**Runs**、**Benchmarks**、**Factors**。

- **Issues**：每个候选 × 每轮的 issue 状态矩阵（sustained / overruled / resolved）。
- **Debate**：C1–C5 的时间线，按轮次展示 brief、evidence、proposal/revision、challenge、defense、ruling、plan。
- **Factor**：计划公式、Rank IC / ICIR / 净价差 / 覆盖率、年度 IC 与分层收益图、测试列表。没有评估时可直接调用 sandbox；有结果后可 save to library。
- **Benchmarks**：C4 种子缺陷基准的命中率、每个种子的类别/blocking/耗时与展开的 issue。
- **Factors**：可折叠因子目录 + 全宽报告；年度 Rank IC（2000–2024，按 train/validation/OOS/decay 着色）、每日 IC/20 日均值、HAC t/95% CI、正 IC 占比、10 层收益与超额、收益百分位、IC 分布、IC 自相关、非重叠 phase、月度 IC、月度分层稳定性、覆盖率、validation/OOS/decay 窗口表。

页面不展示 prompt，也不写操作说明；标签只保留数据本身需要的字段。

## 构建与运行

```bash
npm install
npm run build          # tsc --noEmit && node build.mjs (esbuild)
python -m research_layer serve --port 8765
```

打开 `http://127.0.0.1:8765`。`research serve` 同时提供 `/api/*` 和 `dist/` 静态文件。

开发模式（HMR，代理 `/api` 到 8765）：

```bash
npm run dev
```

构建用 esbuild（`build.mjs`），不依赖 Rollup native binding；Vite 只用于 dev server。

## API

| 路径 | 内容 |
| --- | --- |
| `GET /api/runs` | run 列表与状态、token、计划数 |
| `GET /api/runs/<id>` | 完整 run：result、plans、executions、sandbox、transcript、matrix、cost |
| `POST /api/runs/<id>/evaluate` | `{"plan_id": "..."}`，运行 sandbox 并把结果写回 run 目录 |
| `GET /api/benchmarks` | 种子缺陷基准列表 |
| `GET /api/factors` | 因子库 |
| `POST /api/factors` | `{"run_id","plan_id","name?","status?"}`，把计划加入库 |
| `DELETE /api/factors/<id>` | 移除因子 |

服务只读 `runs/` 与 `data/`，不持有模型密钥。
