# 使用说明

本页面向组内使用者：怎么看网页、怎么读因子报告、怎么理解 debate 和 Issues。

## 1. 网页结构

左侧只有两个入口：

- **Launch**：发起研究、查看最近 run。
- **Factors**：已保存因子的报告与 debate 记录。

### Launch

字段全部可留空，留空时使用默认研究请求：

- **Economic idea**：研究问题或经济直觉。
- **Train / validation**：默认 2000-01-01–2019-12-01 / 2020-01-01–2022-12-01。
- **Candidates**：默认 1（C3 只提出一个 H）。
- **Rounds**：默认 4；需要更充分探索时可到 5。

启动后 run 会出现在下方列表。点击进入 run 详情。

### Run 详情

- **上方指标**：plans、calls、tokens、cost。
- **Issues**：默认折叠；点开后是逐 issue 的轨迹。
- **Debate**：C1–C5 的按轮对话。
- **Debate pulse**（右栏）：轮次动作、候选状态、issue 计数、open blockers、plan gate。
- **Plan gate**：公式、测试数、evaluate/save；评估后显示一行 IC/ICIR/Net。

## 2. Issues 颜色

每条 issue 一行，按 R1/R2/... 对齐：

| 颜色/状态 | 含义 |
|---|---|
| `open` | C4 刚提出，尚未裁定 |
| `answered` | C3 已辩护，等待 C1 |
| `sustained blocking` | C1 维持批评，阻塞推进 |
| `sustained test_required` | 批评成立，但转成 C5 测试要求，不阻塞 |
| `overruled` | C1 驳回 |
| `resolved` | 修订后已解决 |
| `covered` | 已被 C5 计划测试覆盖 |

`resolved` 之后的轮次不再显示状态；`covered` 说明 issue 仍然成立，但已经变成计划里的测试义务。

## 3. Debate 怎么走

```text
C1 brief → C2 evidence → C3 提出 1 个 H
→ C4 质疑 → C3 辩护 → C1 裁定
   ├─ revise：C3 修订，下一轮
   ├─ advance：C5 生成实验计划
   └─ reject：停止
```

关键规则：

- 一个 H 可以跨轮修订，但 ID 不变。
- 每轮 C3/C4 都会收到 sandbox 的 train/validation RankIC（metric feedback）。
- 反馈里还带 `frontier`、`incumbent`、`search_probes`，帮助 C3 换方向而不是重复同一公式。
- 目标未达到时，C4 会提 `PERF-GAP`；C1 不应在目标未达到时直接 advance。
- 共享的数据包限制是 C5/C7 的测试项，不应成为每轮终止所有候选的理由。

停止原因：

- `converged`：没有候选需要修订。
- `stable`：没有新增 issue。
- `round_limit`：达到轮数上限。
- `no_viable_hypothesis`：所有候选被拒绝或不可检验。

## 4. 因子报告

Factors 页左侧是因子目录，右侧是全宽报告。

报告顶部：

- 表达式、方向、H、来源。
- **train / validation / decay** 窗口。
- Rank IC、ICIR、HAC t / 95% CI、positive IC、net spread、monotonicity、coverage。

图表：

- 年度 Rank IC（按 train/validation/decay 着色）
- 日度 IC / 20 日均值
- 10 层 forward returns
- layer excess vs universe
- return percentile
- IC distribution
- IC autocorrelation
- non-overlap phase
- 月度 IC / 分层稳定性 / coverage

`metrics` 和 `debate` 两个 tab：前者是 sandbox 报告，后者是对应 run 的辩论过程（screen 产生的因子没有 debate）。

## 5. 指标口径

- **Rank IC**：信号与未来收益的横截面 Spearman 相关，日频计算后取均值。
- **train**：2000–2019；**validation**：2020–2022；**decay**：2023–2024。
- **H**：5 / 10 / 20 个交易日。
- **cost**：30 bps（sandbox 单次简化成本，不是正式 C7）。
- **net spread**：10 层多空净价差；报告里同时给出 IC 和 spread，不要只看一个。
- **decay 不参与选因子**，但必须展示，避免只挑 validation 好看的结果。

sandbox 是开发参考，不是 B 的 C6/C7 正式结论；正式结果以执行层为准。

## 6. 当前因子库

当前仓库里的研究 checkpoint（不冒充 0.05/0.03 目标）：

| 因子 | train | validation | 状态 |
|---|---:|---:|---|
| low-price reversal composite | 0.0381 | 0.0258 | candidate |
| supervised low-price + trend H20 | 0.0372 | 0.0301 | candidate |
| supervised low-price × trend/range H20 | **0.0397** | **0.0361** | candidate |

打开 validation-best 报告：

http://127.0.0.1:8765/?view=factors&factor=f-d1a3bfd8e40a

注意：`0.05/0.03` 目标尚未达成；这些是研究记录，不是可交易结论。

## 7. 常用命令

```bash
# 离线
uv run research demo --output runs/demo

# 网页
npm --prefix web run build
uv run research serve --port 8765

# 因子
uv run research factor list
uv run research factor screen --expression "..." --name "..." --holding 20

# key
uv run research config set-key
uv run research config show
```

## 8. 排错

- **白屏**：构建 `web/dist`；确认 Node 版本 ≥ 20。
- **live run 报数据错误**：确认 `data/` 在仓库根目录并且有 `--data-root data`。
- **没有计划**：看 `report.md` 的 stop_reason 和 ledger；可能是 `no_viable_hypothesis` 或 `round_limit`。
- **费用**：只用 `demo` 和 Mock；live DeepSeek 会产生 token 费用。
- **key 泄露**：立即轮换 key，更新 `.local/env`，不要提交历史文件。

## 9. 边界

- 不把 prompt、原始行情、API key 写进页面或日志。
- 不把 `runs/`、`data/`、`.local/`、`node_modules/` 提交到 Git。
- 报告里的 `sandbox` 指标是研究诊断，不是 C7 的正式验证。
