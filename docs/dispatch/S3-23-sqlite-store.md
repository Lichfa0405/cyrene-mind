# 派发单 · S3-23 SQLite 持久化适配器（迁移的前置）

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`476a80e`
> 你的分支：`s3/23-sqlite-store`　worktree：`../wt-s3-23`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-23 -b s3/23-sqlite-store 476a80e
cd ../wt-s3-23
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 1 · 为什么卡在这一步

S3-22 要迁移 468 条真实记忆进 Core，结果发现 Core 的 adapters 里只有：

```
astrbot_mapping.py   astrbot_shadow.py   fakes.py
```

`fakes.py` 是内存假实现，进程一退出数据就没了。**Core 至今没有持久化层。**

没有目标库，迁移无处落地。所以先补这一层，再谈迁移。

## 2 · 你要做什么

### 2.1 实现 `adapters/sqlite_store.py`

严格实现 `application/ports.py` 里已有的两个 Protocol，**签名一个字不许改**：

```
MemoryRepository.save_memory(memory, *, idempotency_key)
MemoryRepository.recall(query) -> Sequence[RecallHit]
MemoryRepository.get_profile(subject_id) -> ProfileSnapshot | None
EventRepository.append_event(event, *, idempotency_key)
EventRepository.get_event(event_id) -> EventEnvelope | None
```

硬性要求：

1 **幂等**：同一 `idempotency_key` 重复写入必须是无操作，返回不与异常都不许骗人。
   第二次导入同一批数据，新增数必须是 0
2 **WAL 模式**：`PRAGMA journal_mode=WAL`、`busy_timeout` 要有非零值、
   `foreign_keys=ON`。读不阻塞写，写排队而不是报错
3 **单写入者**：进程内用一个锁串行化写事务，避免 `database is locked` 抖动
4 **事务边界**：一批写入要么全成要么全不成（单条 save 为一个事务；
   批量导入的「批」由调用方用显式事务定义）
5 **部分失败如实上报**：批量里某条失败，不许静默跳过，要能看到是哪一条、为什么
6 **只加不删**：`events` 表只追加，不提供 UPDATE/DELETE 方法
7 **schema 版本**：`schema_version` 表 + 前向迁移函数，版本不匹配时拒绝启动并说清版本号
8 **不引依赖**：用标准库 `sqlite3`，不许加 SQLAlchemy 或 ORM

### 2.2 表结构（`adapters/sqlite_schema.py` 或同文件内）

至少这些表，字段要能承载 `MemoryRecord` / `EventEnvelope` / `RecallHit` 的现有字段：

```
events(id TEXT PK, subject_id, kind, content, occurred_at, source_system,
       source_id, idempotency_key UNIQUE, created_at)
memories(id TEXT PK, subject_id, kind, content, importance, created_at,
         superseded_by, idempotency_key UNIQUE, content_sha256)
source_refs(memory_id REFERENCES memories(id), source_system, source_id,
            PRIMARY KEY(memory_id, source_system, source_id))
profile_snapshots(subject_id, version, payload_json, created_at)
schema_version(version INTEGER)
```

· `source_refs` 是 S3-03 出口门的依据，缺失的记忆在召回时必须被拦下
· 时间统一存 UTC ISO8601 字符串（`Z` 结尾），读出来还原成带时区的 `datetime`
· 索引：`memories(subject_id, created_at)`、`events(subject_id, occurred_at)`、
  `memories(content_sha256)`

### 2.3 契约测试要两边跑

`tests/test_store_contract.py`：**同一套测试**对 `fakes.py` 与 `sqlite_store.py` 各跑一遍。

这是本任务最重要的要求。如果只对 SQLite 写测试，假实现就会慢慢和真实现分叉，
而所有上层测试跑的仍是假实现——绿得毫无意义。

必须覆盖：

· save → recall 往返，字段逐项一致（含时区）
· 同 key 重复 save → 只存一条
· 不同 key 同内容 → 存两条（幂等靠 key，不靠内容）
· 无 source_refs 的记忆 → recall 时被拦下
· 空库 recall → 空结果，不抛异常
· `get_event` 命中与未命中
· 批量写入中途一条非法 → 该批全部未写入（事务回滚）
· 关闭再打开 → 数据还在（这是 fakes 做不到的，只对 SQLite 断言）
· schema_version 不匹配 → 明确报错

### 2.4 导入器 `tools/s3_22_import.py`

消费 S3-22 抽取产物（`tools/s3_22_extract.py --write` 生成的 JSONL），导入 SQLite 库：

```
python tools/s3_22_import.py --input <jsonl> --db <target.db> [--limit N] [--dry-run]
```

· 默认 `--dry-run`：打印将写入条数、按来源表分组、内容 digest，不打开写事务
· `--limit 10` 用于先跑十条再跑余量
· 导入后自动对账：条数、内容 sha256 集合、按表分组逐个比对，不一致就返回非零退出码
· 重复导入同一文件：新增 0 条（幂等键由 `source_table + source_pk + content_sha256` 组成）

## 3 · 允许改的路径

- `src/cyrene_mind/adapters/sqlite_store.py`（新建）
- `src/cyrene_mind/adapters/sqlite_schema.py`（新建，或并入上面）
- `src/cyrene_mind/adapters/__init__.py`（只加导出）
- `tests/test_store_contract.py`、`tests/test_sqlite_store.py`（新建）
- `tools/s3_22_import.py`（新建）
- `docs/deliveries/S3-23-交付说明.md`

## 4 · 禁止改的路径

- `application/ports.py`、`domain/models.py`（契约与模型不动）
- `application/{service,recall,extraction,dedup,budget,consolidation,profile_version,pipeline}.py`
- `eval/**`、`adapters/fakes.py` 的既有行为（可以加方法，不许改已有语义）
- `main` 分支

> 如果你认为 ports 缺了什么（比如批量事务入口），**停下来提案**。
> 改契约是另一件事，不能让适配器倒逼契约。

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

外加一条真机演练（不碰线上库，用快照）：

```
# 线上两份库的只读快照（已有）
SNAP=/root/backup/memory-20261204-2015

python tools/s3_22_extract.py --cyrene-db $SNAP/cyrene_memory.db --days 14 --limit 200 --write --out-dir /tmp/s322
python tools/s3_22_import.py --input /tmp/s322/s322_extract.jsonl --db /tmp/s322/target.db --limit 10
python tools/s3_22_import.py --input /tmp/s322/s322_extract.jsonl --db /tmp/s322/target.db
python tools/s3_22_import.py --input /tmp/s322/s322_extract.jsonl --db /tmp/s322/target.db   # 第二遍应为 0 新增
```

预期：首跑 468 条，二跑新增 0 条；`sqlite3 /tmp/s322/target.db "select count(*) from memories"` 与对账输出一致。

## 6 · 交付

必须真推：`git push -u origin s3/23-sqlite-store`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交，并写清：
表结构、幂等键构成、三遍导入的实际输出、以及你认为还没解决的部分（例如并发写压力下是否会出现锁等待）。

最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
