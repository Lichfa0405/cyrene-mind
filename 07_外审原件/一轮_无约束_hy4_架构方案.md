# Cyrene Memory v3「Ledger」· 无约束版架构方案

> 设计前提：02 任务书的五条硬约束与「已决定不做」三件事全部解除，允许改写 `req.contexts`、允许工具循环内注入、允许调整人设与工具白名单、允许接管上下文管理。
> 设计对象仍是原场景：AstrBot 私聊、长期陪伴型 Agent、单人为主、宿主 `max_turns 85` 先丢 25 轮、DeepSeek 系前缀缓存、本地 Ollama `qwen3-embedding:0.6b`、SQLite 单文件部署。
> 凡涉及运行态的数值一律标注「需实测确认」；本方案给出的阈值都是**初始建议值**，须用 golden set 校准。

---

## 零 · 先说三件事

### 0.1 有一条「限制」我不会解

**配对安全切点保留**。它不是产品决策，是协议事实：`tool_calls` 与 `tool` 结果之间切开，整轮请求会被 provider 直接拒绝，且报错信息通常指向模型供应商、极难归因。放开限制不等于可以制造 bug。所以本方案里所有对 `req.contexts` / `req.messages` 的改写，都要过 `safe_cut_points()` 并配单测（见 §5.4）。

### 0.2 「最完善」的定义

不按「记得多」定义，按五个可证伪的性质定义：

| 性质 | 含义 | 现有系统的状态 |
| :--- | :--- | :--- |
| **可回放** | 给定同一段事件日志，能逐字重建任意一轮的注入内容 | 不具备：L0/L1/L2 是三个独立可写的真相源 |
| **可纠错** | 写错一条事实，能定位来源、撤销、且不留残影 | 弱：删除不删向量，纠错靠模型自觉传 `old_key` |
| **可迁移** | 换嵌入模型 / 换分层策略 / 换宿主，不必手工搬库 | 弱：向量 BLOB 与提炼结果不可重建 |
| **前缀成本可预测** | 缓存命中率不随记忆内容变化而抖 | 不具备：见上一轮评审错判 C |
| **召回可解释** | 每条被选中的记忆能回答「为什么是它」 | 不具备：向量分数是黑箱 |

这五条合起来指向同一个结论：**完善度不取决于检索算法多强，取决于有没有唯一的真相源，以及其余一切是否都是它的可重建投影。**

### 0.3 核心论点

> **放开限制后，最完善的方案反而更不需要压缩，也不需要注入。**

现有架构的全部痛点来自一个选择：把记忆当成「每轮往 prompt 前面塞一段文本」。这个选择同时制造了前缀抖动、3500 字符预算、被动召回、以及「L1 只进不出」这类伪问题。

v3 的做法是：**主请求前缀里只放一段字节级恒定的「记忆契约」（工具说明 + 画像版本号 + 游标），所有个性化内容要么编译进消息序列尾部的动态块，要么由模型用工具按需取回。** 原文全量、逐字、只增不改地存进 append-only 事件日志；所谓「上下文管理」不是压缩历史，而是**按游标从日志确定性回放 + 单调折叠**。压缩因此成为伪需求——你不需要把 8 万 token 摘要成 700 token，你只需要让模型能在需要时按 `cursor` 把那 700 token 逐字取回来。

这直接吸收了横评里最结实的三块：Cursor 的文件化按需回溯、DSH 的确定性逐字保留、Open Claw / Claude Code 的缓存单调性。

---

## 一 · 六条设计原则

1. **单一真相源**：只有 Event Log 是 source of truth，永不 `UPDATE` / `DELETE`。Fact Store、向量、全文索引、画像全部是它的投影，随时可从 `seq=0` 重建。
2. **前缀零变动**：`[0..k-1]` 段跨轮逐字一致，变化只允许出现在紧贴当前用户输入的尾部动态块。缓存命中率与记忆库规模解耦。
3. **确定性优先**：硬信息由规则抽取、零模型调用；LLM 只做「归类、冲突判断、叙事蒸馏」这类非它不可的事，且输出必须带 evidence 引用，否则丢弃。
4. **纠错靠追加，不靠删除**：新事实 `supersedes` 旧事实，旧条目记 `valid_to_seq`。历史上任何时刻的状态都可查询。
5. **遗忘是编译期选择，不是存储期删除**：`use_count` / 新鲜度只影响「本轮选不选它」，不影响「它是否存在」。上一轮的「L1 只进不出」在 v3 里不是问题，因为根本不需要出口。
6. **可解释与可测**：编译器是纯函数，检索结果带 `why`，所有改动有 golden set 回归。

---

## 二 · 总体架构

```
                       ┌──────────────────────────────────────────┐
   user / assistant /  │  L0  Event Log   ← 唯一真相源            │
   tool_call / result ─▶│      append-only, 逐字原文, 单调 seq    │
   （全量、无摘要）     │      热: SQLite  冷: 只读 zstd 分片     │
                       └───────┬──────────────────────────────────┘
                               │ 确定性投影（可重放、可重建）
          ┌────────────────────┼────────────────────┬─────────────────┐
          ▼                    ▼                    ▼                 ▼
   ┌─────────────┐     ┌─────────────┐     ┌─────────────┐   ┌─────────────┐
   │ L1 Fact     │     │ L2 Index    │     │ L3 Profile  │   │ L4 Working  │
   │ Store       │     │             │     │ / Narrative │   │ Set         │
   │ 结构化事实  │     │ 向量/FTS5/  │     │ 慢变画像    │   │ 本轮编译结果│
   │ +时态       │     │ 实体倒排    │     │ 带版本      │   │ 纯内存      │
   │ +provenance │     │ 全部派生    │     │ 带 evidence │   │ 不持久化    │
   └──────┬──────┘     └──────┬──────┘     └──────┬──────┘   └──────┬──────┘
          └───────────────────┴───────────────────┘                  │
                               ▼                                      │
                  ┌────────────────────────┐                          │
                  │  Retrieval Compiler    │◀── query / cursor         │
                  │  5 路召回 + 可解释融合 │                          │
                  └───────────┬────────────┘                          │
                              ▼                                       │
                  ┌────────────────────────┐                          │
                  │  Context Compiler      │──────────────────────────┘
                  │  纯函数 compile()      │
                  │  前缀恒定 + 尾部动态块 │
                  └───────────┬────────────┘
                              ▼
        system ─ 契约(恒定) ─ 历史回放(单调折叠) ─ TAIL_BLOCK(变动) ─ 本轮输入
                              ▲
                              └── 配对安全切点只在 safe_cut_points() 内选

   侧路：memory_* 工具面（模型主动回查）→ 结果不进前缀，直接作为 tool_result
```

| 层 | 是否持久化 | 是否可重建 | 谁能写 |
| :--- | :--- | :--- | :--- |
| L0 Event Log | 是，只增 | 不适用（它就是源） | 钩子、用户命令、工具面 |
| L1 Fact Store | 是 | 是，由 L0 抽取器重放 | 规则抽取器、LLM 蒸馏（须带 evidence）、用户 `pin` |
| L2 Index | 是 | 是，由 L0/L1 重建 | 索引构建器，唯一写入者 |
| L3 Profile | 是 | 是，慢速异步蒸馏 | LLM 蒸馏器，唯一写入者 |
| L4 Working Set | 否 | 每轮重算 | Context Compiler |

**关键约束**：L1–L3 禁止外部直接写入。现有系统里 `cyrene_update_profile` / `cyrene_record_event` / 反思器 / 面板 API 四条路径都能直接改 L0/L1/L2，这是脏数据无法根治的结构性原因。v3 里它们全部改成「往 Event Log 追加一条 `fact_draft` 事件」，由抽取器统一投影。

---

## 三 · 数据模型

### 3.1 Event Log（唯一真相源）

```sql
CREATE TABLE events (
  seq          INTEGER PRIMARY KEY AUTOINCREMENT,  -- 全局单调，重放基准
  session_id   TEXT NOT NULL,
  turn_id      INTEGER NOT NULL,
  role         TEXT NOT NULL,      -- user | assistant | tool_call | tool_result | system | fact_draft
  content      TEXT NOT NULL,      -- 逐字原文，永不改写
  meta         TEXT,               -- JSON: call_id, tool_name, token_count, host_cursor...
  created_at   REAL NOT NULL,
  source       TEXT NOT NULL,      -- host | plugin | user_command | tool
  content_hash TEXT NOT NULL       -- 完整性校验，重放时验证
);
CREATE INDEX idx_events_session ON events(session_id, seq);
-- 无 UPDATE、无 DELETE；冷数据按 seq 范围导出为只读 zstd 分片，保留索引目录
```

冷分片目录另存一张 `shards(seq_start, seq_end, path, token_count, created_at)`，检索时按需挂载，`memory_timeline` 可跨热/冷无缝回看。

### 3.2 Fact（L1 投影）

```python
@dataclass(frozen=True)
class Fact:
    id: str
    key: str
    type: str            # path | endpoint | command | error | config | decision
                         # | preference | identity | event | credential
    value: str           # 逐字，禁止摘要
    status: str          # active | superseded | retracted
    valid_from_seq: int
    valid_to_seq: int | None
    supersedes: str | None       # 被覆盖的 fact_id
    evidence: tuple[Evidence]    # [{event_seq, span_start, span_end}]，代码层强制非空
    writer: str                  # rule:path_v1 | model:distill_v3 | user:pin
    confidence: float
    pin: bool                    # 用户显式固定 → 编译期必选
    acl: str                     # public | sensitive；credential 默认 sensitive
    tags: tuple[str]             # 会话 / 项目 / 主题标签，用于多维检索
```

**`evidence` 非空是硬约束**：LLM 蒸馏输出若不带 `event_seq + span`，整条丢弃。这一条把「模型编造记忆」从概率问题变成不可能事件。

### 3.3 时态与纠错

```
seq 120  event: user "归档路径改成 /mnt/backup/nas"
        → rule:path_v1 抽出 Fact{key="归档路径", value="/mnt/backup/nas", ...}
seq 415  event: user "还是用回 /mnt/archive 吧"
        → 新建 Fact{key="归档路径", value="/mnt/archive", supersedes=F120}
        → F120.status = superseded, valid_to_seq = 415
```

查询 `as_of(seq=300)` 返回 `/mnt/backup/nas`，`as_of(seq=500)` 返回 `/mnt/archive`。`memory_diff("归档路径")` 直接给出这条时间线及两处原文依据。**任何一条被召回的事实，模型都能顺手验证它有没有过期。**

### 3.4 索引（L2，全部派生）

| 索引 | 实现 | 解决什么 |
| :--- | :--- | :--- |
| 结构化精确 | `facts(key, type, status)` + 别名字典 | `memory_get("归档路径")` 直出 |
| 字面子串 | FTS5 `trigram`（中文子串、路径、报错码、端口） | 专名与带符号字面量，不依赖分词器 |
| 语义向量 | Ollama embedding，BLOB + 版本号 | 换说法的语义近似 |
| 时间轴 | `events(session_id, seq)` + 倒排 | `memory_timeline(cursor, n)` 逐字回看 |
| 实体共现 | `fact_id ↔ entity` 倒排 + 共现计数 | 从一个点跳到相关点（横评里 Cyrene-Agent 的横切联想） |

每个索引行都带 `built_from_seq` 与 `extractor_version`。换嵌入模型时按版本重建，不必搬库、不必手工清洗。`embeddings` 表由索引构建器独占写入，删除/归档由投影重算处理，**上一轮发现的「孤儿向量」在架构上不可能出现**。

---

## 四 · 写入流水线

### 4.1 捕获（零损耗）

钩子：`on_llm_request`、`on_llm_response`，以及放开后的**工具循环内 hook**（每次 `tool_call` / `tool_result` 完成即捕获）。四类内容全量、逐字写入 Event Log，含 `call_id` 以便重建配对。宿主 `max_turns 85` 丢掉的那 25 轮，在插件侧从来没丢过——这正是上一轮错判 D 的实证，v3 把它升格为设计基点。

### 4.2 确定性抽取器（零模型调用）

`extract(event) -> list[FactDraft]`，规则表驱动，按优先级短路：

| 类型 | 触发 | 保留方式 |
| :--- | :--- | :--- |
| `path` | 绝对路径 / UNC / 挂载点 | 逐字，含符号 |
| `endpoint` | URL / IP:port / 主机名 | 逐字 |
| `command` | 代码块首行、shell 提示符后 | 逐字整行 |
| `error` | 报错码、异常类型、堆栈关键行 | 逐字 |
| `config` | `key = value` / YAML 片段 / 版本号 | 逐字 |
| `decision` | 「决定用 X」「以后都按 X」「改成 X」 | 逐字 + 前后各 1 句上下文 |
| `correction` | 「不对」「其实是」「别再…」 | 逐字，并触发 `supersedes` 候选 |
| `credential` | 密钥形态 | 逐字入日志但 `acl=sensitive`，**默认不进任何上下文** |

规则表是纯数据（正则 + 归一化函数 + 白名单），可版本化、可 golden set 单测、可回放比对。这一步承担了横评里 DSH 的全部价值，且**不需要"丢弃前抢救"这种时机博弈**——原文已经落盘，抽取随时可重跑。

### 4.3 冲突消解

`project(fact_drafts)` 按 `(key, type)` 查 `active` 事实：值相同则只累加 `use_count`；不同则追加 `supersedes` 链。若 `correction` 信号命中但无法确定覆盖谁，挂一个 `pending_conflict` 交给 LLM 裁决（唯一的模型介入点之一），裁决结果同样写回 Event Log。

### 4.4 异步蒸馏（低频、可跳过、可重放）

L3 Profile / Narrative 由 `distill()` 生成，触发条件改为**事件驱动 + 静默期 debounce**（例如「出现 ≥3 条新 decision/preference 事实 且 30 分钟无新事件」），而不是现有「每 10/15 条硬触发」。输入是「已抽取的事实 + 对应原文片段」，输出强制带 `evidence`。这一步失败、限流、模型不可用都**不影响主流程**——L1 的确定性事实已经可用，画像只是锦上添花。

### 4.5 索引异步构建

`reindex(from_seq)` 增量更新五路索引，带 `extractor_version` / `embedder_version`。`rebuild(from_seq=0)` 是运维级命令，用于纠错、迁移、换模型后重蒸馏。

---

## 五 · 上下文编译器（方案核心）

### 5.1 消息序列布局

放开 `req.contexts` 之后，关键不是「能不能改」，而是「**改在哪**」：

```
[0]  system   宿主 system_prompt                    ← 不动
[1]  system   MEMORY_CONTRACT                      ← 字节级恒定
              · memory_* 工具契约（不变）
              · 画像版本号 vN（仅在蒸馏产出新版本时变，非每轮）
              · 当前 cursor / session_id
              · 「需要事实就调工具，不要凭印象」的恒定指令
[2..k-1]      历史消息段：由 Event Log 按 cursor 确定性回放
              + 单调折叠占位符（一旦折叠，位置与文本永久固化）
[k]  user     TAIL_BLOCK                           ← 唯一变动区
              · 本轮编译出的动态片段，模板固定、只换内容
              · 每段带 [why] 与 [as_of seq]
[k+1] user    本轮用户输入
```

**这是与现有实现最本质的差别**：现有 `main.py:63` 把整块记忆前插到 `req.prompt`，浮动内容位于前缀中部，于是「要相关」和「要缓存」直接冲突；v3 把变化隔离到尾部，`[0..k-1]` 跨轮逐字一致，前缀缓存命中率只受「画像版本升级」这种低频事件影响。上一轮建议 4「固定段独立预算」在这里被彻底解决——不需要给固定段分配预算，因为它压根不随记忆内容变化。

### 5.2 历史回放与单调折叠

宿主自己的 `max_turns` 截断与 LLM 压缩会改写消息序列，两套逻辑会打架。放开限制后**由插件接管上下文管理**（宿主侧只保留兜底）：

- 每轮按 `cursor` 从 Event Log 确定性重建 `[2..k-1]`，同 `cursor` 必然逐字一致；
- 超预算时按 `safe_cut_points()` 选切点，把被裁的区间换成**固定占位符** `[已折叠 seq=120..184，可用 memory_timeline 回看]`；
- **单调性硬规则**：某段一旦折叠，后续轮次不得因「又老了一步」重排或重新展开（00 横评第 23 行）。占位符文本一旦生成就冻结。

这样连历史段也不再抖动，整个 `[0..k-1]` 是稳定前缀。被「丢掉」的内容没有摘要、没有 JPEG 式退化，只有一条可寻址的指针——模型真需要时 `memory_timeline(cursor, n)` 逐字取回。

### 5.3 TAIL_BLOCK 的编译

`compile(seq, query, budget) -> Context` 是**纯函数**：输入相同则输出逐字相同，可单测、可回放、可复现任意历史轮次。

- 候选来自 Retrieval Compiler（§6），每段带 `why` 与 `as_of seq`；
- 预算按 **token 精确计价**（中文按真实密度，不用「3500 字符」这种混合单位；DSH 的 CJK 密度经验可作初值，**需实测确认**）；
- 分配用 knapsack：`边际收益 / token`，`pin` 事实与 `exact` 命中优先；
- 渲染模板恒定（`### 事实\n- [why] key: value (as_of seq)\n`），只有内容变化，避免格式抖动；
- 尾部固定以 `【上下文结束】` 收口，删除现有 `main.py:588–589` 那种按字符硬截断（它会把结尾标记切掉并追加漂移的尾巴）。

工具循环内的注入（放开后可用）：每次 `tool_result` 之后允许**追加**一条新的 tail 消息（如刚查到的路径），但只能 append 在完整配对组之后，绝不 insert 到组中间。

### 5.4 配对安全（保留项的具体落地）

```python
def safe_cut_points(messages) -> list[int]:
    """只允许三类位置：user 边界 / 无 tool_calls 的 assistant 之后 /
    完整 tool_call+tool_result 组之后。返回可安全插入或裁剪的索引。"""
```

- 所有对 `req.contexts` / `req.messages` 的裁剪、折叠、追加，必须先过这个函数；
- 单测 `test_pairing_safety.py`：构造含 `tool_calls`、多个并行 tool 结果、以及嵌套调用的序列，断言任何返回位置都不切断配对，且重组后能被 provider 接受（用 schema 校验器模拟）；
- 这一条是**不可协商**的，即使「去掉限制」也不去掉。

---

## 六 · 检索编译器

`retrieve(query, cursor, scope) -> list[RankedFragment]`，五路并行、按 `fact_id` 去重、可解释融合：

| 优先级 | 路 | 信号 | 输出标记 |
| :--- | :--- | :--- | :--- |
| 1 | 结构化精确 | `key` / 别名 / `type` 命中，`status=active` | `[exact]` |
| 1 | 字面子串 | FTS5 trigram 命中路径、端口、报错码 | `[literal]` |
| 2 | 用户 `pin` | 显式固定 | `[pinned]` |
| 3 | 语义向量 | 余弦相似（换说法） | `[semantic 0.82]` |
| 4 | 时间近邻 | `cursor` 前后 N 个 event | `[recent seq=...]` |
| 5 | 实体共现 | 与 top 候选共享 entity | `[related via X]` |

**不采用 RRF 之类的黑箱融合**。理由：这里的两路分数根本不需要可比——硬命中就该置顶，语义结果只负责补位。可解释性比 0.3% 的 nDCG 更重要，因为模型看到 `[literal]` 会信任它，看到 `[semantic 0.82]` 会知道该验证一下。融合逻辑是确定性排序 + 白名单规则，能写 golden query 单测。

每条 `RankedFragment` 携带 `fact_id / evidence / as_of_seq / why / token_cost`，编译器据此做 knapsack，模型据此判断可信度。`credential` 类事实默认不返回，除非用户在当轮显式请求（`acl` 在编译期检查）。

去重按 `fact_id` 而非文本：L1 与 L3、事件与画像讲同一件事时只保留最"硬"的那条（优先级 1 > 5），并附上被折叠的来源——这直接回答了 05 问题 8，且不需要合并存储层。

---

## 七 · 工具面与人设契约

放开人设白名单后，工具集重新设计为正交的 7 个（现有 6 个工具里 `update_profile` / `record_event` / `update_working_memory` / `update_task` 四个都是"写"，职责重叠且绕过真相源）：

| 工具 | 职责 | 写 Event Log | 是否可进前缀 |
| :--- | :--- | :--- | :--- |
| `memory_get(key)` | 精确取当前有效值 + 版本数 | 否 | 否 |
| `memory_search(query, scope, since, until)` | 五路混合检索，返回带 evidence 的片段 | 否 | 否 |
| `memory_timeline(cursor, n)` | 按事件轴逐字回看原文（跨热/冷分片） | 否 | 否 |
| `memory_diff(fact_id)` | 事实变更史 + 每次的原文依据 | 否 | 否 |
| `memory_pin(key, note)` | 用户显式固定 / 取消固定 | 是 | 否 |
| `memory_forget(fact_id, reason)` | 追加 `retracted` 事件（不物理删除） | 是 | 否 |
| `memory_commit(value, evidence_seq)` | 模型主动写事实，**必须带 evidence**，否则拒绝 | 是 | 否 |

**人设里的恒定契约**（写进 `MEMORY_CONTRACT`，随人设走面板 API 一次性配置，不随记忆变化）：

> 你有一个可寻址的记忆库。不要凭印象回答路径、端口、报错、配置、过往决策；先调 `memory_get` / `memory_search`。回答里引用事实时带上它的 `as_of seq`。写回记忆必须给出原文依据。

工具描述与契约都不随记忆内容变化，避免现有系统里「工具描述改一句 → 人设缓存失效 → 面板 PUT 才能生效」的耦合（硬约束三在 v3 里被架构性消解：人设只存恒定契约，事实全在库里）。

---

## 八 · 遗忘、容量与重放

- **不删除、不渐淡、不物理淘汰原文**。Event Log 只增。`use_count` / 新鲜度只进编译排序，不决定存在性——上一轮的「L1 只进不出」在 v3 里是正确的设计而非缺陷。
- 容量靠**分层存储**：热数据留 SQLite；冷数据按 `seq` 范围导出为只读 zstd 分片，向量与 FTS 索引只为热数据 + `pin` 条目保留；冷检索走 `memory_timeline` 按需加载，有 I/O 成本但可预测。
- **重放**：`compile(seq, query, budget)` 纯函数 + `rebuild(from_seq=0)`，CI 断言同一 `seq` 重放两次逐字一致、且 `content_hash` 全通过。任何「记忆被写脏」「模型升级要重蒸馏」「换嵌入模型」都只需一次重放，不需要人工搬库。
- **审计**：`memory_diff` + `evidence` 让每条事实可追溯到具体某轮原文，`acl` 让凭据类不泄漏进上下文。

---

## 九 · 评估指标（可证伪，取代「字符数波动」）

| 指标 | 定义 | 现有口径的问题 |
| :--- | :--- | :--- |
| `prompt_cache_hit_ratio` | provider 返回的 `prompt_cache_hit_tokens / prompt_tokens` | 01 用「字符数波动 572」代替，测不到真实命中；**需实测确认**基线 |
| `fact_recall@budget` | 给定 token 预算下 golden query 集的关键事实召回率 | 现在只测「注入了多少字符」，不测「该出现的出现没」 |
| `provenance_coverage` | L1/L3 事实中 `evidence` 非空的比例 | 目标 100%，代码层强制 |
| `replay_determinism` | 同一 `seq` 编译两次逐字一致率 | 目标 100% |
| `contradiction_rate` | 同 `key` 未 `supersede` 的 active 事实对数 | 目标 0 |
| `llm_calls_per_100_events` | 写入侧模型调用密度 | 越低越好，衡量「确定性优先」是否落实 |
| `exact_hit_rate` | 专名类 query 被 `[exact]/[literal]` 命中比例 | 直接对应上一轮「机械硬盘归档路径」那次失败 |

golden query 集从真实日志里人工标注 50–100 条（路径、端口、报错、决策、偏好、时间引用各若干）。**没有这套集子，任何"记得更准"的说法都不可信。**

---

## 十 · 从当前系统迁移（不是推倒重来）

现有系统有一个被低估的资产：`raw_logs` + `archives/*.zip` 已经存着逐字原文（上一轮错判 D）。迁移从这里起步，成本远低于重写：

| 阶段 | 动作 | 验收 |
| :--- | :--- | :--- |
| 0 | 全量导入 `raw_logs` + archives → Event Log，补齐 `seq` / `session_id` / `content_hash`；原有 L0/L1/L2 标记为 `legacy` 投影 | 逐字比对，原文零丢失 |
| 1 | 上确定性抽取器 + Fact Store，与旧三层**双写对照**跑一周；旧路径只读 | golden query 上 `exact_hit_rate` 不低于旧路径 |
| 2 | 切 Context Compiler：`MEMORY_CONTRACT` 恒定化 + 历史回放单调折叠 + TAIL_BLOCK；宿主压缩降为兜底 | `prompt_cache_hit_ratio` 与 `replay_determinism` 实测 |
| 3 | 旧 L0/L1/L2 降级为 L3 的一种投影，停止直接写入；开放 `rebuild` 与 `memory_diff` | `provenance_coverage` 100% |
| 4 | 下掉旧 `_recall_l1/_recall_l2` / 反思器直写路径 / 面板直改库接口 | `contradiction_rate` 0 |

阶段 0–1 完全可以复用上一轮建议里的三条小改动（关键词并行化、前缀隔离、打通原文检索）作为过渡收益，不必等 v3 全量上线。

---

## 十一 · 代价、风险，以及「什么时候不该做」

**代价是真实的，不粉饰：**

- 复杂度上了一个数量级：append-only 日志 + 投影 + 重放 + 冷分片，比现在 1389 行主文件 + 492 行存储重得多，估计 3–5 个模块、2500–4000 行，且需要一套 golden set 与 CI。
- **接管上下文管理会和宿主打架**：必须和 AstrBot 的 `max_turns` / LLM 压缩明确分工（插件主导、宿主兜底），否则两套折叠逻辑互相踩，比现在更糟。
- 改写 `req.contexts` / 工具循环内追加都直接触碰协议序列，配对风险靠单测守，但没有"零风险"这回事。
- trigram 索引体积、中文 token 密度、冷分片检索延迟、Ollama 单线程信号量下的向量吞吐，全是要实测的工程项（现有 `embedding_engine.py` 的全局 `Semaphore(1)` 在重放时会成为瓶颈，需要批量化）。
- L3 蒸馏仍依赖 LLM，编造风险靠 `evidence` 硬约束压住，但"归类错误"和"叙事偏心"无法完全消除。

**我的判断：这套架构不是所有场景都该上。**

如果就是单人私聊、日活几十轮、不需要审计/迁移/多会话，那它是过度设计——上一轮 `建议.md` 里的第 1、3、4 条（关键词并行化、打通原文检索、固定/浮动隔离）加上第 2、5 条的小修，几百行就能把体验拉到位，性价比高得多。

v3 的价值只在三种情况下成立：**多会话/多项目长期运行**、**需要纠错与可追溯**（比如记忆里存了配置与凭据）、**预期要换模型或换宿主**。这三样占一样，append-only 真相源就开始回本；一样都不占，就别造这个东西。

---

## 十二 · 与上一轮 `建议.md` 的关系

| 上一轮建议 | 在 v3 里的归宿 |
| :--- | :--- |
| 1 关键词并行化 | 升格为 §6 的五路检索编译器，硬命中置顶 |
| 2 反思并发去重 | 消失：写入不再由异步反思驱动，`project()` 幂等 |
| 3 打通 raw_logs / archives | 升格为 §3.1 Event Log + `memory_timeline` 设计基点 |
| 4 固定/浮动独立预算 | 消失：前缀恒定，浮动内容根本不进前缀 |
| 5 孤儿向量清理 | 消失：索引由构建器独占，投影重算不会产生孤儿 |
| 6 `_current_query` 显式传参 | 消失：`compile(seq, query, budget)` 天然纯函数 |
| 7 面板链路修复 | 消失：面板不再直改库，只发 Event Log 事件 |
| 8 配置口径统一 | 保留：契约版本、抽取器版本、预算仍需单一配置源 |
| 9 L1 晋升 / 归档边界 | 消失：无出口需求，`supersedes` 时态模型替代晋升 |
| 10 前缀回归测试 | 升格为 §9 的 `replay_determinism` + `test_pairing_safety` |

**一句话**：上一轮是在既有框架里把十颗螺丝拧紧；这一轮是把「前插注入」这根梁换掉。梁换了之后，十颗螺丝里有八颗不再需要存在——这本身就是判断架构该不该换的依据。
