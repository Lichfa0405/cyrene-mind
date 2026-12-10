# Stage 2 · Core 最小闭环 项目书

> 基准 Commit：`720fbcb`（2026-12-03，Stage 2 任务包本身）
> Wave 2 / Wave 3 的基准改为上一波验收后的合并 Commit，不一直沿用初始基准。
> 设计基线：`docs/decisions/17_Core契约冻结_v1_20261203.md`、`docs/decisions/19_八问决议_20261203.md`
> 定位：证明这套 Core 架构能独立跑起来，不是把 Cyrene 一次做完。

## 1 · 完成定义（DoD）

Stage 2 结束时，下列五条同时成立才算完成：

1. 纯 Python 包可 `pip install -e .` 安装、可 `import cyrene_mind`，不依赖 AstrBot。
2. Memory / Event / Profile 三组能力都有 Port 与可工作的 Fake Adapter。
   说明：Profile 按冻结契约 v1 属于 `MemoryRepository` 的一部分（`get_profile()`），**不新增独立 ProfileRepository**；Fake 侧由 `FakeMemoryRepository` 一并实现并可预置 `ProfileSnapshot`。
3. `record` / `recall` / `get_profile` 三条路径有单元测试，且测试只用 Fake，不碰真实库。
4. 写入幂等、错误分类、来源追踪三条基础约束有测试证明。
5. AstrBot Adapter 能接入 Core 并跑 Shadow Mode（只比对、不接管回复），旧插件保持独立运行与回滚能力。

## 2 · 非目标（Stage 2 明确不做）

· 人格演化、情绪趋势、目标系统、自主行动 —— 属 Stage 4。
· 历史数据迁移与双库合并 —— 属 Stage 3。
· 第二宿主接入 —— 属 Stage 3。
· 改动正在运行的插件目录 `/root/astrbot-data/data/plugins/astrbot_plugin_cyrene_memory` —— 全程只读。
· 修改已冻结契约的字段语义 —— 需 Contract Owner 提案并升版本。

## 3 · 任务表

| 任务 | 内容 | 依赖 | 并行 |
|---|---|---|---|
| S2-00 | 契约补齐：错误模型、契约测试、接口核验 | 契约 v1 | 起点，串行 |
| S2-01 | 工程基线：安装、pytest、ruff、mypy | 无 | 可与 S2-00 并行 |
| S2-02 | Fake Adapters 与测试夹具（含 `get_profile()` 替身） | S2-00 | Wave 2 前段 |
| S2-03 | 三条核心用例与失败语义 | S2-02 合并后 | Wave 2 后段 |
| S2-04 | AstrBot Adapter（Shadow Mode） | S2-03 合并 | Wave 3a |
| S2-05 | 集成验收与回滚验证 | S2-04 合并 | Wave 3b，最后 |

## 4 · 波次

· Wave 1：S2-00（Contract Owner）、S2-01（Agent A）、S2-00 的只读复核（Agent B）
· Wave 2a：S2-02（Agent A）
· Wave 2b：S2-02 合并、Fake 行为稳定后，S2-03（Agent B）才开始写实现；等待期间 Agent B 只做测试设计（只读，不写依赖代码）
· Wave 3a：S2-04（Agent A），前置是 S2-03 已合并
· Wave 3b：S2-04 合并后，S2-05（Agent B）才开验收；等待期间 Agent B 只准备验收用例，不得把还不存在的 S2-04 产物当验收对象
· Independent Reviewer 在 3b 之后复核全部 diff 与证据

同一时刻不允许两个 Agent 改同一文件；公共接口变更只走 Contract Owner。

## 4.4 · 两条已定的契约决策（Contract Owner 拍板，其他 Agent 不再讨论）

**决策 1 · DTO 校验异常归属**
DTO 层自己负责数据合法性，校验失败一律抛 `ValidationError`（当前代码里的 `ValueError` 全部替换）。理由：错误类型应与产生错误的那一层一致，应用层不再做二次翻译。只改异常类型，不改字段名、字段语义与不变量。

**决策 2 · 跨 Repository 的组合幂等**
一个 `idempotency_key` 绑定的是**同一组 Event + Memory 业务载荷**：
· 重试必须传完全相同的载荷；
· 同 key、载荷相同 → 视为重复提交，幂等返回；
· 同 key、载荷不同（哪怕只是 Memory 内容换了）→ 抛 `Conflict`，不允许一边去重一边补写。
这条由 S2-03 用反例测试锁住，实现上不得为此给 Ports 加方法。

## 4.5 · Shadow Mode 的写入边界（S2-04 硬约束）

· 普通聊天消息只能转成 `EventEnvelope`，作为**内存中的标准化输入**，不落库。
· `MemoryRecord` 只能来自**明确的记忆候选**，严禁把每条聊天消息直接当成一条记忆。
· Stage 2 的 Shadow Mode 只执行 `recall` 与结果比对。
· 不写生产库、不写入正式记忆、不影响旧插件行为。

## 5 · 质量门（每条都要跑）

· `pytest -q` 全绿，新增测试覆盖新增行为
· 不变量第 7、8 条不在 DTO 层造异常；归属与验收见 `docs/decisions/ADR-0002-contract-gaps.md`
· `ruff check .` 与 `mypy src`（若引入，先只对 `src/` 生效）
· 不引入新运行时依赖，除非任务书明确列出并说明用途
· 每个任务一次提交（或一组逻辑提交），提交信息写明「改了什么、为什么、怎么验」

## 6 · 已知技术风险

1. **错误模型缺失**：当前代码没有任何统一异常体系，S2-00 必须先落地，否则各 Agent 会各自定义异常。
2. **record 的部分失败**：现在先写 Event 再写 Memory，前者成功后者失败会留下半完成状态。两个 Repository 不支持跨存储事务，且不允许为此改公共接口。
   第一版定死为「重试收敛」：Event 先写 → Memory 失败时抛 `StorageError`（带部分完成信息）→ **用同一个 `idempotency_key` 重试** → Event 侧幂等去重、Memory 侧补写未完成部分 → 测试断言重试后两边一致。
   错误模型需要一个「部分完成」字段，由 S2-00 的 Contract Owner 定义，其他 Agent 不得自行新增字段。
3. **旧任务书错位**：`T-005` 仍写「冻结 DTO 与 Ports」，这件事已经完成，Stage 2 不再重复；旧任务作为历史保留，不再分发。
