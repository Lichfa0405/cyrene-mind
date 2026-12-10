# 02 · livingmemory 库结构盘点

> 任务：S3-10 真实库只读盘点　基准 Commit：`0e5836c`　盘点日期：2026-12-04
> 目标库：`/root/astrbot-data/data/plugin_data/astrbot_plugin_livingmemory/livingmemory.db`

## 0 · 执行状态（先读这一节）

| 项目 | 结果 |
|---|---|
| 路径确认 | 已确认，不是猜测：代码硬编码于 `test_reader.py` L6；兼容层通过 `data_reader.py` L47 以 `mode=ro` 读取 |
| 源库是否存在 | **否**（`os.path.isfile()` 返回 False） |
| 复制命令 | 未执行（存在性检查先于复制） |
| 源库大小 | 无法取得（本次执行环境无此文件） |
| 查询结果 | 无（未连接、未复制、未执行任何 SQL） |
| 脚本退出码 | `2`（`SOURCE_MISSING`） |

复现命令与输出：

```text
$ python3 tools/inventory_readonly.py \
    --db /root/astrbot-data/data/plugin_data/astrbot_plugin_livingmemory/livingmemory.db
{
  "source": "/root/astrbot-data/data/plugin_data/astrbot_plugin_livingmemory/livingmemory.db",
  "status": "SOURCE_MISSING",
  "message": "源库文件不存在；未执行复制，也未产生任何查询结果。"
}
exit=2
```

历史基线仅作对照（不用于本次验收）：`docs/deliveries/17_资产盘点_20261201.md` L16–18 记录 2026-12-01 实测为 **113.2 MB、49 张表**，其中 `documents 1339`（含 4 张 FTS 表）、`memory_sources 51`、`memory_write_ops 363`、`graph_nodes 6812`、`graph_edges 36715`、`migration_status 8`、`db_version 2`。

## 1 · 证据分级（按 T-003 要求：未知字段标待确认，不按表名推断业务含义）

| 等级 | 含义 | 本文处理 |
|---|---|---|
| A · 代码确认 | 仓库代码里出现具体 SQL/字段名，列名与用法可见 | 列出字段并注明代码行号 |
| B · 名称确认 | 仓库文档明确写出表名，但无字段定义 | 只列表名，字段标「待确认」 |
| C · 未知 | 49 张表中的其余部分 | 本次不补写，留待 `PRAGMA` 枚举 |

## 2 · A 级：代码确认的表与字段

### 2.1 `memory_atoms`（记忆原子）

证据：[`data_reader.py`](../../docs/archive/08_外审包_v2/cyrene-memory/data_reader.py) L35–44 的查询。

```sql
SELECT a.id, a.content, a.importance, a.created_at,
       a.session_id, d.text AS summary_text
FROM memory_atoms a
LEFT JOIN documents d ON a.parent_memory_id = d.id
WHERE (...)
  AND a.status = 'active'
  AND a.importance >= ?
ORDER BY a.importance DESC, a.created_at DESC
LIMIT ?
```

由此可确认存在且被使用的列：

| 字段 | 类型（待 `PRAGMA` 确认） | 代码中的用法 | 语义 |
|---|---|---|---|
| id | 未知（按排序与外键推断为整数主键） | `a.id`、去重键 | 原子主键 |
| content | 未知（按 `LIKE`/`TRIM` 推断为文本） | 内容匹配、空值清洗 | 记忆正文 |
| importance | 未知（与 `0.3` 比较，推断为数值） | `>= ?`、`ORDER BY DESC` | 重要度 |
| created_at | 未知（`ORDER BY DESC`） | 排序 | 创建时间 |
| session_id | 未知（`LIKE '%...%'`） | 私聊/群聊轨过滤 | 会话标识，内含平台与用户段 |
| parent_memory_id | 未知 | `= d.id` | 指向 `documents.id` 的父级引用 |
| status | 未知（与字符串 `'active'` 比较） | 过滤 | 生命周期状态，至少含 `active` |

复核 SQL（副本上执行）：

```sql
PRAGMA table_info(memory_atoms);                                  -- 补齐类型/默认值/非空
SELECT COUNT(*) FROM memory_atoms;                                -- 历史未单列，待实测
SELECT status, COUNT(*) FROM memory_atoms GROUP BY status;
SELECT COUNT(*) FROM memory_atoms WHERE content IS NULL OR TRIM(content)='';
SELECT COUNT(*) FROM memory_atoms WHERE importance IS NULL OR importance < 0 OR importance > 1;
SELECT COUNT(*) FROM memory_atoms a LEFT JOIN documents d ON a.parent_memory_id=d.id
 WHERE a.parent_memory_id IS NOT NULL AND d.id IS NULL;           -- 孤儿父引用
```

### 2.2 `documents`

证据：同上 L37–39，`d.text` 与 `d.id` 被使用。

| 字段 | 类型（待确认） | 代码中的用法 | 语义 |
|---|---|---|---|
| id | 未知 | 被 `memory_atoms.parent_memory_id` 引用 | 文档主键 |
| text | 未知（文本） | `d.text LIKE '%kw%'`、作为 `summary_text` 返回 | 文档正文/摘要 |

> 文档名的“documents”在两条代码链里都出现：`03_代码地图_v2.md` L12 说明兼容层「读宿主 livingmemory documents 表」；具体业务含义（是原文文档还是摘要容器）**待确认**，不按表名断言。

复核 SQL：

```sql
PRAGMA table_info(documents);
SELECT COUNT(*) FROM documents;                                   -- 历史基线 1339
SELECT COUNT(*) FROM documents WHERE text IS NULL OR TRIM(text)='';
```

## 3 · B 级：名称确认、字段待确认

来源：`docs/research/12_立项清单.md` L31–33、`docs/deliveries/17_资产盘点_20261201.md` L16–18。

| 表名 | 已知信息 | 待确认 |
|---|---|---|
| `memory_profiles` | 文档点名存在 | 全部字段、主键、与 `l0_profile` 的对应关系 |
| `memory_profile_history` | 文档点名存在，说明有「画像历史」能力 | 全部字段；是否有 `valid_from/valid_to/superseded_by` 双时间轴 |
| `memory_sources` | 历史基线 51 行 | 全部字段；是否承担来源可追溯（对应 cyrene 的 `event_stream.ref`） |
| `memory_write_ops` | 历史基线 363 行 | 全部字段；写入操作日志的幂等键/状态机 |
| `graph_nodes` | 历史基线 6812 行 | 节点类型、唯一键 |
| `graph_edges` | 历史基线 36715 行 | 边类型、方向、权重、是否外键约束 |
| `graph_entries` | `docs/research/12_立项清单.md` L33 点名 | 与 nodes/edges 的关系 |
| `migration_status` | 历史基线 8 行 | 迁移版本与方向 |
| `db_version` | 历史基线 2 行 | 版本记录方式 |
| FTS 表（4 张） | 历史盘点记为「含 FTS 索引 4 张表」，`docs/research/12_立项清单.md` 提到 bigram | 具体表名、分词器、被索引源表与触发器 |

复核 SQL（须在副本上一次性枚举，禁止按表名猜测）：

```sql
SELECT name, type, sql FROM sqlite_master
 WHERE type IN ('table','view','trigger') AND name NOT LIKE 'sqlite_%'
 ORDER BY type, name;                                              -- 49 张表的权威全量
SELECT name FROM sqlite_master WHERE sql LIKE '%USING fts%';      -- FTS 表
SELECT name, tbl_name FROM sqlite_master WHERE type='trigger';     -- FTS 同步触发器
PRAGMA table_info(memory_profiles);
PRAGMA table_info(memory_profile_history);
PRAGMA table_info(memory_sources);
PRAGMA table_info(memory_write_ops);
```

以上每一条在本次环境均返回 `未执行`。

## 4 · 两库同名字段的口径差异（重点）

下表只针对**能确认或高度可能同名**的字段；差异结论来自代码用法，不是业务猜测。

| 字段/概念 | cyrene_memory | livingmemory | 口径差异与迁移风险 |
|---|---|---|---|
| `content` | `l2_events.content` 为提炼后事件；`event_stream.content` 为原文；`raw_logs.content` 为原始流水 | `memory_atoms.content` 为记忆原子正文，查询时还会被 `TRIM`、过滤空串和纯逗号 | **粒度不同**：atom 可能是一句可独立召回的事实，cyrene 的 event 是整轮事件。直接按 `content` 对齐会错配。 |
| `importance` | `l2_events.importance REAL DEFAULT 0.5` | `memory_atoms.importance`，召回门槛 `>= 0.3`（`data_reader.py` L42） | 两者都像 0–1 数值，但来源与标定不同；cyrene 的 `l0_profile.confidence`（默认 0.8）是**置信度**，不能与重要度互换。 |
| `created_at` | `REAL NOT NULL`，写入用 `time.time()`（epoch 秒） | 存在该列并用于倒序；**单位（秒/毫秒）与是否 UTC 待确认** | 迁移前必须抽样验证量级；若为毫秒需 ÷1000。 |
| `session_id` | `event_stream.session` 存宿主会话；`user_id` 单独存纯用户段 | `memory_atoms.session_id` 把平台与用户编码在一个字符串里（`data_reader.py` L120–126 按 `:` 切分，含 `global` 群聊标记） | **身份口径不同**：cyrene 是「session + user_id」两列；livingmemory 是单列复合键。需要身份映射表（代码里已有 `identity_mappings` 配置，`test_reader.py` L8–10）。 |
| `status` | 无统一 `status`；仅 `tasks.status` 是任务状态 | `memory_atoms.status='active'` 是**记忆生命周期** | 同名不同义，不可复用。 |
| 来源追溯 | `event_stream.ref` + `source` + `sha256`；`auto_facts.event_id` | `memory_sources` 表 + `memory_atoms.parent_memory_id` → `documents.id` | 追溯模型不同：cyrene 是「事件流内引用」，livingmemory 是「记忆→文档」父链。映射时不能 1:1。 |
| `summary` | `tasks.summary`、`l2_events` 无 summary；`documents` 无 | `documents.text` 在查询里被别名为 `summary_text` | 名称相近但来源不同：不要把 `tasks.summary` 当记忆摘要。 |
| `user_id` | 纯数字 UMO 用户段（历史盘点记为「唯一用户」，具体值本文不复制） | **未见独立 `user_id` 列**，用户信息在 `session_id` 内 | 迁移时必须先解析 session_id；解析规则 `_parse_session()` 仅处理 4 段以上格式，边界待验证。 |
| 向量 | `embeddings(record_id, record_type, vector BLOB)` | 未见独立向量表（49 表中是否有待枚举） | 若 livingmemory 也有向量，维度/模型可能不同，禁止混用索引。 |
| 画像历史 | 无历史表，`l0_profile` 原地 upsert 覆盖旧值 | 有 `memory_profile_history` | **cyrene 迁移到 livingmemory 模型会获得历史能力；反向迁移会丢历史**。 |

## 5 · 结论口径

- 本文只写代码/文档能证明的内容；`memory_atoms`、`documents` 之外的字段全部标「待确认」。
- 数据量、FTS 能力、profile history 结构必须由 `PRAGMA` + `sqlite_master` 在副本上枚举，见 §3 SQL。
- 本文不含任何聊天原文或个人身份信息；示例中的用户标识仅来自仓库历史盘点的**已脱敏汇总**，未复制原文。
