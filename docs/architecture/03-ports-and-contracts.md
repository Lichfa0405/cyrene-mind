# Ports & Contracts

第一版使用 Python Protocol 和不可变 DTO。具体 Adapter 必须通过契约测试。

## 1. 必须有的 Port

- MemoryRepository：记录、检索、读取 profile。
- EventRepository：追加事件、按来源/主体查询。
- ModelProvider：生成结构化候选，不拥有写库权限。
- HostAdapter：把宿主事件转换为统一输入，负责身份映射。
- Clock：可注入 UTC 时间，便于测试。
- PolicyEngine：判断操作是否允许、需要确认或拒绝。

## 2. 用例边界

- `record_event`：接收标准化事件并保存来源。
- `recall`：按主体、查询和预算返回带证据的候选。
- `get_identity_snapshot`：读取身份快照，不允许隐式修改。
- `propose_profile_change`：产生变更提案，不直接应用。
- `assemble_context`：根据预算选择内容，不重写宿主原始历史。
- `evaluate_action`：输出 allow / require_approval / deny。

## 3. 契约要求

- 每个请求带 `request_id`、`subject_id` 和来源信息。
- 所有时间字段 timezone-aware UTC。
- 所有记忆召回结果包含 source references。
- 写入接口必须支持幂等键。
- 错误分类至少区分 validation、not_found、conflict、unavailable、policy_denied。
- 领域对象不能携带数据库连接、HTTP Session 或宿主对象。

## 4. 兼容策略

公共 Schema 采用显式版本号。新增字段优先可选；破坏性变化必须提供迁移和兼容窗口。没有 ADR 不得擅自更改。

## 5. get_profile 的空值边界

`MemoryRepository.get_profile(subject_id)` 在 Port 上返回 `ProfileSnapshot | None`。`None` 表示该主体尚无 profile，是正常空值而非错误：Adapter / Fake 直接返回 `None`，不自行抛 `NotFound`。把 `None` 转成 `NotFound` 是服务层（application）的职责。

## 6. S2-00 核验记录（2026-12-03）

- 五个 Protocol 中只有 `MemoryRepository.save_memory` 与 `EventRepository.append_event` 是写入方法，二者均带 `*, idempotency_key: str`；`ModelProvider` / `PolicyEngine` / `Clock` 没有写入方法，无需幂等键。
- 错误模型已落地于 `src/cyrene_mind/errors.py`：`CyreneError(code, message, *, retryable=False, partial=None)` 与六类子类，DTO 校验失败统一抛 `ValidationError`。
- 两处契约缺口按 `docs/decisions/ADR-0002-contract-gaps.md` 执行：第 7、8 条不变量不在 DTO 层造异常（第 7 条归 S2-04 / S2-05，第 8 条归 S2-02 / S2-03）；`StorageError.retryable` 默认 `True`，可构造时传 `False` 覆盖。

