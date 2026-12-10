# R1 · 02 与 Cyrene 差距表

> 对照基准：`docs/decisions/17_Core契约冻结_v1_20261203.md` 的五类 Port 与八条数据不变量。
> Cyrene 现状口径：DTO 与 Ports 已冻结；`FakeMemoryRepository` / `FakeEventRepository` / `FakeClock` 已实现；**生产 Adapter 尚未落地**。因此下表中的“已覆盖”指契约与测试替身层已满足，不等于生产可用。
> 外部项目口径：`已覆盖` = 行为语义与契约等价；`做法不同` = 有相近能力但语义/边界不同；`缺` = 没有对应能力。

## 0 · 判定图例

| 标记 | 含义 |
|---|---|
| ✅ 已覆盖 | 语义等价，且能在该项目的公开接口/实现中找到对应 |
| ◐ 做法不同 | 有相近能力，但缺关键约束或语义不一致，不能直接替换 |
| ✗ 缺 | 没有对应能力，或完全不在该项目范围内 |

---

## 1 · 五类 Port 逐条对照

### 1.1 `MemoryRepository`

契约要求：

- `save_memory(memory, *, idempotency_key) -> None`
- `recall(query) -> Sequence[RecallHit]`
- `get_profile(subject_id) -> ProfileSnapshot | None`

| 项目 | 判定 | 证据与差异 |
|---|---|---|
| **Cyrene** | ✅ 已覆盖（Fake） | `FakeMemoryRepository` 实现三方法；同 key 同载荷幂等、不同载荷 `Conflict`；`recall` 带 `source_refs`；`get_profile` 未预置返回 `None`。生产 Adapter 未实现。 |
| **Mem0** | ◐ 做法不同 | 有 `add` / `search`，但没有 `idempotency_key`，也没有 `get_profile`。`add` 是“抽取 + 批量写入”管线，不是“保存一条已构造好的 `MemoryRecord`”。写入会原地改历史，不能表达 `superseded_by`。 |
| **Letta** | ◐ 做法不同 | 有块写入（core）、归档写入（archival）与检索；没有统一的 `save_memory(record, key)`，没有 `get_profile`，没有幂等 key。写入由 Agent 工具触发，应用层无法以“一条记录 + 一个 key”的粒度控制。 |
| **LLMLingua** | ✗ 缺 | 无存储、无召回、无画像；纯文本压缩函数。 |

### 1.2 `EventRepository`

契约要求：

- `append_event(event, *, idempotency_key) -> None`
- `get_event(event_id) -> EventEnvelope | None`

| 项目 | 判定 | 证据与差异 |
|---|---|---|
| **Cyrene** | ✅ 已覆盖（Fake） | `FakeEventRepository` 实现两方法；同 key 同载荷幂等、不同载荷 `Conflict`；`get_event` 按 id 返回。 |
| **Mem0** | ◐ 做法不同 | SQLite 有 `messages` 表与 `history` 表（ADD/UPDATE/DELETE 审计），但没有 `EventEnvelope` 的 `occurred_at / recorded_at` 分离，也没有公开的 `append_event(event_id, key)` / `get_event(event_id)` 契约；消息写入是抽取管线的副产物。 |
| **Letta** | ◐ 做法不同 | 消息历史持久化在 DB，`AgentState.message_ids` 维护上下文内的消息；但没有独立的“事件追加 + 按 event_id 读取”Port，也没有 `occurred_at` 与 `recorded_at` 的显式分离。 |
| **LLMLingua** | ✗ 缺 | 无事件模型。 |

### 1.3 `ModelProvider`

契约要求：

- `async generate_structured(task, input_data, output_schema) -> dict`

| 项目 | 判定 | 证据与差异 |
|---|---|---|
| **Cyrene** | ✗ 缺实现（仅 Port） | `Protocol` 已冻结；没有生产实现，测试也未覆盖真实模型；Stage 2 不引入模型调用。 |
| **Mem0** | ◐ 做法不同 | 有 `LlmFactory` 与 `llm.generate_response(..., response_format={"type": "json_object"})`，能产出结构化 JSON；但它是具体工厂直连，不是 `task + input_data + output_schema` 的 Port，也没有统一的 schema 校验/错误分类。 |
| **Letta** | ◐ 做法不同 | 有 provider registry、`LLMConfig`、模型句柄与工具调用；结构化输出依赖各 provider 的能力，不是统一 Port；服务端强绑定。 |
| **LLMLingua** | ✗ 缺 | 不是生成模型；不产出业务结构。 |

### 1.4 `PolicyEngine`

契约要求：

- `evaluate(subject_id, operation, risk_level) -> str`

| 项目 | 判定 | 证据与差异 |
|---|---|---|
| **Cyrene** | ✗ 缺实现（仅 Port） | `Protocol` 已冻结；无任何 Adapter 或测试替身。 |
| **Mem0** | ✗ 缺 | 没有策略/风险判定；写入与检索直接执行。 |
| **Letta** | ◐ 做法不同 | 有块级 `read_only`、工具规则（tool rules）等粗粒度权限，但没有“按 subject + operation + risk_level 返回策略”的统一引擎；权限模型是资源级，不是操作风险级。 |
| **LLMLingua** | ✗ 缺 | 无策略概念。 |

### 1.5 `Clock`

契约要求：

- `now_utc() -> datetime`

| 项目 | 判定 | 证据与差异 |
|---|---|---|
| **Cyrene** | ✅ 已覆盖（FakeClock） | `FakeClock` 返回注入的固定 UTC 时间；生产实现未接。 |
| **Mem0** | ◐ 做法不同 | 代码内直接 `datetime.now(timezone.utc)`，时间以 ISO 字符串写入元数据；没有可注入的 Clock，测试不能精确控制时间。 |
| **Letta** | ◐ 做法不同 | 使用数据库时间戳与服务端时钟；没有面向应用的 `Clock` Port，时间语义依赖 DB/服务端。 |
| **LLMLingua** | ✗ 缺 | 无时间概念。 |

### 1.6 Port 层小结

| Port | Cyrene | Mem0 | Letta | LLMLingua |
|---|---|---|---|---|
| MemoryRepository | ✅（Fake） | ◐ | ◐ | ✗ |
| EventRepository | ✅（Fake） | ◐ | ◐ | ✗ |
| ModelProvider | ✗（仅 Port） | ◐ | ◐ | ✗ |
| PolicyEngine | ✗（仅 Port） | ✗ | ◐ | ✗ |
| Clock | ✅（Fake） | ◐ | ◐ | ✗ |

结论：**没有任何一个外部项目可以直接实现 Cyrene 的 Port**。Mem0 与 Letta 是“能力相近但语义不同”，LLMLingua 完全在记忆系统范围之外。外部实现只能作为适配层内部的算法/提示词来源，不能替代 Core 的契约。

---

## 2 · 八条数据不变量逐条对照

| # | 不变量 | Cyrene 现状 | Mem0 | Letta | LLMLingua |
|---|---|---|---|---|---|
| 1 | 所有 datetime 必须 timezone-aware 且为 UTC | ✅ `_require_utc` 在 DTO 构造时强制 | ◐ 写入用 `datetime.now(timezone.utc)` / ISO 字符串，但无统一校验；元数据时间可被调用方覆盖 | ◐ DB 时间戳带时区，但无“必须 UTC”的领域校验；依赖数据库/服务端 | ✗ 无时间字段 |
| 2 | `confidence ∈ [0, 1]` | ✅ `MemoryRecord.__post_init__` 校验 | ✗ 无 confidence 字段 | ✗ 无 confidence 字段 | ✗ 无 |
| 3 | `subject_id` 去空白后非空 | ✅ DTO 校验 | ◐ 要求 `user_id/agent_id/run_id` 至少一个，并做 trim/空值校验；但不是统一的 `subject_id` 语义 | ◐ 依赖 `agent_id` / `user_id` 外键与 DB 约束；无统一 `subject_id` 校验 | ✗ 无 |
| 4 | `content` 去空白后非空 | ✅ DTO 校验 | ◐ 抽取结果为空文本会被跳过；查询有非空校验；但没有“记录内容不得为空白”的统一不变量 | ◐ 块 `value` 允许空串（`core_memory_replace` 用空串表示删除）；不是“内容非空”语义 | ◐ 空上下文可处理，但无“内容非空”契约 |
| 5 | `RecallQuery.limit ≥ 1` | ✅ DTO 校验 | ◐ `top_k` 校验为 `≥ 0`，允许 0；默认 20 | ◐ `top_k` 可选、默认 10；未见 `≥ 1` 的统一约束 | ✗ 无 recall；`target_token=-1` 表示不设目标 |
| 6 | `ProfileSnapshot.version ≥ 0` 且单调递增 | ✅ DTO 校验 + Fake 预置；**并发覆盖检测尚未实现/未测试** | ✗ 无画像与版本 | ✗ 无画像版本（`AgentState` 是整体状态，不是版本化画像） | ✗ 无 |
| 7 | 召回结果必须携带 `source_refs` | ✅ `FakeMemoryRepository` 复制 `memory.source_refs`；`AstrBotShadowAdapter` 丢弃无来源命中 | ✗ 返回 `id/memory/score/...`，无强制 `source_refs`；来源只能从元数据侧面还原 | ✗ 块/passage 有 id，但无“命中必须带来源引用”的契约 | ✗ 无召回 |
| 8 | 同 `idempotency_key` 重复提交 = 无副作用 | ✅ Fake + 服务层测试覆盖；**生产 Adapter 必须自行遵守，契约未提供按 key 反查载荷的能力** | ◐ 有内容哈希去重与 `linked_memory_ids`，但没有 key 级幂等；同 key 不同载荷的概念不存在 | ✗ 无 key 级幂等；块写入是覆盖式 | ✗ 无写入 |

### 2.1 不变量层小结

- **1、2、3、4、5、6**：Cyrene 已在 DTO 层强制；三个外部项目要么缺字段，要么只有弱校验，无法替代。
- **7（source_refs）**：Cyrene 的不变量由 Adapter/召回实现承接；Mem0/Letta 都只提供 id 或元数据，不提供强制来源。
- **8（幂等）**：Cyrene 的 Fake 已覆盖，但生产 Adapter 是缺口；Mem0 的“哈希去重”只能作为预过滤，不能表达“同 key 不同载荷 → Conflict”。

---

## 3 · 差距归并：真正影响 Stage 3 的五条

按“是否会在 Cyrene 自己的场景里造成问题”排序，而不是按项目热度：

1. **组合幂等的生产实现缺口**（不变量 8）。
   Stage 2 已定“同 key 绑定同一组 Event + Memory 载荷”，但生产 Adapter 还没有；Mem0 的哈希去重解决不了“同 key 换载荷”。这是 Stage 3 数据迁移前必须补的。
2. **召回来源追踪缺口**（不变量 7）。
   Cyrene 要求每条命中带 `source_refs`；外部项目都不强制。生产 Adapter 必须在召回出口做 gate，否则 Shadow 比对与审计都失真。
3. **抽取入口缺失**（Stage 2 §4.5）。
   Cyrene 明确“普通聊天消息不能直接当记忆”，但没有抽取器；Mem0 的提示词设计可以借鉴，但不能把 LLM 抽取直接塞进 Core。
4. **上下文预算缺口**（19_八问 §1/§3）。
   3500 字符注入预算、1200 字符固定段、L0 37 条会挤掉召回位；LLMLingua 能压缩，但依赖太重且会误删路径/错误码。需要的是“字符预算 + 强制保留 + RRF 填充”，不是引入模型。
5. **状态持久化与画像版本缺口**（不变量 6）。
   `ProfileSnapshot.version` 已冻结但未落地并发检测；Letta 的 `AgentState` 可重建思路可借鉴，但权威源必须留在 Cyrene。

## 4 · 结论

- **可覆盖**：Cyrene 的五类 Port 与八条不变量，外部项目没有一项能整体满足；不存在“换个库就完成 Stage 3”的选项。
- **可借鉴**：Mem0 的抽取提示词/哈希预去重/混合召回，Letta 的分层/巩固/压缩/状态重建，LLMLingua 的预算裁剪/强制保留，都是设计级借鉴。
- **不可让渡**：记忆权威源、幂等语义、来源追踪、不可变记录与 UTC 约束必须留在 `Cyrene Memory`；外部实现只能待在适配层后面。
