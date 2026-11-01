# MAFS6100Y Multi-Agent System

成员 B 阶段一补充已加入 `src/execution_layer/`：服务协议、多成本情景交接、四类证据裁决和失败对象。阅读 [执行协议提案](docs/execution_protocol.md) 和 [B 验收记录](docs/member_b_phase1.md)。这是待 A/B 评审的增量提案，真实回测和 C6–C8 业务实现仍属阶段二。

Windows 环境验证（已安装 uv 时）：

```powershell
uv sync --frozen --all-extras
uv run pytest -q
uv run research demo --output runs/member-b-demo
uv run python tools/build_execution_examples.py
```

如 uv 安装在项目虚拟环境中，可用 `.\.venv\Scripts\uv.exe` 替代 `uv`。程序不自动加载 `.env`；PowerShell 中真实模型配置使用 `$env:OPENAI_API_KEY` 和 `$env:OPENAI_MODEL`。阶段一验收使用离线 Mock。

假设驱动 → 独立质疑 → 实验裁决。当前实现成员 A 的阶段 1、阶段 2：C1–C5、研究调度、Prompt、Pydantic/JSON 契约、离线 Mock、测试与研究报告。

公共契约为 **v0.1.0 待双方确认草案**。成员 B 的数据服务、DSL/AST、C6–C8、回测和指标计算通过接口接入。当前的 `plans_ready` 代表实验设计通过研究门槛，尚无实证收益结论。

## 快速运行

要求 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。在仓库根目录运行：

```bash
uv sync --frozen
uv run research demo --output runs/first-demo
uv run pytest -q
```

查看 `runs/first-demo/report.md`、`result.json` 和 `plans/*.json`。输出目录必须是新目录，避免覆盖之前的研究记录。默认 Demo 全部使用合成元数据与确定性 Mock，无网络调用、无 API 费用。

其他研究路径：

```bash
uv run research demo --scenario revise_once --output runs/revision-demo
uv run research demo --scenario reject --output runs/rejection-demo
uv run research demo --scenario always_revise --output runs/round-limit-demo
```

## 本地数据

原 `~/Desktop/data/` 已移动至项目 `data/`，约 640 MB，包含 1,195 个个股 CSV 和 5 份参考文件。`/data/` 已被 `.gitignore` 排除，虚拟环境、密钥和运行产物也不入库。

```bash
uv run research inspect-data --data-root data --as-of 2021-12-01
uv run research demo --data-root data --output runs/local-catalog-demo
```

此入口只遍历文件元信息并读取一个个股 CSV 的表头，供研究层理解可用字段；不加载行情矩阵、不计算因子、不把原始价格行传给模型。`metadata-*` 是路径、大小和修改时间的指纹，**不是完整内容校验或经审核的数据版本**。成员 B 接入时需提供经过审核、按内容登记的 `EvidencePacket.snapshot_id`。

个股文件使用 `s<PERMNO>`，不是当前股票代码。SPY 使用不同的 CRSP 原始字段。历史成分区间、行业分类可用时间、复权口径和市值单位均需 B 审核。当前目录跨越研究截止日，执行层必须再次实施日期过滤。

## 自定义研究与模型

```bash
uv run research run \
  --request examples/research_request.json \
  --evidence examples/evidence_packet.json \
  --limits examples/run_limits.json \
  --provider mock --output runs/custom-mock
```

`--evidence` 与 `--data-root` 二选一。使用真实 OpenAI 模型时：

```bash
uv sync --frozen --extra openai
export OPENAI_API_KEY='your-key'
export OPENAI_MODEL='your-structured-output-capable-model'
uv run research run \
  --request examples/research_request.json \
  --data-root data --provider openai --output runs/live-research
```

`.env.example` 是配置模板，程序只读取进程环境变量，不自动加载 `.env`。模型由调用者明确指定。可选的 `OPENAI_BASE_URL` 需要支持 Responses API 和 Structured Outputs，不能假设只支持 Chat Completions 的服务可以直接使用。其他厂商可实现 `ModelProvider` 协议，无须改调度逻辑。

适配器使用官方 [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) 的 `responses.parse`，每次只发送当前角色需要的上下文；SDK 隐式重试已关闭。真实 API 尚未做付费端到端验证。

## 代码与文档

| 路径 | 内容 |
| --- | --- |
| `architecture.md` | 模块边界、研究流程、效率与失败处理 |
| `interface_contract.md` | A/B 契约、约束、版本与接入步骤 |
| `docs/member_a_delivery.md` | 阶段验收、验证记录、待对接事项 |
| `src/research_layer/contracts.py` | Pydantic 契约唯一来源 |
| `src/research_layer/orchestrator.py` | 轮次、独立质疑、推进与修改的状态机 |
| `src/research_layer/prompts/` | C1–C5 角色 Prompt |
| `src/research_layer/runtime.py` | 模型预算、并发、超时、重试与审计 |
| `src/research_layer/execution.py` | 成员 B 的 ExecutionGateway 与结果校验 |
| `examples/`、`schemas/` | 可验证的 JSON 示例及导出的 JSON Schema |

## 开发检查

```bash
uv sync --frozen --all-extras
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run research export-schemas
uv build
```

只修改契约时需同步导出 Schema、示例与文档，并与另一位成员确认。CI 不依赖本地 `data/` 或 API key。
