# R2 · 08 Stage 4 候选清单

> 排序原则：先按 **价值/成本**，再按依赖风险与契约影响。`S/M/L` 只表示相对工作量，不是工期承诺。
> 所有候选都不新增 Port 方法、不改冻结 DTO；存储 schema 的变更必须配迁移脚本与回滚。
> 每条都能指回一个已取证痛点；不写“提升效果”这类空话。

## 0 · 排序总表

| 排序 | 编号 | 候选 | 解决痛点 | 来源 | 工作量 | 依赖风险 | 契约变更 | 价值/成本 |
|---:|---|---|---|---|---|---|---|---|
| 1 | S4-01 | FTS 缺口自检 + 495 条 backfill | `memory_atoms` 3571 vs FTS 3076，约 495 条漏索引 | TencentDB-Agent-Memory | S | 无 | 否 | 极高 |
| 2 | S4-02 | 确定性预算裁剪 + 锚点保留率 | 固定段 ≤1200、总注入 3500；L0 37 条挤占召回 | LLMLingua / Amazon | S | 无（纯函数） | 否 | 极高 |
| 3 | S4-03 | 记忆评测 harness（100 题 + 证据召回） | 没有评测；“比旧插件记得更好”不可证伪 | LongMemEval / LoCoMo / MemBench | M | 无运行时依赖 | 否 | 高 |
| 4 | S4-04 | 迁移双时间轴四元组 | `graph_edges` 37,362 条只有 valid_from/to，缺“何时被系统标记失效” | Graphiti | M | 无 | 否（存储列，非 DTO） | 高 |
| 5 | S4-05 | 关系状态五维 + 版本化 | `relationship_state` 仅 1 行，无法表达“对 A 信任、对 B 警惕” | PAD / OCC / Character.AI | M | 无 | 否（attributes/metadata） | 高 |
| 6 | S4-06 | 情绪 PAD + OCC 标签进 metadata | `affective` 只有枚举，没有情绪维度与强度 | OCC / PAD | S | 无 | 否 | 高 |
| 7 | S4-07 | 人格 Big Five 版本化向量 | `ProfileSnapshot.attributes` 无 schema；人格与模型耦合 | BFI-2 / IPIP-NEO | S | 无 | 否（attributes.schema_version） | 高 |
| 8 | S4-08 | L1 溢出归档 + 可解释保留 | L1 上限 20；`archive_batches` 仅 4 条；FIFO 删除会丢重要旧事实 | MemOS / Tencent | M | 无 | 否 | 中高 |
| 9 | S4-09 | A-mem 式候选 + LLM 建链，落 `RELATIONAL` | 关联只有 `superseded_by`，没有可审计的联想边 | A-mem | M | LLM 可选，经 ModelProvider | 否 | 中高 |
| 10 | S4-10 | sqlite-vec 可选向量通道 | 现有 AstrBot vec_db 与记忆不同库；需要可选同库向量检索 | sqlite-vec | M | 中（SQLite 扩展加载/pre-v1） | 否 | 中 |
| 11 | S4-11 | Cognee 稳定节点 id + FactConflict 最小集 | `graph_nodes` 7,015 无稳定 id；关系/情绪冲突无状态机 | Cognee | M | 无 | 否 | 中 |
| 12 | S4-12 | HippoRAG 式 PPR 2 跳重排 | 单条匹配弱；多跳/跨天关联召回不足 | HippoRAG | M | 无重依赖（纯 Python） | 否 | 中 |
| 13 | S4-13 | 睡眠巩固游标 + 修正建议 | 无后台巩固；L1 108 / L2 220 / auto_facts 1056 持续膨胀 | Letta / MemOS | L | 无 | 否 | 中 |

---

## S4-01 · FTS 缺口自检 + 495 条 backfill

- **解决什么痛点**：`livingmemory.db` 的 `memory_atoms` 3,571 行，`memory_atoms_fts` 只有 3,076 行，约 495 条原子未进全文索引；迁移后检索会直接漏掉这些记忆（`docs/migration/05_宿主实测数据_20261204.md:61-62`）。
- **来源**：TencentDB-Agent-Memory 的 `rebuildFtsIndex()` / v1→v2 迁移模式（`MemoryCore` 的 FTS 重建路径）。
- **做法**：启动自检 `count(atoms) - count(fts)`；差值 >0 时按 `id NOT IN (SELECT rowid FROM fts)` 分批回填，每批 500 条，单事务；记录 `fts_built_at`、`fts_source_max_id`；迁移/重建后重置。
- **验收**：在 495 条缺口上修复前后 Recall@10 对比；构造“新增 atom 后 FTS 延迟”场景，确认下一次启动能修复；缺口最终为 0。
- **工作量**：S。
- **依赖风险**：无；只用 SQLite FTS5。
- **契约变更**：否。
- **价值/成本**：极高。一次性小改动，直接消除迁移漏检。

## S4-02 · 确定性预算裁剪 + 锚点保留率

- **解决什么痛点**：固定段 ≤1200 字符、总注入约 3500 字符；L0 全量 37 条会挤掉召回位（`docs/decisions/19_八问决议_20261203.md` §1）。当前没有“裁了什么”的记录，也没有关键 token 保护。
- **来源**：LLMLingua 的 `target_token` 优先与 `ratio/rate` 双口径；Amazon 的实体保留率；kvpress 的 `n_sink` / `max(1,...)` 思路。
- **做法**：
  - `variable_budget = 3500 - fixed_chars(≤1200)`；固定段拆 `persona` / `relationship_invariants` / 工具 schema，先占预算；
  - 召回按“精确命中 → RRF → 其余”填满；每类至少保留 1 条；
  - `force_tokens`：路径、端口、错误码、ID、数值、工具名、`source_refs` 100% 保留；
  - 日志固定输出 `origin_chars / compressed_chars / ratio / rate / budget_remaining / dropped_items`。
- **验收**：预算测试（≤1200 / ≤3500）；锚点保留率按类型统计，路径/错误码类 100%；不出现半个路径/半个错误码；与 LLMLingua 离线基准对照关键 token 丢失数。
- **工作量**：S。
- **依赖风险**：无；纯函数。
- **契约变更**：否。
- **价值/成本**：极高。直接解决当前注入预算的结构性问题。

## S4-03 · 记忆评测 harness（100 题 + 证据召回）

- **解决什么痛点**：没有记忆评测；“迁移后比旧插件记得更好”不可证伪（`docs/stages/stage-3/STAGE3_PLAN.md` DoD 4/6；F 组结论）。
- **来源**：LongMemEval 的五类能力 + 拒答；LoCoMo 的 `dia_id` 证据标签；MemBench 的 capacity 思路。
- **做法**：
  - 独立 `eval/` 目录，JSONL 冻结 100 题；只通过现有 `MemoryRepository`/`EventRepository` 读脱敏副本，`Clock` 固定 `as_of`；
  - 切片：单跳 / 多跳 / 时序 / 更新 / 拒答；每题带 `evidence_refs`；
  - 指标：答案 accuracy、`evidence_recall@k`、`evidence_precision@k`、latency；
  - 更新题必须检查“没有把 `superseded_by` 旧记录当当前事实”；
  - 配对 bootstrap 10,000 次 + McNemar + Holm–Bonferroni；预注册判定门槛。
- **验收**：同一套题在 Old / New 两套实现上跑；update 的 Δ CI 下界 >0，refusal 非劣效，macro 不低于 Old；答案对但证据不中记为“猜对”，不计入记忆收益。
- **工作量**：M。
- **依赖风险**：无运行时依赖；如用 LLM judge，必须可关闭、可缓存、固定模型版本。
- **契约变更**：否。
- **价值/成本**：高。没有它，后续所有机制升级都无法证明有效。

## S4-04 · 迁移双时间轴四元组

- **解决什么痛点**：`graph_edges` 37,362 条只有 `valid_from/valid_to`，没有“系统何时标记失效”；迁移时容易把迁移时间误写进 `valid_to`（A 组 Graphiti 结论）。
- **来源**：Graphiti 的 `valid_at / invalid_at / expired_at / reference_time`。
- **做法**：
  - `valid_at = valid_from`；`invalid_at = valid_to`（空 => null）；`expired_at = 已失效边的迁移时刻 / 有效边 null`；`reference_time = 来源 l2_events 时间`；
  - 稳定边 id：`(subject_id, edge_type, source_node, target_node, valid_from)`；
  - 查询统一提供 `as_of`；失效只写字段，不物理删除。
- **验收**：同一 `as_of` 时间点，旧 SQL 与新字段查询结果完全一致；重复执行迁移不新增边；任何边不得物理删除。
- **工作量**：M。
- **依赖风险**：无；SQLite 加列 + 索引。
- **契约变更**：否（DTO 已有 `valid_from/valid_to`；新字段放元数据/适配层列）。
- **价值/成本**：高。41k 图条目迁移的正确性基础。

## S4-05 · 关系状态五维 + 版本化

- **解决什么痛点**：`relationship_state` 仅 1 行，无法表达“对 A 信任高、对 B 警惕”“关系从亲密变疏远”（`docs/migration/01_cyrene_memory_schema.md:220-231`；E 组结论）。
- **来源**：PAD 的 dominance；OCC 的 appraisal；Character.AI 的 Definition/Lorebook 二分。
- **做法**：按 `subject_id × counterpart_id × valid_from` 建模；维度 `closeness/trust/dominance/commitment/reciprocity` ∈[0,1]，带 `confidence/evidence_refs/valid_from/valid_to/superseded_by`；每次更新写新行 + 旧行失效；`stage` 只是展示标签。
- **验收**：跨 3 个时间点的关系变化可追溯；旧行不被物理删除；并发更新不覆盖；每条维度能指回至少一条证据。
- **工作量**：M。
- **依赖风险**：无。
- **契约变更**：否（放 `ProfileSnapshot.attributes` 或 `RELATIONAL` 记录的 metadata；如新建表，属适配层 schema，不是 Port）。
- **价值/成本**：高。人格/关系从“1 行文本”变成可计算状态。

## S4-06 · 情绪 PAD + OCC 标签进 metadata

- **解决什么痛点**：`MemoryKind.AFFECTIVE` 只有枚举，没有情绪维度、强度、衰减（E 组结论）。
- **来源**：OCC 的 22 类型 + 强度；PAD 的三维连续状态与半衰期。
- **做法**：`MemoryRecord.metadata.affect = {pad:{p,a,d}, occ:{type,intensity,appraisal_ref}, half_life_hours, source_event_id, annotator, confidence}`；规则优先，LLM 只做可选标注；不从一句语气直接推断关系。
- **验收**：100 段脱敏对话双人标注，OCC 类型 Cohen's κ ≥ 约定阈值；PAD 连续值与标注相关性；衰减后仍可回溯原始事件。
- **工作量**：S。
- **依赖风险**：无。
- **契约变更**：否（metadata 扩展）。
- **价值/成本**：高。给 `affective` 一个可计算的最小 schema。

## S4-07 · 人格 Big Five 版本化向量

- **解决什么痛点**：`ProfileSnapshot.attributes` 无 schema；人格与模型耦合，换模型就变（E 组结论）。
- **来源**：BFI-2 的 5 domain + 15 facet；IPIP-NEO-120 的公共领域题项与计分。
- **做法**：`attributes.personality = {schema_version, model:"big-five", domains:{...}, facets:{...}, source:"self_report|inferred", confidence}`；全部归一化 [0,1]；渲染器只读 schema，不直接读模型提示词；自评与推断分开存。
- **验收**：同一人格向量在换模型后渲染一致；重测信度；不采集真实用户数据，只用模拟/自评。
- **工作量**：S。
- **依赖风险**：无。
- **契约变更**：否（attributes 内部 schema + `schema_version`）。
- **价值/成本**：高。人格与模型解耦的最小落地。

## S4-08 · L1 溢出归档 + 可解释保留

- **解决什么痛点**：L1 上限 20；`archive_batches` 仅 4 条；MemOS 的 FIFO 删除会丢重要旧事实（B 组结论；`19_八问` §6）。
- **来源**：MemOS 的 Working 20 / LongTerm 1500 与 DreamAction；Tencent 的 L0–L3 分层。
- **做法**：超过 20 条不删除，写 `archive_batches(candidate → committed)`；保留评分 `score = w1*relevance + w2*freshness + w3*log1p(use_count) + w4*confidence`；`freshness = max(0.30, 0.5**(days/halflife))`；下沉走 `valid_to` + `superseded_by`；晋升写新 `ProfileSnapshot(version+1)` + 一条 `SEMANTIC` 记录。
- **验收**：L1 不超过 20；溢出项 100% 可在 archive 找到；重要旧事实不被 FIFO 删除；重放幂等。
- **工作量**：M。
- **依赖风险**：无。
- **契约变更**：否。
- **价值/成本**：中高。控制容量且保持可回溯。

## S4-09 · A-mem 式候选 + LLM 建链，落 `RELATIONAL`

- **解决什么痛点**：关联只有 `superseded_by`，没有可审计的联想边；跨天/多跳召回弱（B 组结论）。
- **来源**：A-mem 的“向量 top-k 候选 + LLM 判定建链”流程。
- **做法**：新记忆写入时召回 top-k 候选；LLM 只做“从候选中选 + 关系类型 + 证据”的判定；通过后写一条 `kind=RELATIONAL` 的 `MemoryRecord`，`source_refs` 指向两端，`metadata={from,to,relation,weight,evidence_quote}`；关系类型受控枚举；失败退回纯规则/向量，不阻塞主写入。
- **验收**：50 对样本的链接 precision/recall；无自环/重复；每条边可回溯；LLM 关闭时仍能工作。
- **工作量**：M（规则版 S，LLM 版 M/L）。
- **依赖风险**：LLM 可选，经 `ModelProvider`；不引外部 SDK。
- **契约变更**：否（写现有 `RELATIONAL` kind）。
- **价值/成本**：中高。把“联想”变成可审计记录。

## S4-10 · sqlite-vec 可选向量通道

- **解决什么痛点**：现有 AstrBot vec_db 与记忆不同库；需要可选同库向量检索；但不想引服务（C 组结论）。
- **来源**：sqlite-vec 的 `vec0` 虚拟表、partition key、`distance_metric`。
- **做法**：`SqliteMemoryRepository` 内可选 `Vec0Index`；表 `record_id, embedding, subject_id PARTITION KEY, kind, confidence, valid_to`；启动从 `embeddings` BLOB 重建；查询 `MATCH + k`，应用层过滤 `superseded_by`/`valid_to`/NaN；AstrBot vec_db 仍是默认路径。
- **验收**：A/B 对比全扫与 vec0 的 Recall@10、P95、内存；确认目标镜像 `enable_load_extension` 可用；扩展不可用时自动降级。
- **工作量**：M。
- **依赖风险**：中；pre-v1 alpha + 宿主 SQLite 扩展加载限制。
- **契约变更**：否。
- **价值/成本**：中。只在“需要同库/可重建”时启用。

## S4-11 · Cognee 稳定节点 id + FactConflict 最小集

- **解决什么痛点**：`graph_nodes` 7,015 无稳定 id；关系/情绪冲突没有状态机（A 组结论）。
- **来源**：Cognee 的 `uuid5(Class:identity)`、`identity_fields/index_fields` 分离、`FactConflict`。
- **做法**：节点 id `uuid5(namespace, subject_id|node_type|normalized_name)`；身份字段与召回文本分离；冲突用最小状态机 `kind=time_varying|fixed`、`status=resolved|unresolved`、`selected_fact_id/rejected_fact_ids`；时间变化不覆盖旧记录，走 `superseded_by`。
- **验收**：同一实体重复迁移不新增节点；改描述不换 id；冲突用例可解释“为什么选 A 不选 B”。
- **工作量**：M。
- **依赖风险**：无。
- **契约变更**：否。
- **价值/成本**：中。迁移去重与冲突解释的基础。

## S4-12 · HippoRAG 式 PPR 2 跳重排

- **解决什么痛点**：单条匹配弱；多跳/跨天关联召回不足；旧库已有 7,015 节点/37,362 边（B/C 组结论）。
- **来源**：HippoRAG 的带权 PPR（d=0.5，passage 种子 0.05，hub 抑制）。
- **做法**：保持 FTS5 + 精确 + RRF(k=60) 主路径；从精确/FTS 命中抽实体作种子，RRF 前 20 条作低权重 passage 种子；只在“种子 2 跳邻居”子图上跑无向加权 PPR；PPR 作为 RRF 加权项/tie-break，不替代 RRF；无种子回退 RRF。
- **验收**：多跳集 Recall@10/MRR 提升；P95 不超预算；1 跳/2 跳对比；无图时结果不退化。
- **工作量**：M。
- **依赖风险**：无重依赖；纯 Python 实现。
- **契约变更**：否。
- **价值/成本**：中。收益依赖图质量，放 P2。

## S4-13 · 睡眠巩固游标 + 修正建议

- **解决什么痛点**：无后台巩固；`l1_working 108 / l2_events 220 / auto_facts 1056` 持续膨胀（A/B 组结论；`19_八问` §6）。
- **来源**：Letta 的 sleep-time agent `frequency/cursor/last_processed_message_id`；MemOS 的 DreamAction schema。
- **做法**：用 `Clock` + 事件表最大 `event_id` 作游标；每 N 轮/每 N 事件触发；只处理游标之后的增量；巩固任务只输出 `MemoryRecord` 的 `superseded_by/confidence/valid_to` 修正建议，由既有 Repository 写入；不直接改 L0/L1 文本；每次动作带 rationale。
- **验收**：同一批事件重放两次，第二次零写入；巩固后注入字符数不超 1200/3500；每条修正可回溯到 `source_refs`。
- **工作量**：L。
- **依赖风险**：无；但需要离线任务调度与预算上限。
- **契约变更**：否。
- **价值/成本**：中。长期收益大，但前置依赖（不可变记录、评测、归档）多，放 P2。

---

## 1 · 不建议进入 Stage 4 的项

| 项 | 理由 |
|---|---|
| mem0 / letta / cognee / graphiti / qdrant / faiss 作为运行时依赖 | 依赖重（8/69/53/9/920 crate/OpenMP+BLAS），或强依赖外部服务；违反单机插件与 Core 解耦 |
| LLMLingua / kvpress 作为运行时依赖 | torch/transformers + 大模型/GPU；与黑盒 API 不匹配 |
| amazon-science 代码 | CC BY-NC 4.0，禁商用；只能借指标 |
| MemBench 代码 | 无 LICENSE 文件；缺 runner/依赖清单 |
| Character.AI | 闭源、商业 ToS；只能借设计 |
| DeepMind context compression | 未找到官方实现；不臆造 |
| faiss ANN（当前规模） | 3,571 条 atom 用 flat/vec0 足够；IVF 训练下界 39×nlist，当前最多 nlist≈91 |
| 为“热度”新增公式 | MemOS 的 heat 未实现，A-mem/HippoRAG 无；Cyrene 已有 `_freshness` 半衰，够用；改进应接“保留/晋升/归档”，不是再加公式 |

## 2 · 契约与迁移约束

- 13 条候选全部 **不改 Port、不改冻结 DTO 字段语义**。
- S4-04 新增存储列、S4-05/S4-06/S4-07 扩展 `attributes`/`metadata`、S4-10 新增适配层表：都属于**存储 schema/适配层变更**，需要迁移脚本、备份、回滚演练；不需要升契约 v2。
- 若实现中发现必须新增 Port 方法，停止并走契约升级流程（ADR + 版本号 + 迁移说明），不在 Stage 4 私自加。

## 3 · 建议的 Stage 4 批次

| 批次 | 内容 | 理由 |
|---|---|---|
| W0（先做） | S4-01 FTS backfill + S4-02 预算裁剪 + S4-03 评测 harness | 三个 S/M 小项，先建立“可测”与“不漏检”的地基 |
| W1 | S4-04 双时间轴迁移 + S4-05 关系状态 + S4-06 情绪 + S4-07 人格 | 迁移正确性与人格/关系 schema 一起定 |
| W2 | S4-08 L1 归档 + S4-09 建链 + S4-11 稳定 id/冲突 | 记忆演化与容量控制 |
| W3 | S4-10 sqlite-vec + S4-12 PPR + S4-13 睡眠巩固 | 依赖前序数据质量，按收益评估后再做 |

## 4 · 结论

R2 的增量不在“换一个记忆框架”，而在四类机制：

1. **时间**：Graphiti 的四元组，把 37k 条边迁移从“搬字段”变成“可回放的历史”。
2. **关系**：PAD/OCC/Big Five 给 relational/affective 两类记忆一个可计算、可版本化的 schema。
3. **评测**：LongMemEval/LoCoMo 的题型与证据标签，让“记得更好”可证伪。
4. **工程闭环**：Tencent 的 FTS 自检、A-mem 的建链、MemOS 的 Dream schema、sqlite-vec 的可选同库向量通道。

先做 S4-01/02/03，能在不改契约的前提下拿到最大确定性收益；其余按数据质量与评测结果推进。
