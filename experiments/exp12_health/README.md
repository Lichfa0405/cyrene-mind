# EXP-12 · 服务健康与故障监测（离线原型）

读取合成心跳、队列快照与桥接探针 JSONL，输出**健康摘要**、**异常时间线**与**恢复通知预览**。
纯标准库、只读、离线；不探测任何真实主机，不重启服务，不发送任何消息。

- 任务书：<https://github.com/Lichfa0405/cyrene-mind/blob/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md>
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`
- 当前修订：**EXP-12-Fix01**（故障恢复判定与时间线整改，见第 11 节）
- 交付目录：`experiments/exp12_health/`（仅新增，不改动其他目录）

## 1. 最小运行与复验

```sh
# 一条命令复验（跑 20 个合成场景 + 32 项验收测试，并打印结果表）
python -m experiments.exp12_health.verify

# 单次运行
python -m experiments.exp12_health.cli \
  --input experiments/exp12_health/samples/scenarios/sustained_failure/input.jsonl \
  --now 2026-12-30T00:02:30Z --text

# 只跑测试
python -m unittest experiments.exp12_health.test_health -v

# 重新生成合成样例（确定性）
python experiments/exp12_health/samples/build_samples.py
```

## 2. 输入

JSONL，每行一条记录。三种 `kind`：

| kind | 用途 | 监测对象 | 默认通道 | 关键字段 |
|---|---|---|---|---|
| `heartbeat` | 服务心跳 | `service:chat` | `chat` | `ts` `ok` `latency_ms` `error` |
| `probe` | 桥接探针 | `service:bridge` | `bridge` | `ts` `ok` `latency_ms` `error` `http_status` `body_size` |
| `queue` | 队列快照 | `dispatcher:queue` | `ops` | `ts` `queue_depth` `dispatch_paused` |

```json
{"ts":"2026-12-30T00:00:00Z","kind":"heartbeat","channel":"chat","ok":true,"latency_ms":100,"error":null}
{"ts":"2026-12-30T00:00:20Z","kind":"probe","channel":"bridge","ok":true,"latency_ms":40,"error":null,"http_status":200,"body_size":0}
{"ts":"2026-12-30T00:00:40Z","kind":"queue","channel":"ops","queue_depth":80,"dispatch_paused":true}
```

### 输入合法性（Fix01）

- `ok` 缺失时不再默认为健康：`probe` 按 `http_status` 兜底（2xx 健康 / 4xx 探针自身错误 / 5xx 不可达）。
- 缺少必要状态信息（`ok`、`error`、`http_status`、`queue_depth` 全缺）→ 隔离为 `missing_state`。
- `NaN` / `Infinity` / `-Infinity` 不是合法 JSON，直接判为 `malformed`；`1e999` 这类溢出值隔离为 `bad_number`。
- 输出用 `json.dumps(..., allow_nan=False)` 保证严格合法 JSON。

### 隔离区

下列记录不参与任何统计，只在 `quarantined` 里计数并给出明细。

| 原因 | 触发 |
|---|---|
| `malformed` | JSON 解析失败（含 NaN/Infinity）、`ts` 非法、`kind` 未知 |
| `missing_state` | 缺少必要状态字段 |
| `bad_number` | 数值字段非有限值（溢出为 Infinity 等） |
| `late` | 同一通道的时间戳回退超过 `late_tolerance_s`（默认 60s） |
| `future_timestamp` / `clock_skew` | `ts` 超前评估时刻超过 `clock_skew_s` |

## 3. 故障分类

| 原因标识 | 含义 | 触发条件 |
|---|---|---|
| `service_unreachable` | 服务不可达 | 连接拒绝/重置/DNS 失败，或 HTTP 5xx / 502/503/504 |
| `db_busy` | 数据库忙 | `error` 含 `database is locked` / `db_busy` |
| `dispatch_paused` | 停派保护 | `queue` 记录 `dispatch_paused=true` |
| `model_timeout` | 模型超时 | `error=model_timeout` / 含 `model timeout` |
| `queue_backlog` | 队列堆积 | `queue_depth ≥ backlog_threshold`（默认 50） |
| `state_stale` | 状态过期 | 最后一次有效心跳早于评估时刻 `stale_after_s`（默认 90s） |
| `probe_self_error` | 探针自身错误 | `error` 以 `probe_` 开头，或 HTTP 4xx（请求被拒） |
| `session_error` | 会话异常 | `error` 含 `session_error` / `session corrupt` |

## 4. 统计口径

- **分位数**：最近秩法，`P50/P95` 按 `ceil(q/100·n)` 取样本值。
- **无有效样本 → `unknown`**：没有任何可用延迟样本时输出字符串 `"unknown"`，**不使用 -1 占位**。
- **-1 / 负数 / NaN / Infinity**：一律无效，计入 `invalid_latency_samples`，**绝不进入任何统计**。
- **失败样本的延迟不参与分位数**（只看 `ok=true` 且有有效延迟的样本）。
- **失败率** = `failure_count / conclusive_samples`；`empty_response`（探针 HTTP 200 空正文）与
  `inconclusive`（探针自身错误）不进分母。
- 分别输出 `chat`（心跳）与 `bridge`（探针）的 `P50/P95`、样本数、失败率；`ops` 只出队列指标。

## 5. 故障跟踪与恢复（Fix01 重写）

**按「监测对象 + 通道 + 故障类型」三元组独立跟踪**，每个三元组是一个条件，各自有独立的状态机：

1. 条件第一次命中 → 建立事件（`INC-n`）；同一条件的后续命中并入同一事件（`event_count` 递增）。
2. 恢复证据必须来自**同一对象、同一通道、同一类样本**：
   - 聊天心跳健康**不能**解除桥接故障；
   - 普通心跳**不能**解除停派保护或队列堆积（只能由队列快照解除）；
   - 心跳过期**只能**由新的有效心跳解除（探针再健康也不算）。
3. 连续 `recovery_confirmations`（默认 2）个健康样本即关闭该条件，记录 `closed_at`。
4. **已确认恢复的条件再次命中 → 建立新事件**（不再与旧事件合并）。
5. **处理顺序**按 `(时间戳, 输入序号)` 稳定排序；同一时间戳下排在故障**之前**的健康样本
   不再作为恢复证据。
6. **`alert_grace_s` 语义**（默认 60s）：
   - 恢复确认的第一条健康样本必须落在最后一次异常（或上一条确认样本）之后的 `alert_grace_s` 内；
   - 相邻确认样本间隔超过 `alert_grace_s` → 确认计数清零，事件保持打开；
   - 最后一次异常后 `alert_grace_s` 内没有任何观测 → 事件标记 `silent=true`（观测中断），仍保持打开。
7. `merge_gap_s`：Fix01 后只作文档化的保留参数（显示聚合窗口），**不再影响恢复判定**。
8. `overall`：`unknown`（无有效结论）/ `critical`（存在未恢复的服务事件或心跳过期）/
   `recovered`（服务事件均已关闭）/ `healthy`。仅由 `probe_self_error` 构成的事件不计入服务告警。

## 6. 输出

`cli` 输出一份 JSON（`--out` 写文件，`--text` 额外打印可读摘要）：

| 字段 | 说明 |
|---|---|
| `overall` / `window` / `config` / `revision` | 总体判定、时间窗、生效阈值、修订号 |
| `channels.{chat,bridge,ops}` | 每通道样本数、失败率、P50/P95、原因计数、首末时间 |
| `queue` | 最新/最大深度、停派状态、阈值 |
| `heartbeat` | `fresh` / `stale` / `unknown`，最后有效心跳与年龄 |
| `reasons` | 各故障原因的异常点计数（含合成的 `state_stale`） |
| `incidents.timeline[]` | 每个事件：`id` `state` `target` `channel` `reason` `first_seen` `last_seen` `closed_at` `duration_seconds` `event_count` `silent` |
| `incidents.recovery_progress` | 未恢复事件当前的恢复确认计数（`recovery_streak`） |
| `quarantined` | 隔离样本按原因计数 + 明细（最多 20 条） |
| `recovery_previews[]` | 每个已恢复事件一条预览，逐条带 `incident_id` / `target` / `reason` |
| `recovery_preview` | 最后一条预览（兼容字段），无则 `null` |
| `suppressed_previews[]` | 因对象仍在故障中被抑制的恢复通知（`suppress_reason=target_still_failing`） |
| `notes` | 口径提示 |

**恢复通知一致性（Fix01）**：每条预览只指向一个具体已恢复事件；对象仍有未恢复事件时，
其历史恢复预览不会生成（转入 `suppressed_previews`）；预览恒为
`"dry_run": true`、`"delivered": false`、`"delivery.performed": false`，不投递到任何真实通道。

## 7. 合成样例（samples/scenarios/，20 个）

| 场景 | 覆盖点 | 期望 |
|---|---|---|
| `http_empty_state` | HTTP 200 空正文 | bridge 无结论，overall=unknown |
| `error_session` | 会话异常 + 恢复 | 1 个已关闭事件，失败率 3/9 |
| `all_failed` | 全失败 | 失败率 1.0，分位数 unknown，critical |
| `stale_heartbeat` | 心跳过期 | `state_stale` 事件未恢复 |
| `late_samples` | 迟到样本 | 1 条被隔离 |
| `transient_jitter` | 抖动后恢复 | 2 个独立事件（中间已确认恢复） |
| `sustained_failure` | 持续故障 | 事件保持 open，无恢复预览 |
| `probe_self_error` | 探针自身错误 | 不计失败率、不触发服务告警 |
| `invalid_latency` | -1 哨兵延迟 | 2 条被排除，P50=200/P95=300 |
| `taxonomy_queue` | 库忙/堆积/停派 | 3 个独立事件，各自恢复 |
| `independence_cross_object` | 跨对象独立 | 聊天健康不能解除桥接故障 |
| `queue_needs_queue_sample` | 心跳不能解除队列故障 | 两个队列事件保持 open |
| `stale_needs_heartbeat` | 心跳过期只能由心跳解除 | 探针健康不解除，新心跳后关闭 |
| `reopen_after_recovery` | 恢复后再发 | 建立新事件（共 2 个） |
| `same_ts_order` | 同时间戳顺序 | 故障前的健康样本不计入恢复 |
| `grace_boundary` | grace 边界内 | 恰好 60s 间隔 → 可恢复 |
| `grace_expired` | grace 超窗 | 计数清零，事件保持 open |
| `input_validity` | 缺 ok 的 5xx/4xx、缺字段、NaN、Infinity | 5xx→不可达、4xx→探针自身错误、其余隔离 |
| `notify_suppressed` | 对象仍在故障 | 已恢复事件的预览被抑制 |
| `notify_two_objects` | 两对象各自恢复 | 2 条预览分别指向各自事件 |

## 8. 边界与禁止事项

- 只读离线：不发起任何网络请求，不连接真实主机或生产服务，不读取真实聊天/凭据/数据库。
- 不自动重启、不自动降级、不自动改配置。
- 恢复通知只做预览，`delivered` 恒为 `false`；接入真实通知必须由人工单独授权。
- 结果是**离线判定**，不代表生产可用；阈值未经真实数据标定。

## 9. 移除办法

本实验不修改任何既有文件，删除即回滚：`rm -rf experiments/exp12_health`。

## 10. 文件清单

| 文件 | 作用 |
|---|---|
| `records.py` | 输入解析、严格 JSON、隔离判定、故障分类 |
| `health.py` | 分位数、通道统计、条件状态机、恢复判定、摘要与预览 |
| `cli.py` | 命令行入口（严格 JSON 输出） |
| `verify.py` | 一条命令复验 |
| `test_health.py` | 32 项验收测试 |
| `samples/build_samples.py` | 合成样例生成器（20 个场景） |
| `ACCEPTANCE.md` | 验收记录（含 Fix01 整改前后对照） |

## 11. Fix01 整改要点

1. 恢复判定改为按三元组独立状态机；跨对象/跨样本类型的健康样本不再误清故障。
2. 处理顺序稳定化；恢复后再发建立新事件；同时间戳前的健康样本不作恢复证据。
3. `alert_grace_s` 从"死参数"落实为恢复确认窗口 + `silent` 观测中断标记。
4. 输入合法性：HTTP 4xx/5xx 不再因缺 `ok` 被判健康；缺字段隔离；NaN/Infinity 拒绝；输出严格 JSON。
5. 恢复通知逐条指向具体事件，仍在故障中的对象不生成自身恢复通知，仍只出预览。
6. 保留原 17 项测试覆盖（其中 3 项判据随新规则修正并写明原因），新增 15 项反例测试。
7. Ruff 15 项问题清零。
