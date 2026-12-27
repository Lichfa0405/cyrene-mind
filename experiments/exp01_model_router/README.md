# EXP-01 · 模型选择与故障降级（合成原型）

任务书：[`brief/exp-01-model-router`](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-01-model-router)
基线提交：`e053e330fcfae5580cab304b16649bc54560533d`
变更范围：仅本目录 `experiments/exp01_model_router/`。主仓源码、根配置、共享依赖、CI 均未改动。

> 这是**离线合成原型**：目录、请求、供应商与模型全部为自建匿名数据，执行使用本地脚本替身与虚拟时钟，不联网、不接触真实凭据/聊天/生产服务/付费模型。结果不能当作生产可用结论；真实验收状态为「待验收」。

## 1. 目标与最小示例

给定模型目录、任务所需能力、数据等级、允许的供应商和剩余预算（截止时间）：

1. **先过滤**（能力、许可、数据等级、模型上限、截止时间），再按分数**排序**，返回按序候选与逐项理由，以及被排除项的原因代码；
2. 用本地替身**执行一次选择**：主模型失败时只对 `rate_limited` / `timeout` 在剩余预算内切换一次合格后备；
3. 输出每次尝试的审计记录：**匿名模型别名、耗时、结果、切换理由**，不保存提示词。

## 2. 最小运行命令

在仓库根目录执行（仅需 Python 3.10+ 标准库，无第三方依赖）：

```sh
# 一条命令复验：运行全部正反例验收测试，退出码 0 表示全过
python -m experiments.exp01_model_router.verify

# 运行 9 个合成样例，查看排序理由、排除原因、尝试审计与降级标记
python -m experiments.exp01_model_router.demo
python -m experiments.exp01_model_router.demo --json

# 等价的标准测试入口
python -m unittest experiments.exp01_model_router.test_model_router -v
```

Windows 终端若出现中文编码问题，可写成 `python -X utf8 -m experiments.exp01_model_router.verify`。
本机实测环境为 Python 3.10.11（仓库目标 3.12 尚未在本机验证，见 `ACCEPTANCE.md`）。

## 3. 目录结构

| 文件 | 作用 |
| --- | --- |
| `model_router.py` | 核心原型：目录/请求 DTO、过滤与排序 `Router.plan`、执行状态机 `Router.execute`、结果与审计 DTO |
| `stub_transport.py` | `FakeClock` / `MonotonicClock`、`StubBehaviour`、`StubTransport`（按 `request_id + alias` 查脚本，不联网、不保留 payload） |
| `sample_data.py` | 读取 `samples/*.json` 并构建 `RouteRequest` |
| `samples/catalog.json` | 合成供应方与模型目录（local / trusted_cloud / ordinary_cloud 各一个合成供应方，8 个匿名模型） |
| `samples/requests.json` | 9 个合成场景：请求 + 替身脚本 + 合成 prompt 哨兵 |
| `demo.py` | 打印每个样例的排序、排除、执行、降级与审计 |
| `test_model_router.py` | 36 个正向/反向验收测试（原有 27 项 + Fix01 回归 9 项，`unittest`） |
| `verify.py` | 一条命令验收入口，打印环境与逐项结果 |
| `README.md` | 本文件 |
| `ACCEPTANCE.md` | 验收记录：环境、完整命令、预期与实际、失败样本、未验证项、接入建议 |

## 4. 输入

### 4.1 模型目录 `samples/catalog.json`

- `providers[]`：`provider_id`、`tier`（`local` / `trusted_cloud` / `ordinary_cloud`）
- `models[]`：`alias`（匿名别名，不含 vendor/真实模型名）、`provider_id`、`capabilities[]`、`max_data_level`（`public` / `internal` / `sensitive`）、`quality`（0–100 合成分数）、`cost_per_1k`（合成成本）、`enabled`

### 4.2 路由请求 `RouteRequest`

| 字段 | 含义 | 缺失/非法时的行为 |
| --- | --- | --- |
| `request_id` | 请求标识（非空） | 非法抛 `ValidationError`，不派发 |
| `required_capabilities` | 任务所需能力集合 | 非法抛 `ValidationError` |
| `data_level` | 数据等级：`public` < `internal` < `sensitive` | 未知等级抛 `ValidationError`（fail closed） |
| `allowed_providers` | 允许使用的供应商 id 列表；**这是原任务许可** | `null`/缺失：全部按 `permission_missing` 拒绝；空列表：全部 `provider_not_allowed` |
| `sensitive_egress_grants` | 额外显式出域许可：敏感数据发往可信云时必须显式列出的供应商 id | 缺失视为空（默认拒绝）；**后备切换不能新增许可** |
| `budget_ms` | 请求受理时的剩余预算（毫秒） | 负数/非整数/布尔抛 `ValidationError` |
| `attempt_timeout_ms` | 单次尝试上限（可选）；缺省则等于剩余预算 | `<= 0`/非法抛 `ValidationError` |

截止时间为 `deadline_ms = planned_at_ms + budget_ms`；单次尝试的有效截止时间为 `attempt_deadline_ms = started_ms + min(deadline_ms - started_ms, attempt_timeout_ms)`（未设 `attempt_timeout_ms` 时即 `deadline_ms`）；仓库约定的时间语义为单调毫秒。`sample_data.build_request` 与 `load_catalog` 不再在校验前做 `tuple()`/`frozenset()` 转换：JSON 中的字符串（如 `"abc"`）会被当作非法输入直接抛 `ValidationError`，不会被拆成字符或供应商授权。

## 5. 输出

### 5.1 路由计划 `RoutePlan`（`plan()`）

- `candidates[]`（排序后）：`rank`、`alias`、`provider_id`、`tier`、`score`、`quality`、`cost_per_1k`、`reason`（中文理由，含得分公式、能力、数据等级策略、供应商许可）
- `excluded[]`：`alias`、`provider_id`、`code`、`detail`
- `planned_at_ms`、`deadline_ms`、`data_level`、`allowed_providers`

排除原因代码：`model_disabled`、`provider_unknown`、`permission_missing`、`provider_not_allowed`、`capability_mismatch`、`data_policy_denied`、`model_clearance_exceeded`、`deadline_exhausted`。

### 5.2 执行结果 `ExecutionResult`（`execute()`）

- `status`：`succeeded` / `failed` / `rejected`
- `stop_reason`：如 `primary_success`、`fallback_success`、`no_qualified_fallback`、`deadline_budget_exhausted`、`auth_error_stop`、`submitted_result_unknown`、`late_result_invalidated`、`permission_missing`、`no_qualified_model`、`fallback_<failure>` 等
- `output`：仅有效成功时有值；迟到结果或失败为 `null`
- `attempts[]`：`attempt`、`alias`、`elapsed_ms`、`result`、`switch_reason`
- `degraded` / `review_required` / `permission_basis`（恒为 `"original_task"`）/ `independent_consent`（恒为 `false`）/ `outcome_unknown`
- `deadline_exceeded`：完成时间超过总 `deadline_ms`
- `attempt_deadline_exceeded`：完成时间超过单次有效截止 `attempt_deadline_ms`
- `plan`：本次实际使用的过滤排序结果

审计面 `audit_records()` 每行仅含：`request_id`、`attempt`、`alias`、`elapsed_ms`、`result`、`switch_reason`。`payload`（提示词）只传给 transport，不进入 plan / result / audit。

## 6. 策略与状态机

### 6.1 过滤（先于排序）

按顺序检查，命中第一条即排除：

1. `model_disabled`：`enabled == false`
2. `provider_unknown`：模型的 `provider_id` 不在目录中（fail closed）
3. `permission_missing`：请求未提供 `allowed_providers`（`null`）——缺少许可默认拒绝
4. `provider_not_allowed`：供应商不在 `allowed_providers`
5. `capability_mismatch`：缺少任一 `required_capabilities`
6. `data_policy_denied`：超出供应方策略上限或遇到未知供应方层级（fail closed）
7. `model_clearance_exceeded`：超出模型自身 `max_data_level`
8. `deadline_exhausted`：剩余预算 < `min_attempt_budget_ms`（默认 50ms）——不派发

### 6.2 数据等级与供应方策略

| 供应方层级 | 策略上限（未授予出域许可时） | 显式授予 `sensitive_egress_grants` 后 |
| --- | --- | --- |
| `local` | `sensitive`（不产生外部出域） | 同左（本就在本地） |
| `trusted_cloud` | `internal` | 仅对该供应商提升到 `sensitive` |
| `ordinary_cloud` | `public` | 仍为 `public`（普通云不允许 internal/sensitive） |
| 未知层级 | 拒绝（`data_policy_denied`） | 拒绝 |

模型自身 `max_data_level` 是第二道上限。敏感输入若没有任何同时通过许可与策略的候选，计划为空或仅剩本地候选，绝不隐式外发。

### 6.3 排序（过滤之后）

```
score = quality - cost_weight × cost_per_1k      # 默认 cost_weight = 10
```

排序键：`score` 降序 → `quality` 降序 → 层级偏好（`local` < `trusted_cloud` < `ordinary_cloud`，即隐私优先）→ `alias` 字典序。每条候选的 `reason` 给出完整得分与过滤依据。

### 6.4 执行与降级

| 主模型结果 | 行为 |
| --- | --- |
| `success` | 成功结束；**只调用一次**，`degraded=false`，`review_required=false` |
| `rate_limited` / `timeout` | 仅这两类可切换：若存在下一**合格**候选且剩余预算 ≥ `min_attempt_budget_ms`，**最多切换一次**；否则停止（`no_qualified_fallback` / `deadline_budget_exhausted`） |
| `auth_error` | 立即停止，不重试、不切换后备（`auth_error_stop`） |
| `unknown_after_submit` | 已提交但结果未知：立即停止，不重试、不切换后备（`submitted_result_unknown`，`outcome_unknown=true`） |
| `invalid_response` / 其他 | 不属于可切换失败，停止 |
| 完成时间 > `attempt_deadline_ms` | 结果作废（`late_result_invalidated`，`output=null`，`attempt_deadline_exceeded=true`），**立即停止且不切换后备**；若回复类型为 `unknown_after_submit`，仍保留 `outcome_unknown=true`；若同时超过 `deadline_ms`，`deadline_exceeded=true` |
| 完成时间 == `attempt_deadline_ms` | 仍在有效边界内（含等号），按回复类型正常处理 |
| 完成时间 > `deadline_ms` | 结果作废（`late_result_invalidated`，`output=null`，`deadline_exceeded=true`）；`== deadline_ms` 仍有效 |
| 后备已尝试后再失败 | 不再尝试第三个候选 |

**单次调用截止时间（Fix01）**：主模型与备用模型都受单次上限约束。例如总预算 1000ms、`attempt_timeout_ms=400` 时，主模型或后备在 401ms 返回 `success` 均视为迟到并作废，绝不将已提交且结果未知/迟到的请求当成安全重试，也不再派发后续候选。审计仍只记录 `late_result_invalidated` 与耗时，截止超限标记位于结果 DTO。

**降级语义**：后备必须来自同一份 `plan`（同一批 `allowed_providers`、同一数据等级与出域许可约束），因此保留原任务权限；一旦实际切换到后备，结果恒为 `degraded=true`、`review_required=true`、`permission_basis="original_task"`、`independent_consent=false`——降级不是第二份独立同意，也不扩大权限。

切换理由写入 `attempts[].switch_reason`：`primary`、`fallback_after_rate_limited`、`fallback_after_timeout`。

## 7. 合成样例

`samples/requests.json` 覆盖 9 个场景（每个场景自带替身脚本与合成 prompt 哨兵）：

1. `primary_success`：主模型成功，仅 1 次调用
2. `rate_limited_then_fallback`：限流后切到下一合格候选并成功
3. `timeout_then_fallback`：单次尝试 400ms 超时后，用剩余 600ms 切换后备成功
4. `sensitive_no_qualified_fallback`：敏感数据，云侧全部被过滤，本地限流后停止，零外发
5. `auth_error_stops`：鉴权失败，1 次调用后停止
6. `unknown_after_submit_stops`：已提交结果未知，1 次调用后停止
7. `late_result_invalidated`：750ms 才返回，超过 600ms 截止 → 作废
8. `missing_permission_default_deny`：缺 `allowed_providers` → 默认拒绝，零调用
9. `sensitive_with_explicit_grant`：敏感数据 + 显式授予可信云出域许可，展示许可仅提升指定供应商

所有结果均可用 `python -m experiments.exp01_model_router.demo` 直接观察。

## 8. 边界与未做事项

- 仅合成目录/请求/供应商/模型与本地替身；**不联网**、不调用真实模型或生产服务、不接数据库/常驻进程。
- 执行耗时来自 `FakeClock` 虚拟时钟与脚本替身（模拟），不是真实网络时延；`MonotonicClock` 已提供但未做真实网络验证。
- 成本/质量分数与 `cost_weight` 是合成估算，不代表真实价格或实测质量。
- Fix01 整改仅覆盖单次尝试截止时间、字符串授权/能力参数拒绝与迟到 `unknown_after_submit` 保留；真实网络超时、取消与时钟抖动仍未验证（待验收）。
- 本原型不实现全局限流器、重试退避、流式取消、真实异步传输、审计持久化/轮转；并发仅验证进程内「按请求隔离配置」语义，不是高并发压测。
- 未修改主仓任何代码/配置/共享依赖/CI；未移植 `cyrene-memory` 的参考实现（`thinker/inference.py`、`standalone_model.py` 仅作对照阅读）。
- 真实验收状态：**待验收**。

## 9. 移除办法

- 直接删除整个目录 `experiments/exp01_model_router/` 即可，无共享依赖、无根配置改动、无外部状态需要清理；
- 若已提交，使用 `git revert <commit>` 或在特性分支上丢弃该提交；不影响 `src/`、`tests/`、CI 或其他外围任务分支。
- 回滚风险：零（仅新增本目录文件）。

## 10. 建议接入点（仅提案，本单未改）

1. **Port**：在 `src/cyrene_mind/application/ports.py` 旁新增模型路由端口（输入任务能力/数据等级/允许供应商/截止时间，输出候选排序与执行结果），将 `ModelProvider` 的调用纳入 `Router.execute` 的 transport 适配层。
2. **策略**：把 `allowed_providers` / `sensitive_egress_grants` / 数据等级过滤交给现有 `PolicyEngine` 决策，路由层只消费 `allow / require_approval / deny`；保持「缺少许可默认拒绝」。
3. **错误模型**：`timeout` / `rate_limited` 对应 `ProviderUnavailable(retryable=True)` 且只允许一次后备；`auth_error` 映射 `PolicyDenied` 或不可重试错误直接停止；`unknown_after_submit` 应进入人工复核而非自动重试。
4. **审计**：`AttemptRecord` 可写入现有事件/观测通道（仅别名、耗时、结果、切换理由），不要写入 prompt/消息原文；`degraded` 时产生需复核事件，权限沿用原任务，不生成新的授权记录。
5. **测试夹具**：将 `samples/catalog.json` 与 `samples/requests.json` 作为 `tests/` 的新增合成夹具或 `eval/` 的回归样本；`ModelProvider` 真实适配器需另做契约测试与超时/迟到结果验证。
