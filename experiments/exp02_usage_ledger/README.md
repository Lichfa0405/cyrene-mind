# EXP-02 · 模型用量与费用核算（合成原型）

任务书：[`brief/exp-02-usage-ledger`](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-02-usage-ledger)
基线提交：`e053e330fcfae5580cab304b16649bc54560533d`
开发分支：`agent/external/exp-02-usage-ledger`
变更范围：仅本目录 `experiments/exp02_usage_ledger/`。主仓源码、根配置、共享依赖、CI、任务书分支均未改动。

> 这是**离线合成原型**：回执、费率、预算与任务名全部为自建匿名数据，仅使用 Python 标准库，不联网、不调用真实模型/供应商、不接触真实凭据、聊天或生产服务。结果**不能**当作生产可用结论；真实接入状态为「待验收」。
>
> Fix01 整改（PR #15 独立深审 HOLD 项）：费用改为 10^-12 货币单位整数累计，`usage.input_tokens` 参与一致性校验与冲突判定，坏行不再中断批次；复验见 `ACCEPTANCE.md` §8。

## 1. 目标

输入模拟调用回执 JSONL 与带生效时间的费率表，按 `UTC 日期 × 任务 × 模型` 输出：

- 用量：缓存命中输入、缓存未命中输入、输出与总输入（**总输入含缓存**：`total_input_tokens = cache_hit_input_tokens + cache_miss_input_tokens`）；
- 已知费用：按币种分别合计的精确 `Decimal` 金额（字符串输出，无浮点误差、无科学计数法）；
- 未知费用条数：按原因计数，未知不填零、不猜测、不计入已知费用；
- 预算预警：只展示（`advisory_only=true`、`service_stopped=false`），不停止处理、不丢弃任何回执。

## 2. 最小运行命令

在仓库根目录执行（仅需 Python 3.10+ 标准库，无第三方依赖）：

```sh
# 一条命令复验：运行全部正反例验收测试（退出码 0 表示全过）
python -X utf8 -m experiments.exp02_usage_ledger.verify

# 用默认合成样例输出 JSON 账单
python -X utf8 -m experiments.exp02_usage_ledger.cli

# 人类可读账单（含预算预警与问题清单）
python -X utf8 -m experiments.exp02_usage_ledger.cli --format text

# 指定输入/输出文件
python -X utf8 -m experiments.exp02_usage_ledger.cli \
  --receipts experiments/exp02_usage_ledger/samples/receipts.jsonl \
  --rates experiments/exp02_usage_ledger/samples/rates.json \
  --budgets experiments/exp02_usage_ledger/samples/budgets.json \
  --format json --output /tmp/exp02_bill.json

# 等价的标准测试入口
python -X utf8 -m unittest experiments.exp02_usage_ledger.test_usage_ledger -v
```

Windows 终端若出现中文编码问题，保留 `-X utf8`。`--no-budgets` 可关闭预算表；省略 `--budgets` 时默认使用样例预算表。退出码：`0` 表示已产出账单（未知费用、冲突、非法行均记录在报告内，不中断）；`2` 表示命令行、文件读取、费率表或预算表非法。

## 3. 目录结构

| 文件 | 作用 |
| --- | --- |
| `__init__.py` | 包标记（空文件） |
| `usage_ledger.py` | 核心原型：回执/费率/预算解析与校验、`Decimal` 计费、按调用 ID 去重与冲突检测、聚合、预算预警、文本渲染 |
| `cli.py` | 命令行入口：默认读取 `samples/`，支持 `--format json\|text`、`--output`、`--no-budgets` |
| `verify.py` | 一条命令验收入口，打印环境与逐项结果 |
| `test_usage_ledger.py` | 70 个正向/反向验收测试（`unittest`，仅标准库；含 Fix01 追加的 14 项） |
| `samples/receipts.jsonl` | 13 行合成回执：覆盖跨日换价、缓存缺失、无 usage、零费率、重放、冲突、失败调用、多币种、无费率 |
| `samples/rates.json` | 虚构费率表：4 个匿名模型、CNY/USD/JPY、含跨日生效窗口与未生效窗口 |
| `samples/budgets.json` | 合成预算：task-report 超额、task-ingest 未超额 |
| `samples/expected_bill.json` | 样例账单快照，测试逐字段比对，亦可用于手算复核 |
| `README.md` | 本文件 |
| `ACCEPTANCE.md` | 验收记录：环境、完整命令、预期与实际、失败样本、未验证项、接入建议 |

## 4. 输入

### 4.1 回执 JSONL `receipts.jsonl`

每行一个 JSON 对象，空行跳过。只按白名单读取以下字段，**其它字段（如提示词、原始响应、延迟）一律忽略且不出现在输出中**：

| 字段 | 必填 | 规则 |
| --- | --- | --- |
| `call_id` | 是 | 调用 ID，匹配 `[A-Za-z0-9._:-]{1,128}`；去重键 |
| `task_id` | 是 | 任务 ID，同一规则 |
| `model` | 是 | 模型匿名别名，同一规则 |
| `timestamp` | 是 | ISO 8601 且**必须带时区**；统一折算为 UTC 后取日期分桶、匹配费率 |
| `status` | 是 | `success` 或 `failed` |
| `usage` | 否 | 对象或 `null`；省略、`null`、`{}` 均视为“无 usage” |
| `usage.cache_hit_input_tokens` | 完整 usage 必填 | 非负整数（拒绝布尔/浮点/字符串/负数/≥2^60） |
| `usage.cache_miss_input_tokens` | 完整 usage 必填 | 同上 |
| `usage.output_tokens` | 完整 usage 必填 | 同上 |
| `usage.input_tokens` | 否 | 仅作一致性校验：若 `cache_hit_input_tokens` 与 `cache_miss_input_tokens` 均存在，必须等于二者之和（无论 `output_tokens` 是否存在），否则整行判非法；缓存字段不完整时保留原值仅用于同 `call_id` 冲突判定，不用于反推缓存拆分 |

- 任一行 JSON 解析失败（含超大整数触发 Python 整数转换上限）、缺必填字段、ID/时间/状态/usage 类型非法、时间戳转 UTC 溢出，或不满足 `input_tokens` 一致性校验：进入 `issues` 的 `invalid_receipt`（含行号与原因），计入 `totals.invalid_lines`，不进入任何桶、不进入 `calls_total`，**不会静默跳过**，也不会中断后续行的核算；`reason` 只描述原因，不回显原始行内容或时间戳。
- `usage` 是白名单：未识别的 usage 子字段被忽略；非空 `usage` 缺少任一必填字段时，该回执仍归属桶，但计为**未知费用**，不推导缺失字段（即使给了 `input_tokens` 也不反推缓存拆分）。

### 4.2 费率表 `rates.json`

```json
{
  "rates": [
    {
      "model": "synth-alpha",
      "currency": "CNY",
      "effective_from": "2026-03-01T00:00:00Z",
      "effective_to": "2026-03-02T00:00:00Z",
      "cache_hit_input_per_million": "0.10",
      "cache_miss_input_per_million": "1.00",
      "output_per_million": "2.00"
    }
  ]
}
```

- 生效窗口为左闭右开 `[effective_from, effective_to)`；`effective_to` 可省略表示无上界；`effective_from`/`effective_to` 支持带时区 ISO 8601，或纯日期 `YYYY-MM-DD`（按当天 `00:00:00Z` 解释）。
- 同一模型的生效窗口**不允许重叠**（配置加载即拒绝）；同一模型可按窗口切换币种。
- 单价单位为“每百万 token”，必须是十进制字符串或非负整数，拒绝 JSON 浮点数，最多 6 位小数、不超过 1e9；`currency` 为 3 位大写字母。
- 计费公式：`cost = (cache_hit × hit_rate + cache_miss × miss_rate + output × output_rate) / 1_000_000`。实现上把单价按 10^6 放大为整数，`token × 放大单价` 即 10^-12 货币单位的整数金额；单笔、分桶、总计与预算比较全程整数精确累计（预算按精确十进制整数比较），不依赖调用方 `Decimal` 上下文精度，也不修改全局上下文；不四舍五入。
- 费率表非法（JSON 损坏、缺字段、未知字段、浮点单价、超大整数、窗口时间转 UTC 溢出、窗口重叠等）直接报错退出（退出码 2），整表拒绝且不产出账单。

### 4.3 预算表 `budgets.json`（可选）

```json
{"budgets": [{"task_id": "task-report", "currency": "CNY", "limit": "0.01"}]}
```

- `limit` 为非负十进制字符串/整数（最多 6 位小数）；同一 `(task_id, currency)` 不允许重复。
- 预算只比较该任务在**该币种**下的已知费用合计；`已知费用 > limit` 记为 `exceeded`，相等或更低为 `ok`。
- 预警只写入 `budget_alerts`（含 `advisory_only=true`、`service_stopped=false`），不改变任何回执的处理结果。

## 5. 输出

`build_ledger()` 返回可 JSON 序列化的报告：

```json
{
  "schema_version": "exp02.usage_ledger.v1",
  "total_input_semantics": "cache_inclusive: total_input_tokens = cache_hit_input_tokens + cache_miss_input_tokens",
  "buckets": [
    {
      "date": "2026-03-01", "task_id": "task-report", "model": "synth-alpha",
      "calls_total": 3, "known_cost_calls": 2, "unknown_cost_calls": 0,
      "failed_no_usage_calls": 1, "usage_calls": 2, "duplicate_replays": 1,
      "usage": {"cache_hit_input_tokens": 1000, "cache_miss_input_tokens": 6000,
                "output_tokens": 1500, "total_input_tokens": 7000},
      "known_cost": {"CNY": "0.0091"},
      "unknown_reasons": {}
    }
  ],
  "totals": {"calls_total": 11, "known_cost_calls": 6, "unknown_cost_calls": 4,
             "failed_no_usage_calls": 1, "usage_calls": 7, "duplicate_replays": 1,
             "invalid_lines": 0,
             "usage": {"cache_hit_input_tokens": 3600, "cache_miss_input_tokens": 14400,
                       "output_tokens": 3250, "total_input_tokens": 18000},
             "known_cost": {"CNY": "0.0203", "JPY": "0", "USD": "0.00255"},
             "unknown_reasons": {"cache_fields_missing": 1, "conflicting_replay": 1,
                                 "rate_missing": 1, "usage_missing": 1}},
  "budget_alerts": [
    {"task_id": "task-ingest", "currency": "CNY", "limit": "1", "known_cost": "0.001",
     "unknown_cost_calls": 4, "status": "ok", "advisory_only": true, "service_stopped": false},
    {"task_id": "task-report", "currency": "CNY", "limit": "0.01", "known_cost": "0.0193",
     "unknown_cost_calls": 0, "status": "exceeded", "advisory_only": true, "service_stopped": false}
  ],
  "issues": []
}
```

### 5.1 桶字段与口径

- 分桶键：`(UTC 日期, task_id, model)`，按日期、任务、模型字典序排序。
- **总输入口径**：`total_input_tokens = cache_hit_input_tokens + cache_miss_input_tokens`（**包含缓存命中**，无重复计数）；输出在 `total_input_semantics` 字段中显式声明。
- `calls_total = known_cost_calls + unknown_cost_calls + failed_no_usage_calls`。
- `usage` 与 `usage_calls` 只汇总**usage 完整且未冲突**的回执；其中即使因缺少生效费率而费用未知，其完整 usage 仍计入用量。usage 缺失/缓存字段缺失/冲突的回执不进入用量汇总（不填零）。
- `known_cost`：`{币种: 精确十进制字符串}`，不同币种分别合计、互不换算；零费率是**已知 0**（例如 `{"JPY": "0"}` 且 `known_cost_calls=1`）；没有任何已知费用时为空对象 `{}`。
- `duplicate_replays`：同一 `call_id` 的精确重放次数（重复行数，首条计 1 次调用）；精确比较的语义字段为 `task_id`、`model`、UTC 时间点、`status`、`usage` 三字段，以及缓存拆分缺失时保留的 `usage.input_tokens`，忽略未知额外字段、JSON 键顺序与等价时区写法。完整 usage 的 `input_tokens` 若等于 `cache_hit + cache_miss` 会被归一化忽略，因此“有等价总数”与“无总数”的完整回执仍视为同一回执可去重。
- 未知费用原因 `unknown_reasons`：

| 原因 | 触发条件 | 是否计入用量 | 已知费用 |
| --- | --- | --- | --- |
| `usage_missing` | `success` 且 usage 省略/`null`/`{}` | 否 | 不填零 |
| `cache_fields_missing` | 有 usage 但缺 `cache_hit_input_tokens` 或 `cache_miss_input_tokens`（不从 `input_tokens` 反推） | 否 | 不填零 |
| `output_missing` | 有 usage 且缓存字段齐全但缺 `output_tokens` | 否 | 不填零 |
| `rate_missing` | 该模型在回执 UTC 时间点没有生效费率窗口 | 是（完整 usage） | 不填零 |
| `conflicting_replay` | 同一 `call_id` 出现内容不同的回执（任意语义字段不同，含数值冲突） | 否 | 不填零 |

- **冲突**：同一 `call_id` 的多条回执只要有任何语义字段不同（含缓存字段缺失时 `usage.input_tokens` 不同），整组不做计费/不取第一条的值；`call_id` 只计 1 次调用并归入**首次出现**的桶，记 1 条 `conflicting_replay`，并在 `issues` 中输出 `conflict`（记录 `lines` 与差异字段名，不回显数值/原文；差异字段可能包含 `usage.input_tokens`）。冲突行不重复计 `duplicate_replays`。
- **同任务多次尝试**：使用不同 `call_id` 的回执天然各自计费；同一 `call_id` 的重复行才视为重放去重。
- **失败调用策略**：`status=failed` 且没有 usage 的回执记为 `failed_no_usage_calls`（非计费、非未知，单独显式计数，`known_cost` 不填零）；`failed` 但供应商报告了完整 usage 的回执照常计费并计入用量；`failed` 且 usage 不完整计为未知费用。这是本原型的显式约定，真实计费需按供应商合同复核。
- 费用输出均为精确十进制字符串（最多 12 位小数，因为费率最多 6 位小数再除以 10^6），由 10^-12 货币单位整数渲染，尾随零去除、零为 `"0"`，无科学计数法、无四舍五入、不依赖 `Decimal` 上下文精度。

### 5.2 `issues`

- `invalid_receipt`：`line`（1 起始行号）、`reason`（不含原始行内容）。
- `conflict`：`call_id`、`lines`、`fields`（差异字段名，含可能的 `usage.input_tokens`）、首次归属的 `date`/`task_id`/`model`。
- `unknown_cost`：`call_id`、`reason`、归属 `date`/`task_id`/`model`。
- 输出不包含提示词、原始响应或其它额外字段。

## 6. 合成样例与可手算账单

`python -X utf8 -m experiments.exp02_usage_ledger.cli --format text` 的实际账单摘要：

| 日期 (UTC) | 任务 | 模型 | 调用/已知/未知/失败无usage | 重放 | 用量 (hit / miss / total_input / output) | 已知费用 |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-03-01 | task-report | synth-alpha | 3 / 2 / 0 / 1 | 1 | 1000 / 6000 / 7000 / 1500 | CNY 0.0091 |
| 2026-03-02 | task-report | synth-alpha | 1 / 1 / 0 / 0 | 0 | 1000 / 4000 / 5000 / 500 | CNY 0.0102 |
| 2026-03-01 | task-report | synth-beta | 1 / 1 / 0 / 0 | 0 | 1000 / 2000 / 3000 / 1000 | USD 0.00255 |
| 2026-03-01 | task-report | synth-zero | 1 / 1 / 0 / 0 | 0 | 100 / 900 / 1000 / 200 | JPY 0 |
| 2026-03-01 | task-ingest | synth-alpha | 4 / 1 / 3 / 0 | 0 | 0 / 1000 / 1000 / 0 | CNY 0.001 |
| 2026-03-01 | task-ingest | synth-later | 1 / 0 / 1 / 0 | 0 | 500 / 500 / 1000 / 50 | 无（未知） |

费率与手算（公式：`(hit×hit价 + miss×miss价 + output×output价) / 1_000_000`）：

- `synth-alpha` CNY：2026-03-01 窗口（hit `0.10`、miss `1.00`、output `2.00`），2026-03-02 起（`0.20` / `2.00` / `4.00`）。
- `synth-beta` USD：hit `0.05`、miss `0.50`、output `1.50`。`synth-zero` JPY：全 `0`。`synth-later` CNY：2026-03-05 才生效。

| 回执 | 手算过程 | 结果 |
| --- | --- | --- |
| `c-report-1`（2026-03-01，alpha） | `(1000×0.10 + 4000×1.00 + 500×2.00)/1e6 = 5100/1e6` | CNY 0.0051 |
| `c-report-1` 重复行 | 同一 `call_id` 精确重放，只计一次，`duplicate_replays=1` | 不重复计费 |
| `c-report-2-attempt1`（failed 无 usage） | 非计费失败，`failed_no_usage_calls=1`，费用不填零也不计未知 | — |
| `c-report-2-attempt2`（同任务第 2 次尝试） | `(0×0.10 + 2000×1.00 + 1000×2.00)/1e6 = 4000/1e6` | CNY 0.004 |
| `c-report-nextday`（2026-03-02 00:00:00Z，换价） | `(1000×0.20 + 4000×2.00 + 500×4.00)/1e6 = 10200/1e6` | CNY 0.0102 |
| `c-beta-1`（2026-03-01，beta，USD） | `(1000×0.05 + 2000×0.50 + 1000×1.50)/1e6 = 2550/1e6` | USD 0.00255 |
| `c-zero-1`（synth-zero，JPY 全零） | `(100×0 + 900×0 + 200×0)/1e6` | JPY 0（已知零，非未知） |
| `c-cache-missing` | usage 缺 `cache_miss_input_tokens` → `cache_fields_missing`，不推导、不填零 | 未知 1 |
| `c-no-usage` | success 无 usage → `usage_missing` | 未知 1 |
| `c-conflict` | 同 `call_id` 第 10/11 行 `output_tokens` 100 vs 200 → 数值冲突，只计 1 次调用、不取任一行、不计用量 | 未知 1 |
| `c-failed-billed`（failed 但带完整 usage） | `(0×0.10 + 1000×1.00 + 0×2.00)/1e6 = 1000/1e6` | CNY 0.001 |
| `c-rate-missing`（synth-later 2026-03-01） | 费率 2026-03-05 才生效 → `rate_missing`；完整 usage 仍计入 500/500/50 | 未知 1 |

合计：`calls_total = 11 = known 6 + unknown 4 + failed_no_usage 1`；用量 `hit=3600`、`miss=14400`、`total_input=18000`、`output=3250`；已知费用 `CNY=0.0091+0.0102+0.001=0.0203`、`USD=0.00255`、`JPY=0`（**分币种，不跨币种相加**）；未知原因各 1（`cache_fields_missing`、`conflicting_replay`、`rate_missing`、`usage_missing`）。

预算预警：`task-report/CNY` 已知费用 `0.0193 > 0.01` → `exceeded`；`task-ingest/CNY` 已知 `0.001 ≤ 1` → `ok`。两者均 `advisory_only=true`、`service_stopped=false`，全部 11 次调用（含第 2 条之后的所有回执与未知费用条目）照常入账。

完整 JSON 快照见 `samples/expected_bill.json`，测试逐字段比对并另做手算断言。

## 7. 边界与未做事项

- 仅离线合成数据与本地计算；未接入任何真实供应商回执格式、真实定价、汇率换算、税费、折扣、退款、免费额度或账单对账。
- 失败调用按上文显式约定处理（无 usage 视为非计费、有完整 usage 照常计费、部分 usage 计未知）；真实合同可能不同，接入前必须确认。
- 金额不四舍五入，费率单价上限 6 位小数、每币种分别合计；不提供跨币种折算，也不提供发票级舍入策略。金额累计不依赖调用方 `Decimal` 精度，但输出精度固定为 10^-12 货币单位。
- 非法行（含时间戳 UTC 溢出、JSON 超大整数）逐行报告并继续核算；不会因单行坏数据中断整批，也不会回显原始内容。
- 用量仅汇总完整且未冲突的 usage；缓存拆分缺失时不从总输入反推、不部分入账，避免把未知摊成已知。
- 冲突按首次出现的桶归属并只记一次未知；不尝试合并或仲裁冲突值；状态保存在单次运行内存中，不写数据库、不做幂等持久化。
- 预算只读展示、不拦截、不降级、不停服务；不实现通知推送、历史预算累计或跨运行预算。
- 未做高并发/大文件流式/持久化/UI/常驻服务；样例为小规模离线验证。
- 本机实测 Python 3.10.11；仓库目标 Python 3.12 与根测试套件（pytest/mypy/ruff）未在本机运行（见 `ACCEPTANCE.md`）。
- 真实验收状态：**待验收**。

## 8. 移除办法

- 删除整个目录 `experiments/exp02_usage_ledger/` 即可；无共享依赖、无根配置改动、无数据库/外部状态需要清理。
- 若已提交，使用 `git revert <commit>` 或在独立分支丢弃该提交；不影响 `src/`、`tests/`、CI 或其他外围任务分支。
- 回滚风险：仅新增本目录文件，零。

## 9. 建议接入点（仅提案，本单未改）

1. **核算服务/领域端口**：在 `src/cyrene_mind/application/` 增加用量核算端口（输入回执流 + 版本化费率表 + 预算配置，输出账单报告），把本目录 `usage_ledger.py` 作为纯函数参考实现移植或封装。
2. **回执适配器**：由接入层把供应商响应映射为白名单字段（`call_id`、`task_id`、`model`、UTC 时间、状态、三项 usage），不落提示词/原始响应；沿用本原型的显式失败与 unknown 原因码。
3. **费率与预算存储**：费率按 `(model, effective_from, effective_to, currency)` 版本化只读仓库；预算作为展示型告警事件发出，不进入拦截链路。
4. **审计接入**：`issues` 与 `budget_alerts` 可作为观测事件写入现有日志/审计通道；冲突与未知费用不自动重试或改价，进入人工复核。
5. **测试夹具**：将 `samples/` 作为 `tests/` 或 `eval/` 的合成回归夹具；接入真实供应商前需补充真实回执字段契约测试、舍入/税费策略与跨运行幂等持久化验证。
