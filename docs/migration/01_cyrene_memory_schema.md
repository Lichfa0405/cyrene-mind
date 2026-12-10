# 01 · cyrene_memory 库结构盘点

> 任务：S3-10 真实库只读盘点　基准 Commit：`0e5836c`　盘点日期：2026-12-04
> 目标库：`/root/astrbot-data/data/plugin_data/astrbot_plugin_cyrene_memory/cyrene_memory.db`

## 0 · 执行状态（先读这一节）

| 项目 | 结果 |
|---|---|
| 源库是否存在 | **否**（`os.path.isfile()` 返回 False） |
| 复制命令 | 未执行（脚本在复制前做存在性检查，不存在即退出，避免产生空副本） |
| 源库大小 | 无法取得（本次执行环境无此文件） |
| 查询结果 | 无（未连接、未复制、未执行任何 SQL） |
| 脚本退出码 | `2`（`SOURCE_MISSING`） |

复现命令与输出：

```text
$ python3 tools/inventory_readonly.py \
    --db /root/astrbot-data/data/plugin_data/astrbot_plugin_cyrene_memory/cyrene_memory.db
{
  "source": "/root/astrbot-data/data/plugin_data/astrbot_plugin_cyrene_memory/cyrene_memory.db",
  "status": "SOURCE_MISSING",
  "message": "源库文件不存在；未执行复制，也未产生任何查询结果。"
}
exit=2
```

因此本文件分为两部分：

- **A 结构**：来自仓库内权威建表代码 [`storage.py`](../../docs/archive/08_外审包_v2/cyrene-memory/storage.py)（`SCHEMA_VERSION = 2`，L15），结论可由代码逐行复核；每条附「库里复核 SQL」。
- **B 数据量与质量**：**本次未执行**。原因同上。所有数据级指标一律标注 `未执行`，不以历史数字冒充本次结果。

历史基线仅作对照（不用于本次验收）：`docs/deliveries/17_资产盘点_20261201.md` L11–L14 记录 2026-12-01 的实测值为 **19.2 MB、10 张表**，行数见 §3。

## 1 · 结构来源与版本

- 建表入口：`CyreneStorage._init_db()`（`storage.py` L21 起），使用 `CREATE TABLE IF NOT EXISTS`，随后补 `ALTER TABLE`（L146–153）。
- 结构版本：`SCHEMA_VERSION = 2`（L15）；版本号存于 `meta.schema_version`（L154–173），代码只比对告警，不自动追平。
- 连接参数：`PRAGMA busy_timeout = 10000`、`journal_mode = WAL`（L186–187）。**WAL 意味着复制时必须连同 `-wal` / `-shm` 一起复制**，否则副本可能缺最近事务；`tools/inventory_readonly.py` 已处理。

## 2 · 表清单（10 张）

下列「复核 SQL」用于在源库可用时核对结构；本次均未执行。

### 2.1 `l0_profile`（L0 常驻画像）

`CREATE` 见 `storage.py` L29–40。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| id | INTEGER | PK AUTOINCREMENT | 行号 |
| user_id | TEXT | NOT NULL | 用户标识（代码侧为纯数字 UMO 用户段） |
| category | TEXT | NOT NULL | 画像分类（preference / identity / environment / relationship 等，由写入方决定） |
| key | TEXT | NOT NULL | 画像键 |
| value | TEXT | NOT NULL | 画像值（自然语言） |
| confidence | REAL | DEFAULT 0.8 | 置信度 |
| created_at | REAL | NOT NULL | 创建时间（epoch 秒，`time.time()`） |
| updated_at | REAL | NOT NULL | 更新时间 |

- 唯一约束：`UNIQUE(user_id, category, key)`（L37），写入走 `ON CONFLICT ... DO UPDATE`（L197–204），**只保留当前值，不保留历史版本**。
- 复核 SQL：

```sql
PRAGMA table_info(l0_profile);
SELECT COUNT(*) FROM l0_profile;                                  -- 历史基线 40
SELECT category, COUNT(*) FROM l0_profile GROUP BY category;      -- 分类分布
SELECT COUNT(*) FROM (SELECT user_id,category,key FROM l0_profile
                      GROUP BY 1,2,3 HAVING COUNT(*)>1);           -- 应为 0
```

### 2.2 `l1_working`（当前工作记忆）

`CREATE` 见 `storage.py` L43–50；另有 `ALTER TABLE` 追加两列（L146–153）。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| id | INTEGER | PK AUTOINCREMENT | 行号 |
| user_id | TEXT | NOT NULL | 用户标识 |
| key | TEXT | NOT NULL | 工作记忆键 |
| value | TEXT | NOT NULL | 工作记忆值 |
| updated_at | REAL | — | 更新时间 |
| last_used_at | REAL | 由 ALTER 追加 | 最近使用时间（P3 渐淡） |
| use_count | INTEGER | DEFAULT 0，由 ALTER 追加 | 使用次数（P3 渐淡） |

- **注意**：`last_used_at` / `use_count` 不出现在 `CREATE TABLE` 中，只由 L146–153 的 `ALTER TABLE` 追加。新库首次初始化后即有这两列；文档/迁移脚本必须以**实际库的 `PRAGMA table_info` 为准**，不能只看 `CREATE` 语句。
- 无唯一约束：同一 `(user_id, key)` 可存在多行。
- 复核 SQL：

```sql
PRAGMA table_info(l1_working);                                    -- 应有 7 列
SELECT COUNT(*) FROM l1_working;                                  -- 历史基线 103
SELECT COUNT(*) FROM (SELECT user_id,key FROM l1_working
                      GROUP BY 1,2 HAVING COUNT(*)>1);            -- 同键多行计数
```

### 2.3 `l2_events`（长期事件）

`CREATE` 见 `storage.py` L53–66；同样有 ALTER 追加列。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| id | INTEGER | PK AUTOINCREMENT | 行号 |
| user_id | TEXT | NOT NULL | 用户标识 |
| event_time | REAL | — | 事件发生时间 |
| content | TEXT | NOT NULL | 事件正文（已提炼） |
| entities | TEXT | DEFAULT '[]' | 实体 JSON 数组 |
| sentiment | TEXT | — | 情感标签 |
| tags | TEXT | DEFAULT '[]' | 标签 JSON 数组 |
| importance | REAL | DEFAULT 0.5 | 重要度 |
| created_at | REAL | NOT NULL | 写入时间 |
| emotion_note | TEXT | DEFAULT '' | 情感备注 |
| last_used_at | REAL | 由 ALTER 追加 | 最近使用时间 |
| use_count | INTEGER | DEFAULT 0，由 ALTER 追加 | 使用次数 |

- 复核 SQL：

```sql
PRAGMA table_info(l2_events);                                     -- 应有 12 列
SELECT COUNT(*) FROM l2_events;                                   -- 历史基线 211
SELECT MIN(event_time), MAX(event_time) FROM l2_events;           -- 时间范围
SELECT COUNT(*) FROM l2_events WHERE importance IS NULL OR importance < 0 OR importance > 1;
```

### 2.4 `raw_logs`（原始流水账）

`CREATE` 见 `storage.py` L68–78。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| id | INTEGER | PK AUTOINCREMENT | 行号 |
| user_id | TEXT | NOT NULL | 用户标识 |
| role | TEXT | NOT NULL | user / assistant |
| content | TEXT | NOT NULL | 原始对话内容 |
| created_at | REAL | NOT NULL | 写入时间 |
| expires_at | REAL | — | 过期时间（写入时 `now + ttl_days*86400`，默认 7 天） |
| is_reflected | INTEGER | DEFAULT 0 | 是否已被反思提炼 |

- 写入逻辑见 `append_raw_log()`（L319–334）：每 100 条触发 `_archive_l1_batch()` 归档。
- 复核 SQL：

```sql
SELECT COUNT(*) FROM raw_logs;                                    -- 历史基线 71
SELECT COUNT(*) FROM raw_logs WHERE is_reflected = 1;
SELECT COUNT(*) FROM raw_logs WHERE expires_at < strftime('%s','now');  -- 已过期未清
```

### 2.5 `event_stream`（事件流 / 证据层）

`CREATE` 见 `storage.py` L80–91；索引 L93–94。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| id | INTEGER | PK AUTOINCREMENT | 全局序号 |
| session | TEXT | — | 会话标识（宿主侧 UMO/session） |
| user_id | TEXT | — | 用户标识 |
| kind | TEXT | DEFAULT 'chat' | 事件类型 |
| role | TEXT | NOT NULL | user / assistant |
| content | TEXT | NOT NULL | 原文（只追加，不修改） |
| sha256 | TEXT | — | 内容 SHA-256（L233 计算） |
| ref | TEXT | — | 溯源引用（来源可追溯率的核心字段） |
| source | TEXT | DEFAULT 'live' | 来源：live / backfill 等 |
| created_at | REAL | NOT NULL | 事件时间 |

- 索引：`idx_event_stream_session(session, id)`、`idx_event_stream_time(created_at)`。
- 写入逻辑 `append_event()`（L227–244）：只 INSERT，不 UPDATE。
- 复核 SQL：

```sql
SELECT COUNT(*) FROM event_stream;                                -- 历史基线 3466
SELECT COUNT(*) FROM event_stream WHERE ref IS NOT NULL AND TRIM(ref) <> '';
SELECT COUNT(*) - COUNT(DISTINCT sha256) FROM event_stream WHERE sha256 <> '';
SELECT session, COUNT(*) c FROM event_stream GROUP BY session ORDER BY c DESC LIMIT 10;
```

### 2.6 `auto_facts`（确定性抽取产出）

`CREATE` 见 `storage.py` L98–111；索引 L113。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| id | INTEGER | PK AUTOINCREMENT | 行号 |
| kind | TEXT | NOT NULL | 事实类型（路径/端口/网址/命令/报错等） |
| value | TEXT | NOT NULL | 规范化值 |
| surface | TEXT | — | 原文表面形式 |
| session | TEXT | — | 来源会话 |
| user_id | TEXT | — | 用户标识 |
| role | TEXT | — | 来源角色 |
| event_id | INTEGER | — | 指向 `event_stream.id`（**无外键**） |
| hits | INTEGER | DEFAULT 1 | 命中次数 |
| first_seen | REAL | NOT NULL | 首次出现 |
| last_seen | REAL | NOT NULL | 最近出现 |

- 唯一约束：`UNIQUE(kind, value)`（L110），写入 `ON CONFLICT` 累加 `hits`（L252–261）。
- 复核 SQL：

```sql
SELECT COUNT(*) FROM auto_facts;                                  -- 历史基线 994
SELECT kind, COUNT(*) FROM auto_facts GROUP BY kind ORDER BY 2 DESC;
SELECT COUNT(*) FROM auto_facts WHERE event_id IS NOT NULL
  AND event_id NOT IN (SELECT id FROM event_stream);              -- 孤儿引用
```

### 2.7 `tasks`（任务看板）

`CREATE` 见 `storage.py` L117–126。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| id | INTEGER | PK AUTOINCREMENT | 行号 |
| user_id | TEXT | NOT NULL | 用户标识 |
| title | TEXT | NOT NULL | 任务标题 |
| status | TEXT | DEFAULT 'active' | 状态 |
| summary | TEXT | — | 摘要 |
| created_at | REAL | — | 创建时间 |
| updated_at | REAL | — | 更新时间 |

- 复核 SQL：`SELECT status, COUNT(*) FROM tasks GROUP BY status;`（历史基线 106）

### 2.8 `relationship_state`（关系状态）

`CREATE` 见 `storage.py` L129–134。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| user_id | TEXT | PK | 用户标识 |
| stage | TEXT | DEFAULT '初识' | 关系阶段 |
| recent_mood | TEXT | DEFAULT '平稳' | 近期情绪 |
| updated_at | REAL | — | 更新时间 |

- 复核 SQL：`SELECT COUNT(*) FROM relationship_state;`（历史基线 1）

### 2.9 `embeddings`（向量索引）

`CREATE` 见 `storage.py` L138–143；唯一索引 L145。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| record_id | INTEGER | NOT NULL | 被索引记录 id |
| record_type | TEXT | NOT NULL | 记录类型（如 l1/l2/事件） |
| vector | BLOB | NOT NULL | 向量二进制 |
| updated_at | REAL | — | 更新时间 |

- 唯一约束：`idx_emb_record UNIQUE(record_id, record_type)`。
- **无外键**，`record_type` 的取值集合无约束；`record_id` 的解释依赖 `record_type`。
- 复核 SQL：

```sql
SELECT COUNT(*) FROM embeddings;                                  -- 历史基线 3131
SELECT record_type, COUNT(*) FROM embeddings GROUP BY record_type;
SELECT COUNT(*) FROM embeddings WHERE vector IS NULL OR LENGTH(vector)=0;
```

### 2.10 `meta`（键值元数据）

`CREATE` 见 `storage.py` L156–159。

| 字段 | 类型 | 约束/默认 | 含义 |
|---|---|---|---|
| key | TEXT | PK | 元数据键 |
| value | TEXT | — | 元数据值 |

- 至少含 `schema_version` 一行（L161–164）。
- 复核 SQL：`SELECT * FROM meta;`（历史基线 1）

## 3 · 行数：本次与历史

本次全部 `未执行`（源库缺失）。历史基线（2026-12-01，`docs/deliveries/17_资产盘点_20261201.md` L11–14）：

| 表 | 历史行数 | 本次结果 |
|---|---|---|
| l0_profile | 40 | 未执行 |
| l1_working | 103 | 未执行 |
| l2_events | 211 | 未执行 |
| event_stream | 3466 | 未执行 |
| embeddings | 3131 | 未执行 |
| auto_facts | 994 | 未执行 |
| tasks | 106 | 未执行 |
| raw_logs | 71 | 未执行 |
| relationship_state | 1 | 未执行 |
| meta | 1 | 未执行 |
| **合计** | 8124 | 未执行 |

> 历史值仅说明量级；两版盘点间隔 3 天，不能当作本次结论。

## 4 · 索引清单

| 索引 | 表 | 列 | 来源 |
|---|---|---|---|
| `idx_event_stream_session` | event_stream | (session, id) | `storage.py` L93 |
| `idx_event_stream_time` | event_stream | (created_at) | L94 |
| `idx_auto_facts_kind` | auto_facts | (kind, last_seen) | L113 |
| `idx_emb_record`（UNIQUE） | embeddings | (record_id, record_type) | L145 |
| `sqlite_autoindex_l0_profile_1`（UNIQUE） | l0_profile | (user_id, category, key) | L37 隐含 |

复核 SQL（在副本上执行）：

```sql
SELECT name, tbl_name, sql FROM sqlite_master WHERE type='index' ORDER BY tbl_name, name;
PRAGMA index_list('l2_events');
PRAGMA index_list('tasks');
```

疑似索引缺口（结构推断，需用实际 `EXPLAIN QUERY PLAN` 验证）：

- `l2_events` 无 `user_id` / `event_time` 索引，按用户取事件会全表扫描。
- `l1_working`、`tasks`、`raw_logs` 无显式索引，`user_id` 过滤依赖全表扫描。
- `raw_logs` 的归档查询按 `is_reflected` / `created_at` 排序，无对应索引。

```sql
EXPLAIN QUERY PLAN SELECT * FROM l2_events WHERE user_id=? ORDER BY event_time DESC LIMIT 50;
```

## 5 · 疑似冗余列 / 表（结构推断）

| 对象 | 疑似冗余点 | 依据 | 验证 SQL |
|---|---|---|---|
| `raw_logs` vs `event_stream` | `user_id/role/content/created_at` 四列语义重叠；前者带 TTL 与 `is_reflected`，后者带 `sha256/ref/source` 且只追加 | 两表字段定义 L68–91；用途注释「原始流水账」vs「证据可回溯」 | `SELECT (SELECT COUNT(*) FROM raw_logs), (SELECT COUNT(*) FROM event_stream), (SELECT COUNT(*) FROM raw_logs r JOIN event_stream e ON r.content=e.content AND r.role=e.role AND r.user_id=e.user_id);` |
| `l2_events` vs `event_stream` | 均有 `user_id/content/created_at`；L2 是提炼结果，event_stream 是原文 | L53–66、L80–91 | `SELECT COUNT(*) FROM l2_events l JOIN event_stream e ON l.content=e.content;` |
| `l0_profile` vs `l1_working` | 均为 `(user_id, key, value)` 形状，仅生命周期不同 | L29–50 | `SELECT COUNT(*) FROM l0_profile p JOIN l1_working w ON p.user_id=w.user_id AND p.key=w.key;` |
| `auto_facts.value` vs `l0_profile.value` | 抽取的专名可能已作为画像值写入，无跨表去重键 | L29–40、L98–111 | `SELECT COUNT(*) FROM auto_facts a JOIN l0_profile p ON a.value=p.value;` |
| `embeddings.record_id + record_type` | 多态引用无外键，`record_type` 取值无约束；`updated_at` 与源记录时间重复 | L138–145 | `SELECT record_type, COUNT(*) FROM embeddings GROUP BY record_type;` |
| `l1_working.last_used_at/use_count`、`l2_events.last_used_at/use_count` | 只由 ALTER 追加，容易在建表文档中漏记 | L146–153 | `PRAGMA table_info(l1_working); PRAGMA table_info(l2_events);` |

## 6 · 结论口径

- 结构结论全部可回到 `storage.py` 具体行号；本次未对真实库做任何连接。
- 数据量、重复率、来源可追溯率等只能由源库副本得出，见 `04_质量报告.md` 的 SQL；在源库可用后运行 `tools/inventory_readonly.py` 即可补齐。
- 本文不含任何聊天原文或个人信息；表名、字段名均为代码公开内容。
