# EXP-01 验收记录

- 记录日期：2026-12-27（UTC）
- 任务书：[`brief/exp-01-model-router`](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-01-model-router)
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`
- 整改记录：EXP-01-Fix01（独立审计反例整改，追加于原分支 `agent/external/exp-01-model-router`，保留提交 `437ad7d` 及既有历史）
- 交付目录：`experiments/exp01_model_router/`（仅修改本目录，共 11 个文件）
- 状态口径：本地合成替身原型**实测通过**（36/36）；真实供应方/生产接入**未验证（待验收）**

## 1. 环境

| 项 | 值 |
| --- | --- |
| OS | Windows 10.0.26100（`platform.platform()` = `Windows-10-10.0.26100-SP0`） |
| Python | 3.10.11（64-bit MSC v.1929），仅标准库，无第三方依赖 |
| Git | 2.52.0.windows.1 |
| 运行方式 | 离线；未访问真实网络、真实模型、真实凭据、真实聊天或生产服务 |
| 目录搭建 | 通过 GitHub API / codeload 获取基线 `e053e330…` 源码包；**当前网络无法直连 github.com 的 Git 端口**，因此在本地按基线 tree `3dee202c…` 与原始提交元数据重建出完全一致的基线提交 `e053e330fcfae5580cab304b16649bc54560533d` 后再开工 |
| 目标版本差异 | 仓库 `pyproject.toml` 要求 Python ≥3.12；本机仅有 3.10.11，实验代码刻意保持 3.10+ 标准库兼容；**未在 3.12 上运行**（列入未验证项） |

## 2. 实测 / 模拟 / 估算的区分

| 类别 | 内容 |
| --- | --- |
| **实测** | 本机实际执行了下列命令；原有 27 个 `unittest` 用例 + Fix01 新增 9 个回归用例共 36 项全部通过；验证了过滤/排序逻辑、计划理由、排除原因、执行状态机、单次尝试截止边界、字符串参数拒绝、审计字段、零外发计数、并发隔离（4 线程 + Barrier）、输入校验与样例一致性。 |
| **模拟** | 超时、限流、鉴权失败、提交后结果未知、404/非法响应、网络时延、迟到结果、并发交错均由本地 `StubTransport` 脚本与 `FakeClock` 虚拟时钟模拟；没有任何真实 HTTP/模型调用。`MonotonicClock` 仅提供实现，未做真实网络计时验证。 |
| **估算** | 模型目录中的 `quality`、`cost_per_1k` 与排序权重 `cost_weight=10` 均为合成估算，不代表真实质量或真实价格。 |

## 3. 完整命令与实际结果

所有命令均在仓库根目录（`cyrene-model-router/`）执行；Windows 下显式加 `-X utf8` 避免控制台编码问题，不加该参数等价。

### 3.1 一条命令复验

```sh
python -X utf8 -m experiments.exp01_model_router.verify
```

预期：退出码 0，全部用例 ok，汇总 `failed=0 errors=0`。
实际（Fix01 整改后复跑，退出码 0，耗时 0.090s）：

```text
EXP-01 model router acceptance (synthetic local stub, no network)
python=3.10.11 platform=Windows-10-10.0.26100-SP0
test_concurrent_requests_do_not_cross_configurations (experiments.exp01_model_router.test_model_router.AuditAndIsolationTests) ... ok
test_prompt_is_not_stored_in_result_or_audit (experiments.exp01_model_router.test_model_router.AuditAndIsolationTests) ... ok
test_auth_error_stops_without_retry_or_fallback (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_deadline_exhausted_before_dispatch_has_zero_calls (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_fallback_auth_error_and_unknown_stop (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_filter_before_ranking_never_uses_excluded_fallback (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_invalid_response_and_fallback_timeout_stop (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_late_fallback_result_is_invalidated (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_late_result_after_deadline_is_invalidated (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_missing_permission_defaults_to_deny (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_only_one_fallback_attempt_even_with_more_candidates (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_primary_success_calls_once (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_rate_limited_then_fallback_success (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_result_exactly_at_deadline_is_valid (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_sensitive_with_ordinary_only_is_rejected_with_zero_calls (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_sensitive_without_qualified_fallback_has_zero_external_egress (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_timeout_exhausting_budget_stops_without_fallback (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_timeout_then_fallback_within_remaining_budget (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_unknown_after_submit_stops_without_retry_or_fallback (experiments.exp01_model_router.test_model_router.ExecutionTests) ... ok
test_attempt_deadline_accepts_fallback_exact_limit (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_attempt_deadline_accepts_primary_exact_limit (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_attempt_deadline_rejects_fallback_late_success (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_attempt_deadline_rejects_primary_late_success (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_build_request_rejects_string_fields_without_any_call (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_late_unknown_after_submit_on_fallback_preserves_unknown_and_stops (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_late_unknown_after_submit_preserves_unknown_and_stops (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_load_catalog_rejects_string_capabilities (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_unknown_after_submit_at_exact_deadline_remains_unknown (experiments.exp01_model_router.test_model_router.Fix01RegressionTests) ... ok
test_capability_mismatch_reason (experiments.exp01_model_router.test_model_router.PlanTests) ... ok
test_filter_before_ranking_sensitive_excludes_high_quality_cloud (experiments.exp01_model_router.test_model_router.PlanTests) ... ok
test_public_plan_filters_then_ranks_with_reasons (experiments.exp01_model_router.test_model_router.PlanTests) ... ok
test_sensitive_grant_is_explicit_and_scoped (experiments.exp01_model_router.test_model_router.PlanTests) ... ok
test_tie_break_is_deterministic (experiments.exp01_model_router.test_model_router.PlanTests) ... ok
test_unknown_provider_or_tier_fails_closed (experiments.exp01_model_router.test_model_router.PlanTests) ... ok
test_sample_scenarios_expected_outcomes (experiments.exp01_model_router.test_model_router.SampleAndValidationTests) ... ok
test_validation_fails_closed (experiments.exp01_model_router.test_model_router.SampleAndValidationTests) ... ok

----------------------------------------------------------------------
Ran 36 tests in 0.090s

OK
summary: total=36 passed=36 failed=0 errors=0 skipped=0
```

注：初版 27 项测试用例全部保留、未改动断言，Fix01 以新增 `Fix01RegressionTests` 9 项追加；完整日志上方为整改后实际输出。

### 3.2 合成样例演示

```sh
python -X utf8 -m experiments.exp01_model_router.demo --json
```

预期：9 个样例均可运行，`prompt_stored` 全为 `false`，结果与 README 一致。
实际（退出码 0，`--json` 输出经解析后汇总）：

| # | 样例 | status | stop_reason | 调用次数 | degraded | prompt_stored |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `primary_success` | succeeded | primary_success | 1 | false | false |
| 2 | `rate_limited_then_fallback` | succeeded | fallback_success | 2 | true | false |
| 3 | `timeout_then_fallback` | succeeded | fallback_success | 2 | true | false |
| 4 | `sensitive_no_qualified_fallback` | failed | no_qualified_fallback | 1 | false | false |
| 5 | `auth_error_stops` | failed | auth_error_stop | 1 | false | false |
| 6 | `unknown_after_submit_stops` | failed | submitted_result_unknown | 1 | false | false |
| 7 | `late_result_invalidated` | failed | late_result_invalidated | 1 | false | false |
| 8 | `missing_permission_default_deny` | rejected | permission_missing | 0 | false | false |
| 9 | `sensitive_with_explicit_grant` | succeeded | primary_success | 1 | false | false |

样例行（样例 2 实际输出节选）：排序候选 7 个、排除 1 个（`alias-local-retired [model_disabled]`）；执行尝试 1 `alias-ordinary-max` 35ms `rate_limited`（`primary`），尝试 2 `alias-local-strong` 180ms `success`（`fallback_after_rate_limited`）；`degraded=true review_required=true permission_basis=original_task independent_consent=false`。

### 3.3 等价标准测试入口

```sh
python -X utf8 -m unittest experiments.exp01_model_router.test_model_router -v
```

预期与实际：同上 36 项全过（`OK`）。

### 3.4 Fix01 独立审计反例与正控

| 反例/正控 | 构造 | 预期与实际结果 |
| --- | --- | --- |
| 主模型单次超时反例 | 预算 1000ms、单次上限 400ms、主模型 401ms 返回 `success`（脚本后备成功 10ms） | 拒绝结果：`failed / late_result_invalidated`，`output=null`，`deadline_exceeded=false`，`attempt_deadline_exceeded=true`，调用仅主模型 1 次，不切换后备 |
| 主模型单次边界正控 | 同上但主模型恰在 400ms 返回 `success` | 接受：`succeeded / primary_success`，`output` 有效，两个超限标记均为 `false` |
| 备用模型单次超时反例 | 预算 1000ms、单次上限 400ms，主模型 400ms timeout，备用 401ms 返回 `success` | `failed / late_result_invalidated`，`output=null`，`degraded=true`、`review_required=true`，`deadline_exceeded=false`，`attempt_deadline_exceeded=true`，调用 2 次 |
| 备用模型单次边界正控 | 同上但备用恰在 400ms 返回 `success`（总计 800ms ≤ 1000ms） | 接受：`succeeded / fallback_success`，`degraded=true`，超限标记均 `false` |
| 迟到未知结果反例（主） | 预算 1000ms、未设单次上限，主模型 1001ms 返回 `unknown_after_submit`（脚本后备成功 10ms） | `failed / late_result_invalidated`，`outcome_unknown=true` 保留，`output=null`，`deadline_exceeded=true`，`attempt_deadline_exceeded=true`，调用仅主模型 1 次，不调用备用 |
| 迟到未知结果边界正控 | 同上但 1000ms 返回 `unknown_after_submit` | `failed / submitted_result_unknown`，`outcome_unknown=true`，`output=null`，超限标记均 `false`，调用 1 次 |
| 迟到未知结果反例（后备） | 预算 1000ms、未设单次上限，主模型 10ms 限流，备用 991ms（累计 1001ms）返回 `unknown_after_submit`，第三候选脚本成功 5ms | `failed / late_result_invalidated`，`outcome_unknown=true`，`degraded=true`、`review_required=true`，`output=null`，`deadline_exceeded=true`，调用 2 次，不调用第三候选 |
| 字符串授权参数反例 | `build_request` 输入 `required_capabilities="chat"/"abc"`、`sensitive_egress_grants="prov-trusted"/"abc"`、`allowed_providers="prov-local"` | 均在构造期抛 `ValidationError`，零模型调用；`"abc"` 不被拆成三个供应商授权 |
| 目录字符串能力反例 + 正控 | 临时 `catalog.json` 的模型 `capabilities="chat"/"abc"`；正控 `["chat","code"]` | 字符串均在加载时抛 `ValidationError`；列表正控加载为 `frozenset({"chat","code"})` |

**Fix01 截止边界语义**：`attempt_deadline_ms = started_ms + min(deadline_ms - started_ms, attempt_timeout_ms)`（未设单次上限时等于 `deadline_ms`）；完成时间 `<= attempt_deadline_ms` 有效（含等号），`> attempt_deadline_ms` 即作废为 `late_result_invalidated`，立即停止、不重试、不切换后备；若迟到回复类型为 `unknown_after_submit`，结果仍保留 `outcome_unknown=true`。结果 DTO 新增 `deadline_exceeded`（完成时间 > 总 `deadline_ms`）与 `attempt_deadline_exceeded`（完成时间 > 单次有效截止）用于审计；`audit_records()` 行字段保持不变。

## 4. 任务验收条件逐项对照

| 验收项（任务书） | 预期 | 实测依据（用例） | 实际结果 | 口径 |
| --- | --- | --- | --- | --- |
| 主模型成功只调用一次 | 主成功时 transport 只被调用 1 次，无后备 | `test_primary_success_calls_once`；样例 1 | `calls=[(rid,"alias-ordinary-max")]`，`attempts` 长度 1，`degraded=false`，`stop_reason=primary_success` | 实测（替身） |
| 限流后后备成功 | 主限流 → 剩 1 个合格后备在预算内成功；标记需复核且非独立同意 | `test_rate_limited_then_fallback_success`、`test_timeout_then_fallback_within_remaining_budget`；样例 2/3 | 调用 2 次；`switch_reason=fallback_after_rate_limited`/`fallback_after_timeout`；`degraded=true, review_required=true, permission_basis=original_task, independent_consent=false` | 实测（限流/超时为脚本模拟） |
| 敏感输入无合格后备时零外发 | 云侧候选全部被过滤；本地失败后不调用任何云端 | `test_sensitive_without_qualified_fallback_has_zero_external_egress`、`test_sensitive_with_ordinary_only_is_rejected_with_zero_calls`；样例 4 | 敏感 + 全部供应商允许 + 无出域许可：候选仅 `alias-local-strong`，限流后 `no_qualified_fallback`，调用记录仅本地别名，非 local 调用数 = 0；仅普通云场景：计划空、零调用、`rejected/no_qualified_model` | 实测（替身调用计数，无真实 socket） |
| 鉴权失败不重试 | 首次 `auth_error` 立即停止，不调用后备 | `test_auth_error_stops_without_retry_or_fallback`；样例 5 | 调用 1 次，`attempts` 长度 1，`stop_reason=auth_error_stop`，`outcome_unknown=false` | 实测（鉴权失败为脚本模拟） |
| 截止后迟到结果无效 | 完成时间 > deadline 的结果作废，`output=null` | `test_late_result_after_deadline_is_invalidated`、`test_late_fallback_result_is_invalidated`、`test_result_exactly_at_deadline_is_valid`；样例 7 | 750ms > 600ms → `late_result_invalidated`、`output=None`、无后备；后备迟到 510ms > 500ms → 同样作废；恰好等于 deadline（600ms）有效成功 | 实测（虚拟时钟模拟时延） |
| 并发请求不串配置 | 多请求交错执行时，各自计划/调用/输出/许可互不泄漏 | `test_concurrent_requests_do_not_cross_configurations` | 4 线程在首次调用处用 Barrier 强制并发交错：A（本地敏感+限流后备）、B（普通云公开）、C（敏感零外发）、D（内部数据超时后备可信云）；总调用 6 次，每请求调用序列/耗时/输出/允许供应商均与本请求一致；C 仅调用本地；各结果不含其他请求 payload | 实测（进程内线程 + 虚拟时钟；非高并发压测） |
| 记录匿名别名、耗时、结果、切换理由，不存提示词 | 审计仅含要求字段，prompt 不进入 plan/result/audit | `test_prompt_is_not_stored_in_result_or_audit`；`test_sample_scenarios_expected_outcomes` | `audit_records()` 每行键恒为 `{request_id, attempt, alias, elapsed_ms, result, switch_reason}`；哨兵 prompt 在 `result.to_dict()`、`audit_records()`、`plan.to_dict()`、`repr(result)` 中均不存在；样例演示 `prompt_stored=false` | 实测 |
| 过滤先于排序、缺少许可默认拒绝 | 排除项不参与排序、不被选为后备；`allowed_providers=null` 时全部拒绝且零调用 | `test_public_plan_filters_then_ranks_with_reasons`、`test_filter_before_ranking_sensitive_excludes_high_quality_cloud`、`test_filter_before_ranking_never_uses_excluded_fallback`、`test_missing_permission_defaults_to_deny`、`test_unknown_provider_or_tier_fails_closed` | 公开请求排序为 `ordinary-max(94) > local-strong(86) > ordinary-chat(84) > trusted-pro(80) > local-fast(78) > trusted-lite(76) > local-lite(72)`，禁用模型仅出现在 `excluded`；最高质量 `alias-ordinary-max`（97）在敏感请求中被 `data_policy_denied` 排除且从未被调用，后备落到 `alias-local-fast`；缺少 `allowed_providers` → 非禁用项全为 `permission_missing`，`rejected`，零调用；未知层级/未知供应商 fail closed | 实测 |
| 降级保留原任务权限 | 后备来自同一 `plan`；不扩大许可、不产生独立同意 | 后备各用例 + 并发用例 A/D | 后备候选均在原 `plan.candidates` 中；敏感无出域许可时不会切换到云端；降级结果 `permission_basis=original_task`、`independent_consent=false`、`review_required=true` | 实测（原型语义；未接真实权限系统） |

## 5. 实现要求逐项对照

- **三个合成供应方**：`samples/catalog.json` 含 `prov-local(local)`、`prov-trusted(trusted_cloud)`、`prov-ordinary(ordinary_cloud)`，全部自建。
- **过滤先于排序**：`Router.plan` 先产出 `excluded`，只对通过项打分排序；测试断言排除项（含最高质量模型）不在候选序列中且不会被选作后备。
- **缺少许可默认拒绝**：`allowed_providers=null` → `permission_missing` 全部拒绝零调用；`ordinary_cloud` 对 `internal/sensitive`、`trusted_cloud` 对 `sensitive`（无显式 `sensitive_egress_grants`）、未知层级/未知供应商均拒绝。
- **超时/限流可换一次合格后备**：仅 `timeout` / `rate_limited` 可切换，最多一次；后备必须来自同一 `plan`，且剩余预算 `>= min_attempt_budget_ms`（默认 50ms）；预算耗尽则不派发。
- **鉴权错误或已提交结果未知时停止**：`auth_error` → `auth_error_stop`；`unknown_after_submit` → `submitted_result_unknown` + `outcome_unknown=true`；二者均不重试、不切换后备。
- **降级保留权限、标记复核、非第二份同意**：`degraded=true` 时 `review_required=true`、`permission_basis="original_task"`、`independent_consent=false`。

## 6. 失败样本（受控反向用例，均通过）

以下是按预期应被拒绝或停止的样本；本次运行中**全部按预期失败/拒绝，未出现非预期失败**（36/36 passed，0 failed，0 errors）：

| 样本 | 构造 | 预期与实际 |
| --- | --- | --- |
| 缺少许可 | `allowed_providers=null` | `rejected / permission_missing`，0 次调用 |
| 空许可列表 | `allowed_providers=[]` | `rejected / no_qualified_model`，0 次调用，非禁用项 `provider_not_allowed` |
| 敏感数据 + 仅普通云 | `data_level=sensitive, allowed=[prov-ordinary]` | 计划空，`rejected / no_qualified_model`，0 次调用 |
| 敏感数据 + 可信云无出域许可 | `grants=()`，`allowed` 含可信云 | `alias-trusted-pro/lite` 均 `data_policy_denied`；有显式 grant 后仅指定供应商提升上限 |
| 数据等级超模型上限 | 本地 `alias-local-lite(max=internal)` 处理 sensitive | `model_clearance_exceeded`，不进入候选 |
| 未知供应方层级 / 未知供应商 | 自定义目录 `mystery_tier` / 缺失 `provider_id` | `data_policy_denied` / `provider_unknown`，0 次调用 |
| 鉴权失败 | 主脚本 `auth_error` | `failed / auth_error_stop`，调用 1 次，后备未调用 |
| 提交后结果未知 | 主脚本 `unknown_after_submit` | `failed / submitted_result_unknown`，`outcome_unknown=true`，调用 1 次 |
| 非法响应 | 主脚本 `invalid_response` | `failed / invalid_response_stop`，调用 1 次，不切换 |
| 超时耗尽预算 | 预算 500ms、无 `attempt_timeout_ms`、主超时 500ms | `failed / deadline_budget_exhausted`，后备未派发，调用 1 次 |
| 后备再失败 | 主限流 + 后备限流/超时/鉴权/未知 | 不再尝试第三候选；`fallback_rate_limited` / `fallback_timeout` / `fallback_auth_error_stop` / `fallback_submitted_result_unknown` |
| 迟到结果 | 主成功 750ms > 600ms；后备成功 510ms > 500ms | `failed / late_result_invalidated`，`output=None` |
| 预算不足/截止 | 预算 0ms 或 49ms（< 最小尝试预算 50ms） | 计划空，`rejected / deadline_exhausted`，0 次调用 |
| 非法输入 | 负预算、布尔预算、未知 data_level、字符串形式的 provider/grant/capabilities、`attempt_timeout_ms=0`、空 request_id、重复 alias/provider、负 now_ms；Fix01 额外覆盖 `build_request`/`load_catalog` 原始字符串字段 | 构造/加载期抛 `ValidationError`，不进入执行，零模型调用 |
| 单次调用截止 | Fix01：总预算 1000ms、单次上限 400ms，主或后备在 401ms 返回 `success`；迟到的 `unknown_after_submit`（1001ms） | 均 `failed / late_result_invalidated`、`output=None`；保留 `outcome_unknown=true`、`deadline_exceeded`/`attempt_deadline_exceeded` 审计标记；不重试、不调用后续候选；400ms/1000ms 边界正控有效 |
| 提示词泄漏检查 | 合成 sentinel prompt 走成功/后备/失败/拒绝路径 | 结果、计划、审计与 `repr` 均不含 sentinel；审计键严格限定 |

## 7. 未验证项与限制

1. **真实供应方/网络未验证**：无真实 HTTP 客户端、无真实鉴权/限流/超时/连接错误；`timeout`/`rate_limited`/`auth_error`/`unknown_after_submit` 等均由 `StubTransport` 模拟。`MonotonicClock` 有实现但未在真实网络调用上验证，迟到边界的真实时钟抖动未测。
2. **Python 版本**：仅在 3.10.11 运行；仓库目标 3.12 未运行验证。
3. **并发范围**：仅验证 4 线程 + Barrier 的进程内「按请求隔离配置」与调用计数；不是高并发/多进程/真实异步取消/连接池压测。
4. **估算数据**：`quality`、`cost_per_1k`、`cost_weight` 为合成值，排序结果仅用于演示规则，不代表真实模型质量或成本。
5. **审计落地**：审计记录目前只存在内存对象和演示输出中；未接现有事件/日志/存储，未实现持久化、轮转或脱敏管线。
6. **权限系统**：`allowed_providers` / `sensitive_egress_grants` 仅在本原型内生效，未接主仓 `PolicyEngine`；降级「保留原任务权限、需复核」为原型字段语义，不是已接入的审批流。
7. **对照实现**：仅阅读了 `cyrene-memory` 基线 `dc021bad…` 的 `thinker/inference.py` 与 `standalone_model.py` 作行为对照，未复制代码、未向其交付任何内容。
8. **主仓集成**：未修改 `src/`、`tests/`、根配置、共享依赖、CI 或任务书分支；接入主仓属于后续提案，尚未实现。

## 8. 建议接入点

1. `src/cyrene_mind/application/ports.py`：新增模型路由端口，将 `ModelProvider` 调用包装为 `transport`，由路由层统一处理能力/许可/数据等级/截止时间。
2. `src/cyrene_mind/policy/` 与 `PolicyEngine`：由独立策略层产出允许供应商、敏感数据出域许可与数据等级上限；路由层不做权限提升；后备沿用原任务的策略结论。
3. `src/cyrene_mind/errors.py`：`timeout`/`rate_limited` ↔ `ProviderUnavailable(retryable=True)` 且仅一次后备；`auth_error` 与 `unknown_after_submit` 使用不可重试错误直接停止，后者进入人工复核。
4. 观测/事件通道：`AttemptRecord`（别名、耗时、结果、切换理由）写入事件或观测日志，禁止写入 prompt/消息原文；`degraded=true` 触发「需复核」标记而不是新授权。
5. 测试夹具：`samples/catalog.json` 与 `samples/requests.json` 可作为 `tests/` / `eval/` 的合成回归样本；真实适配器需补充契约测试、真实超时与迟到结果验证。

## 9. 变更范围核对与回滚

提交前在仓库根目录执行（基线 `e053e330fcfae5580cab304b16649bc54560533d`）：

```sh
git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD
git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD
```

实际结果：

- `git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD`：无输出，退出码 0（无空白错误、无冲突标记）。
- `git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD`：仅以下 11 个新增路径（全部位于 `allowed_paths = experiments/exp01_model_router/`）：

```text
experiments/exp01_model_router/ACCEPTANCE.md
experiments/exp01_model_router/README.md
experiments/exp01_model_router/__init__.py
experiments/exp01_model_router/demo.py
experiments/exp01_model_router/model_router.py
experiments/exp01_model_router/sample_data.py
experiments/exp01_model_router/samples/catalog.json
experiments/exp01_model_router/samples/requests.json
experiments/exp01_model_router/stub_transport.py
experiments/exp01_model_router/test_model_router.py
experiments/exp01_model_router/verify.py
```

未触碰任何 `protected_paths`（`src/`、`tests/`、根配置、共享依赖、主面板、正式数据库、CI 及其他目录），未修改任务书分支，未合并/部署/发布。

回滚与移除：删除目录 `experiments/exp01_model_router/` 或 `git revert` 对应提交即可；无共享依赖、无数据库、无配置、无后台进程需要清理，回滚风险为零。

## 10. 结论声明

- 本地合成原型在合成目录、合成请求、本地替身与虚拟时钟下 **36/36 测试通过**（原有 27 项 + Fix01 9 项），9 个合成样例结果符合预期。
- Fix01 独立审计反例均已修复并有回归覆盖：主/后备单次截止时间生效（400ms 有效、401ms 作废且不重试不切换）；`sample_data` 不再预先把字符串字段 `tuple()`/`frozenset()` 化，错误输入明确拒绝且零调用；迟到的 `unknown_after_submit` 保留 `outcome_unknown=true`、不接受输出、不调用备用，并可通过 `deadline_exceeded` 审计。
- 上述结果属于实测（测试执行）+ 模拟（故障与时延）+ 估算（质量/成本）的组合，**不构成真实供应方或生产可用的证明**。
- 真实系统接入与生产验收状态：**待验收**。
