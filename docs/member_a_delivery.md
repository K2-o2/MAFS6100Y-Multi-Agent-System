# 成员 A 阶段交付

本次在空仓库中完成阶段 1 的工程基础与公共接口初稿，以及阶段 2 的 Research Layer。公共接口尚需成员 B 确认。阶段 3 的真实量化执行与阶段 4 的人工实证验收不在本次完成范围内。

## 阶段 1

- [x] 仓库克隆到 `~/Desktop/MAFS6100Y-Multi-Agent-System`，远端采用本机可用 SSH 认证。
- [x] 约 640 MB 数据从 Desktop/data 移入项目 data；Git 忽略数据、密钥、虚拟环境和运行产物。
- [x] Python 包、uv 环境、锁定依赖、CLI、静态检查与离线 CI。
- [x] C1–C5 输入输出、Pydantic/JSON、完整示例与 Schema。
- [x] architecture.md 和 interface_contract.md。
- [ ] 成员 B 确认公共契约和金融计算口径。

## 阶段 2 成员 A

- [x] C1 简报、逐项裁决与确定性报告。
- [x] C2 证据引用和局限保留。
- [x] C3 初始假设、稳定 ID 与受控 revision。
- [x] C4 独立上下文质疑及 blocking 门槛。
- [x] C5 实验设计、固定切分、成本、滞后、测试和拒绝条件。
- [x] Orchestrator、有限讨论轮次、候选数、并发和预算。
- [x] 可替换模型协议、确定性 Mock、OpenAI Responses 适配器。
- [x] 运行追溯、失败记录、调用级输入/输出与报告。
- [x] 成员 B 的结果契约、Mock fixture 和默认锁定 holdout 的接收校验。
- [x] 研究模块、异常路径与 SDK HTTP 模拟测试。

## 验证与限制

本机 Python 3.12 下 59 项测试全部通过，Ruff 检查、格式检查和 wheel/sdist 构建通过，wheel 已确认包含全部 7 个 Prompt 文件且不含数据。离线测试覆盖通过、修改后通过、全部拒绝和轮次耗尽；还覆盖引用篡改、未知字段、未来证据、切分变更、问题遗漏、预算、取消、重试和错误计费。真实数据目录已通过只读目录清点流程，并用其元数据完成 Mock 研究设计。

本机目录清点的 3 次测量中位耗时约 0.094 秒，tracemalloc 记录的 Python 堆峰值约 1.62 MiB；这些数字只衡量元数据清点，不代表行情计算或模型调用性能。

真实 OpenAI 适配器使用 HTTP MockTransport 校验 SDK 的实际请求与解析，没有调用付费 API。未运行真实行情回测、计算因子表现、验证金融口径或接受任何因子。样本研究日期、概念公式和成本只用于开发与接口演示。

## 交给成员 B

先阅读 interface_contract.md，运行 tests 和 examples 中的对象校验，确认未定口径。B 在自己的执行层实现 EvidencePacket 数据服务、DSL/AST、FactorSpec、回测、ValidationReport 和 KnowledgeRecord，然后提供 ExecutionGateway。A/B 一起连接执行结果、最终裁决和归档，并在规格冻结、人工批准后才解锁 holdout。

研究层代码在 `codex/research-layer` 开发分支维护。公共接口后续经双方确认，再进入集成与合并流程。
