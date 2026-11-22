# Quick Start

目标：在一个新环境里，10 分钟内跑通 demo、打开网页；有数据和 key 后再跑 live research。

## 0. 先准备

- Python **3.11+**
- [uv](https://docs.astral.sh/uv/)
- Node.js **20+** 和 npm（只有构建网页时需要）
- 组内共享的 `data/` 目录（约 640 MB，**不在 Git 里**）

把 `data/` 放到仓库根目录，结构类似：

```text
data/
├── s10001.csv
├── s10002.csv
├── ...
├── membership.parquet 或组内约定的参考文件
└── ...
```

没有 `data/` 时，demo 和已保存因子报告仍可运行；live research 会提示找不到数据。

## 1. 安装 Python 依赖

在仓库根目录：

```bash
uv sync --frozen --all-extras
```

`--all-extras` 会安装 Polars sandbox 和 OpenAI/DeepSeek 适配器。只跑离线 demo 时也可以先用 `uv sync --frozen`。

验证：

```bash
uv run pytest -q
```

## 2. 离线跑通

```bash
uv run research demo --output runs/quickstart-demo
```

查看：

```text
runs/quickstart-demo/report.md
runs/quickstart-demo/result.json
runs/quickstart-demo/plans/
```

这一步不联网、不需要 key，不会产生 API 费用。输出目录必须是新目录。

## 3. 构建并启动网页

网页产物在 `web/dist/`，默认不入库，首次使用必须构建：

```bash
npm --prefix web ci
npm --prefix web run build
uv run research serve --host 127.0.0.1 --port 8765
```

打开：

http://127.0.0.1:8765/

没有 `web/dist/` 时，`serve` 可能只返回 API 或空页面；先执行上面的 build。

## 4. 配置 DeepSeek key

推荐用本地配置命令，不要把 key 写进文件、命令行参数或 Git：

```bash
uv run research config set-key
```

- 默认写到仓库根目录 `.local/env`，权限 600，已 gitignore。
- 只检查是否设置：`uv run research config show`
- 清除：`uv run research config clear`

也可以临时用环境变量；不要把它写进 `.env`、脚本或提交记录。

## 5. 检查数据并跑第一个 live run

```bash
uv run research inspect-data --data-root data --as-of 2021-12-01
```

跑一个单候选、5 轮的研究：

```bash
uv run research run \
  --request examples/us_reversal_simple_request.json \
  --data-root data \
  --provider deepseek \
  --limits examples/live_5round_limits.json \
  --output runs/quickstart-live
```

输出：

```text
runs/quickstart-live/report.md
runs/quickstart-live/result.json
runs/quickstart-live/plans/
runs/quickstart-live/events.jsonl
```

网页的 Launch 页也会显示最近的 run；run 详情里可以看辩论、Issues 轨迹和 plan gate。

## 6. 因子库

```bash
uv run research factor list
```

打开网页左侧 **Factors**，选择因子后可切换 **metrics / debate**。

保存一个自己筛过的表达式（默认门槛 train ≥ 0.03、validation ≥ 0.02）：

```bash
uv run research factor screen \
  --expression "rank(-close) + 0.5 * rank(-mean(close,20)/mean(close,60))" \
  --name "my low-price candidate" \
  --holding 20 \
  --max-assets 500
```

0.05/0.03 的目标更高；如果要保存未达标的 checkpoint 用于报告检查，可显式降低 screen 门槛，但请在名字/notes 中标注，不要冒充目标达成。

## 7. 本地研究库与研究包

第一阶段 C8 功能不需要行情或 API key。双方各自运行本地库，用研究包交换实验；GitHub 同步代码，不合并运行中的 SQLite 文件。

在仓库根目录的 PowerShell 中可跑一个纯合成记录的交换示例：

```powershell
# 输出当前已确认的冻结执行口径；首次运行时输出文件应不存在。
uv run research store init
uv run research store protocol --output .local/protocol.json

# 登记示例计划。代码版本及 clean/dirty 是显式声明，不会自动检测。
$commit = git rev-parse HEAD
uv run research store register --plan examples/experiment_plan.json --protocol .local/protocol.json --code-commit $commit --code-state dirty

# 从上一步 JSON 复制 registration_id 到下方；默认数据库位于 .local/research-store/。
$registration = "reg-替换为实际ID"
uv run research store outcome --registration $registration --file examples/execution/failed.json --idempotency-key demo-failure-1
uv run research store export --registration $registration --output artifacts/exchange/demo.zip

# 用另一个本地目录模拟组员的研究库；实际协作时由组员在自己电脑执行。
uv run research store import --store .local/teammate-store --file artifacts/exchange/demo.zip
uv run research store show --store .local/teammate-store --registration $registration
```

示例只是登记合成的 `DSL_INVALID` 失败记录，不运行回测，也不产生正式研究证据。

详细的产物、裁决、去重与版本规则见 [使用说明第 10 节](docs/GUIDE.md#10-本地研究库与研究包)。

## 8. 离线运行 C6 并归档到 C8

在仓库根目录的 PowerShell 中：

```powershell
$commit = git rev-parse HEAD
uv run research c6-demo --output artifacts/c6-demo --code-commit $commit --code-state dirty
```

输出目录必须不存在。该命令生成明确标为 synthetic 的小型数据，按 v2 协议分别执行 train / validation，每个样本运行 0、10、30 bps 三个单边成本场景，并将结果、持仓、交易、净值和源数据清单归档到 `artifacts/c6-demo/store/`。`artifacts/c6-demo/research.zip` 可导入另一份本地库：

```powershell
uv run research store import --store .local/teammate-store --file artifacts/c6-demo/research.zip
uv run research store list --store .local/teammate-store
```

这是真正运行数值账本的合成数据演示，但 `is_mock=true`，C7 保持 `inconclusive`，不会接受研究候选。真实数据的快照、证据包和独立执行方法见使用说明第 11 节。

## 9. 固定 1 bps 的 C7 指标验收

```powershell
$commit = git rev-parse HEAD
uv run research c7-demo --output artifacts/c7-demo --code-commit $commit --code-state dirty
uv run research store import --store .local/teammate-store --file artifacts/c7-demo/research.zip
```

输出目录必须不存在。该命令按新的 v3 协议运行 train / validation、追加 C7 指标验收并导出研究包。费用为每笔实际单边成交金额的 0.01%；计算 RankIC、ICIR、净收益、Sharpe、最大回撤、换手、费用及覆盖情况，不计算 p 值、t 值或置信区间。

既定门槛为 train RankIC ≥ 0.05、validation RankIC ≥ 0.03、validation 扣费后累计净收益 > 0。演示使用合成数据，因此最终证据为 `insufficient`，不是研究候选通过。真实数据的 v3 登记与独立验收命令见 [使用说明第 12 节](docs/GUIDE.md#12-c7-指标验收固定单边-1-bps)。

## 10. 网页与 C1 自动修订闭环

启动网页后，点击左侧 **Research Workflow**，选择 **合成演示 · 无需 API**，点击 **运行完整演示**。页面自动显示进度、训练／验证指标、净资产曲线、C7 明细、C1 裁决和各轮研究包。合成演示预期以“证据不足”停止，不会接受研究候选。

```powershell
npm --prefix web ci
npm --prefix web run build
uv run research serve
```

CLI 也能运行同一后端流程，输出目录应不存在：

```powershell
$commit = git rev-parse HEAD
uv run research workflow-demo --output artifacts/workflow-demo --code-commit $commit --code-state dirty
```

结果位于 `artifacts/workflow-demo/run/workflow.json`，完整历史在 `cycles/` 和本地 `store/`，每个计划的研究包在 `packages/`。默认最多三个研究周期；网页上的普通 Launch / Sandbox 仍是原来的开发流程。真实行情与模型入口、预算和恢复边界见 [使用说明第 13 节](docs/GUIDE.md#13-完整研究工作流与网页)。

## 11. 使用港科 HKUST API

如只想展示因子研究流程，可以先在网页 **Research Workflow** 中点击 **Open factor walkthrough**：查看五日短期反转因子的 C1–C8 输入、输出、质疑与辩护、实际计算指标和研究包。该示例使用预设角色与合成行情，无需配置模型或真实数据。重复打开复用同一任务。

在项目目录的 PowerShell 配置学校密钥，输入时不显示字符：

```powershell
.\.venv\Scripts\python.exe -m research_layer config set-key --provider hkust
.\.venv\Scripts\python.exe -m research_layer hkust models
```

新密钥只在本机输入；学校 Key 与 DeepSeek 官方 Key 分开保存。`models` 读取学校当前可用清单。随后做一次小型生成检查，该步骤会消耗学校额度：

```powershell
.\.venv\Scripts\python.exe -m research_layer hkust check --probe
```

默认学校模型为 `deepseek/deepseek-v4-flash-0731`。若清单中没有它，用 `--model <清单中的名称>` 显式选择，不会自动切到别的模型。看到 `probe.status` 为 `passed`，表示这一模型的鉴权、回答和本地 JSON 契约检查已通过。

该固定模型默认采用实测的 low 推理配置；学校完整研究的单次输出上限为 32,000 Token，仍受总调用和总 Token 预算约束。Probe 通过只验证接口，完整研究还可能因辩论未收敛、数据缺口或指标不达标而停止。2026-11-15 的真实行情检查发现缺失开盘价和成分区间内缺行，当前不能宣称已有完整样本的有效回测结论。具体状态见使用说明第 14 节。

重新启动网页服务，在 **Research Workflow → Market data · HKUST** 中选择模型。页面提供“读取学校模型清单”和“测试一次结构化调用”；没有配置学校 Key 时相关按钮禁用。完整研究还需准备第 8 节／使用说明第 11 节要求的行情，并通过 `serve --data-root <实际目录>` 指定。完整步骤见 [使用说明第 14 节](docs/GUIDE.md#14-港科-hkust-学校接口)。

## 数据就绪与历史查询

在项目根目录运行。以下步骤不调用生成模型，不消耗学校模型额度：

```powershell
.\.venv\Scripts\python.exe -m research_layer data-check --data-root D:\IP-26Fall\data --request examples/research_request.json --output artifacts/data-check-01
.\.venv\Scripts\python.exe -m research_layer history refresh --root artifacts/hkust-live-verified --root runs --library factor_library.json
.\.venv\Scripts\python.exe -m research_layer history summary
.\.venv\Scripts\python.exe -m research_layer history list --status execution_failed
```

`--output` 须使用新目录。检查通过退出码为 0，数据缺口／无效输入为 1；报告在 `coverage/report.json`，明细在 `coverage/gaps.csv`。默认检查开盘和收盘覆盖，可追加 `--required-field volume` 等公式输入。当前真实数据会报告 `blocked`，不要用填充或临时删股票绕过检查。

历史刷新按实际目录指定 `--root`，可重复提供。默认索引为 `.local/history/index.sqlite3`；已有完整研究通过 CLI／网页结束或失败后会尝试更新索引，并在运行目录保存 `history-index.json`。旧运行、独立 C6/C7 执行及新导入研究包需手动刷新其存储目录。索引记录数不等于独立因子数；旧 Sandbox 候选不是正式成功因子。详见 [使用说明第 15 节](docs/GUIDE.md#15-数据就绪检查与统一历史索引)。

## 常见问题

**`research: command not found`**

使用 `uv run research ...`，不要直接依赖全局安装。

**网页 404 / 白屏**

先 `npm --prefix web run build`，再重启 `serve`。确认 `web/dist/index.html` 存在。

**没有数据**

Demo 不需要数据；live run 需要 `--data-root data`，且目录里有行情 CSV 和参考文件。向组内要数据，不要提交到 Git。

**端口被占用**

换端口：

```bash
uv run research serve --port 8766
```

**不想产生 API 费用**

只用 `research demo` 和 Mock；不要跑 `--provider deepseek`。

**Windows**

PowerShell 里同样使用 `uv run ...` 和 `npm --prefix web ...`。如果 uv 装在虚拟环境里，可用 `.\.venv\Scripts\uv.exe` 代替 `uv`。

## 安全规则

- 不提交 `.local/`、`.env`、`data/`、`runs/`、`node_modules/`。
- 不把 key 粘贴到聊天、文档、截图或命令行历史。
- 提交前跑一次：

```bash
git status --short
git grep -nE 'sk-[A-Za-z0-9]{16,}|API_KEY *= *[^ ]+' || true
```
