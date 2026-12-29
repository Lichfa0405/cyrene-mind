# EXP-03 验收记录

- 记录日期：2026-12-28（UTC；含 EXP-03-Fix01 追加记录）
- 任务书：[`brief/exp-03-agent-catalog`](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-03-agent-catalog)（提交 `21e57c341cb5b1daedf0713fdaf525127edc0a3e`）
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`
- 开发分支：`agent/external/exp-03-agent-catalog`
- 交付目录：`experiments/exp03_agent_catalog/`（仅新增本目录，共 17 个文件：代码 5、合成样例与快照 10、文档 2；`__pycache__` 由 `.gitignore` 忽略）
- 状态口径：本地合成数据与离线计算**实测通过**（90/90，含 Fix01 回归）；Ruff 0.17.6 本目录检查 **All checks passed**；真实平台/模型/额度/授权接入**未验证（待验收）**

**实际开发基线与当前 main 的关系**

- 任务书固定基线 `e053e330fcfae5580cab304b16649bc54560533d` 是当前 `main` 的祖先（无分叉）：本次交付时 `main` 为 `22c6c22e629b8749a9f0d692b48d3ca90fc1a0d9`，比 `e053e33` 多 11 个提交（含 PR #13 仓库归属重构与若干 docs 变更，均为本单未触碰的主仓文件）。
- 本地开发提交 `24fa572db9198afe4a4c5a73015df1d7690a1314` 直接基于 `e053e33`（父提交即 `e053e33`），仅新增本目录 17 个文件。
- 因本机 Git 推送凭据不可用，远端分支 `agent/external/exp-03-agent-catalog` 由 GitHub 连接器从当时的 `main`（`22c6c22`）创建并追加提交；远端分支历史包含 `main` 相对 `e053e33` 的 11 个提交，但本单未改动其中任何文件，PR 相对 `main` 的 diff 仅包含 `experiments/exp03_agent_catalog/`。

## 1. 环境

| 项 | 值 |
| --- | --- |
| OS | Windows 10.0.26100（`platform.platform()` = `Windows-10-10.0.26100-SP0`） |
| Python | 3.10.11（64-bit），仅标准库，无第三方依赖 |
| Git | 2.52.0.windows.1 |
| 运行方式 | 离线；未访问真实模型/平台/凭据/聊天/生产服务；除公开仓库克隆与交付 Git 操作外无联网 |
| 目录搭建 | 从 `https://github.com/Lichfa0405/cyrene-mind.git` 克隆，基于固定基线 `e053e33…` 新建 `agent/external/exp-03-agent-catalog` 分支并创建本目录；未改动任务书分支或主仓其它目录 |
| 目标版本差异 | 仓库 `pyproject.toml` 要求 Python ≥3.12；本机仅有 3.10.11，实验代码保持 3.10+ 标准库兼容；**未在 3.12 上运行**（列入未验证项） |
| 根测试/静态检查 | 本机无 Python 3.12，未运行根测试套件与 `mypy src`；仅用本地缓存的 Ruff 0.17.6 按根 `pyproject.toml` 配置检查本目录（`experiments/exp03_agent_catalog`），结果 `All checks passed!`；本单仅新增独立实验目录，根测试路径不受影响（未验证项） |

## 2. 实测 / 模拟 / 估算的区分

| 类别 | 内容 |
| --- | --- |
| **实测** | 本机实际执行了下列命令：`unittest` 共 90 项全部通过（0 失败 0 错误 0 跳过，含 Fix01 新增 9 项回归）；Ruff 0.17.6 检查本目录 0 问题；样例 CLI 输出与 `samples/expected_selection.json` 解析后逐字段一致；选择表与 `samples/expected_selection_table.md` 一致；两个子场景与各自快照一致；手算/边界断言覆盖硬过滤顺序与原因码、跨平台同模型、额度到期排序与边界、成本/成功率/ID 平局、余额未知/为 0、并发边界、健康与额度新鲜度边界、截止时间边界、数据等级边界、授权撤权/挂起/缺失/矛盾状态、加急不越权、重复 JSON 键（含嵌套）、时区转换与日期加法溢出、最大 32 字符十进制精度、重复运行与反转输入顺序稳定性、CLI 退出码与错误处理。 |
| **模拟** | 全部平台、模型、执行器、许可、数据等级、健康状态、并发、额度、成本、历史成功率、授权与任务均为本地自建合成数据（`synth-*` / `proj-synth-*` / `agg-*` 等匿名名）；没有任何真实 HTTP/模型/平台调用；跨平台同模型、撤权、积分临期、全部占满等场景均由合成 JSON 模拟。 |
| **估算** | 成本（如 CNY 2.40/1.60）、历史成功率（如 0.93/0.97）、额度余额（如 150/80）均为虚构样例，不代表任何真实报价、余额或统计；未做汇率换算。 |

## 3. 完整命令与实际结果

所有命令均在仓库根目录（`cyrene-agent-catalog/`）执行。

### 3.1 一条命令复验

```sh
python -X utf8 -m experiments.exp03_agent_catalog.verify
```

预期：退出码 0，90 项 `ok`，汇总无失败/错误/跳过。
实际（退出码 0；`python=3.10.11 platform=Windows-10-10.0.26100-SP0`，Fix01 修后）：

```text
EXP-03 agent catalog acceptance (synthetic local data, offline, advisory only)
python=3.10.11 platform=Windows-10-10.0.26100-SP0
----------------------------------------------------------------------
Ran 90 tests in 2.796s

OK
EXP-03 agent catalog acceptance (synthetic local data, offline, advisory only)
python=3.10.11 platform=Windows-10-10.0.26100-SP0
summary: total=90 failures=0 errors=0 skipped=0
```

（说明：`unittest.TextTestRunner` 写 stderr，汇总写 stdout，重定向合并时可能先看到测试结果；退出码 0。）

测试分布：`SampleScenarioTests` 16、`ScenarioTests` 5、`DeterminismTests` 5、`ValidationTests` 32、`BoundaryAndRankingTests` 22、`CliTests` 10，共 90。

### 3.2 等价标准测试入口

```sh
python -X utf8 -m unittest experiments.exp03_agent_catalog.test_agent_catalog -v
```

预期与实际：退出码 0，`Ran 90 tests` / `OK`（逐项 `ok`）。

### 3.3 主场景选择表

```sh
python -X utf8 -m experiments.exp03_agent_catalog.cli --format table
```

预期：退出码 0；排名 2 个（`ex-agg-orbit-vision`、`ex-direct-nova-vision`）、淘汰 14 个、统计 `共 16 个执行器，可选 2，淘汰 14`。
实际（与 `samples/expected_selection_table.md` 一致）：见 README 第 7 节表格；语义要点全部吻合（排名 1 额度到期 08:40 早于排名 2 的 04-12，虽成本更高/成功率更低；撤权候选即使更便宜、更早到期且任务加急仍被淘汰）。测试 `test_table_snapshot_matches`、`test_cli_table_matches_snapshot` 通过。

### 3.4 调度器 JSON 快照对比

```sh
python -X utf8 -m experiments.exp03_agent_catalog.cli --format json --output-json experiments/exp03_agent_catalog/samples/expected_selection.json
python -X utf8 -m experiments.exp03_agent_catalog.cli --format json
```

预期与实际：退出码 0；`--format json` 标准输出可直接 `json.loads`，与 `samples/expected_selection.json` 解析后相等（本机实测 `json_parsed_equal=True`）；`test_json_snapshot_matches`、`test_cli_json_matches_snapshot` 通过。关键字段：`mode=advisory_only`、`dispatch_executed=false`、`outcome=selected`、`selected.executor_id=ex-agg-orbit-vision`、`counts={total_executors:16, eligible:2, rejected:14}`。

### 3.5 子场景（全部占满 / 加急但未授权）

```sh
python -X utf8 -m experiments.exp03_agent_catalog.cli \
  --registry experiments/exp03_agent_catalog/samples/scenarios/all_busy/registry.json \
  --task experiments/exp03_agent_catalog/samples/scenarios/all_busy/task.json --format json
python -X utf8 -m experiments.exp03_agent_catalog.cli \
  --registry experiments/exp03_agent_catalog/samples/scenarios/urgent_unauthorized/registry.json \
  --task experiments/exp03_agent_catalog/samples/scenarios/urgent_unauthorized/task.json --format json
```

预期与实际（均退出码 0，且分别与各自 `expected_selection.json` 相等）：

- `all_busy`：`outcome=no_eligible_candidate`、`selected=null`、`ranked_candidates=[]`、两项均 `concurrency_full`；选择表结论为「无可选候选（no_eligible_candidate）；不派单」。
- `urgent_unauthorized`：`outcome=no_eligible_candidate`、`selected=null`；`ex-urgent-revoked → authorization_revoked`、`ex-urgent-not-granted → authorization_missing`、`ex-urgent-license-mismatch → license_not_allowed`；`manual_urgency={requested:true, requested_by:"synth-operator", bypasses_authorization:false, bypasses_filters:false}`。

### 3.6 退出码 2 的非法输入

```sh
python -X utf8 -m experiments.exp03_agent_catalog.cli --registry missing.json --format json
```

预期：stderr 输出 `error: ...`、退出码 2、stdout 为空、不产出建议。
实际：`error: registry: cannot read 'missing.json': [Errno 2] No such file or directory: 'missing.json'`，退出码 2；`test_cli_errors_return_exit_code_two` 同时覆盖缺失文件与损坏 JSON，均通过。Fix01 另覆盖重复 JSON 键与超范围时区转换 → 退出码 2 且无 `Traceback`（见第 8 节）。

## 4. 验收项逐项对照

| 验收项 | 样本/测试证据 | 预期与实际 |
| --- | --- | --- |
| 同一模型跨平台 | 主场景 `synth-vision-1` 同时出现在 `ex-agg-orbit-vision`（agg-orbit, aggregator）与 `ex-direct-nova-vision`（direct-nova, direct），分列排名 1/2；同模型另有 `ex-direct-basic-vision`（缺工具能力）与 `ex-auth-revoked`（撤权）各自独立淘汰；`test_same_model_across_platforms_kept_separate`、`test_platform_kind_and_capability_sources_distinguished` | 两个平台候选独立保留、不合并，平台类型与能力来源分别输出；通过 |
| 图像能力不足 | `ex-agg-orbit-text`（模型仅 `text`）、`ex-free-hobby-vision`（模型仅 `text`）→ `missing_model_capabilities（missing=image_understanding）`；`ex-direct-basic-vision` 模型有图像理解但平台缺 `code_execution` → `missing_tool_capabilities`；`test_image_capability_insufficient`、`test_tool_capability_insufficient`、`test_missing_lists_are_sorted` | 模型能力与工具能力分开校验，不互相顶替；通过 |
| 余额未知 | `ex-quota-unknown`（`balance="unknown"`，到期 08:20、成本 0.80、成功率 0.98 均具吸引力）→ `quota_balance_unknown（kind=credits）`；`test_unknown_balance_is_rejected_not_treated_as_free`、`test_unknown_balance_reason_is_exclusive`、`test_zero_balance_is_exhausted_not_unknown` | 未知余额不按 0、也不按无限免费处理，直接淘汰；余额为 0 单独为 `quota_exhausted`；通过 |
| 积分临期 | `ex-agg-orbit-vision` 到期 08:40 排在无临期的 `ex-direct-nova-vision`（04-12）之前，尽管成本 2.4>1.6、成功率 0.93<0.97；`ex-quota-expiring-too-soon` 到期 08:05 早于预计完成 08:10 → `quota_expires_before_completion`；`test_expiring_credits_rank_first_and_too_soon_rejected`、`test_expiry_exact_expected_finish_is_allowed`、`test_expiry_one_second_before_finish_is_rejected`、`test_expiry_at_as_of_is_expired`、`test_null_expiry_sorts_after_determinate_expiry` | 临期且可用者优先消耗；不够完成者淘汰；边界相等允许；无到期排最后；通过 |
| 免费低能力 | `ex-free-hobby-vision`：`free_tier`、成本 `0.00`、余额 9999、并发充足、健康新鲜 → 仍因模型缺图像能力淘汰；`test_free_low_capability_not_chosen` | 免费/零成本不豁免任何硬过滤；通过 |
| 全部占满 | 主场景 `ex-all-busy`（剩余并发 0）→ `concurrency_full`；`all_busy` 子场景 2 个执行器全部占满 → `no_eligible_candidate`、`selected=null`、不派单；`test_all_busy_single_executor_rejected`、`test_all_busy_scenario_has_no_eligible_candidate`、`test_concurrency_boundary`（剩余 1 需求 2 → `concurrency_insufficient`） | 全部占满时无可选候选并逐项给出原因，不猜测、不降级绕过；通过 |
| 状态过期 | `ex-health-stale`（健康快照 30 分钟前，>900 秒）→ `health_status_stale`；`ex-quota-stale`（额度快照 2 小时前，>3600 秒）→ `quota_status_stale`；`test_stale_health_and_quota_status_rejected`、`test_health_age_boundary`、`test_quota_age_boundary`（恰好等于阈值允许，超 1 秒淘汰）；`test_registry_rejects_future_checked_at` | 过期快照淘汰；边界口径明确；通过 |
| 撤权 | 主场景 `ex-auth-revoked`（`authorization.status=revoked`，`revoked_at=2026-04-09T12:00:00Z`）→ `authorization_revoked`；`urgent_unauthorized` 子场景覆盖撤权/未授权/许可不符；`test_revoked_authorization_rejected_and_manual_urgency_does_not_bypass`、`test_authorization_pending_and_missing`、`test_urgent_unauthorized_scenario_selects_nothing` | 撤权/挂起/未授权/许可不符一律淘汰；通过 |
| 人工加急不得越过授权 | 主任务 `priority=urgent`：撤权候选（更便宜、更早到期、更高成功率）仍被淘汰；`test_urgent_flag_changes_nothing_but_urgency_echo` 证明 normal 与 urgent 除 `manual_urgency` 标注外结果逐字段相同；`test_urgent_cannot_bypass_capability_filter`、`test_urgent_cannot_bypass_busy_filter`；输出 `bypasses_authorization=false`、`bypasses_filters=false` | 加急只透传标注，不放松许可/授权/能力/并发等任何检查；通过 |
| 证明相同输入结果稳定 | `test_repeated_calls_identical_json`、`test_reversed_executor_order_identical_output`（反转输入顺序逐字节一致）、`test_inputs_not_mutated`、`test_result_json_roundtrip`、`test_cli_repeated_runs_identical`；不读系统时钟，评估时刻来自 `registry.as_of` | 重复执行与输入重排均输出完全一致；通过 |
| 选择表 + 调度器 JSON | `samples/expected_selection_table.md`、`samples/expected_selection.json`（主场景），两个子场景各有 `expected_selection.json`；CLI `--format json` 纯 JSON 输出、`--output-json`/`--output-table` 写文件；`test_cli_output_files`、`test_cli_default_both_contains_table_and_json` | 选择表与可被调度器直接 `json.loads` 的 JSON 均产出且快照稳定；通过 |
| 区分聚合平台、具体模型和工具能力 | 输入 `platform.kind`（`aggregator`/`direct`）、`model.capabilities`、`tools.capabilities` 分开；输出 `platform`、`model`、`capability_sources.{model,tool}`；任务 `required_model_capabilities` 与 `required_tool_capabilities` 分开校验；`test_platform_kind_and_capability_sources_distinguished`、`test_same_model_across_platforms_kept_separate` | 三类对象在输入、过滤与输出中均显式区分；通过 |
| 其他硬过滤与边界 | 许可（`ex-license-not-allowed`）、数据等级（`ex-data-level-insufficient`）、截止时间（`ex-deadline-missed`，另见 `test_deadline_equality_is_allowed`）、健康 down（`ex-health-down`）、成本币种（`ex-cost-other-currency`）、多原因固定顺序（`test_multiple_reasons_in_canonical_order`）、排序平局（`test_cheaper_wins_when_expiry_equal`、`test_higher_success_wins_when_expiry_and_cost_equal`、`test_executor_id_breaks_full_tie`）、空清单（`test_empty_registry_yields_no_eligible_candidate`） | 硬过滤 9 类与排序 4 级键均按规则生效且边界确定；通过 |

## 5. 失败样本与开发过程记录

### 5.1 负例样本（预期淘汰，全部符合）

主场景 14 个淘汰样本（逐项见 README 第 7 节与 `samples/expected_selection.json` 的 `rejected[].reasons/details`）：

`ex-agg-orbit-text`、`ex-all-busy`、`ex-auth-revoked`、`ex-cost-other-currency`、`ex-data-level-insufficient`、`ex-deadline-missed`、`ex-direct-basic-vision`、`ex-free-hobby-vision`、`ex-health-down`、`ex-health-stale`、`ex-license-not-allowed`、`ex-quota-expiring-too-soon`、`ex-quota-stale`、`ex-quota-unknown`，各 1 个原因码，与设计一致。

子场景负例：`all_busy` 2 项 `concurrency_full`；`urgent_unauthorized` 3 项 `authorization_revoked` / `authorization_missing` / `license_not_allowed`。

### 5.2 开发过程中出现过的失败

首次运行 `verify` 为 78/81 通过、3 项失败，均为**测试预期写错**，已在同一提交内修正后复验 81/81：

1. `test_multiple_reasons_in_canonical_order`：构造任务时仍保留了 `code_execution` 工具要求，未触发预期的 `missing_tool_capabilities`；改为要求 `web_search` 并断言四类原因固定顺序。
2. `test_null_expiry_sorts_after_determinate_expiry`：`selected` 是排名第一的 `ex-direct-nova-vision`（有到期），无到期的 `ex-agg-orbit-vision` 在排名 2；断言对象写错，已改为检查 `ranked_candidates[1]`。
3. `test_registry_missing_executors`：缺少 `executors` 字段时实现抛出 `registry.executors: must be a list`，测试期望文本不符；改为匹配实际错误信息。

最终一次复验：`total=81 failures=0 errors=0 skipped=0`，无已知失败样本。

## 6. 未验证项

- 未接入任何真实聚合平台/具体模型/工具能力目录，未验证真实注册清单格式能否完整映射本 schema。
- 未验证真实余额、积分到期、并发占用、健康探针、授权/撤权与许可数据的来源与实时性；样例均为合成快照。
- 未实现也未验证并发/额度预留与锁：本原型只基于 `as_of` 快照评估，快照之后余额变化、撤权或并发被占用的竞态（TOCTOU）未覆盖；调度器若消费本 JSON，必须在派单前重新校验。
- 未验证真实调度器接入、审计/持久化、重试/降级/通知；未做多币种换算、余额是否足够覆盖预估成本、额度消耗扣减、税额/折扣模型。
- 未定义人工加急的审批流或显式授权覆盖机制；只验证了「加急不能越过现有硬过滤/授权」。
- 未做大规模清单性能、并发读写、常驻服务或 UI；样例规模为 16 个执行器与 3 个子场景。
- 未在 Python 3.12（仓库目标版本）上运行；未运行根 `pytest`/`mypy`。本目录已用本地缓存的 Ruff 0.17.6 按根 `pyproject.toml` 配置检查通过（0 问题），但仍非 3.12 环境。仅新增独立目录，未改根配置。
- 本机 Windows 下 `sys.stdout` 重定向到文件会输出 CRLF；测试与快照比对统一按 UTF-8 文本/JSON 解析进行，快照文件本身为 LF。跨平台原始字节级 stdout 对比未作为验收项。
- 结论：真实接入状态为**待验收**；本记录仅证明合成数据上的离线原型行为。

## 7. 建议接入点（仅提案，本单未改）

1. **应用服务/领域端口**：在 `src/cyrene_mind/application/` 增加只读「执行器目录选择」端口（输入注册快照 + 任务需求 + 评估时刻，输出 `exp03.agent_catalog.selection.v1` JSON），复用本原型的选择逻辑与原因码；保持「仅建议，不派单」边界。
2. **注册清单适配器**：在接入层分别采集平台（`kind`、工具能力）、模型（模型能力）、账户（许可、授权、数据等级、并发、额度、健康、历史成功率）并写入 `as_of` 与 `checked_at`；未知余额必须显式 `"unknown"`，禁止缺省填 0；金额使用十进制字符串输入。
3. **授权与许可权威源**：`license.allowed_projects` 与 `authorization`（`active`/`revoked`/`pending`、`revoked_at`）应来自权威配置/授权记录；派单前重新读取授权与并发状态，弥补快照竞态。
4. **调度器消费方**：未来调度器只读取 JSON 的 `outcome`、`selected`、`ranked_candidates`、`rejected[].reasons/details` 与 `manual_urgency`；把 `mode=advisory_only`、`dispatch_executed=false` 作为显式门禁，是否派单由独立权限策略决定，不把本原型当派单器。
5. **审计与回归夹具**：将 `rejected` 原因码与 `manual_urgency` 写入观测/审计事件；`samples/` 可作为 `tests/` 或 `eval/` 的合成回归夹具。接入真实来源前需补充真实授权变更、并发预留、余额扣减、跨平台同模型回退与健康过期策略的契约测试。

## 8. EXP-03-Fix01 修复与回归记录

- 日期：2026-12-28（UTC）
- 触发：GPT 独立复查（Python 3.12 环境 81/81 通过）发现额外问题；委托人安排 Fix01，要求原分支追加提交、新增回归测试、提供修前失败/修后通过记录及远端干净检出结果。
- 范围：仅修改 `experiments/exp03_agent_catalog/` 内既有文件（`agent_catalog.py`、`cli.py`、`test_agent_catalog.py`、`README.md`、`ACCEPTANCE.md`），未新增文件、未改主仓、未合并/部署/发 Release；仍只产出建议，不接入实际派单。

### 8.1 修复内容

1. **拒绝矛盾授权状态**：`_parse_executor` 在 `status != "revoked"` 且 `revoked_at` 非空时拒绝整份输入（`authorization: revoked_at is only allowed when status is 'revoked'`）；`active`/`pending` 与已生效 `revoked_at` 同时存在不再可通过或入选。
2. **JSON 解析禁止重复键（含嵌套）**：`load_json` 增加 `object_pairs_hook=_reject_duplicate_keys`，顶层对象、嵌套对象、数组内对象出现重复键均抛 `duplicate JSON object key '<key>'`，CLI 退出码 2、stdout 为空；防止后一个 `authorization.status` 等字段覆盖前一个。
3. **成功率排序不依赖外部 Decimal 精度**：以 `_DescendingDecimal` 精确比较替换 `-executor.success_rate`（避免一元负号按上下文精度舍入）；`0.931` 与 `0.934` 在 `precision=2` 与 `precision=28` 下排名一致；同时覆盖 32 字符最大长度十进制输入（成功率 `0.` + 30 位数字、成本 32 字符），输出保留完整精度且排序与上下文精度无关。
4. **日期加法与时区转换溢出**：
   - `parse_utc` 捕获 `astimezone(UTC)` 的 `OverflowError`，转为 `ValueError(... supported UTC range)`，CLI 退出码 2 且无 `Traceback`；
   - `_evaluate_executor` 捕获 `expected_finish` 加法的 `OverflowError`，淘汰为 `deadline_missed`（`expected_finish_at=null`、`expected_finish_overflow=true`），额度到期比较同样对 `expected_finish=null` 设防；CLI 对 `(ValueError, OverflowError)` 兜底返回退出码 2。
5. **修复 Ruff 全部 5 项问题**：`parse_utc` 消除 F841（未使用 `exc`）与 B904（改为 `raise ValueError(...) from exc`）；以 `UTC = timezone(timedelta(0))` 替换 3 处 `timezone.utc`（UP017×3），同时保持 Python 3.10+ 兼容。
6. **补充实际开发基线与当前 main 的关系**：见本文件头部与 README 顶部说明（`e053e33` 为 `main` 祖先，`main` 领先 11 个提交；本地 `24fa572…` 基于 `e053e33`；远端分支从 `main` 创建，PR diff 仅本目录）。

### 8.2 修前失败记录（旧实现 + 新增回归测试）

命令（仓库根目录）：

```sh
python -X utf8 -m experiments.exp03_agent_catalog.verify
/…/ruff.exe check experiments/exp03_agent_catalog
```

预期：新增回归在旧实现上应失败，用于证明缺陷存在。实际：

- `verify`：退出码 1，`Ran 90 tests in 2.726s`，`FAILED (failures=13, errors=4)`，`summary: total=90 failures=13 errors=4 skipped=0`；原 81 项通过，新增 9 项回归全部失败或报错，关键样本：
  - `active`/`pending` 携带 `revoked_at` 未报错（应为 `ValueError`）；
  - 顶层、嵌套、授权字段、数组内对象重复键均未被拒绝（`authorization.json` 子例报 `missing field 'as_of'` 而非重复键）；
  - `parse_utc("0001-01-01T00:00:00+14:00")` / `("9999-12-31T23:59:59-14:00")` 抛出未处理 `OverflowError: date value out of range`；
  - `0.931` 与 `0.934` 在 `precision=2` 排名颠倒（`['ex-a','ex-z']`），与 `precision=28` 结果不一致；
  - 32 字符最大长度成功率在 `precision=2` 与 `precision=28` 下均排名颠倒；
  - `as_of=9999-12-31T23:59:59Z` + `estimated_duration_seconds=600` 抛出未处理 `OverflowError`；
  - CLI 重复键未返回 2、时区/日期溢出返回 1 且 stderr 含 `Traceback`。
- Ruff：退出码 1，`Found 5 errors.`（`F841`、`B904`、`UP017`×3）。

### 8.3 修后通过记录（本机）

命令同上。实际：

- `verify`：退出码 0，`Ran 90 tests in 2.796s`，`OK`，`summary: total=90 failures=0 errors=0 skipped=0`。
- Ruff：退出码 0，`All checks passed!`。
- 主场景/子场景快照未变：主场景仍为 `selected=ex-agg-orbit-vision`、`counts={total_executors:16, eligible:2, rejected:14}`；`all_busy` 与 `urgent_unauthorized` 仍为 `no_eligible_candidate`；重复运行与反转输入顺序仍逐字节一致。

### 8.4 远端干净检出记录

- 远端分支：`Lichfa0405/cyrene-mind` · `agent/external/exp-03-agent-catalog`（原分支追加提交，未改写历史）。
- 代码/测试最终远端提交：`27a926690533179458a321f31e016dbf52babbb6`（`fix/test` 追加提交，文件 blob 与本地提交 `cf78fff…` 中对应文件逐字节一致；后续仅追加 `README.md`/`ACCEPTANCE.md` 文档提交）。
- 干净检出方式：从该 SHA 下载 GitHub tarball 到全新临时目录（与工作区隔离，无未跟踪文件），在仓库根目录执行：
  - `python -X utf8 -m experiments.exp03_agent_catalog.verify` → 退出码 0，`Ran 90 tests`，`OK`，`summary: total=90 failures=0 errors=0 skipped=0`；
  - 本地缓存 Ruff 0.17.6：`ruff.exe check experiments/exp03_agent_catalog`（按检出根 `pyproject.toml` 配置）→ 退出码 0，`All checks passed!`。
- 环境：Python 3.10.11，Windows；离线合成数据，仅建议不派单。

### 8.5 Fix01 未验证项与限制

- 仅合成数据与离线本地计算；不改变「真实接入待验收」结论，不宣称生产可用。
- 本机为 Python 3.10.11，未在仓库目标 Python 3.12 上运行；未运行根 `pytest`/`mypy`。
- Ruff 使用本地缓存的 0.17.6 可执行文件按根 `pyproject.toml` 检查本目录，未运行根全套 lint/CI。
- 重复键检测覆盖 JSON 文本解析入口（`load_json`）；直接调用 `parse_registry`/`parse_task` 传入已构造的 Python dict 时不存在重复键概念。
- 时区转换溢出以拒绝输入（退出码 2）处理；日期加法溢出以淘汰该执行器（`deadline_missed` + `expected_finish_overflow=true`）处理，二者均不向用户输出未处理异常。

## 9. 增量层记录（个人后缀分支 `agent/external/dsh/exp-03-agent-catalog`）

- 背景：任务书官方分支 `agent/external/exp-03-agent-catalog` 已被他人占用并合入 main（PR #26，90 项测试）。按任务书「已占用时使用个人后缀、不覆盖他人成果」，本分支在**既有实现之上**做增量增强。
- 增量内容（不修改 `agent_catalog.py` 原有判定与排序；原有 90 项测试与 3 份预期快照保持逐字节不变）：
  - `hints.py`：`REASON_HINTS` 字典（18 个淘汰原因码的标题 + 可行动建议）、`explain_rejection`、`executor_health_summary`、`portfolio_summary`、`enrich_selection`；
  - `cli.py` 新增两个开关：`--enrich-hints`（在 `rejected[].hints` 追加提示，`hints_schema_version=exp03.agent_catalog.hints.v1`）与 `--portfolio`（只读分布汇总）；
  - `test_hints.py`：13 项增量测试；`verify.py` 纳入第二套测试，最终 103 项。
- 实测（本机 Python 3.12.14，Linux）：
  - `python -X utf8 -m experiments.exp03_agent_catalog.verify` → 退出码 0，`Ran 103 tests in 0.854s`，`OK`，`summary: total=103 failures=0 errors=0 skipped=0`；
  - 主场景结果不变：`selected=ex-agg-orbit-vision`、`counts={total_executors:16, eligible:2, rejected:14}`；
  - `--enrich-hints` 输出中 `rejected[].hints` 与 `reasons` 一一对应；`--portfolio` 覆盖 16 个执行器并给出平台/能力/额度分布与到期排序。
- 未验证项：增量层仍为离线合成数据、纯只读派生；不改变「真实接入待验收」结论。
- 建议接入点：`hints.py` 可作为 Matrix 或调度器看板的解释层数据源；`enrich_selection` 的 `hints` 不进入派单判定，仅用于提示与审计展示。

### 9.1 远端干净检出记录（增量层）

- 远端分支：`Lichfa0405/cyrene-mind` · `agent/external/dsh/exp-03-agent-catalog`，提交 `d8400dd4690705acd91943f97ef0d996ff04f764`。
- 干净检出（`git clone --depth=1 --no-checkout --branch ...` → `git checkout`，全新临时目录），在仓库根执行：
  - `python3 -X utf8 -m experiments.exp03_agent_catalog.verify` → 退出码 0，`Ran 103 tests`，`OK`，`summary: total=103 failures=0 errors=0 skipped=0`；
  - 环境：Python 3.12.14，Linux。
- 变更范围核对：`git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD` 仅 `experiments/exp03_agent_catalog/`；`git diff --check` 无输出。

## 9. Fix01 独立复查整改（个人分支 `agent/external/dsh/exp-03-agent-catalog`）

- 对齐最新 main：分支重建在 `main@4a4a396` 之上，保留已合入 PR #26 的全部成果（含 PR #26 的 90 项测试与 17 个文件），仅叠加本单实际增量（6 个文件/550 行：`hints.py`、`test_hints.py`、`cli.py`、`verify.py`、`README.md`、`ACCEPTANCE.md`）。
- 修正 `portfolio_summary` 的 `quota_expiring` 排序：先按**解析后的 UTC 时间**（`agent_catalog.parse_utc`）升序，同一时刻以 `executor_id` 字典序作稳定次级排序；`expires_at` 原样输出。新增混合时区回归（`+01:00`/`-05:00`/`Z`/`+02:00` 交错，原串字典序与 UTC 顺序相反）与同一时刻稳定次级排序测试各 1 项。
- `portfolio` 改用 `agent_catalog.load_json` 单一已验证读取（重复键/非法 JSON 仍拒绝），不再重复 `json.loads` 读文件，且不依赖 task 文件。新增两项测试：不存在的 `--task` 路径不报错；`load_json` 只被调用 1 次。
- Ruff：`python3 -m ruff check experiments/` → `All checks passed!`（修复了 `executor_health_summary` 未使用导入、`cli.py` 缺失 `json` 导入两处）。
- 复验：`python -X utf8 -m experiments.exp03_agent_catalog.verify` → `Ran 107 tests`，`OK`，`summary: total=107 failures=0 errors=0 skipped=0`（原 90 + 增量 17；主场景快照与排序逐字节不变）。
- 修复前失败证据：同一混合时区输入用旧字符串排序得到 `['ex-mixed-minus','ex-mixed-b','ex-mixed-plus','ex-mixed-a']`，与期望 UTC 顺序 `['ex-mixed-minus','ex-mixed-a','ex-mixed-b','ex-mixed-plus']` 不一致。
- 未验证项不变：离线合成数据、纯只读派生；真实接入仍「待验收」。

## 10. Fix02 整改记录（portfolio 完整校验）

- `--portfolio` 改为**单次读取 + 完整校验**：`raw = load_json(...)` 一次，`parse_registry(raw)`
  做完整 schema 校验；校验通过后才生成汇总；非法输入一律退出码 2、stderr 输出 `error: ...`，
  **不输出伪造的空统计、不输出 Python Traceback**。
- 新增非法输入回归（`test_hints.py`）：
  - 空对象 `{}`；
  - 缺失必要字段（去掉 `freshness_policy`）；
  - 错误 `platform` 类型（字符串而非对象）；
  - 非法 `executors`（对象/字符串/整数）；
  - 重复 `executor_id`。
- 复验（本机 Python 3.12.14，Linux）：
  - `python -X utf8 -m experiments.exp03_agent_catalog.verify` → `Ran 112 tests`，`OK`，
    `summary: total=112 failures=0 errors=0 skipped=0`；
  - `python -X utf8 -m experiments.exp03_agent_catalog.cli --portfolio` 正常输出；
  - `python -m ruff check experiments/` → `All checks passed!`；
  - 原有选择、排序、hints、UTC 排序测试全部保持通过。
- 修复前对照：Fix01 代码（`6337a1b`）上 `--portfolio` 对 `{}` 只做 `isinstance(dict)` 判断并
  输出空统计（`executor_count=0`），不会拒绝；Fix02 后拒绝并返回退出码 2（见上文 5 项用例）。
