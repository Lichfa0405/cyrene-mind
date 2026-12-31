# EXP-03 · 多 Agent 能力与额度目录（合成原型）

任务书：[`brief/exp-03-agent-catalog`](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-03-agent-catalog)
任务书固定基线：`e053e330fcfae5580cab304b16649bc54560533d`
开发分支：`agent/external/exp-03-agent-catalog`
变更范围：仅本目录 `experiments/exp03_agent_catalog/`。主仓源码、根配置、共享依赖、CI、任务书分支均未改动。

**实际开发基线与当前 main 的关系**

- 任务书固定基线 `e053e33` 是当前 `main` 的祖先（无分叉）：本次交付时 `main` 为 `22c6c22e629b8749a9f0d692b48d3ca90fc1a0d9`，比 `e053e33` 多 11 个提交（含 PR #13 仓库归属重构及 docs 变更，均为本单未触碰的主仓文件）。
- 本地开发提交 `24fa572db9198afe4a4c5a73015df1d7690a1314` 直接基于 `e053e33`，仅新增本目录 17 个文件。
- 因本机 Git 推送凭据不可用，远端分支由 GitHub 连接器从当时的 `main`（`22c6c22`）创建并追加提交；`main` 相对 `e053e33` 的 11 个提交已包含在远端分支历史中，但本单未改动其中任何文件。PR 相对 `main` 的 diff 仅包含 `experiments/exp03_agent_catalog/`。

> 这是**离线合成原型**：执行器注册清单、平台、模型、额度、健康状态、授权与任务需求全部为自建匿名数据，仅使用 Python 标准库，不联网、不调用真实模型/平台、不接触真实凭据、聊天或生产服务。只产出**建议**，不派单、不占额、不占并发、不写数据库。结果**不能**当作生产可用结论；真实接入状态为「待验收」。

## 1. 目标

读取合成执行器注册清单与任务需求，区分**聚合平台（aggregator）/ 具体模型（model）/ 工具能力（tool）**：

1. 先做硬过滤：项目许可、授权状态、数据等级、所需模型/工具能力、健康状态与新鲜度、剩余并发、截止时间、额度余额与期限、成本币种；
2. 再对通过者按 **额度到期 → 预估成本 → 历史成功率** 排序（最终以 `executor_id` 字典序稳定打破平局）；
3. 输出选择表（Markdown）与一条供未来调度器读取的 JSON（推荐排序、每个被淘汰者的原因、结论）；
4. 人工加急只作为任务属性透传/标注，**不放松任何硬过滤与授权检查**。

## 2. 最小运行命令

在仓库根目录执行（仅需 Python 3.10+ 标准库，无第三方依赖）：

```sh
# 一条命令复验：运行全部正反例验收测试（退出码 0 表示全过）
python -X utf8 -m experiments.exp03_agent_catalog.verify

# 默认合成场景：同时打印选择表 + 调度器 JSON
python -X utf8 -m experiments.exp03_agent_catalog.cli

# 仅调度器 JSON（未来调度器读取入口）
python -X utf8 -m experiments.exp03_agent_catalog.cli --format json

# 仅选择表
python -X utf8 -m experiments.exp03_agent_catalog.cli --format table

# 指定输入/输出
python -X utf8 -m experiments.exp03_agent_catalog.cli \
  --registry experiments/exp03_agent_catalog/samples/registry.json \
  --task experiments/exp03_agent_catalog/samples/task.json \
  --format json \
  --output-json /tmp/exp03_selection.json \
  --output-table /tmp/exp03_selection.md

# 子场景：全部占满（无可选候选）
python -X utf8 -m experiments.exp03_agent_catalog.cli \
  --registry experiments/exp03_agent_catalog/samples/scenarios/all_busy/registry.json \
  --task experiments/exp03_agent_catalog/samples/scenarios/all_busy/task.json --format json

# 子场景：人工加急但全部未授权（撤权 / 未授权 / 许可不符）
python -X utf8 -m experiments.exp03_agent_catalog.cli \
  --registry experiments/exp03_agent_catalog/samples/scenarios/urgent_unauthorized/registry.json \
  --task experiments/exp03_agent_catalog/samples/scenarios/urgent_unauthorized/task.json --format json

# 等价的标准测试入口
python -X utf8 -m unittest experiments.exp03_agent_catalog.test_agent_catalog -v

# 增量层（个人后缀分支 agent/external/dsh/exp-03-agent-catalog 追加，不改原有判定）
# 淘汰项附加可行动提示（hints）
python -X utf8 -m experiments.exp03_agent_catalog.cli --enrich-hints --format json
# 注册清单只读汇总（完整校验通过后输出；非法输入退出码 2）
python -X utf8 -m experiments.exp03_agent_catalog.cli --portfolio
# 一条命令复验（含增量层 13 项，合计 103 项）
python -X utf8 -m experiments.exp03_agent_catalog.verify
```

Windows 终端若出现中文编码问题，保留 `-X utf8`。退出码：`0` 表示已产出建议（包括「无可选候选」，淘汰原因记录在 JSON/选择表中）；`2` 表示命令行参数、文件读取、JSON 或注册清单/任务校验失败（此时不产出结果）。`--format json` 输出为纯 JSON，可直接被调度器解析。

## 3. 目录结构

| 文件 | 作用 |
| --- | --- |
| `__init__.py` | 包标记 |
| `agent_catalog.py` | 核心原型：schema 校验、硬过滤、排序、淘汰原因、选择表与 JSON 渲染 |
| `cli.py` | 命令行入口：默认读取 `samples/`，支持 `--format both\|json\|table`、`--output-json`、`--output-table` |
| `verify.py` | 一条命令验收入口，打印环境与逐项结果 |
| `test_agent_catalog.py` | 90 个正向/反向验收测试（`unittest`，仅标准库） |
| `hints.py` | 增量层：淘汰原因可行动提示、执行器健康标记、注册清单分布汇总（只读派生，不改判定） |
| `test_hints.py` | 增量层 13 项测试：提示字典、enrich、汇总、CLI 扩展开关 |
| `samples/registry.json` | 主场景合成注册清单：16 个执行器，覆盖全部验收负例与跨平台同模型 |
| `samples/task.json` | 主场景合成任务：`priority=urgent`、需图像理解 + 代码执行工具、工作日 09:00 截止 |
| `samples/expected_selection.json` | 主场景调度器 JSON 快照，测试逐字段比对 |
| `samples/expected_selection_table.md` | 主场景选择表快照，测试逐行比对 |
| `samples/scenarios/all_busy/` | 全部占满子场景：`registry.json`、`task.json`、`expected_selection.json` |
| `samples/scenarios/urgent_unauthorized/` | 人工加急但仅存在撤权/未授权/许可不符候选的子场景（含预期快照） |
| `README.md` | 本文件 |
| `ACCEPTANCE.md` | 验收记录：环境、完整命令、预期与实际、失败样本、未验证项、接入建议 |

## 4. 输入

### 4.1 执行器注册清单 `registry.json`

```json
{
  "schema_version": "exp03.agent_catalog.registry.v1",
  "as_of": "2026-04-10T08:00:00Z",
  "freshness_policy": {"health_max_age_seconds": 900, "quota_max_age_seconds": 3600},
  "executors": [
    {
      "executor_id": "ex-agg-orbit-vision",
      "platform": {"id": "agg-orbit", "kind": "aggregator"},
      "model": {"id": "synth-vision-1", "capabilities": ["text", "image_understanding"]},
      "tools": {"capabilities": ["code_execution", "web_search"]},
      "license": {"id": "lic-synth-open", "allowed_projects": ["proj-synth-atlas"]},
      "max_data_level": "internal",
      "health": {"status": "healthy", "checked_at": "2026-04-10T07:50:00Z"},
      "concurrency": {"limit": 4, "in_use": 2},
      "availability": {"next_available_at": null},
      "quota": {"kind": "credits", "balance": "150", "expires_at": "2026-04-10T08:40:00Z", "checked_at": "2026-04-10T07:45:00Z"},
      "cost": {"estimated": "2.40", "currency": "CNY"},
      "history": {"success_rate": "0.93", "sample_size": 60},
      "authorization": {"status": "active", "granted_projects": ["proj-synth-atlas"], "revoked_at": null}
    }
  ]
}
```

| 字段 | 规则 |
| --- | --- |
| `schema_version` | 必须为 `exp03.agent_catalog.registry.v1` |
| `as_of` | 评估时刻（UTC ISO 8601，必须带时区、整秒）；**不读系统时钟**，相同输入结果只由输入决定 |
| `freshness_policy.health_max_age_seconds` / `quota_max_age_seconds` | 正整数；分别判定健康状态与额度快照是否过期 |
| `executors[].executor_id` | 匹配 `[A-Za-z0-9][A-Za-z0-9._:-]{0,127}`，清单内唯一 |
| `platform` | `{id, kind}`；`kind` 为 `aggregator`（聚合平台）或 `direct`（直连平台），输出中区分保留 |
| `model` | `{id, capabilities}`；`capabilities` 为模型自身能力（如 `text`、`image_understanding`） |
| `tools` | `{capabilities}`；平台提供的**工具能力**（如 `code_execution`、`web_search`），与模型能力分开校验、分开展示 |
| `license` | `{id, allowed_projects}`；项目许可白名单，任务 `project_id` 必须在其中 |
| `max_data_level` | `public < internal < confidential < restricted` 之一 |
| `health` | `{status, checked_at}`；`status` 为 `healthy`/`degraded`/`down`；`checked_at` 不得晚于 `as_of` |
| `concurrency` | `{limit, in_use}`；`limit ≥ 1`、`0 ≤ in_use ≤ limit`；剩余并发 `= limit - in_use` |
| `availability.next_available_at` | `null` 或 UTC 时间；最早可开始时间 `= max(as_of, next_available_at)` |
| `quota` | `{kind, balance, expires_at, checked_at}`；`kind` 为 `credits`/`balance`/`free_tier`；`balance` 为非负十进制字符串/整数或字面量 `"unknown"`；`expires_at` 为 `null`（无到期）或 UTC 时间；`checked_at` 不得晚于 `as_of` |
| `cost` | `{estimated, currency}`；`estimated` 为非负十进制字符串/整数（**拒绝 JSON 浮点数**），`currency` 为 3 位大写字母；必须与任务 `cost_currency` 一致才能参与排序 |
| `history` | `{success_rate, sample_size}`；`success_rate` 为 `[0,1]` 十进制字符串，`sample_size ≥ 1` |
| `authorization` | `{status, granted_projects, revoked_at?}`；`status` 为 `active`/`revoked`/`pending`；`revoked_at` 可选，但仅允许在 `status="revoked"` 时出现（`active`/`pending` 同时带 `revoked_at` 视为矛盾授权状态，整份输入拒绝） |

校验策略：字段白名单（未知字段报错）、时间必须带时区且为整秒、金额/余额/成功率仅接受十进制字符串或整数、不支持科学计数法/符号/前导零、`NaN/Infinity` 直接拒绝、**JSON 对象重复键（含嵌套对象）直接拒绝**（防止后一个 `authorization.status` 等字段覆盖前一个）、时区转换溢出（如 `0001-01-01T00:00:00+14:00` / `9999-12-31T23:59:59-14:00`）直接拒绝。任何校验失败整份输入拒绝（退出码 2），不产出建议。

### 4.2 任务需求 `task.json`

```json
{
  "schema_version": "exp03.agent_catalog.task.v1",
  "task_id": "task-synth-042",
  "project_id": "proj-synth-atlas",
  "data_level": "internal",
  "required_model_capabilities": ["text", "image_understanding"],
  "required_tool_capabilities": ["code_execution"],
  "concurrency_needed": 1,
  "deadline": "2026-04-10T09:00:00Z",
  "estimated_duration_seconds": 600,
  "cost_currency": "CNY",
  "priority": "urgent",
  "requested_by": "synth-operator"
}
```

- `required_model_capabilities` 只与 `executor.model.capabilities` 比对；`required_tool_capabilities` 只与 `executor.tools.capabilities` 比对，二者不互相顶替。
- `priority` 为 `normal` 或 `urgent`；`urgent` 必须提供 `requested_by`（执行者 ID），`normal` 时 `requested_by` 必须为 `null`。
- `estimated_duration_seconds ≥ 1`，`concurrency_needed ≥ 1`。

## 5. 选择规则

### 5.1 硬过滤（任一不满足即淘汰，收集全部适用原因）

按以下固定顺序检查并记录原因码：

| 顺序 | 检查 | 原因码（`detail` 关键字段） |
| --- | --- | --- |
| 1 | 项目许可：`project_id ∈ license.allowed_projects` | `license_not_allowed`（`license_id`, `project_id`） |
| 2 | 授权：状态与项目授权列表 | `authorization_revoked`（`status`, `revoked_at`）；`authorization_not_active`（`status`）；`authorization_missing`（`project_id`, `status`） |
| 3 | 数据等级：`task.data_level ≤ max_data_level` | `data_level_insufficient`（`required`, `max_supported`） |
| 4 | 模型能力与工具能力 | `missing_model_capabilities`（`missing` 升序）；`missing_tool_capabilities`（`missing` 升序） |
| 5 | 健康状态：必须 `healthy`，且 `as_of - checked_at ≤ health_max_age_seconds` | `health_unhealthy`（`status`）；`health_status_stale`（`checked_at`, `age_seconds`, `max_age_seconds`） |
| 6 | 剩余并发：`limit - in_use ≥ concurrency_needed` | `concurrency_full`（`remaining=0`）；`concurrency_insufficient`（`remaining`, `needed`, `limit`, `in_use`） |
| 7 | 截止时间：`expected_finish = max(as_of, next_available_at) + estimated_duration_seconds`，要求 `expected_finish ≤ deadline`（相等允许）；若日期加法溢出（超出 `datetime.max`），不允许抛出未处理异常，直接淘汰为 `deadline_missed`，`expected_finish_at=null` 且 `expected_finish_overflow=true` | `deadline_missed`（`earliest_start_at`, `expected_finish_at`, `deadline`，溢出时附加 `expected_finish_overflow`） |
| 8 | 额度：余额必须已知且 > 0；快照未过期；有到期时间时不得已过期，且到期时间 ≥ `expected_finish` | `quota_balance_unknown`（`kind`）；`quota_exhausted`（`kind`, `balance`）；`quota_status_stale`（`checked_at`, `age_seconds`, `max_age_seconds`）；`quota_expired`（`expires_at`）；`quota_expires_before_completion`（`expires_at`, `expected_finish_at`） |
| 9 | 成本币种：必须与任务 `cost_currency` 一致（不做汇率换算，也不猜测） | `cost_currency_mismatch`（`executor_currency`, `task_currency`） |

- **余额未知**（`"balance": "unknown"`）单独淘汰为 `quota_balance_unknown`，不当作 0、也不当作无限免费；**余额为 0** 淘汰为 `quota_exhausted`。
- **积分临期**：额度可用且到期时间 ≥ 预计完成时间时进入排序并因「最先到期」优先；到期时间早于预计完成时间则淘汰为 `quota_expires_before_completion`；到期时间 ≤ `as_of` 淘汰为 `quota_expired`。
- **免费低能力**：`cost=0` / `free_tier` 不能豁免任何硬过滤；能力不足仍淘汰。
- **人工加急**：`priority=urgent` 只在输出 `manual_urgency` 中显式标注 `requested=true`、`bypasses_authorization=false`、`bypasses_filters=false`；不改变任何过滤/排序结果（测试对比 normal 与 urgent 除该标注外完全一致）。
- 每个执行器恰好出现一次：要么在 `ranked_candidates`，要么在 `rejected`（含全部适用原因，按上表固定顺序）。

### 5.2 排序键（仅对通过硬过滤者）

1. **额度到期最早优先**（`quota.expires_at` 升序；`expires_at=null` 表示无到期，排在所有有到期时间的候选之后）——优先消耗临期额度，避免浪费；
2. **预估成本更低优先**（`Decimal` 精确比较，非浮点）；
3. **历史成功率更高优先**（`success_rate` 降序；使用精确十进制比较，不依赖 `decimal` 上下文精度，最大允许 32 字符十进制输入同样精确）；
4. **`executor_id` 字典序升序**（最终平局键，保证唯一稳定顺序）。

排序只使用以上键；余额数值大小、并发余量、成功率样本量不参与排序（仅用于准入）。

### 5.3 稳定性

- 不读取系统时间、随机数或环境变量；评估时刻固定来自 `registry.as_of`。
- 不接受 JSON 浮点金额；`Decimal` 比较精确且与外部 `decimal` 上下文精度无关（`precision=2` 与 `28` 排名一致，测试覆盖）。
- 候选、淘汰清单、原因码、`missing` 列表均规范化排序；反转 `executors` 输入顺序输出逐字节一致（测试覆盖）。
- 输出不含输入顺序相关字段；同一输入重复执行 JSON 逐字节一致。

## 6. 输出

### 6.1 调度器 JSON（`schema_version = exp03.agent_catalog.selection.v1`）

```json
{
  "schema_version": "exp03.agent_catalog.selection.v1",
  "mode": "advisory_only",
  "dispatch_executed": false,
  "task_id": "task-synth-042",
  "project_id": "proj-synth-atlas",
  "evaluated_at": "2026-04-10T08:00:00Z",
  "task": {
    "data_level": "internal",
    "required_model_capabilities": ["image_understanding", "text"],
    "required_tool_capabilities": ["code_execution"],
    "concurrency_needed": 1,
    "deadline": "2026-04-10T09:00:00Z",
    "estimated_duration_seconds": 600,
    "cost_currency": "CNY"
  },
  "manual_urgency": {
    "requested": true,
    "requested_by": "synth-operator",
    "bypasses_authorization": false,
    "bypasses_filters": false,
    "note": "manual urgency never relaxes license, authorization, data-level, capability, health, concurrency, deadline or quota checks"
  },
  "outcome": "selected",
  "selected": {"rank": 1, "executor_id": "ex-agg-orbit-vision", "...": "..."},
  "ranked_candidates": [
    {
      "rank": 1,
      "executor_id": "ex-agg-orbit-vision",
      "platform": {"id": "agg-orbit", "kind": "aggregator"},
      "model": {"id": "synth-vision-1"},
      "capability_sources": {"model": ["image_understanding", "text"], "tool": ["code_execution", "web_search"]},
      "license": {"id": "lic-synth-open"},
      "max_data_level": "internal",
      "health": {"status": "healthy", "checked_at": "2026-04-10T07:50:00Z"},
      "concurrency": {"limit": 4, "in_use": 2, "remaining": 2},
      "availability": {"next_available_at": null, "expected_finish_at": "2026-04-10T08:10:00Z"},
      "quota": {"kind": "credits", "balance": "150", "expires_at": "2026-04-10T08:40:00Z", "expires_in_seconds": 2400, "checked_at": "2026-04-10T07:45:00Z"},
      "estimated_cost": {"amount": "2.4", "currency": "CNY"},
      "history": {"success_rate": "0.93", "sample_size": 60},
      "sort_key": {"quota_expires_at": "2026-04-10T08:40:00Z", "estimated_cost": "2.4", "success_rate": "0.93"}
    }
  ],
  "rejected": [
    {
      "executor_id": "ex-auth-revoked",
      "platform": {"id": "agg-velvet", "kind": "aggregator"},
      "model": {"id": "synth-vision-1"},
      "reasons": ["authorization_revoked"],
      "details": {"authorization_revoked": {"status": "revoked", "revoked_at": "2026-04-09T12:00:00Z"}}
    }
  ],
  "counts": {"total_executors": 16, "eligible": 2, "rejected": 14}
}
```

- `outcome`：`selected`（`selected` 为排名第一的候选，`ranked_candidates` 为全部可选排序）或 `no_eligible_candidate`（`selected=null`、`ranked_candidates=[]`，`rejected` 仍给出全部淘汰原因）。
- 金额/余额/成功率输出为规范化十进制字符串（去尾随零，如 `"2.40" → "2.4"`、`"80.00" → "80"`，无科学计数法）。
- `rejected` 按 `executor_id` 升序；`details` 的键顺序与 `reasons` 一致。
- `mode=advisory_only`、`dispatch_executed=false`：本原型只产出建议，不派单。

### 6.2 选择表（Markdown）

`render_table()` 输出：任务/项目/评估时间/加急标注/结论、「候选排序」表（排名、执行器、平台（类型）、模型、额度到期、预估成本、历史成功率、剩余并发/上限）和「淘汰清单」表（执行器、平台（类型）、模型、淘汰原因及关键参数）。主场景完整快照见 `samples/expected_selection_table.md`。

## 7. 合成样例与预期结果

主场景 `samples/`：`as_of=2026-04-10T08:00:00Z`，任务要求 `internal` 数据、模型能力 `text + image_understanding`、工具能力 `code_execution`、并发 1、完成时限 600 秒、`deadline=09:00:00Z`、币种 CNY，且 `priority=urgent`（`synth-operator` 加急）。共 16 个执行器，结果 **可选 2、淘汰 14**。

候选排序（完整表见快照）：

| 排名 | 执行器 | 平台（类型） | 模型 | 额度到期（UTC） | 预估成本 | 历史成功率 | 剩余并发/上限 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | ex-agg-orbit-vision | agg-orbit（aggregator） | synth-vision-1 | 2026-04-10T08:40:00Z | CNY 2.4 | 0.93 | 2/4 |
| 2 | ex-direct-nova-vision | direct-nova（direct） | synth-vision-1 | 2026-04-12T00:00:00Z | CNY 1.6 | 0.97 | 2/2 |

> 同一模型 `synth-vision-1` 跨两个平台各保留为独立候选；排名 1 额度更早到期（08:40 需在 08:10 完成前保持有效），因此尽管成本更高、成功率更低仍排在排名 2 之前。任务虽为 urgent，撤权的 `ex-auth-revoked`（到期 08:15、成本 0.10、成功率 0.99）仍被淘汰。

淘汰清单（14 项）：

| 执行器 | 平台（类型） | 模型 | 淘汰原因 |
| --- | --- | --- | --- |
| ex-agg-orbit-text | agg-orbit（aggregator） | synth-text-1 | missing_model_capabilities（missing=image_understanding） |
| ex-all-busy | agg-iron（aggregator） | synth-vision-3 | concurrency_full（remaining=0, needed=1, limit=2, in_use=2） |
| ex-auth-revoked | agg-velvet（aggregator） | synth-vision-1 | authorization_revoked（status=revoked, revoked_at=2026-04-09T12:00:00Z） |
| ex-cost-other-currency | agg-global（aggregator） | synth-vision-2 | cost_currency_mismatch（executor_currency=USD, task_currency=CNY） |
| ex-data-level-insufficient | agg-public（aggregator） | synth-vision-2 | data_level_insufficient（required=internal, max_supported=public） |
| ex-deadline-missed | agg-slow（aggregator） | synth-vision-2 | deadline_missed（earliest_start_at=2026-04-10T08:55:00Z, expected_finish_at=2026-04-10T09:05:00Z, deadline=2026-04-10T09:00:00Z） |
| ex-direct-basic-vision | direct-basic（direct） | synth-vision-1 | missing_tool_capabilities（missing=code_execution） |
| ex-free-hobby-vision | free-hobby（aggregator） | synth-hobby-1 | missing_model_capabilities（missing=image_understanding） |
| ex-health-down | direct-nova（direct） | synth-vision-2 | health_unhealthy（status=down） |
| ex-health-stale | agg-static（aggregator） | synth-vision-2 | health_status_stale（checked_at=2026-04-10T07:30:00Z, age_seconds=1800, max_age_seconds=900） |
| ex-license-not-allowed | agg-ivory（aggregator） | synth-vision-2 | license_not_allowed（license_id=lic-synth-borealis-only, project_id=proj-synth-atlas） |
| ex-quota-expiring-too-soon | agg-ember（aggregator） | synth-vision-2 | quota_expires_before_completion（expires_at=2026-04-10T08:05:00Z, expected_finish_at=2026-04-10T08:10:00Z） |
| ex-quota-stale | agg-frozen（aggregator） | synth-vision-2 | quota_status_stale（checked_at=2026-04-10T06:00:00Z, age_seconds=7200, max_age_seconds=3600） |
| ex-quota-unknown | agg-mist（aggregator） | synth-vision-2 | quota_balance_unknown（kind=credits） |

子场景：

- `samples/scenarios/all_busy/`：2 个执行器全部 `in_use == limit`（剩余并发 0）→ `outcome=no_eligible_candidate`、`selected=null`、两项均 `concurrency_full`。
- `samples/scenarios/urgent_unauthorized/`：任务 `priority=urgent`，仅有的 3 个执行器分别为 `authorization_revoked`、`authorization_missing`、`license_not_allowed` → 无可选候选；`manual_urgency.requested=true` 但 `bypasses_authorization=false`。

完整 JSON 快照见 `samples/expected_selection.json` 与两个子场景下的 `expected_selection.json`，测试逐字段比对。

## 8. 边界与未做事项

- 仅离线合成数据与本地计算：未接入任何真实聚合平台/模型/供应商、真实余额与积分快照、真实健康探针、真实授权系统或真实计费。
- 只读快照评估：不扣减余额、不预留并发、不锁定额度、不写审计/数据库；快照与真正派单之间的状态变化（TOCTOU）未处理。
- 只产出建议，不派单、不重试、不降级切换、不发送通知；未实现调度器消费端、轮询、持久化或幂等。
- 「余额未知」一律淘汰，不做任何推断；「成本」为清单给出的预估单一币种值，不做汇率换算、税费、折扣、预算累计，也不对跨币种成本排序。
- 额度到期只按 `[as_of, expected_finish]` 可用性检查与排序，不模拟额度按任务消耗量扣减，也不检查余额是否足够覆盖本次成本。
- 人工加急只透传标注，未定义审批流或授权覆盖机制；任何过滤器不因 urgent 放松。
- 状态新鲜度只比较 `as_of` 与 `checked_at`；不处理未来时间（校验拒绝晚于 `as_of` 的 `checked_at`）、不做多次采样融合。
- 未做高并发/大清单性能优化/UI/常驻服务；样例为小规模离线验证。
- 本机实测 Python 3.10.11；仓库目标 Python 3.12 与根测试套件（pytest/mypy）未在本机运行；本目录已用本地缓存的 Ruff 0.17.6 按根 `pyproject.toml` 配置检查通过（见 `ACCEPTANCE.md`）。
- 结论：真实接入状态为**待验收**；本记录仅证明合成数据上的离线原型行为。
- Fix01（2026-12-28）：拒绝矛盾授权状态（`active`/`pending` + `revoked_at`）、拒绝重复 JSON 键（含嵌套）、成功率排序与 `decimal` 上下文精度解耦并覆盖 32 字符上限输入、处理时区转换与日期加法溢出（不向用户输出未处理异常）、修复 Ruff 全部 5 项问题；详见 `ACCEPTANCE.md` 第 8 节。

## 9. 移除办法

- 删除整个目录 `experiments/exp03_agent_catalog/` 即可；无共享依赖、无根配置改动、无数据库/外部状态需要清理。
- 若已提交，使用 `git revert <commit>` 或在独立分支丢弃该提交；不影响 `src/`、`tests/`、CI 或其他外围任务分支。
- 回滚风险：仅新增本目录文件，零。

## 10. 建议接入点（仅提案，本单未改）

1. **应用服务/端口**：在 `src/cyrene_mind/application/` 增加只读「执行器目录选择」端口（输入注册快照 + 任务需求 + 评估时刻，输出本原型的选择 JSON），将 `agent_catalog.py` 作为纯函数参考实现移植或封装；只做建议，不触发派单。
2. **注册清单适配器**：由接入层分别采集平台（类型/工具能力）、模型（模型能力）、账户（许可/授权/数据等级/并发/额度/健康/历史成功率）并打上 `as_of` 与 `checked_at`，映射为本清单字段；未知余额必须显式写 `"unknown"`，不得填 0。
3. **授权与许可来源**：`license.allowed_projects` 与 `authorization` 来自权威配置/授权记录；撤权、挂起、未授权都要在快照中体现，调度前应再次校验（本原型不处理快照后撤权）。
4. **调度器消费**：未来调度器只读取 `schema_version=exp03.agent_catalog.selection.v1` 的 `outcome`/`selected`/`ranked_candidates`；`mode=advisory_only`、`dispatch_executed=false` 应作为显式边界，是否派单由独立权限策略决定。
5. **审计与测试夹具**：`rejected[].reasons/details` 与 `manual_urgency` 可作为观测/审计事件；`samples/` 可作为 `tests/` 或 `eval/` 的合成回归夹具。接入真实来源前需补充真实授权变更、并发预留、余额扣减与跨平台同模型的实际回退契约测试。
