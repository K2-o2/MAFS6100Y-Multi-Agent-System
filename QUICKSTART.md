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
