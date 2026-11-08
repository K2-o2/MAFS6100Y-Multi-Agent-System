# Research Workbench（前端）

React + TypeScript + Plotly，风格对齐 Factor Lab：米白背景、绿色强调、面板化布局、表格数字。侧栏两个模块：**Launch**（运行设置 + 最近 run + run 详情）和 **Factors**（已保存因子）。

- **Issues**：逐 issue 的轮次轨迹；每条 issue 显示在哪一轮提出、在哪一轮变成 resolved/covered，blocking 与 test_required 分色。
- **Debate**：C1–C5 的时间线，按轮次展示 brief、evidence、proposal/revision、challenge、defense、ruling、plan；右侧 **Debate pulse** 汇总轮次动作、候选状态、blocking/resolved、open blockers 和 plan gate。
- **Plan gate**：计划公式、测试数、评估/save；评估后显示一行 IC/ICIR/Net，完整因子报告在 Factors。
- **Factors**：可折叠因子目录 + 全宽报告，报告页有 **metrics** 和 **debate** 两个 tab；metrics 含年度 Rank IC、每日 IC/20 日均值、HAC t/95% CI、正 IC 占比、10 层收益与超额、收益百分位、IC 分布/ACF、phase、月度 IC/分层稳定性、覆盖率；debate 展示对应 run 的迭代过程。

页面不展示 prompt，也不写操作说明；标签只保留数据本身需要的字段。

## 构建与运行

```bash
npm install
npm run build          # tsc --noEmit && node build.mjs (esbuild)
python -m research_layer serve --port 8765
```

打开 `http://127.0.0.1:8765`。`research serve` 同时提供 `/api/*` 和 `dist/` 静态文件。Launch 需要本地 config 或服务器环境中有 `DEEPSEEK_API_KEY`（`python -m research_layer config set-key`）；key 不会写入请求、因子库、日志或页面。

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
| `GET /api/benchmarks` | 内部种子缺陷基准（不在一级导航） |
| `POST /api/launch` | `{"idea","train_start","validation_start","validation_end","max_candidates","max_rounds"}`，启动后台 run |
| `GET /api/factors` | 因子库 |
| `POST /api/factors` | `{"run_id","plan_id","name?","status?"}`，把计划加入库 |
| `DELETE /api/factors/<id>` | 移除因子 |

服务只读 `runs/` 与 `data/`，不持有模型密钥。
