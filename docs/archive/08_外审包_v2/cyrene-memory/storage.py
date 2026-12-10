import os
import time
import sqlite3

try:
    from astrbot.api import logger
except ImportError:
    import logging
    logger = logging.getLogger("cyrene_memory")

DB_PATH = "/root/astrbot-data/data/plugin_data/astrbot_plugin_cyrene_memory/cyrene_memory.db"

# 结构版本号：任何 CREATE / ALTER / 索引变更都必须 +1，并同步写进 CHANGELOG.md。
# 库里的 meta.schema_version 只由迁移脚本改写，代码启动只做比对与告警，不自动追平。
SCHEMA_VERSION = 2


class CyreneStorage:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init_db()

    def _init_db(self):
        conn = self._conn()
        try:
            # L0 画像
            conn.execute("""
                CREATE TABLE IF NOT EXISTS l0_profile (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    confidence REAL DEFAULT 0.8,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(user_id, category, key)
                )
            """)
            # L1 真正的当前工作记忆
            conn.execute("""
                CREATE TABLE IF NOT EXISTS l1_working (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at REAL
                )
            """)
            # L2 长期事件
            conn.execute("""
                CREATE TABLE IF NOT EXISTS l2_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    event_time REAL,
                    content TEXT NOT NULL,
                    entities TEXT DEFAULT '[]',
                    sentiment TEXT,
                    tags TEXT DEFAULT '[]',
                    importance REAL DEFAULT 0.5,
                    created_at REAL NOT NULL,
                    emotion_note TEXT DEFAULT ''
                )
            """)
            # Raw Logs 原始流水账
            conn.execute("""
                CREATE TABLE IF NOT EXISTS raw_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL,
                    is_reflected INTEGER DEFAULT 0
                )
            """)
            # Event Stream 事件流（第二层：证据可回溯，只追加不修改；勿与 l2_events 混淆）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS event_stream (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session TEXT,
                    user_id TEXT,
                    kind TEXT DEFAULT 'chat',
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    sha256 TEXT,
                    ref TEXT,
                    source TEXT DEFAULT 'live',
                    created_at REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_event_stream_session ON event_stream(session, id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_event_stream_time ON event_stream(created_at)")

            # 第三层 · 确定性抽取产出：带符号的专名（路径/端口/网址/命令/报错…）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS auto_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    value TEXT NOT NULL,
                    surface TEXT,
                    session TEXT,
                    user_id TEXT,
                    role TEXT,
                    event_id INTEGER,
                    hits INTEGER DEFAULT 1,
                    first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL,
                    UNIQUE(kind, value)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_auto_facts_kind ON auto_facts(kind, last_seen)")

            # Tasks 任务看板
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT DEFAULT 'active',
                    summary TEXT,
                    created_at REAL,
                    updated_at REAL
                )
            """)
            # Relationship 关系状态
            conn.execute("""
                CREATE TABLE IF NOT EXISTS relationship_state (
                    user_id TEXT PRIMARY KEY,
                    stage TEXT DEFAULT '初识',
                    recent_mood TEXT DEFAULT '平稳',
                    updated_at REAL
                )
            """)
            # Embeddings 向量索引
            conn.execute("""
                CREATE TABLE IF NOT EXISTS embeddings (
                    record_id INTEGER NOT NULL,
                    record_type TEXT NOT NULL,
                    vector BLOB NOT NULL,
                    updated_at REAL
                )
            """)
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_emb_record ON embeddings(record_id, record_type)")
            # P3：久不用渐淡 —— 给 L1/L2 加"使用痕迹"字段（幂等，已存在则静默跳过）
            for _tbl in ("l1_working", "l2_events"):
                for _col, _ddl in (("last_used_at", "REAL"), ("use_count", "INTEGER DEFAULT 0")):
                    try:
                        conn.execute(f"ALTER TABLE {_tbl} ADD COLUMN {_col} {_ddl}")
                        logger.info(f"[Cyrene Memory] P3 迁移: {_tbl}.{_col} 已新增")
                    except sqlite3.OperationalError:
                        pass
            # schema 版本表（v2 新增）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)
            _row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            if _row is None:
                conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
                logger.info(f"[Cyrene Memory] schema 版本初始化 v{SCHEMA_VERSION}")
            else:
                try:
                    _db_ver = int(_row["value"])
                except (TypeError, ValueError):
                    _db_ver = -1
                if _db_ver != SCHEMA_VERSION:
                    logger.warning(
                        f"[Cyrene Memory] schema 版本不一致: 库 v{_db_ver} / 代码 v{SCHEMA_VERSION}，"
                        f"请跑迁移脚本，勿直接改 meta"
                    )
            conn.commit()
            logger.info("[Cyrene Memory] 数据库表结构初始化/检查完成。")
        except Exception as e:
            logger.error(f"[Cyrene Memory] 数据库初始化失败: {e}")
        finally:
            conn.close()

    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 10000")
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            pass
        return conn

    # ---------- L0 ----------
    def upsert_l0(self, user_id: str, category: str, key: str, value: str, confidence: float = 0.8):
        now = time.time()
        conn = self._conn()
        try:
            conn.execute("""
                INSERT INTO l0_profile (user_id, category, key, value, confidence, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, category, key) DO UPDATE SET
                    value = excluded.value,
                    confidence = excluded.confidence,
                    updated_at = excluded.updated_at
            """, (user_id, category, key, value, confidence, now, now))
            conn.commit()
            return conn.execute("SELECT id FROM l0_profile WHERE user_id=? AND category=? AND key=?", (user_id, category, key)).fetchone()["id"]
        finally:
            conn.close()

    def get_l0(self, user_id: str = None):
        conn = self._conn()
        try:
            if user_id:
                rows = conn.execute(
                    "SELECT * FROM l0_profile WHERE user_id = ? ORDER BY updated_at DESC",
                    (user_id,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM l0_profile ORDER BY updated_at DESC"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # ---------- 事件流（第二层：证据可回溯） ----------
    def append_event(self, role: str, content: str, session: str = "", user_id: str = "",
                     kind: str = "chat", ref: str = None, source: str = "live",
                     created_at: float = None) -> int:
        """只追加一条事件。同一轮对话的 user / assistant 依次写入，id 即全局序号。"""
        import hashlib
        now = created_at if created_at is not None else time.time()
        digest = hashlib.sha256(content.encode("utf-8", "ignore")).hexdigest()
        conn = self._conn()
        try:
            cur = conn.execute(
                "INSERT INTO event_stream (session, user_id, kind, role, content, sha256, ref, source, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (session or "", user_id or "", kind, role, content, digest, ref, source, now)
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def add_auto_fact(self, kind: str, value: str, surface: str = "", session: str = "",
                      user_id: str = "", role: str = "", event_id: int = None) -> None:
        """写入一条确定性抽取结果；同 (kind, value) 只累加次数与时间。"""
        now = time.time()
        conn = self._conn()
        try:
            conn.execute(
                "INSERT INTO auto_facts (kind, value, surface, session, user_id, role, event_id,"
                " hits, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)"
                " ON CONFLICT(kind, value) DO UPDATE SET"
                " hits = hits + 1, last_seen = excluded.last_seen,"
                " surface = CASE WHEN excluded.surface != '' THEN excluded.surface ELSE surface END,"
                " session = CASE WHEN excluded.session != '' THEN excluded.session ELSE session END,"
                " event_id = CASE WHEN excluded.event_id IS NOT NULL THEN excluded.event_id ELSE event_id END",
                (kind, value, surface or "", session or "", user_id or "", role or "", event_id, now, now),
            )
            conn.commit()
        finally:
            conn.close()

    def get_auto_facts(self, kind: str = None, limit: int = 50, order_by: str = "hits"):
        """按类型取抽取结果，供注入与巡检查看。"""
        conn = self._conn()
        try:
            order = "last_seen" if order_by == "recent" else "hits"
            sql = "SELECT kind, value, surface, hits, last_seen, event_id FROM auto_facts"
            args = []
            if kind:
                sql += " WHERE kind = ?"
                args.append(kind)
            sql += f" ORDER BY {order} DESC LIMIT ?"
            args.append(limit)
            return [dict(r) for r in conn.execute(sql, args).fetchall()]
        finally:
            conn.close()

    def count_auto_facts(self):
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT kind, COUNT(*) c FROM auto_facts GROUP BY kind ORDER BY c DESC"
            ).fetchall()
            return {r["kind"]: r["c"] for r in rows}
        finally:
            conn.close()

    def get_events(self, session: str = None, limit: int = 50, before_id: int = None):
        """按会话倒序取事件，供复原与校验用。"""
        conn = self._conn()
        try:
            sql = "SELECT * FROM event_stream WHERE 1=1"
            args = []
            if session:
                sql += " AND session = ?"
                args.append(session)
            if before_id:
                sql += " AND id < ?"
                args.append(before_id)
            sql += " ORDER BY id DESC LIMIT ?"
            args.append(limit)
            rows = conn.execute(sql, tuple(args)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def count_events(self) -> int:
        conn = self._conn()
        try:
            return conn.execute("SELECT COUNT(*) FROM event_stream").fetchone()[0]
        finally:
            conn.close()

    # ---------- L1 ----------
    def append_raw_log(self, user_id: str, role: str, content: str, ttl_days: float = 7.0):
        now = time.time()
        conn = self._conn()
        try:
            conn.execute(
                "INSERT INTO raw_logs (user_id, role, content, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, role, content, now, now + ttl_days * 86400)
            )
            conn.commit()
            
            # 自动归档检查
            count = conn.execute("SELECT COUNT(*) FROM raw_logs").fetchone()[0]
            if count >= 100:
                self._archive_l1_batch(conn)
        finally:
            conn.close()

    def _archive_l1_batch(self, conn):
        import os, zipfile, json, time
        try:
            # 优先切片【已反思】的最老 50 条，避免把还没被提炼的原始对话删掉。
            rows = conn.execute(
                "SELECT * FROM raw_logs WHERE is_reflected = 1 ORDER BY created_at ASC LIMIT 50"
            ).fetchall()

            # 兜底：若已反思的不足，退回按 30 天宽限期切片，防止库无限膨胀
            if not rows:
                grace_cutoff = time.time() - 30 * 86400
                rows = conn.execute(
                    "SELECT * FROM raw_logs WHERE created_at < ? ORDER BY created_at ASC LIMIT 50",
                    (grace_cutoff,)
                ).fetchall()

            if not rows:
                return
            
            start_ts = rows[0]["created_at"]
            end_ts = rows[-1]["created_at"]
            fmt = "%Y%m%d_%H%M%S"
            start_str = time.strftime(fmt, time.localtime(start_ts))
            end_str = time.strftime(fmt, time.localtime(end_ts))
            start_id = rows[0]["id"]
            end_id = rows[-1]["id"]
            
            archive_dir = os.path.join(os.path.dirname(self.db_path), "archives")
            os.makedirs(archive_dir, exist_ok=True)
            
            zip_name = f"l1_{start_str}__{end_str}_ID{start_id}-{end_id}.zip"
            zip_path = os.path.join(archive_dir, zip_name)
            jsonl_path = os.path.join(archive_dir, f"temp_{start_id}_{end_id}.jsonl")
            
            # 使用 print 写入，彻底避免换行符转义问题
            with open(jsonl_path, "w", encoding="utf-8") as f_out:
                for r in rows:
                    print(json.dumps(dict(r), ensure_ascii=False), file=f_out)
            
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.write(jsonl_path, os.path.basename(jsonl_path).replace("temp_", "l1_data_"))
            
            os.remove(jsonl_path)
            
            ids = [str(r["id"]) for r in rows]
            conn.execute(f"DELETE FROM raw_logs WHERE id IN ({','.join(ids)})")
            conn.commit()
            print(f"[Cyrene Memory] 切片归档完成: {zip_name}")
        except Exception as e:
            print(f"[Cyrene Memory] 切片归档失败: {e}")

    def get_archives(self):
        import os
        archive_dir = os.path.join(os.path.dirname(self.db_path), "archives")
        if not os.path.exists(archive_dir): return []
        return [f for f in os.listdir(archive_dir) if f.endswith('.zip')]


    def get_raw_logs(self, user_id: str, limit: int = 20):
        now = time.time()
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT * FROM raw_logs WHERE user_id = ? AND (expires_at IS NULL OR expires_at > ?) ORDER BY created_at DESC LIMIT ?",
                (user_id, now, limit)
            ).fetchall()
            return [dict(r) for r in rows][::-1]
        finally:
            conn.close()

    # ---------- L2 ----------
    def append_l2(self, user_id: str, content: str, importance: float = 0.5,
                  sentiment: str = None, tags: str = "[]", entities: str = "[]",
                  event_time: float = None, emotion_note: str = ""):
        now = time.time()
        conn = self._conn()
        try:
            conn.execute("""
                INSERT INTO l2_events (user_id, event_time, content, entities, sentiment, tags, importance, created_at, emotion_note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (user_id, event_time or now, content, entities, sentiment, tags, importance, now, emotion_note or ""))
            conn.commit()
            return conn.execute("SELECT last_insert_rowid() as id").fetchone()["id"]
        finally:
            conn.close()

    def merge_l2_duplicate(self, rid: int, importance: float):
        """把重复事件并入既有条目。
        保留原 content 不动，避免与已存的向量错位；
        importance 取两者较高，use_count 累加，刷新 last_used_at。
        """
        now = time.time()
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT id FROM l2_events WHERE id = ?", (rid,)
            ).fetchone()
            if not row:
                return False
            conn.execute("""
                UPDATE l2_events
                   SET importance = MAX(importance, ?),
                       use_count = COALESCE(use_count, 0) + 1,
                       last_used_at = ?
                 WHERE id = ?
            """, (importance, now, rid))
            conn.commit()
            return True
        finally:
            conn.close()

    def search_l2(self, user_id: str, keyword: str = None, limit: int = 20):
        conn = self._conn()
        try:
            if keyword:
                rows = conn.execute(
                    "SELECT * FROM l2_events WHERE user_id = ? AND content LIKE ? ORDER BY importance DESC, created_at DESC LIMIT ?",
                    (user_id, f"%{keyword}%", limit)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM l2_events WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit)
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # ---------- Relationship ----------
    def get_relationship(self, user_id: str):
        conn = self._conn()
        try:
            row = conn.execute("SELECT * FROM relationship_state WHERE user_id = ?", (user_id,)).fetchone()
            if row:
                return dict(row)
            # 如果没记录，返回默认值
            return {"user_id": user_id, "stage": "初识", "recent_mood": "平稳", "updated_at": time.time()}
        finally:
            conn.close()

    def update_relationship(self, user_id: str, stage: str = None, recent_mood: str = None):
        now = time.time()
        conn = self._conn()
        try:
            conn.execute("INSERT OR IGNORE INTO relationship_state (user_id, updated_at) VALUES (?, ?)", (user_id, now))
            if stage is not None:
                conn.execute("UPDATE relationship_state SET stage = ?, updated_at = ? WHERE user_id = ?", (stage, now, user_id))
            if recent_mood is not None:
                conn.execute("UPDATE relationship_state SET recent_mood = ?, updated_at = ? WHERE user_id = ?", (recent_mood, now, user_id))
            conn.commit()
        finally:
            conn.close()

    # ---------- Reflection 支持 ----------
    def get_unreflected_l1(self, user_id: str, limit: int = 50):
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT id, role, content FROM raw_logs WHERE user_id = ? AND is_reflected = 0 ORDER BY id ASC LIMIT ?",
                (user_id, limit)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def mark_l1_reflected(self, ids: list):
        if not ids: return
        conn = self._conn()
        try:
            placeholders = ','.join('?' * len(ids))
            conn.execute(f"UPDATE raw_logs SET is_reflected = 1 WHERE id IN ({placeholders})", ids)
            conn.commit()
        finally:
            conn.close()

    # ---------- Tasks (状态机) ----------
    def upsert_task(self, user_id: str, title: str, status: str = "active", summary: str = ""):
        now = time.time()
        conn = self._conn()
        try:
            # 检查是否存在同名且未完成的任务
            row = conn.execute("SELECT id FROM tasks WHERE user_id = ? AND title = ? AND status != 'done'", (user_id, title)).fetchone()
            if row:
                conn.execute(
                    "UPDATE tasks SET status = ?, summary = ?, updated_at = ? WHERE id = ?",
                    (status, summary, now, row["id"])
                )
            else:
                conn.execute(
                    "INSERT INTO tasks (user_id, title, status, summary, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, title, status, summary, now, now)
                )
            conn.commit()
        finally:
            conn.close()

    def get_active_tasks(self, user_id: str, limit: int = 5):
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT title, status, summary FROM tasks WHERE user_id = ? AND status IN ('active', 'paused') ORDER BY updated_at DESC LIMIT ?",
                (user_id, limit)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_all_tasks(self, user_id: str):
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT id, title, status, summary, updated_at FROM tasks WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # ---------- Embeddings ----------
    def save_embedding(self, record_id: int, record_type: str, vector_bytes: bytes):
        conn = self._conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO embeddings (record_id, record_type, vector, updated_at) VALUES (?, ?, ?, ?)",
                (record_id, record_type, vector_bytes, time.time())
            )
            conn.commit()
        finally:
            conn.close()

    def get_all_embeddings(self, record_type: str):
        conn = self._conn()
        try:
            rows = conn.execute("SELECT record_id, vector FROM embeddings WHERE record_type = ?", (record_type,)).fetchall()
            return {r["record_id"]: r["vector"] for r in rows}
        finally:
            conn.close()

    def search_archives(self, keyword: str, limit: int = 15):
        """去压缩包冷数据里搜索相关对话"""
        import os, zipfile, json
        archive_dir = os.path.join(os.path.dirname(self.db_path), "archives")
        if not os.path.exists(archive_dir):
            return []
            
        results = []
        # 按时间倒序（最新的包先搜）
        files = sorted([f for f in os.listdir(archive_dir) if f.endswith('.zip')], reverse=True)
        
        for file in files:
            if len(results) >= limit: break
            file_path = os.path.join(archive_dir, file)
            try:
                with zipfile.ZipFile(file_path, 'r') as zf:
                    for name in zf.namelist():
                        if name.endswith('.jsonl'):
                            with zf.open(name) as f:
                                for line in f:
                                    try:
                                        row = json.loads(line.decode('utf-8'))
                                        content = row.get('content', '')
                                        if keyword.lower() in content.lower():
                                            results.append(f"[来自归档 {file}] {row.get('role')}: {content}")
                                            if len(results) >= limit:
                                                return results
                                    except Exception:
                                        pass
            except Exception as e:
                pass
        return results

    # ---------- True L1 Working Memory ----------
    def upsert_l1_working(self, user_id: str, key: str, value: str):
        """写入/更新 L1，返回 record_id（供向量化使用）"""
        now = time.time()
        conn = self._conn()
        try:
            # 检查是否存在该 key
            row = conn.execute("SELECT id FROM l1_working WHERE user_id = ? AND key = ?", (user_id, key)).fetchone()
            if row:
                rid = row["id"]
                conn.execute("UPDATE l1_working SET value = ?, updated_at = ? WHERE id = ?", (value, now, rid))
            else:
                cur = conn.execute("INSERT INTO l1_working (user_id, key, value, updated_at) VALUES (?, ?, ?, ?)", (user_id, key, value, now))
                rid = cur.lastrowid
            conn.commit()
            return rid
        finally:
            conn.close()

    def get_l1_working(self, user_id: str, limit: int = 20):
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT id, key, value, updated_at FROM l1_working WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
                (user_id, limit)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def delete_l1_working(self, row_id: int):
        conn = self._conn()
        try:
            conn.execute("DELETE FROM l1_working WHERE id = ?", (row_id,))
            conn.commit()
        finally:
            conn.close()

    def delete_l1_working_by_key(self, user_id: str, key: str):
        conn = self._conn()
        try:
            conn.execute("DELETE FROM l1_working WHERE user_id = ? AND key = ?", (user_id, key))
            conn.commit()
        finally:
            conn.close()
