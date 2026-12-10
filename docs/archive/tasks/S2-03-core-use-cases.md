# S2-03 · 核心用例：record / recall / get_profile

状态：blocked
基准 Commit：`720fbcb`

## 目标
让三条主路径在 Fake Adapter 上跑通，并把失败语义定清楚——尤其是 record 写 Event 成功、写 Memory 失败时的行为。

## 非目标
不接真实数据库；不改 Ports 签名；不做缓存、不做向量。

## 前置依赖
S2-00 与 S2-02 完成。

## 输入资料
· `application/service.py` 现状（record 先 Event 后 Memory）
· `ports.py`
· 契约 v1 第三、四节
· Stage 2 计划第 6 节风险 2

## allowed_paths（只可改这些）
· `src/cyrene_mind/application/service.py`
· `tests/test_service.py`（新建）

## protected_paths（禁止修改）
· `domain/models.py`、`ports.py`、`errors.py`
· `adapters/fakes.py`（需要扩展先提案）
· 运行中的插件目录

## 实现要求
1 `record()` 第一版定死为「重试收敛」，不引入跨存储事务、不改 Ports 签名：
   · 顺序：先 `append_event`，再 `save_memory`
   · Memory 写入失败：抛 `StorageError`，`partial={"completed":["event"],"pending":["memory"],"idempotency_key":key}`（字段结构由 S2-00 定义）
   · 恢复方式：调用方用**同一个 `idempotency_key`** 重试；Event 侧幂等去重，Memory 侧补写
   · 物理删除已写事件不在本阶段范围内
   · 不允许静默半成功，也不允许自行给 Ports 加补偿方法
   · **组合幂等**：同 key 必须对应同一组 Event + Memory 载荷；同 key 载荷不同 → 抛 `Conflict`，禁止出现「Event 去重成功、Memory 补写进另一份内容」
2 `recall()`：实现 `kinds` 过滤与 `limit` 约束；结果按 score 降序；为空时返回空元组而非 None。
3 `get_profile()`：新增；Port 返回 `ProfileSnapshot | None`，服务层把 `None` 转成 `NotFound` 再抛出，存在时原样返回。
4 所有异常只用 S2-00 定义的六类，不抛裸 Exception。

## 验收标准
· `pytest -q tests/test_service.py` 全绿
· 用例覆盖：正常 record、幂等重复 record、Memory 写入失败后**用同 key 重试至两边一致**、**同 key 但 Memory 内容不同 → Conflict（且不产生半写）**、recall 空结果、recall 过滤、profile 不存在（服务层抛 NotFound）
· `mypy src` 对 service.py 无新增错误

## 交付格式
提交哈希、变更文件、pytest 输出、record 失败语义的一段文字说明（写进提交信息）。

## 风险与回滚
若重试收敛在某场景下不成立（例如 Memory 侧幂等键被复用为不同内容），记录该场景并提案，不擅自加 Ports 方法。
