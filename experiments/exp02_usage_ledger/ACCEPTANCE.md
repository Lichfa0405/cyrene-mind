# EXP-02 验收记录

- 记录日期：2026-12-27（UTC）
- 任务书：[`brief/exp-02-usage-ledger`](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-02-usage-ledger)
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`
- 开发分支：`agent/external/exp-02-usage-ledger`
- 交付目录：`experiments/exp02_usage_ledger/`（仅新增本目录，共 11 个文件）
- 状态口径：本地合成数据与离线计算**实测通过**（56/56）；真实供应商回执/真实计费/生产接入**未验证（待验收）**

## 1. 环境

| 项 | 值 |
| --- | --- |
| OS | Windows 10.0.26100（`platform.platform()` = `Windows-10-10.0.26100-SP0`） |
| Python | 3.10.11（64-bit），仅标准库，无第三方依赖 |
| Git | 2.52.0.windows.1 |
| 运行方式 | 离线；未访问真实网络、真实模型、真实凭据、真实聊天或生产服务 |
| 目录搭建 | 通过 GitHub API 读取任务书分支；本机 Git 端口访问 GitHub 被重置，使用本地基线 `e053e33…` 的 commit/tree 建独立 worktree 与分支 `agent/external/exp-02-usage-ledger`；未改动任务书分支或主仓其它目录 |
| 目标版本差异 | 仓库 `pyproject.toml` 要求 Python ≥3.12；本机仅有 3.10.11，实验代码保持 3.10+ 标准库兼容；**未在 3.12 上运行**（列入未验证项） |
| 根测试/静态检查 | 本机无 pytest/mypy/ruff 且无 Python 3.12，未运行根测试套件与 `mypy src`/`ruff`；本单仅新增独立实验目录，根测试路径不受影响（未验证项） |

## 2. 实测 / 模拟 / 估算的区分

| 类别 | 内容 |
| --- | --- |
| **实测** | 本机实际执行了下列命令：`unittest` 共 56 项全部通过（0 失败 0 错误 0 跳过）；样例 CLI 输出与 `samples/expected_bill.json` 逐字段一致；手算断言覆盖跨日换价及边界、UTC 日期/时区、缓存字段缺失、无 usage、零费率、精确 Decimal、缺费率、多币种、重复回放、同 ID 数值/非数值冲突、失败调用三种情形、总输入含缓存、输入总数不一致、非法 token、额外字段不落账、预算超额仅告警、预算非法配置、非法回执/坏 JSON 行、排序确定性、CLI 退出码与文本输出。 |
| **模拟** | 全部回执、费率、预算、任务/模型名与账单均为本地自建合成数据；没有任何真实 HTTP/模型/供应商调用；跨日换价、缓存缺失、重放、冲突、失败调用等场景由合成 JSONL 模拟。 |
| **估算** | 费率（如 `0.10/1.00/2.00` CNY 每百万 token、USD、JPY 零费率）均为虚构样例，不代表任何真实价格；样例预算阈值也是虚构；未做汇率换算。 |

## 3. 完整命令与实际结果

所有命令均在仓库根目录（`cyrene-usage-ledger/`）执行。

### 3.1 一条命令复验

```sh
python -X utf8 -m experiments.exp02_usage_ledger.verify
```

预期：退出码 0，56 项 `ok`，汇总无失败/错误/跳过。
实际（退出码 0；`python=3.10.11 platform=Windows-10-10.0.26100-SP0`）：

```text
EXP-02 usage ledger acceptance (synthetic local data, offline)
python=3.10.11 platform=Windows-10-10.0.26100-SP0
Ran 56 tests in 0.697s

OK
EXP-02 usage ledger acceptance (synthetic local data, offline)
python=3.10.11 platform=Windows-10-10.0.26100-SP0
summary: total=56 failures=0 errors=0 skipped=0
```

（说明：`unittest.TextTestRunner` 写 stderr，汇总写 stdout，重定向合并时可能先看到测试结果；退出码 0。）

测试分布：`SampleBillTests` 14、`PricingTests` 12、`DedupeTests` 7、`UsageSemanticsTests` 11、`BudgetTests` 6、`RobustnessTests` 6，共 56。

### 3.2 等价标准测试入口

```sh
python -X utf8 -m unittest experiments.exp02_usage_ledger.test_usage_ledger -v
```

预期与实际：退出码 0，`Ran 56 tests in 0.597s` / `OK`（逐项 `ok`）。

### 3.3 样例账单（人类可读）

```sh
python -X utf8 -m experiments.exp02_usage_ledger.cli --format text
```

预期：退出码 0；6 个桶、11 次调用（已知 6/未知 4/失败无 usage 1）、1 次重放、3 个币种分列、2 条预算预警（task-report 超额）、4 条 issue。
实际（节选，完整 50 行可用命令复现）：与 README 第 6 节手算表一致：

```text
[2026-03-01] task-ingest / synth-alpha
  calls=4 known=1 unknown=3 failed_no_usage=0 usage_calls=1 replays=0
  usage cache_hit=0 cache_miss=1000 total_input=1000 output=0
  known_cost CNY=0.001
  unknown_reasons cache_fields_missing=1 conflicting_replay=1 usage_missing=1
...
TOTALS calls=11 known=6 unknown=4 failed_no_usage=1 usage_calls=7 replays=1 invalid_lines=0
  usage cache_hit=3600 cache_miss=14400 total_input=18000 output=3250
  known_cost CNY=0.0203 JPY=0 USD=0.00255
  unknown_reasons cache_fields_missing=1 conflicting_replay=1 rate_missing=1 usage_missing=1

BUDGET ALERTS (display only; service is never stopped)
  task-ingest CNY: known=0.001 limit=1 status=ok unknown_calls=4 advisory_only=true service_stopped=false
  task-report CNY: known=0.0193 limit=0.01 status=exceeded unknown_calls=0 advisory_only=true service_stopped=false

ISSUES 4
  unknown_cost call_id=c-cache-missing reason=cache_fields_missing bucket=2026-03-01/task-ingest/synth-alpha
  unknown_cost call_id=c-no-usage reason=usage_missing bucket=2026-03-01/task-ingest/synth-alpha
  conflict call_id=c-conflict lines=[10, 11] fields=['usage.output_tokens']
  unknown_cost call_id=c-rate-missing reason=rate_missing bucket=2026-03-01/task-ingest/synth-later
```

### 3.4 样例账单 JSON 快照对比

```sh
python -X utf8 -m experiments.exp02_usage_ledger.cli --output /tmp/exp02_bill.json
```

预期与实际：退出码 0；输出与 `experiments/exp02_usage_ledger/samples/expected_bill.json` 解析后相等（`snapshot_equal True`，且 `test_cli_json_matches_expected_snapshot` 通过）。

### 3.5 退出码 2 的非法配置

预期：缺失回执文件或损坏费率 JSON 时 stderr 输出 `error: ...`、退出码 2、不产出账单。实际：`test_cli_errors_return_exit_code_two` 通过（缺失回执文件、损坏费率 JSON 均返回 2）。

## 4. 失败样本与验收项对照

| 验收项 | 样本/测试证据 | 预期与实际 |
| --- | --- | --- |
| 跨日换价 | 样例 `c-report-1`（03-01 旧价）与 `c-report-nextday`（03-02T00:00:00Z 新价）；`test_cross_day_rate_change_and_exact_boundary` | 03-01 为 CNY 0.0091，03-02 为 CNY 0.0102；边界左闭右开，通过 |
| 缓存字段缺失 | 样例第 8 行 `c-cache-missing`（缺 `cache_miss_input_tokens`）；`test_cache_fields_missing_is_unknown_and_never_derived`（含给 `input_tokens` 也不反推）；`test_cache_field_null_value_is_invalid_receipt` | 未知 1（`cache_fields_missing`），不填零；null 值判非法行；通过 |
| 供应商未给 usage | 样例第 9 行 `c-no-usage`；`test_success_missing_usage_is_unknown_not_zero`（省略/null/空对象） | 未知 1（`usage_missing`），`known_cost {}`；通过 |
| 零费率 | 样例 `c-zero-1`（synth-zero JPY 全 0）；`test_zero_rate_is_known_zero_not_unknown` | `known_cost {"JPY":"0"}`、`known_cost_calls=1`、未知 0；通过 |
| 重复回执 | 样例第 1/2 行同一 `c-report-1`；`test_exact_replay_is_counted_once`、`test_reordered_keys_replay_is_same_receipt`、`test_offset_representation_replay_is_duplicate` | 只计 1 次、`duplicate_replays=1`（三连重放为 2）；键序/时区等价写法视为同一回执；通过 |
| 同 ID 数值冲突 | 样例第 10/11 行 `c-conflict`（`output_tokens` 100 vs 200）；`test_same_call_id_numeric_conflict_is_unknown_once`、`test_conflict_with_repeated_payload_is_not_replay`、`test_conflict_attribution_uses_first_seen_bucket`、`test_conflict_on_non_numeric_fields` | 该 `call_id` 只计 1 次调用、未知 1（`conflicting_replay`）、不计用量/费用、`issues` 记录差异字段；通过 |
| 失败调用 | 样例第 3 行 `c-report-2-attempt1`（failed 无 usage）、第 12 行 `c-failed-billed`（failed 带完整 usage）；`test_failed_without_usage_is_non_billable_not_unknown`、`test_failed_with_complete_usage_is_billed`、`test_failed_with_partial_usage_is_unknown` | 无 usage 失败单列 `failed_no_usage_calls` 不计费不计未知；带完整 usage 照常计费（CNY 0.001）；部分 usage 计未知；通过 |
| 同任务多次尝试 | 样例 `c-report-2-attempt1` 与 `c-report-2-attempt2`（不同调用 ID）；`test_same_task_multiple_attempts_are_distinct_calls` | 两次尝试分别计数；通过 |
| 总输入是否含缓存 | `test_total_input_is_cache_inclusive`、样例桶 `total_input_tokens = hit + miss` | 显式 `cache_inclusive`；总输入 7000 = 1000+6000；通过 |
| 不同币种分别合计 | 样例 CNY/USD/JPY；`test_currencies_are_summed_separately`、`test_budget_only_counts_known_cost_in_its_currency` | `known_cost` 按币种分列，无跨币种相加；通过 |
| 未知不得填零 | 样例 `synth-later` 桶 `known_cost {}`、未知 4；`test_missing_rate_gap_keeps_usage_but_marks_unknown`、`test_output_missing_is_unknown` | 未知只计数并保留原因，`known_cost` 为空；通过 |
| 预算预警只展示不停服务 | 样例 `task-report` 超额后仍有全部回执；`test_exceeded_budget_is_advisory_and_never_stops`、`test_zero_limit_and_zero_cost` | `status=exceeded`、`advisory_only=true`、`service_stopped=false`，所有回执照常入账；通过 |
| 非法输入不静默 | `test_malformed_json_line_is_reported_not_swallowed`、`test_invalid_receipt_shapes_are_reported`、`test_invalid_token_values_are_rejected`、`test_input_tokens_mismatch_is_invalid_receipt`、`test_invalid_budget_documents_rejected`、`test_rate_table_rejects_overlap`、`test_rate_table_rejects_invalid_entries` | 非法行/配置显式报错或记 `invalid_receipt`，不崩溃、不吞掉；通过 |
| 隐私最小化 | `test_extra_fields_are_ignored_and_not_persisted` | 提示词/原始响应/延迟等额外字段不进入输出；通过 |
| 排序与确定性 | `test_bucket_and_currency_ordering_is_deterministic`、快照逐字段一致 | 桶按日期/任务/模型、币种/原因按键排序；通过 |

典型失败样本输入与输出：

```jsonl
{"call_id":"c-conflict","task_id":"task-ingest","model":"synth-alpha","timestamp":"2026-03-01T14:02:00Z","status":"success","usage":{"cache_hit_input_tokens":100,"cache_miss_input_tokens":100,"output_tokens":100}}
{"call_id":"c-conflict","task_id":"task-ingest","model":"synth-alpha","timestamp":"2026-03-01T14:02:00Z","status":"success","usage":{"cache_hit_input_tokens":100,"cache_miss_input_tokens":100,"output_tokens":200}}
```

实际：`unknown_cost_calls` +1、`unknown_reasons.conflicting_replay=1`、`known_cost {}`、`issues` 增加 `{"kind":"conflict","call_id":"c-conflict","lines":[10,11],"fields":["usage.output_tokens"],...}`。

```jsonl
{"call_id":"c-cache-missing","task_id":"task-ingest","model":"synth-alpha","timestamp":"2026-03-01T14:00:00Z","status":"success","usage":{"cache_hit_input_tokens":100,"output_tokens":50}}
```

实际：`unknown_reasons.cache_fields_missing=1`，该回执 usage 不计入用量，费用不填零。

## 5. 未验证项与限制

- 未在 Python 3.12 运行；未运行根仓库 `pytest`/`mypy src`/`ruff`（本机缺 dev 依赖与 3.12；本单只新增 `experiments/exp02_usage_ledger/`，未修改根配置/共享依赖/CI）。
- 未接入真实供应商回执字段（真实字段名、嵌套结构、流式/异步回执、重试与取消回执均未验证）；当前只接受本原型白名单 schema。
- 失败调用“无 usage 视为非计费”为本原型显式约定，未与任何真实供应商合同核对；真实账单可能有最低消费、失败扣费、缓存写入费、批处理折扣、税费、退款与舍入规则，均未实现。
- 未实现跨币种折算、汇率、发票舍入、持久化/幂等存储、跨运行预算累计、告警推送、高并发与大文件流式处理；当前单进程内存原型。
- `timestamp` 以 UTC 日期分桶与匹配费率；本地时区账单口径未实现。
- Git 推送与 Draft PR：本机 Git 端口访问 GitHub 被网络重置且本地无远程与凭据，因此本地基线提交基于 `e053e33…`；随后通过 GitHub 连接器创建独立分支 `agent/external/exp-02-usage-ledger`（由连接器基于当前 `main` 创建并推送本目录 11 个文件，PR 仅新增本目录）并向 `main` 开 Draft PR，标题以 `[EXP-02]` 开头、附本单链接；未修改任务书分支、未合并 `main`。分支/PR 编号与本地提交 SHA 见交付回复；同时保留基于固定提交的本地补丁与目录压缩包。

## 6. 建议接入点（仅提案，本单未实施）

1. **应用层端口**：在 `src/cyrene_mind/application/` 增加用量核算端口，复用本目录 `usage_ledger.py` 的纯函数逻辑（回执流 + 版本化费率 + 预算配置 → 账单）。
2. **回执适配器**：接入层把供应商响应映射为白名单字段，不保存提示词/原始响应；未知 usage 保留原因码，不填零。
3. **费率仓库**：按 `(model, effective_from, effective_to, currency)` 版本化只读存储，加载时拒绝重叠窗口与非法单价。
4. **审计与告警**：`issues`、`budget_alerts` 作为观测/审计事件；预算只展示不拦截；冲突与未知费用进入人工复核。
5. **测试夹具**：`samples/` 作为 `tests/` 或 `eval/` 合成回归夹具；真实接入前补充供应商契约、舍入/税费与持久化幂等测试。

## 7. 变更范围核对与回滚

```sh
git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD
git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD
```

预期：`diff --check` 无输出（退出码 0）；`name-only` 仅列出 `experiments/exp02_usage_ledger/` 下 11 个新增文件（无其它目录改动）。
实际：`git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD` 无输出（退出码 0）；`git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD` 恰好列出本目录 11 个新增文件（`ACCEPTANCE.md`、`README.md`、`__init__.py`、`cli.py`、`samples/budgets.json`、`samples/expected_bill.json`、`samples/rates.json`、`samples/receipts.jsonl`、`test_usage_ledger.py`、`usage_ledger.py`、`verify.py`），无其它目录改动。实现提交 SHA：`2e13032`；验收文档补充提交 SHA 见交付回复。

回滚/移除：删除整个目录 `experiments/exp02_usage_ledger/` 或在独立分支丢弃对应提交即可；无共享依赖、无根配置改动、无数据库/外部状态，回滚风险为零。
