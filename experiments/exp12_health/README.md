# EXP-12 · 服务健康与故障监测（离线原型）

读取合成心跳、队列快照与桥接探针 JSONL，输出**健康摘要**、**异常时间线**与**一次恢复通知预览**。
纯标准库、只读、离线；不探测任何真实主机，不重启服务，不发送任何消息。

- 任务书：<https://github.com/Lichfa0405/cyrene-mind/blob/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md>
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`
- 交付目录：`experiments/exp12_health/`（仅新增，不改动其他目录）

## 1. 最小运行与复验

```sh
# 一条命令复验（跑全部合成样例 + 17 项验收测试，并打印结果表）
python -m experiments.exp12_health.verify

# 单次运行（默认读取 transient_jitter 样例）
python -m experiments.exp12_health.cli \
  --input experiments/exp12_health/samples/scenarios/sustained_failure/input.jsonl \
  --now 2026-12-30T00:02:30Z --text

# 只跑测试
python -m unittest experiments.exp12_health.test_health -v
```

重新生成合成样例（确定性）：

```sh
python experiments/exp12_health/samples/build_samples.py
```

## 2. 输入

标准输入是 JSONL，每行一条记录。三种 `kind`：

| kind | 用途 | 关键字段 |
|---|---|---|
| `heartbeat` | 服务心跳，默认 `channel=chat` | `ts` `ok` `latency_ms` `error` |
| `probe` | 桥接探针，默认 `channel=bridge` | `ts` `ok` `latency_ms` `error` `http_status` `body_size` |
| `queue` | 队列快照，默认 `channel=ops` | `ts` `queue_depth` `dispatch_paused` |

示例：

```json
{"ts":"2026-12-30T00:00:00Z","kind":"heartbeat","channel":"chat","ok":true,"latency_ms":100,"error":null}
{"ts":"2026-12-30T00:00:20Z","kind":"probe","channel":"bridge","ok":true,"latency_ms":40,"error":null,"http_status":200,"body_size":0}
{"ts":"2026-12-30T00:00:40Z","kind":"queue","channel":"ops","queue_depth":80,"dispatch_paused":true}
```

**隔离区**：下列记录不参与任何统计，只在 `quarantined` 里计数并给出原因。

| 原因 | 触发 |
|---|---|
| `malformed` | JSON 解析失败、`ts` 非法、`kind` 未知 |
| `late` | 同一通道的时间戳回退超过 `late_tolerance_s`（默认 60s） |
| `future_timestamp` / `clock_skew` | `ts` 超前评估时刻超过 `clock_skew_s` |

## 3. 故障分类

| 原因标识 | 含义 | 触发条件 |
|---|---|---|
| `service_unreachable` | 服务不可达 | 连接拒绝/重置/DNS 失败，或 HTTP 502/503/504 |
| `db_busy` | 数据库忙 | `error` 含 `database is locked` / `db_busy` |
| `dispatch_paused` | 停派保护 | `queue` 记录 `dispatch_paused=true` |
| `model_timeout` | 模型超时 | `error=model_timeout` / 含 `model timeout` |
| `queue_backlog` | 队列堆积 | `queue_depth ≥ backlog_threshold`（默认 50） |
| `state_stale` | 状态过期 | 最后一次心跳早于评估时刻 `stale_after_s`（默认 90s） |
| `probe_self_error` | 探针自身错误 | `error` 以 `probe_` 开头（配置/权限/解析错误） |
| `session_error` | 会话异常 | `error` 含 `session_error` / `session corrupt` |

## 4. 统计口径

- **分位数**：最近秩法（nearest-rank），`P50/P95` 按 `ceil(q/100·n)` 取样本值。
- **无有效样本 → `unknown`**：没有任何可用延迟样本时输出字符串 `"unknown"`，**不使用 -1 占位**。
- **-1 与负值**：视为无效，计入 `invalid_latency_samples`，**绝不进入任何统计**。
- **失败样本的延迟不参与分位数**（只看 `ok=true` 且有有效延迟的样本）。
- **失败率** = `failure_count / conclusive_samples`，其中
  `conclusive = healthy + failures`。以下不计入分母：`empty_response`（探针 HTTP 200 但正文为空）、
  `inconclusive`（探针自身错误）。
- 分别输出 `chat`（心跳）与 `bridge`（探针）的 `P50/P95`、样本数、失败率；`ops`（队列）只出队列指标。

## 5. 时间线与告警恢复

- 每个带原因的样本产生一个异常点；相邻异常间隔 ≤ `merge_gap_s`（默认 120s）的合并为**同一事件**。
- 事件在最后一次异常之后出现连续 `recovery_confirmations`（默认 2）条健康样本即**关闭**，记录 `closed_at`。
- 达不到确认数则事件保持 `open`（持续故障），不自动结案。
- `state_stale` 会在「最后一次心跳 + 过期阈值」处补一个异常点，从而进入同一条时间线。
- 仅由 `probe_self_error` 构成的事件不计入服务健康告警（不影响 `overall`）。
- `overall` 取值：`unknown`（无有效结论）/ `critical`（存在未恢复的服务事件或心跳过期）/ `recovered`（事件均已关闭）/ `healthy`。

## 6. 输出

`cli` 输出一份 JSON（`--out` 可写文件，`--text` 额外打印可读摘要）：

| 字段 | 说明 |
|---|---|
| `overall` / `window` / `config` | 总体判定、样本时间窗、本次生效阈值 |
| `channels.{chat,bridge,ops}` | 每通道样本数、失败率、P50/P95、原因计数、首末时间 |
| `queue` | 最新/最大深度、停派状态、阈值 |
| `heartbeat` | `fresh` / `stale` / `unknown`，最后心跳与年龄 |
| `reasons` | 各故障原因的异常点计数 |
| `incidents` | 事件总数、未恢复数、已恢复数、完整时间线 |
| `quarantined` | 隔离样本计数与明细（最多 20 条） |
| `recovery_preview` | 最近一次已恢复事件的**通知预览**，无则为 `null` |
| `notes` | 口径提示（unknown 通道、被排除的延迟、未恢复事件） |

**恢复通知预览**固定 `"dry_run": true`、`"delivered": false`、`"delivery.performed": false`：
只生成文本，不投递到任何真实通道。

## 7. 合成样例（samples/scenarios/）

每个场景含 `input.jsonl` 与 `case.json`（`now` + 阈值覆盖），由 `samples/build_samples.py` 确定性生成。

| 场景 | 覆盖点 | 期望 |
|---|---|---|
| `http_empty_state` | HTTP 200 空正文 | bridge 无结论，P50/P95 为 unknown，overall=unknown |
| `error_session` | 会话异常 + 恢复 | 1 个已关闭事件，失败率 3/9，出恢复预览 |
| `all_failed` | 全失败 | 失败率 1.0，分位数 unknown，overall=critical |
| `stale_heartbeat` | 心跳过期 | `state_stale`，事件未恢复，overall=critical |
| `late_samples` | 迟到样本 | 1 条被隔离，其余 4 条正常统计 |
| `transient_jitter` | 短暂抖动 | 2 个异常点合并为 1 个事件并关闭 |
| `sustained_failure` | 持续故障 | 1 个事件始终 open，无恢复预览 |
| `probe_self_error` | 探针自身错误 | 不计失败率、不触发服务告警 |
| `invalid_latency` | -1 哨兵延迟 | 2 条被排除，P50=200、P95=300 |
| `taxonomy_queue` | 数据库忙/堆积/停派 | 三类原因分别归桶并合并 |

## 8. 边界与禁止事项

- 只读离线：不发起任何网络请求，不连接真实主机或生产服务，不读取真实聊天/凭据/数据库。
- 不自动重启、不自动降级、不自动改配置。
- 恢复通知只做预览，`delivered` 恒为 `false`；接入真实通知必须由人工单独授权。
- 结果是**离线判定**，不代表生产可用；真实接入前需要真实数据回放与阈值标定（见 `ACCEPTANCE.md`）。
- 未接入主工程：不改根配置、共享依赖、主面板、数据库或 CI。

## 9. 移除办法

本实验不修改任何既有文件，删除即完成回滚：

```sh
rm -rf experiments/exp12_health
```

如需保留运行记录，仅需备份本目录内的 `README.md` 与 `ACCEPTANCE.md`。

## 10. 文件清单

| 文件 | 作用 |
|---|---|
| `records.py` | 输入解析、隔离判定、故障分类 |
| `health.py` | 分位数、通道统计、时间线合并、恢复判定、摘要与预览 |
| `cli.py` | 命令行入口 |
| `verify.py` | 一条命令复验（样例 + 测试） |
| `test_health.py` | 17 项验收测试 |
| `samples/build_samples.py` | 合成样例生成器 |
| `samples/scenarios/*` | 10 个合成场景 |
| `ACCEPTANCE.md` | 验收记录 |
