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

## 10. 本地研究库与研究包

这是成员 B 的登记与交换能力。研究库保存结果；第 11 节的执行器计算 C6 回测，第 12 节的验证器执行 C7 指标验收。现有网页仍读取原来的 run 和因子库；新登记库暂由 CLI 使用，尚未自动触发 C1 裁决或修订。

### 存储与版本

- 默认目录 `.local/research-store/`，可在每个 `research store` 子命令后用 `--store <目录>` 指定。
- `research.sqlite3` 保存登记与不可覆盖的记录；`artifacts/<sha256>` 保存内容寻址的产物文件。建表 SQL 随代码发布，数据库结构版本为 1；不支持的未来版本会明确拒绝打开。
- 登记绑定计划、计划哈希、冻结协议、代码提交号与 clean/dirty 声明。相同内容重复登记得到同一 ID；同一研究内，已经登记的 plan ID 不能换成不同内容，修订必须使用新 plan ID。
- `--code-commit` 和 `--code-state` 由调用者声明，不自动核验 Git 工作区，也不自动打包源代码。标为 dirty 的实验不能仅凭提交号复原全部源码；共享正式复现实验前应提交代码、使用相同提交及锁文件，并确认相同数据快照。第一阶段尚未实现行情内容审计。
- 当前协议只接受已确认的配置，包括多空各 10%、两端各选 10%、组内等权、登记延迟后开盘成交、每日收盘估值、单边实际成交成本、零利息与零借券费、持有期等于调仓间隔。v2 明确账本与保证金规则，v3 冻结 1 bps 和指标验收；配置登记本身不等于已经执行。

### 常用操作

```powershell
uv run research store init
uv run research store protocol --output .local/protocol.json
$commit = git rev-parse HEAD
uv run research store register --plan examples/experiment_plan.json --protocol .local/protocol.json --code-commit $commit --code-state dirty
uv run research store list

# 从登记结果复制完整 registration_id。
$registration = "reg-替换为实际ID"
uv run research store show --registration $registration
uv run research store artifact --registration $registration --file artifacts/daily.csv --name daily.csv --media-type text/csv
uv run research store outcome --registration $registration --file examples/execution/failed.json --idempotency-key demo-failure-1
uv run research store search --query DSL_INVALID
uv run research store export --registration $registration --output artifacts/exchange/research.zip
uv run research store import --store .local/other-store --file artifacts/exchange/research.zip
uv run research store schemas --output schemas/execution
```

`artifact` 只归档明确指定的一个文件，逻辑名称使用 1–96 字符的便携文件名；不会自动扫描原始行情、环境变量或凭据。包含结构化 `ArtifactRef` 的执行结果应先登记其全部关联产物，引用必须使用返回的内容地址和哈希。

裁决通过 `research store decision --registration <ID> --file <裁决JSON> --outcome-record <rec-ID> --idempotency-key <唯一键>` 追加；outcome 命令返回的 `record:rec-...` 引用中，去掉 `record:` 即为 rec-ID。裁决必须关联同一登记下的结果，接受候选继续受原有证据与审核记录检查约束；不能把 Mock 或失败记录变成可接受证据。审核产物也需先通过 artifact 登记。

幂等键标识一个明确的写入意图，应使用独立名称，例如 `<run-id>:validation:outcome`。同一键用于不同内容会拒绝；同一产物逻辑名称也不可覆盖。更新产物、结果或裁决应使用新的版本身份，并保留旧记录。

### 交换与恢复

研究包是带清单的 ZIP，包含 `registration.json`、可读的 `plan.json` 与 `protocol.json`、记录 JSON、关联产物及哈希。默认不包含原始行情，也不包含整个数据库；重算需要另外准备登记的数据快照。接收者不必覆盖自己的数据库，只需导入研究包。

导入会检查格式版本、文件清单、内容哈希、身份和契约引用；路径穿越、符号链接、重复 ZIP 成员与未知文件会被拒绝。首版单个成员上限 64 MiB，总内容上限 256 MiB，最多 10000 个内容成员；不支持的更大研究包需要后续扩展传输格式。研究包清单不是数字签名，哈希校验能发现内容不一致，不证明发送者身份或研究结果真实性。

整个包的数据库登记在一个事务中提交，冲突或验证失败不会留下部分可见实验。文件先按哈希原子发布，异常时可能留下未被数据库引用的文件，但不会据此生成可见实验；不要自动删除这些文件。重复导入不重复写入；同一实验后来追加的新记录可通过再次导出、导入同步，记录按内容合并，冲突明确拒绝。导出也不会覆盖已有 ZIP。

SQLite 事务确保已提交记录可以在程序重启后重新读取。双方分别保管本地库，定期导出需要保留的实验并备份；研究包可用于在新库恢复对应实验，但不自动恢复未包含的实验、原始行情或源码。GitHub 管理代码、协议和结构脚本，日常运行数据库与大型研究产物不直接提交。

## 11. 本地 C6 数值执行

第二阶段新增 `execution_layer` 内的数据服务、核心 DSL、因子工程、C6 账本及 C8 执行归档。旧 Sandbox 和 `research run --execute sandbox` 继续保留；`research execute-local` 接收已登记的 v2 / v3 计划。原始 C6 结果保留 `validation=inconclusive`、`evidence_decision=insufficient`；v3 的 C7 验收另外追加结果，见第 12 节。网页及 C1–C5 尚未自动调用该入口。

### 数据与协议

数据布局沿用现有 US 适配器：

```text
data/
├── OHLCVolumeMktCap/s<PERMNO>.csv
├── MASTER_UNIVERSE_sp500_membership_extended_asOf20260930_v2.csv
├── SPY_OHLCVolume_upTo20260930.csv
└── security_master_with_provisional_classifications.csv  # 可选
```

价格文件要求 DATE、Adj_Open、Adj_High、Adj_Low、Adj_Close、Adj_Volume、Adj_MktCap；成分表要求 permno/start_date/end_date，端点暂按包含关系解释；日历取 SPY 文件的 DlyCalDt。可选分类表使用 permno/indfrom/indthru 及 gind/gsector。日期与源格式兼容，输入不做静默前向填充。数据读取校验哈希、文件集合、重复和顺序、数值有限性及基本价格条件；复权、分类可得日期和公司行为仍标为未审计。

可选分类按研究截止日检查重叠区间。如果同一股票的重叠区间给出不同标签，该分类字段会从目录的 available_fields 中移除，并在 limitations 披露冲突数。原文件仍保留哈希，不猜测或覆盖标签。只依赖数值字段的计划可以继续执行；依赖不可用行业/板块字段的计划会拒绝。C6 的 field-audit.json 保存本次可用字段、实际使用字段与限制，并随研究包交换。

创建内容哈希快照，再生成可交给既有研究入口 `--evidence` 使用的元数据证据包。as-of 应与研究请求一致，覆盖 validation 并早于 holdout；快照只保存输入清单，不复制行情：

```powershell
uv run research store init
$snapshot = uv run research store snapshot --data-root data --as-of 2022-12-01 --source-kind market | ConvertFrom-Json
uv run research store evidence --data-root data --snapshot $snapshot.snapshot_id --as-of 2022-12-01 --output .local/c6-evidence.json
uv run research store protocol --version 2 --output .local/c6-protocol.json
```

`market` / `synthetic` 是调用者声明，不代表独立认证。synthetic 快照的数值结果始终保持 `is_mock=true`；market 声明下结果为非 mock，但仍受未审计数据的限制，原始 C6 完成不代表 C7 通过。快照按实际文件内容哈希；任何输入变更都要求重新冻结并生成相应新计划，不能以相同大小或相同文件名冒充原数据。

v2 扩展已确认的复权价模拟单位、固定尾部人数、PERMNO 同分排序、差额调仓、扣费前开盘净资产定权重、完整周期与保证金规则。初始净资产默认 100 万计量单位，可用 `store protocol --version 2 --initial-nav <数值>` 显式冻结。v1 的字段与身份哈希保留，旧研究包仍可读取；执行 v1 登记会明确要求重新使用 v2 登记，不暗中升级旧配置。SQLite 结构版本仍为 1。

### 登记与执行

使用新证据包生成的计划应携带相同的 `data-...` snapshot_id，持有期与调仓间隔相等；C5 提示已声明这一能力限制。下面的计划路径仅作示意，应替换为实际产生的新计划，不要改写已登记的旧 plan ID：

```powershell
$commit = git rev-parse HEAD
$reg = uv run research store register --plan runs/new-research/plans/plan.json --protocol .local/c6-protocol.json --code-commit $commit --code-state dirty | ConvertFrom-Json
uv run research execute-local --registration $reg.registration_id --data-root data --split train --run-id my-train-01
uv run research execute-local --registration $reg.registration_id --data-root data --split validation --run-id my-validation-01
uv run research store export --registration $reg.registration_id --output artifacts/exchange/c6-results.zip
```

CLI 执行完成返回 0，已归档的失败返回 1。每个执行尝试应使用独立 run-id；相同登记、run-id 和 split 的完全相同结果可幂等重复写入，改变尝试内容时不能覆盖旧身份。失败保留错误阶段与原因；若已开始记账，还归档部分净值、交易和持仓明细，但不标为完整成功。任何成本场景失败时整体返回 ExecutionFailure，已经生成的诊断文件保留，不用缺失成本场景的结果冒充完整执行。

登记时若本地已有对应源数据清单，会一并按内容地址归档。研究包可携带清单，在接收端恢复清单缓存；重新计算仍需接收端准备逐文件内容匹配的行情。年份分片的因子、净值、交易、持仓、IC CSV 及摘要使用 C8 ArtifactRef 关联，并进入同一研究包；大型包仍受第 10 节的大小限制。

### 计算口径与当前范围

- 核心 DSL 共用一套 AST 校验和因果计算：字段、有限数字、`+ - * /`、一元负号，`return/delay/mean/std/min/max/rank/neutralize/abs/sign/log1p/sqrt/clip`。窗口为 1–252，嵌套历史需求累计；未声明字段、过短 lookback、不支持的函数明确拒绝。Sandbox 的 RSI/KDJ 等扩展没有被暗中视为正式核心算子，不会因可选依赖变化而切换计算语义；当前保存的因子表达式均能通过核心解析。
- 横截面排名与中性化只使用当日成分股的可用信号。组内均值和窗口 std 使用完整窗口，std 为总体标准差；数值控制中性化对横截面平均排名做带截距回归，行业控制在组内去均值。无定义数值返回缺失信号，不变造数据。
- 因子 H 天 RankIC 使用方向调整后的信号和登记延迟后的开盘到开盘标签，逐日计算，最后标签不跨样本。ICIR 为日度 RankIC 均值除以样本标准差，不年化；缺失未来标签只影响诊断配对及覆盖率，不用于补选持仓。
- 组合以复权价模拟单位计量，开盘差额成交、收盘估值；净资产包含受限资金但扣除空头市值。卖空所得与另行预留的当前空头市值保证金均不计息，锁定资金不重复当成费用。不能满足资金或必要价格要求时明确失败。
- 组合日收益包含初始与末尾费用，Sharpe 使用样本日收益标准差、252 日年化和零参考利率；最大回撤为相对于历史峰值的正损失比例。turnover 是实际单边总成交金额除以成交前净资产后的日均值，非交易日为零，不另除以 2。
- 只在登记调仓日恢复两侧各 10%，允许价格与扣费后的权重漂移。完整 H 周期之外的样本尾段持现金，不跨 train/validation 带仓。若没有充分的样本前历史，第一信号明确等待因果 warmup，不假装存在历史数据。

这些是 C6 数值与归档能力；C7 指标验收见下节。当前口径不做统计显著性检验、试验选择修正或额外风险门槛，指标达标不代表已验证可交易性。复权与公司行为、借券可得性和零借券费假设继续披露。当前环境未提供真实行情，已验证的是合成数据与可手工核对的账本用例；500 只股票长期样本的实际耗时和资源占用尚未实测。

## 12. C7 指标验收：固定单边 1 bps

第三阶段实现 `MetricsValidationService`、`research validate-local` 和离线 `research c7-demo`。C7 只计算描述指标、核对来源与账本，并检查已经确认的三个门槛；不计算 p 值、t 值、置信区间或显著性检验，不新增风险或最小样本量阈值。

### 新计划与 v3 协议

新计划的 `costs_bps` 必须为 `[1.0]`。每次买入、卖出、卖空、回补和差额调仓均按实际单边成交金额收取 0.01%。v1 / v2 的多成本计划及其历史登记保留原义，不会被改写为新费用口径；使用新 plan ID 和新的 v3 登记进行本轮验收。

```powershell
uv run research store protocol --version 3 --output .local/c7-protocol.json
uv run research store metric-checks --output .local/c7-checks.json
```

输出文件应不存在。`c7-checks.json` 给出可执行的 `tests` 与 `rejection_criteria`，新计划应使用这两组条目；各 test 的 `addresses_issue_ids` 可绑定实际研究问题。C5 提示已使用同一组条目。任意计划额外要求的检验或拒绝条件若未实现，会列入 `unexecuted_requirements` 并保持结论不充分，不会因套用熟悉的 test ID 就视为完成。

先按第 11 节冻结实际数据快照并生成新计划，随后登记、执行两份样本及验收：

```powershell
$commit = git rev-parse HEAD
$reg = uv run research store register --plan runs/new-research/plans/plan.json --protocol .local/c7-protocol.json --code-commit $commit --code-state dirty | ConvertFrom-Json
uv run research execute-local --registration $reg.registration_id --data-root data --split train --run-id metrics-train-01
uv run research execute-local --registration $reg.registration_id --data-root data --split validation --run-id metrics-validation-01
uv run research validate-local --registration $reg.registration_id --train-run metrics-train-01 --validation-run metrics-validation-01 --run-id metrics-assessment-01
uv run research store export --registration $reg.registration_id --output artifacts/exchange/c7-results.zip
```

`--store <目录>` 可指定各条命令使用的本地库。验收追加新的 C7 outcome，保留原始 C6 outcome，且绑定两个明确的源 run-id；不会扫描目录选择表现最好的结果。研究包包含源执行、日度账本、指标报告及引用，接收端导入时重新核对指标和证据链。

### 指标、门槛与结果

报告同时保存 train / validation 的平均 RankIC、ICIR、累计净收益、Sharpe、最大回撤、换手、交易费用、IC 配对覆盖率和观察数量。ICIR 或 Sharpe 无定义时为 `null`，不会凭空填零或单独新增拒绝门槛；必需的 RankIC 或净收益无定义时不通过验收。

三个数值门槛为：train 平均 RankIC ≥ 0.05、validation 平均 RankIC ≥ 0.03、validation 在固定 1 bps 下累计净收益严格 > 0。Sharpe、ICIR、回撤和覆盖情况作为描述指标。C7 也核对数据与因子版本、样本日历和标签边界、持仓与现金连续性、净资产和费用一致性，重新从所引用的 CSV 计算指标并与 C6 缓存汇总比较。

- `support`：有效非合成证据满足上述门槛与登记要求，建议交给 C1 审核；不是自动接受研究候选。
- `against`：必要证据有效，但至少一个数值门槛不满足，建议修订假设。
- `insufficient`：合成数据、必要指标缺失，或登记要求尚未全部执行，需补充证据。
- `invalid`：数据、身份或账本不一致，归档 `ExecutionFailure`，保留诊断，不据此反驳经济假设。

CLI 对已完成的 `support` / `against` / `insufficient` 返回 0，对无效执行返回 1。接受候选仍需 C1 的审核记录；C7 的 support 不替代最终裁决。复权价模拟单位、零借券费、零利息和未审计行情等限制随报告保存，不把指标达标表述为统计显著或真实可交易。

离线运行 `research c7-demo --output artifacts/c7-demo --code-commit <提交号> --code-state dirty` 可检查 C6→C7→C8；目录必须不存在，数据明确标记 synthetic，预期结果为 `insufficient`。C1 自动反馈及网页完整研究入口见下节；真实行情端到端实跑仍待验证。

## 13. 完整研究工作流与网页

`ResearchWorkflow` 统一调度 C1–C8。初始 C1–C5 研究沿用现有调度器，C5 计划按 v3 协议登记，然后执行 train、validation 和 C7，最后调用 C1 的 `execution_review`。每份裁决引用真实归档结果与 C1 审核产物，C8 保存后才进入下一步。

### 周期与边界

研究周期是“计划 → 回测 → 指标验收 → 执行后裁决”的一轮，不等同于原有 `RunLimits.max_rounds` 辩论轮数。默认初始一次加最多两次执行反馈修订，`WorkflowLimits.max_cycles` 可缩小到 1 或 2，不能超过 3。C1 要求修订时，从原有 brief、证据评估、候选 ID 和问题账本继续，经 C3、C4、C1 辩论审核与 C5 形成新计划；旧计划不覆盖，新计划保留父登记身份。修订需要改变信号公式、方向或持有期，不能只改说明文字。

全流程使用同一个 `AgentRuntime`，模型调用与 Token 预算不重置；外层时间预算覆盖研究、执行和审核。C6 / C7 在独立进程执行，超时或取消时终止所启动的执行进程。默认 `max_execution_attempts=24`，一次 train、validation 或 C7 都各记一次执行尝试；多候选和重试共享此上限。`max_repairs_per_cycle=1`，只允许 C1 对明确标记可重试的临时执行故障安排一次重试；数据错误不自动改经济假设。

- C7 `support`：C1 可接受候选或停止；接受继续受证据和审核记录约束。
- C7 `against`：C1 可要求修订或停止；周期耗尽强制停止，保留未达标历史。
- C7 `insufficient`：停止并披露原因，不将合成数据或未执行检验包装为通过。
- 执行失败：仅临时工具故障可有限重试；其他故障停止等待处理。

C1 不能覆盖 C7 门槛。非法接受请求会归档被拒绝的审核产物并停止，不能写入接受裁决。C3 / C4 如果提出当前执行器不支持的测试，仍会在 C7 标为未执行；系统不会为得到通过而删除这些要求。训练／验证范围、内容哈希快照及 holdout 锁在所有周期内保持一致，不读取 holdout 或 decay 的评价结果。

### CLI

无需 API 的演示：

```powershell
$commit = git rev-parse HEAD
uv run research workflow-demo --output artifacts/workflow-demo --code-commit $commit --code-state dirty
```

根目录保存合成数据；实际工作流输出在 `artifacts/workflow-demo/run/`。合成来源预期产生 `insufficient_evidence`。Mock 的审核与修订仅为确定性流程夹具，不代表经济判断。

真实数据与模型使用已有 ResearchRequest JSON：

```powershell
uv run research workflow --request examples/research_request.json --data-root data --source-kind market --provider deepseek --output runs/formal-research-01 --code-commit $commit --code-state dirty
```

运行前确认 request 的时间范围与实际数据相符，且服务端已配置模型密钥；此命令会产生模型费用。也可显式选择 `--provider mock` 检查流程；它不会替代真实研究审核。`--limits <JSON>` 冻结原有 RunLimits，`--workflow-limits <JSON>` 冻结上述三个工作流限制。默认单候选、60 次模型调用、100 万 charged Token、24 次执行尝试，CLI 默认时间预算为 900 秒；实际消耗取决于数据规模和模型。

输出包含 `workflow.json` 当前状态、`events.jsonl` 审计事件、`calls/` 本地模型记录、`cycles/cycle-N/result.json` 每轮研究、`store/` 本地 C8、`packages/` 各登记研究包和 `package-index.json`。每个研究包分别导入接收者本地库；重建整条实验链需保留全部轮次的包及索引。ZIP 默认不包含原始行情与源码。

`completed` 表示流程结束且至少一份候选被接受，不意味着所有候选达标；各候选状态以各轮裁决为准。没有接受候选时为 `stopped`，并给出周期、预算或证据不足等停止原因；异常为 `failed`，取消为 `interrupted`。CLI 对正常完成或有界停止返回 0，对异常和中断返回 1，退出码 0 不代表研究达标。

### 网页

进入 **Research Workflow → Open factor walkthrough**，可查看固定的五日短期反转因子 `-return(close, 5)`。同一服务目录中重复打开复用同一个示例任务。C1–C8 步骤可逐一点击，各步骤显示职责说明、实际归档的输入/输出及角色回复；下方展示训练/验证指标、净值曲线、C7 检查、C1 复核和研究包下载。其他研究放在“Launch another study”折叠区中。

该演示使用 `WalkthroughProvider` 预设角色输出和 20 只合成股票。C4 提出标签跨样本边界的预设质疑，C3 接受，C1 维持为 test_required，C5 将相同 issue_id 关联到实际执行的 c7-boundaries 程序。C6 / C7 实际运行本地计算，默认共 8 次预设角色调用和 3 次执行；模拟 Token 不是实际 API 消耗。最终因合成证据而停止并由 C8 归档，不能将该因子当作真实行情验证通过的候选。

研究工作流界面与新生成的演示角色回复使用英文。英文演示使用独立的 `factor-walkthrough-en-v1` 启动身份；原中文演示和真实研究历史保留原文，不覆盖归档。计算公式、样本、成本和验收门槛保持一致。

回放只读取已有记录，未到达的阶段显示“未执行”，C6 失败也不会伪造 C7 已运行。模型系统提示和原始服务端错误正文不在步骤回放中展示。真实研究任务同样可以查看其已完成的阶段。

重新构建并启动现有 `research serve` 后，进入左侧 **Research Workflow**。合成演示不需要 key。真实行情模式使用服务端配置的 `data_root` 与 DeepSeek key，日期留空沿用现有研究窗口；网页启动时读取当前 Git 提交和 dirty 状态写入登记，不把密钥传给浏览器。网页默认单候选、最多三周期、60 次模型调用、120 万 Token、24 次执行尝试和 5400 秒全局时间上限。

后台任务由独立进程运行，页面定期读取状态。刷新页面或离开再返回可继续查看同一任务。相同启动 request_id 和相同内容只启动一次；相同身份换内容明确拒绝。状态、指标和研究包都来自新执行层，原有 Launch、Factors 与 Sandbox 入口继续保留。

服务端重启后仍可读取已完成历史，不会自动重跑任务或再次调用付费模型。运行中的进程若失去连接会显示“连接状态待核对”；当前没有从任意中间阶段自动恢复计算的功能。若 Python 进程被外部强制终止，已提交 C8 记录保留，未完成阶段不视为成功，应核对后以新任务重新运行。长样本资源占用与真实模型的完整修订路径尚未实测。

## 14. 港科 HKUST 学校接口

HKUST 使用独立的 `HKUSTProvider`，对接学校文档公布的 `https://hkust.azure-api.net/hkust-genai/v1` 和 Chat Completions 接口，实际密钥通过 `api-key` 请求头发送。目标地址固定为学校网关，生产客户端不跟随重定向；学校 Key 不会被当作 DeepSeek 或 OpenAI 官方 Key 使用。接口依据：[学校 API 服务说明](https://itso.hkust.edu.hk/services/it-infrastructure/hkust-genai-api-service)、[学校模型清单](https://itso.hkust.edu.hk/services/general-it-services/generative-ai-tools/hkust-genai-api-service/supported-models)（核对日期 2026-11-15）。

### 配置与检查

```powershell
cd D:\IP-26Fall\MAFS6100Y-Multi-Agent-System
.\.venv\Scripts\python.exe -m research_layer config set-key --provider hkust
.\.venv\Scripts\python.exe -m research_layer config show --provider hkust
.\.venv\Scripts\python.exe -m research_layer hkust status
.\.venv\Scripts\python.exe -m research_layer hkust models
```

`set-key` 用隐藏输入读取学校 Key；默认保存在被 Git 忽略的 `.local/hkust.env`，只加载 `HKUST_API_KEY`。原有 `.local/env` 继续保存 `DEEPSEEK_API_KEY`。密钥文件互不覆盖，优先使用对应的环境变量；若更换密钥且服务已运行，应重新启动服务。`--from-env` 可从对应的环境变量保存，适用于自行管理本机环境的用户；不要把真实 Key 写进命令行、模型输入或 Git。

`hkust status` 只检查本机配置，不访问学校，不证明密钥有效。`hkust models` 调用学校 `/models` 获取当前账号可用清单，不生成模型回答；模型部署可能调整，以实际清单为准。缺省学校模型为 `deepseek/deepseek-v4-flash-0731`，不会自动替换不可用型号。

```powershell
# 会调用一次学校模型并消耗额度；输出 Token 上限为 2048，无隐式重试。
.\.venv\Scripts\python.exe -m research_layer hkust check --probe

# 若需使用清单中的其他模型，显式指定其 ID。
.\.venv\Scripts\python.exe -m research_layer hkust check --model gpt-4.1-mini --probe
```

无 `--probe` 时只读取模型清单。带 `--probe` 时先确认模型可用，再生成一条简短 JSON 回答并进行本地契约验证；输出 `probe.status=passed` 才证明此次实连通过。检查返回模型与 Token 用量，不打印 Key 或原始供应商错误体。此检查不需要行情，也不产生研究结论。

CLI 会立即向终端显示当前阶段，并每 10 秒报告等待时长；进度写入 stderr，最终 JSON 保留在 stdout。检查默认使用 90 秒的整体时间上限（覆盖读取清单和模型回答两步），可用 `--timeout 20` 等显式调整，允许 1–180 秒。网页连接测试也显示等待时长，默认总超时 90 秒。模型以非流式方式返回，JSON 收齐并通过校验后才会显示最终结果。

若等待过久，可按 Ctrl+C 停止当前本地检查，再运行 `research hkust models --timeout 20` 单独测试学校网关。清单成功而生成较慢时，可能是模型或上游服务延迟；不要因此重复配置或重新生成密钥。需要重新测试生成时执行 `research hkust check --probe --timeout 90`。取消或超时不保证上游尚未处理请求，已发出的生成可能消耗额度，程序不会自动重复连接测试。

### 运行完整研究

网页选择 **Market data · HKUST**，先读取模型清单、检查选定模型。学校 Key 在终端配置，网页不填写 Key。学校模式的模型 ID 与任务一起保存；启动后先核对该模型的账号权限，再读取行情并进入原有 C1–C8 流程。

CLI 可直接选择学校服务：

```powershell
$commit = git rev-parse HEAD
.\.venv\Scripts\python.exe -m research_layer workflow --request examples/research_request.json --data-root data --source-kind market --provider hkust --model deepseek/deepseek-v4-flash-0731 --output runs/hkust-research-01 --code-commit $commit --code-state dirty --limits examples/live_run_limits.json
```

输出目录必须不存在；`data` 应替换为实际行情目录。`HKUST_MODEL` 环境变量可设置学校默认模型，显式的 CLI / 网页模型选择优先。实际使用的模型和 `provider=hkust` 进入模型调用审计，密钥不进入任务启动记录、审计载荷或研究包。行情仍在本机计算，模型接收已有研究协议中的证据摘要与指标反馈。

学校接口使用 JSON object 输出模式，并把目标 JSON Schema 作为格式要求发送；Pydantic 仍在本地严格校验完整契约。回答截断、拒绝、JSON 无效、字段不符或 Token 用量缺失都会失败，不用默认对象冒充成功。若某个学校模型明确支持 strict JSON Schema，可由管理员显式设置 `HKUST_JSON_MODE=schema`，并先做 probe 验证；不会在报错后偷偷降级或切换格式。

运行页从审计事件更新模型调用数、已计入预算的 Token 和当前等待的操作。失败记录包含安全的错误类型、契约错误代码或截断原因；不显示服务端原始错误正文或校验输入。技术重启须保留前一次历史并扣除已用调用与 Token 预算，不能反复重跑以挑选最好结果。

固定学校模型 `deepseek/deepseek-v4-flash-0731` 默认发送已实测的 `reasoning: {"effort":"low"}`，为最终 JSON 回答保留输出空间。其他模型不默认发送该选项。可用 `HKUST_REASONING_EFFORT` 显式选择 none/low/medium/high；不同模型支持范围不同，应先 probe。设置仅影响模型推理配置，不改变研究门槛；审计事件保存该配置。`finish_reason=length` 表示回答触及输出上限，不能当成有效研究证据。

SDK 隐式重试关闭，研究中的模型重试继续由同一个 AgentRuntime 计入共享预算；连接检查本身只有一次生成。学校身份验证错误、模型不存在、额度及临时限流分别返回经过过滤的错误，不回显供应商响应体。学校服务费率、额度和限制以 [ITSO 服务说明](https://itso.hkust.edu.hk/services/it-infrastructure/hkust-genai-api-service)为准。一次连接检查成功不能保证某次长研究一定达标，仍需检查 C6、C7、C1 与 C8 的实际产物。

自动化验证覆盖学校协议的模拟 HTTP 传输、鉴权与错误分类、本地契约校验、密钥隔离、网页路由，以及经该传输完整执行 C1–C8 的合成测试。

2026-11-15 本机真实验证使用 `deepseek/deepseek-v4-flash-0731` 与外部真实行情目录。默认推理配置曾使 C4 回答触及输出上限；增加诊断后确认 `finish_reason=length`。经学校网关的 `reasoning: {"effort":"low"}` 复杂契约实测通过后，研究完成两轮辩论，以 `research_inconclusive` 停止，未生成 C5 计划。C1 认为流动性需求的机制归因仍无法与规模/流动性暴露区分。这是有界研究停止，不是回测通过。

另以执行前冻结的固定 `rank(-return(close,5))` 计划做工程检查，明确标为非 C1–C5 合格候选，并保留未完成研究资格要求。C6 在训练期的 s43123 / 2000-02-09 缺少开盘价处失败；验证期在 s61815 / 2020-10-05 缺少行情处失败。C7 归档 `DATA_QUALITY_FAILED`，真实 HKUST C1 审核为 stop。失败历史、部分账本和裁决共 43 条记录已通过 C8 研究包导出、导入与重复导入检查。不能把部分净值或进程退出码 0 当成完整研究指标。

对同一数据快照的训练/验证成分日期做只读覆盖审计：160 只股票至少存在一处价格缺口；训练期有 115 个缺行和 4,963 个已存在行中的空开盘价，验证期有 26 个缺行。这里统计的是原始数据缺口，不是实际成交失败次数，也不覆盖成分退出后仍持仓的全部估值需求。截止日后的分类与价格数值未用于研究，holdout 未执行。原行情文件未修改。详细本机记录在 `artifacts/hkust-live-verified/`；研究包与行情继续按既定规则排除在 Git 之外。

后续顺序：先从原始来源补齐实际开盘价并核对成分结束日期与行情终止日期，保持来源与复权口径可追溯；再以新快照登记重跑固定工程检查；最后处理研究机制缺陷并重新进行正式研究。当前协议要求下一开盘成交，不能用收盘价填补缺失开盘价。若另行采用收盘成交，需要明确修改协议和登记新的实验。

## 15. 数据就绪检查与统一历史索引

补数分类、公开数据补充、向老师核对的字段及固定因子复核命令，见
[真实数据修复说明](DATA_REPAIR.md)。Yahoo 与公开历史档案累计补上 4,906 个原始缺口，剩余 198 个；
补充数据保存为独立副本。新一次固定因子复核仍因必要价格缺失返回无效证据。

### 数据就绪检查

在项目根目录运行离线检查，`--output` 必须是不存在且位于行情目录外的新目录：

```powershell
.\.venv\Scripts\python.exe -m research_layer data-check --data-root D:\IP-26Fall\data --request examples/research_request.json --output artifacts/data-check-01
```

不提供 `--request` 时采用默认研究窗口；实际研究应使用相同的请求文件。检查冻结数据文件清单及内容哈希，按交易日历与历史成分区间审计训练／验证期，默认要求开盘价和收盘价。公式需要其他字段时，可重复追加 `--required-field volume --required-field market_cap`。它会检查样本内数值、重复／乱序日期、必要字段缺失和成分对应的缺行，并保留可选行业分类不可用等限制。

报告在 `coverage/report.json`，逐项缺口在 `coverage/gaps.csv`，后者可用 Excel 打开。`ready` 表示基础覆盖通过；`blocked` 表示有缺口；`invalid` 表示快照、格式、数值或样本配置等校验失败。只有 `ready` 退出码为 0。报告保留快照 ID、样本统计、所需字段、缺口文件哈希及限制，不修改原始行情、前向填充或删除受影响资产。holdout 数值不参与检查。

这不是完整回测认证：额外公式输入、预热区间、成分退出后仍持仓的估值及实际成交需求继续由 C6 对冻结计划检查。复权、退市回报和数据来源质量也仍需核实。`source_kind` 是调用方声明，不能当作来源真实性证明。

`workflow`／`workflow-demo` 及网页启动的完整研究在冻结数据后、C1–C5 生成前自动检查；学校模式可能先查询模型访问权限，但数据未就绪时不会生成模型回答。流程以 `phase=stop_reason=data_not_ready` 保存停止状态和 `readiness/` 报告。网页研究详情显示缺口数量与状态。

2026-11-16 对当前真实行情的复查结果为 `blocked`：160 只股票存在缺口，训练期 4,963 处空开盘价、115 条缺行，验证期 26 条缺行。真实数据启动入口的离线联调确认 `calls=0`、`charged_tokens=0`、`execution_attempts=0`。详细记录在 `artifacts/readiness-gate-real-20261116/`。

### 统一历史索引

默认索引在 `.local/history/index.sqlite3`，与 C8 原始库分开。它是可重建查询视图，原始证据仍由 C8 负责。刷新只读打开 C8 来源库，校验记录及产物，不迁移或覆盖来源库；相同归档记录从多个研究包出现时合并证据位置。

```powershell
.\.venv\Scripts\python.exe -m research_layer history refresh --root artifacts/hkust-live-verified --root runs --root artifacts/readiness-gate-real-20261116 --library factor_library.json
.\.venv\Scripts\python.exe -m research_layer history summary
.\.venv\Scripts\python.exe -m research_layer history list --status execution_failed
.\.venv\Scripts\python.exe -m research_layer history list --expression 'rank(-return(close,5))' --limit 100
```

扫描根目录应实际存在，可重复提供 `--root`。可用 `--index <路径>` 或 `MAFS_HISTORY_INDEX` 指定另一索引。输出为 JSON，包含表达式、方向、周期、字段、样本、快照、成本／执行协议、代码版本、C7 指标、C1 裁决引用、失败阶段／原因及来源位置；不同来源只保留其实际具备的字段。C1–C5 研究日志还保留对应假设版本的质疑、辩护和裁决。不会复制原始系统提示或密钥。

主要状态：

| 状态 | 含义 |
| --- | --- |
| `data_blocked` | 数据预检停止，尚未生成或执行因子 |
| `technical_failure` / `execution_failed` | 研究进程／C6 等技术失败，不是经济假设被证伪 |
| `discussion_inconclusive` | 有界研究辩论尚未收敛 |
| `research_rejected` | C1 在研究设计／辩论阶段拒绝该版本 |
| `registered` / `unexecuted` / `proposed` | 登记或提出过，但该条记录尚无正式验收 |
| `execution_completed` | 单次执行完成，不代表 C7 或 C1 已通过 |
| `metric_rejected` / `insufficient` | C7 门槛未满足／证据不足 |
| `metric_supported` | C7 指标门槛满足，尚不等于正式接纳 |
| `accepted` | 声明为真实行情的 C7 支持记录，并有引用该记录的 C1 接纳裁决 |
| `legacy_exploratory` | 旧因子库探索记录，不能升级为正式成功 |
| `source_invalid` | 刷新时来源校验失败，既有索引项暂停使用 |

C8 校验不认证数据来源声明。合成记录始终限于技术验证；旧因子库不导入 Sandbox 指标、holdout／decay 指标或自由备注，以免把历史泄漏包装为开发证据。正式记录只提供训练／验证指标，跳过 holdout 执行记录。

表达式查询按核心 DSL 的语法树标准化，忽略空白差异；不判断经济等价，也不将不同方向、持有期或实验口径自动合为同一因子。一次因子的训练执行、验证执行、C7 评估和提出记录可能分别占一条，因此总记录数不等于独立因子数。

完整研究 CLI／网页任务结束或失败后自动尝试索引本次目录；结果在 `history-index.json`。索引失败不改变原研究证据，应查看该文件并重试刷新。旧运行、独立执行及研究包导入后，需要对对应目录手动刷新。刷新不会清理已删除来源留下的索引项；只应对仍可追溯的来源使用其结果，需要完整重建时可指定一个新索引路径。

这一步提供历史登记与查询，尚未将跨研究历史注入 C2、C3、C4，也没有批量研究调度或模型训练。下一步应先明确检索口径、取用记录数量、来源有效性和防 holdout 泄漏规则，再接入生成与质疑环节。双方继续用 GitHub 共享代码和协议，通过研究包交换产物，各自刷新本机索引，不将 SQLite、行情或密钥提交到 Git。
