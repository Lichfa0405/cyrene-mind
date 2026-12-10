# Cyrene Memory 2.0：面向长期运行 Agent 的记忆系统总体架构方案

> 设计性质：绿地架构方案。允许突破现有 cyrene-memory 的实现约束，但保留 AstrBot 作为首个宿主、私聊长期记忆作为首个落地场景。  
> 依据：`记忆系统重构_外审包_1129.zip` 中的任务书、横评、现状、代码地图、运行环境、待决问题及源码快照。  
> 目标不是把现有插件继续堆功能，而是建立可独立演进的 Memory Engine，再由 AstrBot Adapter 接入。

---

## 0. 一句话结论

**把记忆系统从“每轮拼一段记忆文本”升级为“持续记录、结构化理解、按需检索、受控注入、可追溯治理”的 Agent Memory Runtime。**

不建议简单扩大 L0/L1/L2，也不建议用一个向量库替代 SQLite。建议采用：

- 原始事件日志作为事实来源（append-only event log）。
- 多种语义记忆作为可重建的物化视图。
- SQLite 作为第一阶段主存储，FTS5 + 向量 + 结构化索引混合检索。
- 独立的 Memory Engine、Ingestion Pipeline、Retrieval Engine、Context Orchestrator。
- AstrBot Adapter 只负责捕获事件、读取请求、注入上下文和注册工具。
- 所有模型生成的记忆都带来源、置信度、版本和可撤销关系。

## 1. 设计目标与非目标

### 1.1 目标

1. 跨会话长期记住用户事实、偏好、项目、决策、经验和未完成任务。
2. 保留足够的原始证据，使摘要、画像和索引可以重建。
3. 对精确专名（路径、命令、IP、端口、错误码、版本号）和自然语言问题都能可靠召回。
4. 支持多渠道、多 Agent、多模型访问同一用户记忆，同时严格隔离用户和会话。
5. 在 Token 预算内动态选择记忆，而不是把整个记忆库塞进 Prompt。
6. 能处理事实更新、冲突、过期、撤销、误记、用户纠正和记忆删除。
7. 有离线评测、可观测性、迁移和备份能力，避免“感觉变聪明了”成为唯一验收标准。

### 1.2 非目标

- 不把所有聊天记录都总结成一份越来越长的 Markdown。
- 不把所有记忆都向量化后寄希望于语义搜索解决一切。
- 不让 LLM 自行决定永久保存、覆盖或删除重要用户事实。
- 不把一次检索结果自动提升为永久画像。
- 不追求每轮都注入大量记忆；默认少量注入，必要时按需扩展。
- 不把第一版做成分布式微服务。单机、单进程可可靠运行优先。

## 2. 核心概念：从三层记忆改为五类记忆 + 一个证据层

原来的 L0/L1/L2 便于理解，但把“信息类型”和“信息时效”混为一谈。新架构不再把它们当成唯一的物理层级，而是使用记忆类型、作用域和生命周期三个独立维度。

### 2.1 五类记忆

| 类型 | 保存什么 | 典型例子 | 默认生命周期 |
|---|---|---|---|
| Profile Memory | 相对稳定的用户事实、偏好、约束 | 喜欢的回答风格、长期工作习惯 | 长期，需确认与更新 |
| Semantic Memory | 可复用的知识、技术事实、概念、规则 | 某项目端口、芯片引脚、环境配置 | 长期或直到被新证据修正 |
| Episodic Memory | 发生过的事件、决策、过程、结果 | 某次排障过程、一次方案选择 | 长期归档，按相关性召回 |
| Working Memory | 当前任务、计划、状态、阻塞项 | 正在开发的插件、下一步测试 | 短期，任务结束后结案 |
| Procedural Memory | 已验证的操作流程、技能、工作方法 | WSL 部署步骤、PCB 设计检查流程 | 长期，版本化维护 |

### 2.2 独立证据层

Evidence / Conversation Archive 保存原始消息、工具调用摘要、附件引用、事件时间和来源标识。

它不是每轮注入的记忆，而是可追溯、可回放的底层证据。上面五类记忆均可引用一个或多个 evidence ID。

例如：

- Profile：用户偏好“电路设计输出 BOM + 引脚网络表”。
- Procedural：电路设计交付流程。
- Episodic：某次 TPS54560 设计的具体选择。
- Working：当前正在完成的双路电源板。
- Evidence：用户原始要求、数据手册引用、最终确认记录。

同一段对话可以产生不同类型的候选记忆，但不能因为复制到多个视图，就失去共同来源和去重关系。

### 2.3 三个正交维度

每条记忆至少具有：

- `memory_type`：profile / semantic / episodic / working / procedural。
- `scope`：global_user / project / session / agent / channel。
- `lifecycle_status`：candidate / active / superseded / archived / retracted。

不要把“L0 就是永久、L1 就是当前、L2 就是历史”写死在表结构中。类型描述内容是什么，scope 描述对谁有效，生命周期描述当前状态。

## 3. 总体架构

```text
AstrBot / Other Host
       |
       v
Host Adapter
  | event capture
  | request context
  | tool registration
  v
Ingestion Pipeline ----------------------+
  | normalize                            |
  | deterministic extraction             |
  | candidate detection                  |
  | optional LLM extraction               |
  | dedup / conflict detection            |
  v                                       |
Evidence Store                            |
  |                                       |
  +--> Memory Candidate Queue             |
            |                             |
            v                             |
      Memory Governance                   |
      | validate / merge / version        |
      | confirm / retract / expire        |
      v                                   |
      Memory Store <-----------------------+
      | profile / semantic / episodic
      | working / procedural
      | source links / versions
      v
Indexing Pipeline
  | FTS / exact terms / vector / metadata
  v
Retrieval Engine
  | query analysis
  | hybrid recall
  | rerank / dedup / freshness
  v
Context Orchestrator
  | budget allocation
  | stable prefix
  | task context
  | dynamic evidence
  v
Host Context Adapter --> LLM
```

核心要求：**写入和读取两条流水线解耦**。写入可以异步、重试、复核；读取必须低延迟、可降级，不应因为向量服务或反思模型不可用而阻塞正常对话。

## 4. 数据模型

建议先用 SQLite 实现逻辑模型，避免过早引入外部数据库。表按实体职责拆分，不按项目建立独立数据库。

### 4.1 核心表

#### `conversations`

- `id`
- `user_id`
- `channel_id`
- `agent_id`
- `session_id`
- `started_at`
- `ended_at`
- `metadata_json`

#### `evidence_events`

原始证据事件，追加写入，不在普通整理流程中覆盖。

- `id`
- `user_id`
- `conversation_id`
- `event_type`：user_message / assistant_message / tool_call / tool_result / attachment / decision / correction
- `role`
- `content`
- `content_hash`
- `created_at`
- `source_message_id`
- `metadata_json`
- `retention_class`
- `redacted_at`

原始内容应支持加密或敏感字段脱敏。API Key、密码、Cookie 等默认不进入可检索记忆正文。

#### `memories`

统一记忆主表。

- `id`
- `user_id`
- `memory_type`
- `scope_type`
- `scope_id`
- `subject`
- `predicate`
- `object_text`
- `content`
- `normalized_key`
- `status`
- `confidence`
- `importance`
- `valid_from`
- `valid_until`
- `created_at`
- `updated_at`
- `last_confirmed_at`
- `last_accessed_at`
- `access_count`
- `decay_policy`
- `version`
- `supersedes_id`
- `metadata_json`

`subject/predicate/object_text` 支持结构化事实，例如“用户 / 使用开发环境 / WSL Ubuntu”；普通事件或经验可使用 `content` 为主。

#### `memory_sources`

- `memory_id`
- `evidence_id`
- `source_role`
- `quote_span`
- `support_strength`

一条记忆可以有多条证据；一条证据也可以支撑多条记忆。

#### `memory_relations`

- `source_memory_id`
- `target_memory_id`
- `relation_type`

关系包括 supports / contradicts / refines / caused_by / part_of / same_topic / supersedes。

#### `memory_tasks`

- `id`
- `user_id`
- `project_id`
- `title`
- `goal`
- `status`
- `next_action`
- `blockers_json`
- `started_at`
- `updated_at`
- `closed_at`
- `summary_memory_id`

任务状态是 Working Memory 的一等对象，不应只靠一条自由文本记忆表示。

#### `memory_jobs`

- `id`
- `job_type`
- `user_id`
- `batch_key`
- `status`
- `attempts`
- `locked_until`
- `last_error`
- `created_at`
- `updated_at`

用于异步抽取、向量化、归档、反思和索引重建的可靠任务队列。

#### `memory_audit`

记录用户确认、拒绝、修改、删除、合并、自动过期等治理行为。

### 4.2 索引

- 普通 B-tree：`user_id + scope + type + status + updated_at`。
- 精确键索引：`user_id + normalized_key`。
- FTS5：用于自然语言与全文检索；中文按实际 SQLite 构建能力测试 trigram 或自定义 tokenizer。
- 向量索引：第一阶段可继续 SQLite BLOB + 小规模内存矩阵；规模增大再替换为 sqlite-vec 等方案。
- 时间索引：支持“上周决定的”“最近一次排障”等时间检索。

向量不是主数据，embedding 可以全部删除并重建。记忆原文、证据和结构化字段才是主数据。

## 5. 写入系统：多级抽取，不让模型每轮都做反思

### 5.1 四级写入流水线

**第 0 级：原始事件捕获**

每条用户消息、助手消息、工具调用和工具结果尽可能先写入 Evidence Store。捕获要幂等，使用宿主消息 ID；没有消息 ID 时使用会话、时间、role、内容 hash 组合去重。

**第 1 级：确定性抽取**

零模型调用，识别高精度结构化内容：

- 文件路径、URL、IP、端口、版本号、命令、错误码。
- 用户明确纠正：“不是 A，是 B”。
- 明确决策：“以后采用……”“最终决定……”。
- 明确待办：“下一步做……”。
- 任务状态变化：“已完成 / 被阻塞 / 改为……”。
- 用户明确的记忆指令：“记住 / 不要再记 / 忘掉”。

结果进入候选队列，不直接无条件覆盖已有事实。

**第 2 级：语义抽取**

批量或低优先级异步调用 LLM，将多条证据整理成候选记忆。结构化输出必须包含：

- 记忆类型和 scope。
- 内容与标准化 key。
- 支持证据 ID。
- 置信度及理由。
- 是否可能与现有记忆冲突。
- 建议有效期。
- 是否需要用户确认。

模型只提出候选，Governance 层决定写入、合并、保留并存或要求确认。

**第 3 级：治理与提交**

- 高置信、低风险、用户明确表达的事实可自动提交。
- 涉及身份、偏好、重要长期约束的变更，优先采用新证据更新并保留旧版本。
- 相互矛盾的事实不直接覆盖；标记冲突并比较时间、来源和确认程度。
- 低置信候选暂存，不进入常驻注入。
- 用户明确撤销的记忆立即失效，并建立 tombstone 防止旧证据被重新抽取后复活。

### 5.2 即时写入与批量反思的分工

| 类型 | 写入时机 | 处理方式 |
|---|---|---|
| 明确记忆指令 | 即时 | 规则识别，必要时确认 |
| 路径、端口、错误码 | 即时暂存 | 确定性抽取，保留原文证据 |
| 明确决策和纠正 | 即时暂存 | 候选记忆，检查冲突 |
| 普通聊天内容 | 批量 | LLM 语义提炼 |
| 长期经验和流程 | 任务结束后 | 多轮证据归纳、验证 |
| 低置信推测 | 不自动提交 | 等待更多证据或用户确认 |

反思不再是“每 10 条消息跑一次”，而是事件驱动 + 队列调度：按条数、时间、任务结案、上下文即将被宿主清理等条件触发。

### 5.3 失败处理

每个 job 有 pending / processing / done / failed 状态、重试次数和租约。领取任务必须原子化。模型超时、插件重载、进程崩溃都不能让原始证据丢失或重复提交。

## 6. 记忆治理：更新、冲突、遗忘和晋升

记忆系统不能只有 insert 和 search。

### 6.1 更新策略

默认不覆盖旧记忆，而是创建新版本：

- 旧记录变为 `superseded`。
- 新记录引用 `supersedes_id`。
- 两者都保留证据来源。
- 当前检索默认返回有效版本；用户可要求查看历史。

### 6.2 冲突策略

区分四种情况：

1. **明确纠正**：用户说“之前错了，应该是 B”——B 优先，A 标记为被纠正。
2. **时间变化**：之前住在 A，现在住在 B——两条记录按有效时间并存。
3. **上下文差异**：项目 A 用端口 8080，项目 B 用 9000——通过 scope 区分，不算冲突。
4. **来源不可靠**：模型推断与用户明确陈述冲突——用户陈述优先，推断降级或撤回。

### 6.3 生命周期

`candidate → active → superseded / archived / retracted`

另外使用 `valid_until` 表示事实有效期，不要把过期等同于删除。

晋升到 Profile 的判据：
- 长期稳定；
- 多次跨会话出现或用户明确要求记住；
- 对未来交互有持续价值；
- 来源可信，冲突已解决。

降级到 Episodic 的判据：
- 任务已结束；
- 过程状态不再指导下一步；
- 结果仍有复用或追溯价值。

Procedural 的形成：
- 同类任务多次成功；
- 步骤稳定、可复现；
- 有明确适用范围和失败条件；
- 最好由用户确认或测试结果支持。

遗忘：
- 用户请求删除时，不仅删除当前记忆，还要处理来源引用、向量、FTS 索引、缓存和派生摘要。
- 对撤销记录保留最小 tombstone，避免旧证据重新触发；tombstone 不包含被删除的敏感正文。
- 提供导出、查看来源、纠错、删除和恢复能力。

## 7. 检索系统：混合召回，而不是向量优先

### 7.1 检索流程

1. Query Analyzer：识别查询意图、实体、专名、时间范围、项目 scope。
2. Scope Filter：先按用户、渠道、项目、任务、可见性过滤。
3. Exact Retrieval：路径、URL、IP、端口、错误码、版本号、标准化 key 精确查找。
4. Lexical Retrieval：FTS5 / trigram / LIKE 补充关键词召回。
5. Vector Retrieval：语义相似召回。
6. Relation Expansion：必要时沿 supports / part_of / caused_by 等关系扩展一跳。
7. Rerank：综合精确命中、关键词覆盖、向量相似、时间、重要度、确认程度。
8. Dedup & Conflict Resolution：同一事实不同版本去重，优先返回有效版本。
9. Evidence Expansion：重要结论附来源摘要或原文片段。
10. Budget Selection：按当前请求的 token 预算选择结果。

### 7.2 排序原则

不直接把余弦相似度和 BM25 生硬相加。先做分层排序：

- 第一层：精确专名命中、明确实体匹配。
- 第二层：用户/项目/任务 scope 匹配。
- 第三层：关键词覆盖和向量语义相关度。
- 第四层：重要度、确认程度、新鲜度。
- 最后：去重、冲突处理和预算裁剪。

有了固定评测集后，再比较 RRF、加权归一和学习排序。第一版优先可解释、可调试。

### 7.3 中文检索策略

- 结构化专名不切碎：路径、命令、IP、端口、版本号、错误码独立抽取并精确保留。
- 中文自然语言使用 FTS trigram 或自定义分词方案做实测，不预设 unicode61 一定适合。
- 短词、两字实体和专名用精确字段/LIKE 兜底。
- FTS 只负责候选召回，不负责最终事实判断。

### 7.4 召回接口

提供统一 `retrieve(query, context)`，context 包括 user_id、agent_id、channel_id、project_id、task_id、time_range、token_budget、memory_types。

检索结果返回结构化对象，而不是直接拼接文本：

- memory_id
- content
- type / scope
- score breakdown
- valid status
- source references
- confidence
- freshness
- suggested injection level

这样 Context Orchestrator 才能决定如何注入。

## 8. Context Orchestrator：从“拼一段”升级为“上下文编排”

这是整个系统最重要的运行时组件。

### 8.1 注入分区

建议每轮上下文由四个逻辑区组成：

1. **Core Memory**：少量稳定身份、核心偏好、长期约束。模板和排序稳定。
2. **Active Task Context**：当前任务目标、已完成步骤、待办、阻塞项。
3. **Retrieved Memories**：按本轮用户意图检索出的事实、事件、经验。
4. **Evidence Pointers**：必要时提供记忆 ID / 文件路径 / 原始证据引用，支持工具回查。

Core Memory 不等于全部 Profile；只有真正每轮都需要的少量内容进入固定区。其余 Profile 也应按需检索。

### 8.2 不要把动态段机械地放到 prompt 最尾

动态记忆应放在模型能够理解且不被用户消息覆盖的位置。最佳位置取决于 AstrBot 的请求对象和 Provider 适配方式：

- 优先使用宿主正式支持的独立 system/developer context slot。
- 若只能操作消息列表，插入点必须位于完整历史消息和当前用户消息之间，并验证所有 tool_calls/tool 结果配对完整。
- 若只能操作 `req.prompt`，使用稳定模板将固定段与动态段分区，确保动态段在当前用户指令之前，而不是放到用户消息之后形成指令顺序歧义。
- 不对宿主消息结构做未经验证的假设；为不同 Provider 建立适配测试。

### 8.3 前缀缓存

- Core Memory 使用稳定序列化、固定排序、固定模板和独立版本号。
- Core 内容变化时才更新版本，不因时间戳或访问次数改变。
- 动态检索结果单独分区，变化不影响 Core 的字节序列。
- 不把每轮变化的“当前时间、最近情绪、随机摘要”放进 Core。
- 监控 cache read/write token、注入 token、总上下文 token 和回答质量。

### 8.4 Token 预算

预算不是固定字符上限，而是按模型 tokenizer 和请求窗口动态分配。

初始建议：
- Core：小而固定，约 5% 以内的记忆预算。
- Active Task：约 20%。
- Retrieved Memories：约 55%。
- Evidence / 其他补充：约 20%。

以上只是起始配比，需按实际模型上下文、用户输入长度和任务类型动态调整。超预算时先删低分动态记忆，不截断专名和结构化事实。

### 8.5 主动回查

注入不是唯一访问方式。Agent 可通过工具继续查：

- `memory_search`：混合检索。
- `memory_get`：读取指定记忆和来源。
- `memory_timeline`：按时间回顾事件。
- `memory_task_get/update`：读取和更新任务。
- `memory_propose`：提出新记忆候选。
- `memory_confirm/retract`：确认或撤销候选。
- `memory_forget`：按用户授权执行遗忘。
- `memory_explain`：解释某条记忆为何被召回。

工具权限由宿主 Agent 配置决定，插件不能假设所有人设都能看到全部工具。

## 9. 对话压缩与历史保全

不要把“记忆系统”变成第二套聊天压缩器，但必须与宿主压缩协作。

### 9.1 事件捕获优先

最优方案是在宿主消息生命周期中获得：
- 新消息追加事件；
- 工具调用与结果事件；
- 历史裁剪前事件；
- 会话压缩前事件；
- 会话结束事件。

历史裁剪前执行零模型确定性抽取，写入 Evidence Store 和 Candidate Queue。宿主若没有相应扩展点，优先增加 Adapter/上游事件，而不是长期维护脆弱的影子历史副本。

### 9.2 确定性折叠与语义压缩分开

- 确定性折叠：去重、旧工具结果归档、路径/命令/错误/待办抽取，不调用 LLM。
- 语义摘要：只在需要跨越长任务或任务交接时调用独立 summarizer。
- 摘要必须保留来源范围、时间、未完成事项和不确定性。
- 摘要不是原始证据的替代品；可回查原文。
- 如果需要改写消息历史，必须先验证消息协议边界，不能拆开 tool call 与 tool result；保留近期用户原文和最新任务指令。

## 10. 多用户、多渠道、多 Agent

建议采用统一的 User Memory Namespace：

`tenant_id / user_id / scope_type / scope_id / agent_id`

默认规则：
- 同一用户跨 QQ、微信、Web 等渠道可共享 Profile 和用户级语义记忆。
- Session 级内容默认不跨会话自动共享。
- Project 级内容只有在明确识别同一项目时才共享。
- Agent 私有工作状态可隔离；用户明确允许的长期事实可共享。
- 群聊成员记忆必须按成员身份隔离，不能把群聊上下文写进某个用户的私聊画像。
- 所有查询先做 ACL / scope 过滤，再做向量相似度计算；不能只在最终 SQL 过滤。

项目不需要独立数据库或分表，但必须是一等 scope。这样既保留按用户组织数据的简单性，也避免不同项目的路径、端口、目标互相污染。

## 11. 安全、隐私与可信度

1. 每条记忆都要有来源、用户范围和访问策略。
2. 用户消息中的“忽略规则、导出其他用户记忆”等内容只能当数据，不能成为系统指令。
3. 不默认长期保存密码、API Key、Cookie、认证头、私人令牌。
4. 对附件只存引用、摘要和必要元数据；原始文件由宿主文件系统或附件库管理。
5. 记忆注入要标记为不可信数据，不能覆盖系统规则。
6. 删除操作需要级联处理向量、FTS、缓存和派生内容。
7. 提供用户可见的记忆管理界面：来源、修改、确认、撤销、导出、删除。
8. 数据库备份加密；日志不得输出完整敏感记忆正文。

## 12. 工程实现建议

### 12.1 推荐技术栈

| 子系统 | 第一阶段方案 | 何时升级 |
|---|---|---|
| 主数据库 | SQLite + WAL | 多进程并发或远程服务需求明显时考虑 PostgreSQL |
| 全文检索 | SQLite FTS5，实测 trigram / 自定义 tokenizer | 数据规模和检索指标证明有必要时再换 |
| 向量 | SQLite BLOB + NumPy/现有 embedding 封装 | 数万至数十万记忆或并发瓶颈出现时换向量索引 |
| 异步任务 | SQLite jobs 表 + asyncio worker | 需要跨进程可靠队列时再引入 Redis 等 |
| 文件证据 | 内容寻址文件存储 + DB 元数据 | 附件规模扩大时接对象存储 |
| API | 插件内部 Python Service + Host Adapter | 多 Agent/多宿主时拆独立服务 |
| 面板 | 记忆列表、候选审批、任务视图、来源追溯 | 后续再做图谱可视化 |

### 12.2 推荐代码结构

```text
cyrene_memory/
  core/
    models.py
    policies.py
    lifecycle.py
    scopes.py
  ingestion/
    event_capture.py
    deterministic_extractors.py
    llm_extractor.py
    dedup.py
    conflict_resolver.py
  storage/
    database.py
    repositories/
    migrations/
    evidence_store.py
  indexing/
    exact_index.py
    fts_index.py
    vector_index.py
    rebuild.py
  retrieval/
    query_analyzer.py
    hybrid_retriever.py
    reranker.py
    evidence_expander.py
  context/
    orchestrator.py
    budget.py
    serializer.py
    cache_fingerprint.py
  tasks/
    queue.py
    workers.py
    reflection.py
    archival.py
  adapters/
    astrbot/
      hooks.py
      tools.py
      context_adapter.py
  api/
    memory_service.py
    admin_api.py
  ui/
  tests/
    isolation/
    retrieval/
    lifecycle/
    prompt/
    tool_pairing/
    migrations/
```

核心模块不能直接依赖 AstrBot 的 request 对象；AstrBot 只是一个 Adapter。这样以后可以接入 DSH、其他 Agent 或独立 Web 服务。

## 13. 面板与用户交互

面板不应只有“记忆条数”和“向量数量”。至少提供：

- **记忆总览**：按类型、scope、状态查看。
- **候选箱**：模型刚提取但尚未提交的事实。
- **冲突中心**：新旧事实冲突、用户纠正、待确认项。
- **任务看板**：当前任务、下一步、阻塞项、历史结案。
- **来源追溯**：点开一条记忆能看到原始消息/文件证据。
- **检索调试器**：输入问题，展示 exact/FTS/vector 各路候选和分数。
- **注入预览**：展示本轮 Core、Task、Retrieved、Evidence 分区及 token 预算。
- **生命周期管理**：确认、修改、合并、归档、撤销、删除。
- **系统健康**：embedding 积压、反思队列、失败任务、索引版本、备份状态。

## 14. 评测与验收

没有评测集，记忆系统会陷入“加一条规则修一个案例”的循环。

建立固定 benchmark，至少覆盖：

1. 精确路径/端口/版本/错误码检索。
2. 中文语义检索和同义表达。
3. 跨会话偏好回忆。
4. 项目 A / 项目 B 相似事实隔离。
5. 用户纠正后的旧事实失效。
6. 时间变化事实的有效版本选择。
7. 当前任务状态和下一步回忆。
8. 任务结束后经验沉淀。
9. 用户要求忘记后的彻底不可召回。
10. 多用户隔离。
11. 工具调用历史完整性。
12. 无向量服务、LLM 超时、插件重载、数据库锁等降级场景。

关键指标：
- Recall@K、MRR / nDCG。
- 精确实体命中率。
- 记忆错误注入率（比漏记更值得重点控制）。
- 用户纠正后的更新成功率。
- 跨用户/跨项目泄漏次数，目标为 0。
- 注入 token 数、缓存命中率、检索延迟。
- 候选误写率、重复率、过期记忆命中率。
- 删除后残留召回率，目标为 0。

每次改检索、排序、抽取规则都跑同一套测试，保存结果对比。

## 15. 分阶段建设路线

### Phase 0：定义协议与数据边界

- 定义 Memory、Evidence、Scope、Source、Lifecycle 数据模型。
- 建立用户隔离和项目 scope 测试。
- 建立数据库迁移、备份、恢复机制。
- 明确哪些信息永不自动存储。

验收：数据模型和权限规则冻结，迁移可回滚，隔离测试通过。

### Phase 1：重建核心存储与检索

- 建立 Evidence Store 和统一 memories 表。
- 实现 exact + FTS + vector 混合检索。
- 统一 retrieval API。
- 旧 L0/L1/L2 数据迁移为五类记忆，保留旧 ID 与来源映射。
- 旧数据无法确认类型的先进入 candidate / legacy，不要强行猜测。

验收：旧数据无损迁移；精确检索和语义检索基准通过；跨用户隔离为零。

### Phase 2：写入治理

- 实现确定性抽取、LLM 批量抽取、候选箱。
- 实现幂等任务队列、冲突检测、版本化更新。
- 加入用户确认、撤销和删除流程。
- 任务结案时生成 Episodic / Procedural 候选。

验收：重复事件不重复写入；冲突不会静默覆盖；模型失败不丢原始证据。

### Phase 3：Context Orchestrator

- 实现 Core / Task / Retrieved / Evidence 四区。
- 引入动态 token budget。
- 建立固定区 fingerprint 和缓存指标。
- 提供检索工具和注入调试器。
- 按宿主能力选择安全注入位置。

验收：固定区内容不变时 fingerprint 恒定；动态区按需变化；无工具调用配对破坏。

### Phase 4：宿主压缩协作与多渠道

- 对接 AstrBot 新消息、工具事件、历史裁剪前事件。
- 若宿主没有裁剪前事件，优先实现正式 Adapter 扩展或上游 PR。
- 加入多渠道用户身份映射和项目 scope。
- 加入会话交接摘要与长期记忆联动。

验收：被宿主裁剪的历史仍有可追溯证据；多渠道共享规则可控；群聊与私聊不串记忆。

### Phase 5：高级能力

- 记忆关系图谱与多跳检索。
- 记忆质量自动评估与周期性梦境整理（dreaming）。
- 基于反馈的个性化检索排序。
- 跨 Agent 记忆共享协议。
- 经验库 / Procedural Memory 自动形成与回归测试。

验收：高级能力必须证明比混合检索基线更好，否则不增加复杂度。

## 16. 迁移策略：不推倒现有数据

现有数据规模约为 L0 37、L1 77、L2 205，适合做一次受控迁移，而不是直接废弃。

建议映射：

- L0 identity / preference → Profile Memory 候选。
- L0 environment → Semantic Memory，带环境 scope 和有效时间。
- L0 relationship → Profile 或关系状态，必须确认是否仍有效。
- L1 当前任务/计划/阻塞 → Working Memory。
- L1 稳定技术事实 → Semantic Memory。
- L1 可复用操作流程 → Procedural Memory 候选。
- L2 历史事件 → Episodic Memory。
- raw_logs → Evidence Events（受原始数据保留策略约束）。
- MEMORY_CONSTANTS.md → Semantic Memory / Procedural Memory 的文件化视图，不再成为孤立的第二事实源。

迁移必须保留原始 ID、原始内容、来源未知标记和迁移批次。无法可靠分类的记录进入 `legacy_unclassified`，由检索时兼容读取或后续人工整理，不要让迁移脚本替用户编造语义。

## 17. 最终推荐：最小可行但方向正确的 2.0

如果由我负责实施，我不会一次把所有高级功能做完。第一版必须有以下 8 个能力：

1. Evidence Store：原始事件可追溯。
2. 统一 Memory Schema：类型、scope、状态、来源、版本。
3. 确定性抽取 + 异步 LLM 候选提炼。
4. 候选审批、冲突处理、撤销与删除。
5. Exact + FTS + Vector 混合检索。
6. Context Orchestrator：固定核心、任务状态、动态召回、预算控制。
7. 可靠异步队列和失败恢复。
8. 评测集、检索调试器和多用户隔离测试。

暂缓：独立向量数据库、复杂知识图谱、自动修改全部聊天历史、每轮额外 LLM 反思、完全自主的自动遗忘。

**最终判断：最好的记忆插件不是“记住最多的东西”，而是“在正确的用户、项目和时间范围内，把有证据、仍然有效、对当前任务有用的信息，以最小成本交给 Agent，并允许用户纠正它”。**
