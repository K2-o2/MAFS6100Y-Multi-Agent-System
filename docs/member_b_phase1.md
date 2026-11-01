# 成员 B 阶段一交付与验收

日期：2026-11-01。基于本仓库 b93eaa8，工作分支 `feature/quant-phase1-contracts`。本次仅以当前 clone 为基础。B 的本地工程、增量接口提案、示例和文档已完成；阶段一的双方共同确认尚待 A 评审。没有将待评审约定标成已冻结协议。

## 三项任务的交付

| 阶段一任务 | 本次完成 | 仍待共同确认 |
| --- | --- | --- |
| 仓库、目录和基础环境 | 创建 B 本地功能分支；项目 .venv、Python 3.12.14；按现有 uv.lock 安装全部 extras；新增 execution_layer 并纳入 wheel；补充本地产物忽略规则 | 远端 main/PR/成员权限及合并流程 |
| Agent 输入输出与流程 | C6–C8 服务 Protocol；多成本结果、四类证据裁决、早期失败、C1 最终决定；JSON 示例、Schema、交接检查和测试 | A 是否采用提案，最终公共版本与消费者接入方式 |
| 两份架构与接口文档 | 已补充 architecture.md、interface_contract.md；新增执行口径文档 | 数据审核、正式区间与统计门槛，以及首版范围 |

## 已验证结果

- 修改前：59 项原测试通过；离线 Demo 产生 2 份计划、8 次 Mock 调用，状态 plans_ready。
- 修改后：70 项测试全部通过，包括原 59 项和新增 11 项。
- Ruff lint 与全仓库 format --check 通过。
- uv sync --frozen --all-extras 成功；没有增加未使用的数值依赖，uv.lock 无需改动。
- uv build 成功生成 wheel 与 sdist；execution_layer 纳入打包配置。
- 合成示例及新增 Schema 可重建，漂移检查通过。示例包含全部 0/5/10/20 bps 情景；指标全为 null，结论 insufficient；失败示例在尚无 factor/result ID 时返回 DSL_INVALID。
- 测试覆盖缺成本、缺指标、改计划内容、重复费用、Mock 冒充实证、非法重试、C1 接受 Mock/失败结果等拒绝路径。

运行产物位于忽略目录 `runs/member-b-phase1-baseline/`。未调用付费模型或真实回测；接口测试不能证明量化算法正确。安装 uv 曾遇到沙箱网络限制，后续通过授权的依赖安装成功完成。

## 本机复现

仓库根目录下：

```powershell
.\.venv\Scripts\uv.exe sync --frozen --all-extras
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe tools/build_execution_examples.py
.\.venv\Scripts\python.exe -m research_layer demo --output runs/member-b-next-demo
.\.venv\Scripts\uv.exe build
```

每次 Demo 使用新输出目录。其他电脑先安装 Python 3.11+ 与 uv，再直接使用 uv sync/uv run；本地虚拟环境不提交。

## 提交给 A 的评审清单

- [ ] 接受在现有 v0.1.0 上添加 B 外层提案，不破坏 C1–C5；正式采用后统一版本。
- [ ] 确认首版一个计划一个冻结公式，按切分返回全部成本情景。
- [ ] 确认 C7 四类证据状态和 C1 最终决定、C8 追加归档关系。
- [ ] 确认 daily-open-v1-draft 的成交、持有期、组合、费用、指标定义及 H=调仓间隔的首版限制。
- [ ] 冻结正式时间切分和可机器执行的检查/统计阈值；现有文本测试不能自动转化为数值标准。
- [ ] 核实复权、单位、历史成员日期和缺价/退市口径，明确真实执行前的数据审核负责人。
- [ ] 确认样本外隔离及审核记录规则。
- [ ] 在 GitHub PR 中记录 A/B 评审结论和最终版本。

本次已准备本地可评审改动，未创建远端 PR、推送、合并或代替 A 确认。此前连接器对仓库返回 404，远端设置未获核实。本地分支与代码可以由用户通过现有 Git 凭据提交评审。

## 阶段二开发顺序

1. 数据目录、不可变快照、PIT 股票池、质量掩码和时点过滤。
2. 受限 DSL/AST 解析、字段/窗口校验及确定性数值算子。
3. C6 公式生成与冻结；回测流水、完整成本情景和指标计算。
4. C7 实验有效性、稳健性、统计不确定性和风险成本检查。
5. C8 追加存储、幂等、失败保留、开发检索及隔离审核区。
6. 阶段三再连接 ScenarioGateway、C1 最终裁决及完整归档。

本阶段的 Protocol 是实现边界声明，不是已实现的数据服务、回测引擎或存储。
