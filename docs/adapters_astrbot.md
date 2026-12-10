# AstrBot 消息映射层

本层只做「AstrBot 消息 → Core DTO」的纯映射，不接宿主、不做召回、不落库。
实现见 `src/cyrene_mind/adapters/astrbot_mapping.py`，测试见
`tests/test_astrbot_mapping.py`。

## 1 · 输入

一条 AstrBot 消息以普通 `dict` 传入，字段固定为六个：

| 输入字段 | 类型 | 说明 |
|---|---|---|
| `session_id` | `str` | AstrBot 会话标识（umo），非空 |
| `sender_id` | `str` | 发送者平台 ID，非空 |
| `sender_name` | `str` | 发送者显示名，允许空串 |
| `content` | `str` | 消息原文，非空；不做裁剪、改写或转义 |
| `timestamp` | `int` / `float` / `str` / `datetime` | 发送时间 |
| `message_type` | `str` | `FriendMessage` / `GroupMessage`（兼容 `private` / `group`） |

缺字段、字段为 `null`、类型不符或取值为空，一律抛
`cyrene_mind.errors.ValidationError`，不会漏出 `KeyError`。

## 2 · 字段映射表

| 输入 | 输出 | 说明 |
|---|---|---|
| `session_id` | `EventEnvelope.subject_id` | 会话作为当前主体的映射结果 |
| `session_id` | `SourceRef.session_id` / `payload["session_id"]` | 保留溯源 |
| `sender_id` | `payload["actor"]` | 发送者 ID，不直接当全局主体 ID |
| `sender_name` | `payload["actor_name"]` | 发送者显示名 |
| `content` | `payload["content"]` | 原文逐字保留 |
| `content` | `SourceRef.content_hash` | 内容的 SHA-256 |
| `timestamp` | `EventEnvelope.occurred_at` | 统一转成 aware UTC |
| `message_type` | `payload["message_type"]` | `FriendMessage → private`，`GroupMessage → group` |
| 常量 | `EventEnvelope.event_type` | `astrbot.message.received` |
| 常量 | `payload["role"]` | `user`（入站消息） |
| 派生 | `EventEnvelope.event_id` | 由 `session_id + sender_id + occurred_at + content` 的 SHA-256 生成，同一消息稳定可复现 |
| 派生 | `SourceRef.source_system` | `astrbot` |
| 派生 | `SourceRef.source_id` | 等于 `event_id` |
| 参数/时钟 | `EventEnvelope.recorded_at` | 默认 `datetime.now(UTC)`，可注入以保证确定性；必须是 aware 时间 |

映射常量集中在模块顶部的 `FIELD_MAPPING` 与 `MESSAGE_TYPE_TO_CHANNEL`，便于逐项复核。

### 时间戳规则

- 整数/浮点数、数字字符串按 Unix epoch 秒处理；
- ISO-8601 字符串支持 `Z`、`+08:00` 等偏移；
- 不带时区的 `datetime` 或 ISO 字符串按 UTC 解释；
- 带偏移的时间一律换算为 UTC，输出 `occurred_at` 的 `utcoffset()` 恒为 0。

### 未解决问题

输入里没有宿主消息 ID，`event_id` 只能由消息内容派生，`SourceRef.message_id`
暂缺。等 AstrBot 侧提供稳定消息序号后，应改为直接使用该 ID，并同步更新本表。

## 3 · 为什么普通消息只转 EventEnvelope

普通聊天消息是「发生过的事情」，不是「可检索的记忆」。按 `STAGE2_PLAN` 第 4.5 节
的写入边界，Stage 2 的 Shadow Mode 只做 `recall` 与结果比对：

- 每条聊天消息只映射成一个 `EventEnvelope`，作为**内存中的标准化输入**，不落库；
- `MemoryRecord` 只能来自**明确的记忆候选**，严禁把每条消息直接当成一条记忆；
- 因此 `memory_candidate_to_record()` 本阶段只保留签名与空实现（`NotImplementedError`），
  不接真实候选来源，也不写正式记忆。

这样做把「原始事件」和「派生记忆」分开：事件不可变、可追溯；记忆需要经过候选识别、
置信度与来源校验后才能产生。若把两者混在一起，聊天噪声会直接污染记忆库，且无法回滚。

## 4 · Shadow Mode 怎么跑、怎么关

Shadow 只在旁边比对，不接管回复。实现见
`src/cyrene_mind/adapters/astrbot_shadow.py`，测试见
`tests/test_astrbot_shadow.py`。

### 4.1 · 默认关闭

`AstrBotShadowAdapter` 的 `enabled` 默认是 `False`。也就是说，装上 Core、接上适配器
都不会自动开始比对；必须显式 `enable()`（或构造时传 `enabled=True`）才会执行一次
转换 → 召回 → 比对。

```python
from cyrene_mind.adapters.astrbot_shadow import AstrBotShadowAdapter
from cyrene_mind.application.service import MemoryApplicationService

shadow = AstrBotShadowAdapter(service, enabled=False)  # 默认就是 False
shadow.enable()   # 开始 shadow 比对
shadow.disable()  # 关掉 shadow，旧插件照常回复
```

### 4.2 · 一次 shadow 怎么跑

1. 旧插件先按原有逻辑算出候选结果，照常回复用户。
2. 把同一条消息的 `dict` 和旧候选（字符串序列）交给 `compare()`：

```python
diff = shadow.compare(message_dict, legacy_candidates)
```

3. `compare()` 内部按三个阶段执行，每个阶段各自捕获异常：
   - `convert`：`to_event_envelope(message)`，普通消息只变成内存中的 `EventEnvelope`；
   - `recall`：用 `EventEnvelope.subject_id` 与 `payload["content"]` 调
     `MemoryApplicationService.recall()`；
   - `compare`：把 Core 命中的 `memory.content` 与旧候选各自成串，算交集与差集。

4. 返回的 `ShadowDiff` 只在内存里，`to_dict()` 保留完整字段仅供内存检查；
   真正写日志的是 `to_log_dict()`：只有哈希后的 `event_ref` / `subject_ref` 与
   各项计数，不出现消息正文、记忆正文或原始会话/主体 ID。**不调用
   `save_memory` / `append_event`，不落生产库。**

`ShadowDiff` 字段：

| 字段 | 含义 |
|---|---|
| `event_id` / `subject_id` / `query` | 本次 shadow 的消息标识、主体与查询串 |
| `legacy` / `shadow` | 旧候选串、Core 命中串（保序） |
| `common` | 两边都有的串（按旧候选顺序） |
| `only_legacy` / `only_shadow` | 只在一边出现的串 |
| `order_equal` | 两个序列是否逐项相等 |
| `dropped_missing_source_refs` | 因缺 `source_refs` 被丢弃的 Core 命中数 |

### 4.3 · 不变量第 7 条

`RecallHit.source_refs` 为空的命中不会进入 `shadow`，只累加
`dropped_missing_source_refs`。这是 ADR-0002 裁决一对「召回结果缺 `source_refs`
时不得输出」的落地。

### 4.4 · 异常隔离与计数

- 只隔离 Shadow 自身的三个阶段：转换 / 召回 / 比对。任一阶段抛异常，
  `compare()` 返回 `None`，旧插件已经算好的候选与回复不受影响。
- 旧插件的异常不归本模块管：`legacy_candidates` 是**已经算好传进来**的，本模块不调用
  旧插件代码，因此不会捕获、吞掉或改写旧链路的异常。
- 失败写结构化 JSON 日志（`event=shadow_failure`），字段含 `stage`、`error_type`、
  `message_chars`、`stage_count`、`total_count`；不直接写异常原文。
- 计数可查询：

```python
shadow.failure_counts()  # {"convert": 0, "recall": 1, "total": 1}
```

### 4.5 · 怎么关掉 shadow

按优先顺序任选其一：

1. **运行时**：调用 `shadow.disable()`。下一次 `compare()` 立即返回 `None`，
   不再转换、不再召回旧消息，旧插件照常回复。
2. **构造时**：`AstrBotShadowAdapter(service)` 不传 `enabled`，默认即为关闭。
3. **不接线**：从宿主回调里移除 `compare()` 调用即可，Core 侧不需要卸载。

关闭后不影响已写入的任何数据——Shadow 本身从不写生产库。

### 4.6 · 私聊旁路试用（合成回放）

Issue #14 的验收复用同一适配器，但把私聊主体解析收窄到**宿主命名空间 + actor**，
不再用会话 ID 当映射键：

```python
shadow = AstrBotShadowAdapter(
    service,
    enabled=True,
    subject_map={
        "qq": {"alice": "person:alice", "bob": "person:bob"},
        "telegram": {"10001": "person:tg-10001"},
    },
    private_only=True,
)
```

消息在私聊模式下需额外带 `host_namespace`（平台/连接实例），例如：

```python
message = {
    "session_id": "qq:private:alice-session-b",
    "sender_id": "alice",
    "host_namespace": "qq",
    # ... 其余五个既有字段
}
```

- `subject_map` 的键是 `namespace -> actor -> Core 主体`。会话 ID 不参与查表；
  同一 actor 首次出现的新会话会沿用已配置主体。
- 也可传 `subject_resolver(namespace, actor) -> subject | None`，优先于
  `subject_map`；返回 `None` 视为未知 actor。
- 未进入新模式（不传映射/解析器且 `private_only=False`）时完全保留旧行为：
  `session_id` 即 Core 主体。
- `private_only=True` 但既无映射也无解析器 → `no_resolver`，跳过且不调用 Core，
  **不会回退到按 session 查询**。
- 缺 `host_namespace` → `missing_namespace`；映射/解析器查不到 actor →
  `unknown_actor`；非私聊 → `non_private`。四类都跳过且不调用 Core。
- 跳过只累加计数并按 `event=shadow_skip` 写 JSON 日志；可用
  `shadow.skip_counts()` 查询。
- 合成回放入口：

```bash
PYTHONPATH=src python3 -m eval.astrbot_private_pilot \
  --out docs/deliveries/S3-31-data/replay.json
```

回放覆盖同一 actor 首次新会话、不同账号、同 actor 跨命名空间、同会话键不同
actor、未知 actor、缺命名空间、无私聊解析器、非私聊输入、开关关闭、Core 故障与
“零写入”，结果全绿时退出码 0。


