# R1 · 04 Stage 3 改造建议

> 定位：按任务书要求，把 01–03 的结论压缩成“可进入 Stage 3 方案”的条目。
> 每条固定回答三件事：**解决哪个真实痛点 → 怎么验证 → 以什么方式引入**。
> 本文是 Stage 2 验收前的**前置草案**；Stage 2 验收后再按实际合并结果复核一次。
> 硬边界：所有外部实现只能待在适配层/独立工具后面，`Cyrene Memory` 始终是记忆权威源；禁止把 Mem0 / Letta / LLMLingua 直接 `import` 进 `src/cyrene_mind/`。

## 0 · 建议总表

| 编号 | 建议 | 优先级 | 借鉴来源 | 是否改 Core Port |
|---|---|---|---|---|
| S3-01 | 记忆抽取入口（规则优先，LLM 可选） | P0 | Mem0 抽取提示词设计 | 否 |
| S3-02 | 生产级组合幂等与哈希预去重 | P0 | Mem0 内容哈希 | 否（Adapter 内实现） |
| S3-03 | 混合召回 + `source_refs` 出口 gate | P0 | Mem0 混合召回 / Letta 分层检索 | 否 |
| S3-04 | 字符预算裁剪（借 LLMLingua 设计，不引依赖） | P1 | LLMLingua 预算/强制保留 | 否 |
| S3-05 | 离线巩固与 L1 晋升/下沉 | P1 | Letta sleep-time / compaction | 否 |
| S3-06 | `ProfileSnapshot.version` 并发检测与状态重建 | P1 | Letta `AgentState` 可重建 | 否 |
| S3-07 | 召回可解释性与审计 | P2 | Mem0 `explain` / history | 否 |
| S3-08 | CI 边界守卫（禁止外部实现进入 Core） | P0 | 任务书判据 3 | 否 |

---

## S3-01 · 记忆抽取入口（规则优先，LLM 可选）

**解决的痛点**

- `docs/stages/stage-2/STAGE2_PLAN.md` §4.5 明确：普通聊天消息只能转成 `EventEnvelope`，`MemoryRecord` 只能来自“明确的记忆候选”；当前 Core 没有抽取器，Stage 3 直接接真实对话会把每条消息当记忆。
- `docs/decisions/19_八问决议_20261203.md` §5：五类硬信息（路径 / 命令 / 报错 / 待办 / 用户明确要求）先用正则 + 白名单，不引模型。

**借鉴来源（只借鉴设计）**

- Mem0 `ADDITIVE_EXTRACTION_PROMPT` 的结构：只做 ADD、自包含事实、`Observation Date` 锚定相对时间、明确“不要抽取”的内容、输出 JSON。
- 不复制提示词原文，不引入 Mem0 依赖；只把“抽取约束”转成 Cyrene 自己的规则/提示模板。

**验证方式**

1. 固定 30–50 条真实对话样本（含路径、命令、报错、待办、明确要求、客套话、助手自我描述）。
2. 规则版断言：
   - 五类硬信息召回率 ≥ 约定阈值（建议先用基线统计，不拍脑袋定高值）；
   - 客套话/助手自我描述不产出 `MemoryRecord`；
   - 每条产出的记录都有 `source_refs`、非空 `content`、`confidence ∈ [0,1]`；
   - “上周/昨天”被锚定成具体日期（若启用 LLM 版）。
3. 失败模式测试：抽取器异常时只漏抽，不写脏数据；Core 的 `record` 不被绕过。

**引入方式**

- 位置：`adapters/extraction.py`（Stage 3 新建），实现一个 `MemoryExtractor`，输入 `EventEnvelope`，输出候选 `MemoryRecord`。
- 默认纯规则；LLM 版通过 `ModelProvider` 调用，开关默认关闭。
- 不新增/修改 Port；Core 只接收已经构造好的 `MemoryRecord`。
- 如果未来需要“模型抽取”，也只经 `ModelProvider`，不直接依赖任何厂商 SDK。

**三判据自检**

| 判据 | 结论 |
|---|---|
| 有痛点 | 是：Stage 2 §4.5 与 19_八问 §4/§5 已明确 |
| 可验证 | 是：固定样本 + 召回率/污染率/来源完整性断言 |
| 不夺主权 | 是：抽取器在 Adapter 层，Core 不依赖任何外部实现 |

---

## S3-02 · 生产级组合幂等与哈希预去重

**解决的痛点**

- `docs/deliveries/S2-03-交付说明.md` 未解决问题 2/3：组合幂等目前依赖两侧 Repository 的既有语义；Memory 首次写入失败后，同 key 换内容无法被服务层识别。
- 契约不变量 8 要求“同 `idempotency_key` 重复提交 = 无副作用”；生产 Adapter 尚未落地。

**借鉴来源（只借鉴设计）**

- Mem0 的“写入前内容哈希预去重”：先做廉价的哈希比对，再进入昂贵写入。
- 只借“预过滤”的位置，不借它的冲突语义；Cyrene 的权威仍是 `idempotency_key`。

**验证方式**

1. 幂等矩阵测试（在现有 S2-03 用例上扩展）：
   - 同 key 同 Event + 同 Memory → 无副作用；
   - 同 key 换 Memory 内容 → `Conflict`，不留第二份载荷；
   - 同 key 换 Event 内容 → `Conflict`，Event 不落库；
   - Memory 首次写入失败 → `StorageError(partial=...)`；同 key 重试相同载荷 → 收敛为一条 Event + 一条 Memory；
   - **新增**：Memory 首次失败后，同 key 提交不同 Memory 内容 → 必须 `Conflict`，不能悄悄写入新内容。
2. 哈希预去重测试：不同 key 但内容完全相同 → 由业务决定是“允许两条”还是“提示重复”；测试要锁死选择，不能靠隐式行为。

**引入方式**

- 在生产 `MemoryRepository` Adapter 内增加一张“按 key 的载荷指纹”记录（key → Event 指纹 + Memory 指纹 + 完成状态）；不改 Port。
- 哈希只作为预过滤/索引，不作为幂等权威；最终判定仍按 key + 载荷指纹。
- 如果实现发现必须给 Ports 加方法，先走 Contract Owner 提案升 v2，不在 Stage 3 私自加。

**三判据自检**

| 判据 | 结论 |
|---|---|
| 有痛点 | 是：S2-03 交付说明已列为未解决问题 |
| 可验证 | 是：幂等矩阵含“首次失败后换载荷”的反例 |
| 不夺主权 | 是：实现在 Adapter，Core 语义不变 |

---

## S3-03 · 混合召回 + `source_refs` 出口 gate

**解决的痛点**

- `FakeMemoryRepository` 目前只用空格分词做子串匹配，中文、路径、端口、错误码召回弱。
- `19_八问决议` §2/§3：FTS5 用 trigram；路径/端口/错误码走精确匹配通道；RRF（k=60）融合，精确命中置顶。
- 不变量 7：召回结果必须携带 `source_refs`；`AstrBotShadowAdapter` 已实现“无来源即丢弃”。

**借鉴来源（只借鉴设计）**

- Mem0 的“向量 + 关键词 + 实体 boost + `score_details`”混合召回。
- Letta 的“Core 常驻 / Recall 历史 / Archival 语义”分层检索思路。
- 不引入任何外部检索库；用 SQLite FTS5 + 精确匹配表即可。

**验证方式**

1. 黄金查询集（路径、端口、错误码、中文专名、普通语义各若干条），断言：
   - 精确命中置顶；
   - RRF 排序稳定、可复现；
   - 每条命中都有非空 `source_refs`；
   - 无来源命中被 gate 丢弃并计数（与 Shadow 的 `dropped_missing_source_refs` 对齐）。
2. 预算测试：精确通道最多占预算 1/3，其余由 RRF 填满；超出时按预算裁剪。
3. 性能基线：在固定数据集上记录 P95 延迟，作为后续回归基线。

**引入方式**

- 新建生产 `adapters/sqlite_memory.py`（或等价 Adapter），实现 `MemoryRepository.recall`：
  - FTS5 trigram 通道；
  - 精确匹配通道（等值 + 前缀）；
  - 可选向量通道；
  - RRF 融合与字符预算裁剪。
- `source_refs` gate 放在 Adapter 出口，不依赖调用方自觉。
- Core 的 `MemoryApplicationService.recall` 仍做 `kinds`/`limit`/排序的防御性处理。

**三判据自检**

| 判据 | 结论 |
|---|---|
| 有痛点 | 是：Fake 召回弱；19_八问 §2/§3 已定方案；不变量 7 |
| 可验证 | 是：黄金查询集 + 来源完整性 + 预算/延迟断言 |
| 不夺主权 | 是：检索在 Adapter，Core 不依赖具体库 |

---

## S3-04 · 字符预算裁剪（借 LLMLingua 设计，不引依赖）

**解决的痛点**

- `19_八问决议` §1：注入块实测 2455–2686 字符、剩余预算 844；固定段锁死 ≤1200 字符；L0 全量 37 条会挤掉召回位。
- 需要的是“按字符预算裁剪 + 精确命中优先 + RRF 填满”，不是引入一个压缩模型。

**借鉴来源（只借鉴设计）**

- LLMLingua 的预算驱动、首尾句保留、`force_tokens`、三级过滤（上下文段 → 句 → token）、压缩率指标。
- 不安装 `llmlingua`，不引入 `torch/transformers`；只在独立 venv 中做离线基准对照。

**验证方式**

1. 预算单测：输出 ≤ 1200 字符（固定段）/ ≤ 3500 字符（总注入）；超限必须裁剪，不能静默截断。
2. 保真单测：
   - `127.0.0.1:7890`、`TOOL_RESULT_MAX`、错误码、命令等强制 token 全部保留；
   - 不出现半个路径/半个错误码；
   - 首句指令与末句问题保留。
3. 对照实验（可选，独立 venv）：同一批样本上比较“字符裁剪”与“LLMLingua 压缩”的关键 token 丢失数、延迟、压缩率；结论写进 Stage 3 评估，不进入运行时。

**引入方式**

- 位置：`adapters/context_budget.py` 或 `tools/` 下的纯函数 `ContextBudgeter`。
- 输入：候选 `RecallHit` 列表 + 预算 + 强制保留 token；输出：渲染好的注入块 + 裁剪指标。
- 不新增 Port；Core 不感知压缩实现。
- 如果未来要接 LLMLingua，只作为独立进程/独立 venv 的离线工具，不写进 `pyproject.toml`。

**三判据自检**

| 判据 | 结论 |
|---|---|
| 有痛点 | 是：19_八问 §1 的 3500/1200 预算与 L0 溢出 |
| 可验证 | 是：预算/保真/对照三组测试 |
| 不夺主权 | 是：纯函数在 Adapter/工具层，Core 无依赖 |

---

## S3-05 · 离线巩固与 L1 晋升/下沉

**解决的痛点**

- `19_八问决议` §6：L1 上限 20 条；晋升 L0 需引用 ≥3 次且跨 ≥3 天；30 天未用下沉 L2；当前没有执行者。
- 记忆只增不减会挤占召回位，也会让过期信息长期污染上下文。

**借鉴来源（只借鉴设计）**

- Letta 的 sleep-time agent：在非对话时消费消息批次、重写/合并记忆块。
- Letta 的 compaction 模式：按窗口/全量摘要，保留最近上下文。
- 只借“离线整理”的位置与触发方式；Cyrene 用确定性规则 + `Clock`，不让 Agent 自编辑。

**验证方式**

1. 用可注入 `Clock` 跑时间旅行测试：
   - 引用 3 次且跨 3 天 → 晋升 L0；
   - 30 天未引用 → 下沉 L2；
   - 晋升/下沉不物理删除，只改层与 `superseded_by`/状态；
   - `ProfileSnapshot.version` 单调递增。
2. 容量测试：L1 超过 20 条时，按 `0.6 × 使用次数归一 + 0.4 × 新鲜度` 淘汰，断言不会无限增长。
3. 幂等测试：同一批消息重复跑巩固任务，结果一致，不产生重复记录。

**引入方式**

- 位置：`tools/consolidation/` 或独立定时任务（cron/worker），不属于 Core。
- 通过 `MemoryRepository` 公开方法读写；不直接碰数据库。
- 规则先行；如果未来引入摘要，只经 `ModelProvider`，且摘要结果必须落成可追溯的 `MemoryRecord`/`ProfileSnapshot`。
- 功能开关默认关闭，先在 Shadow 数据上跑。

**三判据自检**

| 判据 | 结论 |
|---|---|
| 有痛点 | 是：19_八问 §6 的容量与晋升/下沉规则无执行者 |
| 可验证 | 是：Clock 时间旅行 + 容量 + 幂等测试 |
| 不夺主权 | 是：离线任务调用 Core 接口，规则与权威都在 Cyrene |

---

## S3-06 · `ProfileSnapshot.version` 并发检测与状态重建

**解决的痛点**

- 契约不变量 6：`ProfileSnapshot.version ≥ 0` 且单调递增，用于并发覆盖检测；当前 DTO 只校验 `≥ 0`，没有并发检测实现/测试。
- Fake 只存在内存，重启即丢；Stage 3 接真实存储后必须有“状态重建”路径。

**借鉴来源（只借鉴设计）**

- Letta `AgentState` 的“持久化重建所需最小状态”思路：状态可重建，但权威源在 Cyrene。
- 不引入 Letta 服务端/数据库。

**验证方式**

1. 并发测试：两个调用者用同一个 `version` 更新画像，后提交者必须 `Conflict`，不能静默覆盖。
2. 单调性测试：每次成功更新 `version + 1`；回滚/重建后版本不回退。
3. 重建测试：从存储重新加载后，`ProfileSnapshot` 的 `attributes`、`version`、`updated_at` 与写入前一致。
4. 与 `Clock` 联动：`updated_at` 必须 UTC，且由注入时钟决定，测试可复现。

**引入方式**

- 在 `MemoryRepository` 的生产 Adapter 内实现乐观并发：读取时带 `version`，写入时 `WHERE version = ?`，影响行数为 0 则 `Conflict`。
- 不改 Ports/DTO；`ProfileSnapshot` 已冻结。
- 重建路径由 Adapter 的 `get_profile` 承担；Core 只做 `None → NotFound`。

**三判据自检**

| 判据 | 结论 |
|---|---|
| 有痛点 | 是：契约不变量 6 已冻结但未落地 |
| 可验证 | 是：并发/单调/重建三组测试 |
| 不夺主权 | 是：实现于 Adapter，Core 契约不变 |

---

## S3-07 · 召回可解释性与审计

**解决的痛点**

- `RecallHit.explanation` 是冻结字段，但 Fake 只给“matched N of M query terms”这类泛化解释；真实召回出问题时无法判断“为什么这条排第一”。
- `RecallHit.score` 需要归一到 0–1，且解释必须人可读。

**借鉴来源（只借鉴设计）**

- Mem0 的 `explain=True` / `score_details`：把语义分、BM25 分、实体 boost 分项返回。
- Mem0 `history` 的变更审计思路；Cyrene 用 `superseded_by` 表达纠错链。

**验证方式**

1. 每条命中 `explanation` 非空，且包含：命中通道（精确/FTS/向量）、分项分数、最终分数。
2. 快照测试：固定查询集下解释文本稳定，不因无关字段变化而抖动。
3. 审计测试：每次 `record`/`supersede` 都能通过 `source_refs` 与记录链追溯到来源；不物理删除。

**引入方式**

- Adapter 在构造 `RecallHit` 时填充 `explanation`；Core 不改。
- 如果需要在 `explanation` 中放结构化分项，先确认不破坏“人可读”约束；必要时放在 `metadata`，不改冻结字段语义。

**三判据自检**

| 判据 | 结论 |
|---|---|
| 有痛点 | 是：`explanation` 已冻结但 Fake 解释过弱 |
| 可验证 | 是：非空/快照/审计测试 |
| 不夺主权 | 是：解释由 Adapter 生成，Core 只消费 |

---

## S3-08 · CI 边界守卫（禁止外部实现进入 Core）

**解决的痛点**

- 任务书判据 3：任何外部实现只能待在适配层后面；禁止把 Letta / Mem0 作为 Core 依赖直接 `import` 进 `src/cyrene_mind/`。
- 研究阶段容易“顺手 import”，一旦进入主分支就很难回退。

**借鉴来源**

- 不来自外部项目；来自任务书硬边界。

**验证方式**

1. `import-linter` 或简单的 AST/字符串检查：
   - `src/cyrene_mind/**` 不得出现 `import mem0`、`import letta`、`import llmlingua`；
   - `pyproject.toml` 的运行时依赖不得新增这三个包。
2. CI 失败信息明确指向判据 3，避免后来者误改。
3. 适配层（`adapters/`）如果确实需要调用外部工具，必须走独立进程/独立 venv，并在 ADR 中登记。

**引入方式**

- 在 Stage 3 的 CI 配置中加一条静态检查；不需要改 Core 代码。
- 与现有 `ruff`/`mypy` 并列，作为质量门。

**三判据自检**

| 判据 | 结论 |
|---|---|
| 有痛点 | 是：任务书明确禁止，且研究阶段有误引入风险 |
| 可验证 | 是：静态检查可自动失败 |
| 不夺主权 | 是：守卫本身就是为了保护主权 |

---

## 1 · 建议与三条判据的总对照

| 建议 | 有痛点 | 可验证 | 不夺主权 |
|---|---|---|---|
| S3-01 抽取入口 | ✅ Stage 2 §4.5 / 19_八问 §4–5 | ✅ 样本 + 召回率/污染率 | ✅ Adapter |
| S3-02 组合幂等 | ✅ S2-03 未解决问题 2/3 | ✅ 幂等矩阵反例 | ✅ Adapter |
| S3-03 混合召回 + 来源 gate | ✅ Fake 召回弱 / 不变量 7 | ✅ 黄金查询集 | ✅ Adapter |
| S3-04 预算裁剪 | ✅ 3500/1200 预算 | ✅ 预算/保真/对照 | ✅ 纯函数 |
| S3-05 巩固与晋升 | ✅ L1 容量规则无执行者 | ✅ Clock 时间旅行 | ✅ 离线任务 |
| S3-06 画像版本 | ✅ 不变量 6 未落地 | ✅ 并发/单调/重建 | ✅ Adapter |
| S3-07 可解释性 | ✅ `explanation` 过弱 | ✅ 非空/快照/审计 | ✅ Adapter |
| S3-08 CI 守卫 | ✅ 判据 3 硬边界 | ✅ 静态检查 | ✅ 保护主权 |

## 2 · 明确不做的事

- 不把 Mem0 / Letta / LLMLingua 加进 `pyproject.toml` 或 `src/`。
- 不在 Stage 3 改冻结契约的字段语义；需要改就升 v2 并附迁移说明。
- 不把“抽取/巩固/压缩”做成 Core 内的隐式行为；它们必须是 Adapter/离线任务，可关闭、可回滚、可测试。
- 不用 LLM 替代确定性规则去做幂等、来源追踪、UTC 校验这些硬约束。

## 3 · 落地顺序建议

1. S3-02（幂等）与 S3-03（来源 gate）先做：它们是数据正确性的地基，也是 Stage 3 迁移的前置。
2. S3-01（抽取）随后：没有抽取入口，迁移后的写入语义不完整。
3. S3-04（预算）与 S3-05（巩固）并行：一个控制注入成本，一个控制记忆容量。
4. S3-06（画像版本）与 S3-07（可解释性）补齐状态与可观测性。
5. S3-08（CI 守卫）从第一天就开，防止边界被绕过。
