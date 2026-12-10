# S2-02 · Fake Adapters 与测试夹具

状态：ready
基准 Commit：`dfdaa7d`

## 目标
让 Core 能在没有任何真实存储的前提下被测试：内存版 MemoryRepository / EventRepository、可控 Clock、常用 DTO 构造夹具。

## 非目标
不实现 SQLite/生产 Adapter；不写 AstrBot 相关代码。

## 前置依赖
S2-00 已合入（`dfdaa7d`），`cyrene_mind.errors` 六类错误与 `PartialProgress` 可直接引用。

## 输入资料
· `application/ports.py` 五个 Protocol
· `domain/models.py`
· 契约 v1 第三、四节

## allowed_paths（只可改这些）
· `src/cyrene_mind/adapters/fakes.py`（新建）
· `tests/conftest.py`（新建）
· `tests/test_fakes.py`（新建）

## protected_paths（禁止修改）
· `src/cyrene_mind/application/service.py`
· `domain/models.py`、`ports.py`
· 运行中的插件目录

## 实现要求
1 `FakeMemoryRepository` / `FakeEventRepository`：实现 Protocol 全部方法；重复 `idempotency_key` 时不重复写入（幂等）；内容不同但 key 相同抛 `Conflict`。
   注意：**Profile 不单独建 Port**，按契约 v1 它是 `MemoryRepository.get_profile()` 的一部分，由 `FakeMemoryRepository` 一并实现，并支持预置一个 `ProfileSnapshot`（不存在时返回 None 或抛 `NotFound`，以契约为准）。
2 失败注入（为 S2-03 的失败恢复测试服务，不加进正式 Protocol）：
   · `fail_next_save(times=1)` / `fail_next_append(times=1)`：让下一次（或 N 次）写操作抛 `StorageError`
   · 计数消耗完后自动恢复正常，可重复设定
   · 注入状态可重置：`reset_failures()`
3 `FakeClock`：`now_utc()` 可注入固定时间。
4 `conftest.py`：提供 `make_memory()` / `make_event()` 工厂与 `fake_clock` fixture。
5 所有 fake 只存内存，不落盘。

## 验收标准
· `pytest -q tests/test_fakes.py` 全绿
· 至少覆盖：不变量第 8 条（同 `idempotency_key` 幂等，Fake 侧必须成立）、幂等重复写入、Conflict、Clock 注入、`get_profile()` 预置与缺失两种情况、失败注入生效且能自动恢复、Protocol 完整实现（`isinstance` 判不定的场景用调用全部方法验证）
· 不新增 `ProfileRepository`——若认为确有必要，停下来提案

## 交付格式
提交哈希、变更文件、pytest 输出、每个 fake 支持的方法清单。

## 风险与回滚
fake 行为若与未来真实 Adapter 不一致，必须在文件头注释写清「这是测试替身，语义以契约为准」。
