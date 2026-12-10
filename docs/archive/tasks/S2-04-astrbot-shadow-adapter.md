# S2-04 · AstrBot Adapter（Shadow Mode）

状态：blocked
基准 Commit：`720fbcb`

## 目标
做一个薄适配层：把 AstrBot 的消息转成 Core 的 DTO，在真实对话里并行跑 Core 的 recall，把结果与旧插件结果做比对记录，但不接管回复。

## 非目标
不修改运行中的插件代码；不接管回复内容；不写生产数据库；不改变现有用户可见行为。

## 写入边界（硬约束）
· 普通聊天消息只能转成 `EventEnvelope`，作为**内存中的标准化输入**，不落库。
· `MemoryRecord` 只能来自明确的记忆候选；**严禁把每条聊天消息直接当成一条记忆**。
· 本阶段的 Shadow Mode 只做 `recall` 与结果比对。
· 不写生产库、不写入正式记忆、不影响旧插件行为。

## 前置依赖
S2-03 完成。

## 输入资料
· Core 的 DTO 与 service
· 旧插件注入块日志格式（`[Cyrene Memory]` 行）
· 契约 v1 第二节 Ports

## allowed_paths（只可改这些）
· `src/cyrene_mind/adapters/astrbot_shadow.py`（新建）
· `tests/test_astrbot_shadow.py`（新建）
· `docs/adapters_astrbot.md`（新建）

## protected_paths（禁止修改）
· 插件目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory/**`
· 主仓库 `main` 分支
· 生产数据库

## 实现要求
1 消息 → `EventEnvelope` 的转换函数，字段映射写清（session、user_id、role、时间戳）；`MemoryRecord` 只留一个「候选 → 记录」的接口签名，本阶段不接真实候选来源、不落库。
2 Shadow 模式：一次请求内调用 Core 的 `recall`，与旧插件结果各自成串比对，产出差异记录（仅日志或内存，不落生产库）。
3 异常隔离范围只限 **Shadow 链路自身**：
   · Shadow 内部任何异常必须被捕获，绝不影响旧链路（旧插件是唯一对外行为来源）
   · **不得**捕获或吞掉旧插件自身的异常，也不得改写旧插件的异常处理
   · 捕获后写结构化日志，至少含：异常类型、发生阶段（转换 / 召回 / 比对）、累计计数；日志可被 grep 聚合成一条统计
4 计数器可查询（日志或内存接口任选其一），便于验收时核对「shadow 失败了多少次」。
4 单元测试用 fake 消息，不连真实 AstrBot。

## 验收标准
· `pytest -q tests/test_astrbot_shadow.py` 全绿
· 覆盖：字段映射正确、Core 抛异常时旧链路不受影响、差异记录格式可解析
· 不变量第 7 条：任何召回结果缺 `source_refs` 时**不得输出**（对应 ADR-0002 裁决一）

## 交付格式
提交哈希、变更文件、pytest 输出、字段映射表、一段「如何关闭 shadow」的说明。

## 风险与回滚
若发现 Core 的结果与旧插件差异过大，只记录、不调参——调参属于 Stage 3 的召回质量工作。
