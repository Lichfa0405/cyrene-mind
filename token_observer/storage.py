"""Token 观测 · 存储层

只存统计量，不存任何消息正文。
两个表：req_log（每次模型请求一行）、turn_agg（每条用户消息一轮一行）。
日聚合不建表，查询时按本地日期 group by，避免两处数字对不上。
"""
import hashlib
import os
import sqlite3
import time

DB_PATH = "/root/astrbot-data/data/plugin_data/astrbot_plugin_token_observer/token_observer.db"


def umo_hash(umo: str) -> str:
    if not umo:
        return "unknown"
    return hashlib.sha1(umo.encode("utf-8", "ignore")).hexdigest()[:12]


def prefix_hash(text: str, n: int = 800) -> str:
    if not text:
        return ""
    return hashlib.sha1(text[:n].encode("utf-8", "ignore")).hexdigest()[:12]


class TokenObserverStorage:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init()

    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def _init(self):
        conn = self._conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS req_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    turn_id TEXT,
                    umo_hash TEXT,
                    platform TEXT,
                    session_type TEXT,
                    model TEXT,
                    sys_chars INTEGER,
                    prompt_chars INTEGER,
                    mem_chars INTEGER,
                    ctx_count INTEGER,
                    ctx_chars INTEGER,
                    in_other INTEGER,
                    in_cached INTEGER,
                    out_tok INTEGER,
                    ctx_tokens INTEGER,
                    usage_state TEXT,
                    tool_calls INTEGER,
                    tools TEXT,
                    latency REAL,
                    prompt_prefix TEXT,
                    sys_prefix TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_req_ts ON req_log(ts);
                CREATE INDEX IF NOT EXISTS idx_req_turn ON req_log(turn_id);

                CREATE TABLE IF NOT EXISTS turn_agg (
                    turn_id TEXT PRIMARY KEY,
                    start_ts REAL NOT NULL,
                    end_ts REAL,
                    umo_hash TEXT,
                    platform TEXT,
                    session_type TEXT,
                    model TEXT,
                    req_count INTEGER DEFAULT 0,
                    in_other INTEGER,
                    in_cached INTEGER,
                    out_tok INTEGER,
                    max_ctx_tokens INTEGER,
                    tool_calls INTEGER DEFAULT 0,
                    mem_chars INTEGER,
                    has_mem INTEGER DEFAULT 0,
                    has_tool INTEGER DEFAULT 0,
                    usage_state TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_turn_start ON turn_agg(start_ts);
                """
            )
            conn.commit()
        finally:
            conn.close()

    # ---------- 写入 ----------
    def insert_requests(self, rows: list[dict]):
        if not rows:
            return
        conn = self._conn()
        try:
            conn.executemany(
                """INSERT INTO req_log (ts, turn_id, umo_hash, platform, session_type, model,
                    sys_chars, prompt_chars, mem_chars, ctx_count, ctx_chars,
                    in_other, in_cached, out_tok, ctx_tokens, usage_state,
                    tool_calls, tools, latency, prompt_prefix, sys_prefix)
                VALUES (:ts, :turn_id, :umo_hash, :platform, :session_type, :model,
                    :sys_chars, :prompt_chars, :mem_chars, :ctx_count, :ctx_chars,
                    :in_other, :in_cached, :out_tok, :ctx_tokens, :usage_state,
                    :tool_calls, :tools, :latency, :prompt_prefix, :sys_prefix)""",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

    def upsert_turns(self, rows: list[dict]):
        if not rows:
            return
        conn = self._conn()
        try:
            conn.executemany(
                """INSERT INTO turn_agg (turn_id, start_ts, end_ts, umo_hash, platform, session_type,
                    model, req_count, in_other, in_cached, out_tok, max_ctx_tokens,
                    tool_calls, mem_chars, has_mem, has_tool, usage_state)
                VALUES (:turn_id, :start_ts, :end_ts, :umo_hash, :platform, :session_type,
                    :model, :req_count, :in_other, :in_cached, :out_tok, :max_ctx_tokens,
                    :tool_calls, :mem_chars, :has_mem, :has_tool, :usage_state)
                ON CONFLICT(turn_id) DO UPDATE SET
                    end_ts=excluded.end_ts, req_count=excluded.req_count,
                    in_other=excluded.in_other, in_cached=excluded.in_cached,
                    out_tok=excluded.out_tok, max_ctx_tokens=excluded.max_ctx_tokens,
                    tool_calls=excluded.tool_calls, mem_chars=excluded.mem_chars,
                    has_mem=excluded.has_mem, has_tool=excluded.has_tool,
                    usage_state=excluded.usage_state, session_type=excluded.session_type""",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

    # ---------- 查询 ----------
    def daily(self, since_ts: float) -> list[sqlite3.Row]:
        conn = self._conn()
        try:
            return list(conn.execute(
                """SELECT date(ts, 'unixepoch', 'localtime') AS d,
                          COUNT(*) AS reqs,
                          SUM(CASE WHEN usage_state='ok' THEN in_other END) AS in_other,
                          SUM(CASE WHEN usage_state='ok' THEN in_cached END) AS in_cached,
                          SUM(CASE WHEN usage_state='ok' THEN out_tok END) AS out_tok,
                          SUM(CASE WHEN usage_state<>'ok' THEN 1 ELSE 0 END) AS no_usage,
                          SUM(tool_calls) AS tools
                   FROM req_log WHERE ts >= ? GROUP BY d ORDER BY d""", (since_ts,)))
        finally:
            conn.close()

    def by_type(self, since_ts: float) -> list[sqlite3.Row]:
        conn = self._conn()
        try:
            return list(conn.execute(
                """SELECT session_type, COUNT(*) AS reqs,
                          SUM(CASE WHEN usage_state='ok' THEN in_other END) AS in_other,
                          SUM(CASE WHEN usage_state='ok' THEN in_cached END) AS in_cached,
                          SUM(CASE WHEN usage_state='ok' THEN out_tok END) AS out_tok,
                          AVG(prompt_chars) AS avg_prompt,
                          AVG(sys_chars) AS avg_sys,
                          AVG(mem_chars) AS avg_mem
                   FROM req_log WHERE ts >= ? GROUP BY session_type ORDER BY in_other DESC""", (since_ts,)))
        finally:
            conn.close()

    def top_turns(self, since_ts: float, limit: int = 5) -> list[sqlite3.Row]:
        conn = self._conn()
        try:
            return list(conn.execute(
                """SELECT turn_id, start_ts, session_type, model, req_count,
                          in_other, in_cached, out_tok, max_ctx_tokens, tool_calls, mem_chars
                   FROM turn_agg WHERE start_ts >= ?
                   ORDER BY COALESCE(in_other,0)+COALESCE(in_cached,0) DESC LIMIT ?""",
                (since_ts, limit)))
        finally:
            conn.close()

    def repeat_injection(self, since_ts: float, limit: int = 5) -> list[sqlite3.Row]:
        conn = self._conn()
        try:
            return list(conn.execute(
                """SELECT prompt_prefix, COUNT(*) AS n, MAX(mem_chars) AS mem_chars,
                          SUM(CASE WHEN usage_state='ok' THEN in_cached END) AS cached
                   FROM req_log WHERE ts >= ? AND prompt_prefix <> ''
                   GROUP BY prompt_prefix HAVING n > 1 ORDER BY n DESC LIMIT ?""",
                (since_ts, limit)))
        finally:
            conn.close()

    def prefix_stats(self, since_ts: float) -> sqlite3.Row:
        conn = self._conn()
        try:
            return conn.execute(
                """SELECT COUNT(*) AS reqs, COUNT(DISTINCT sys_prefix) AS distinct_sys_prefix,
                          COUNT(DISTINCT prompt_prefix) AS distinct_prompt_prefix
                   FROM req_log WHERE ts >= ?""", (since_ts,)).fetchone()
        finally:
            conn.close()

    def export_rows(self, since_ts: float) -> list[sqlite3.Row]:
        conn = self._conn()
        try:
            return list(conn.execute(
                "SELECT * FROM req_log WHERE ts >= ? ORDER BY id", (since_ts,)))
        finally:
            conn.close()

    def count(self) -> sqlite3.Row:
        conn = self._conn()
        try:
            return conn.execute(
                "SELECT (SELECT COUNT(*) FROM req_log) AS reqs,"
                " (SELECT COUNT(*) FROM turn_agg) AS turns,"
                " (SELECT MIN(ts) FROM req_log) AS first_ts").fetchone()
        finally:
            conn.close()

    # ---------- 框架自带记账（token 真值） ----------
    FRAME_DB = "/root/astrbot-data/data/data_v4.db"

    def _frame_conn(self):
        if not os.path.exists(self.FRAME_DB):
            return None
        try:
            conn = sqlite3.connect(f"file:{self.FRAME_DB}?mode=ro", uri=True, timeout=5)
            conn.row_factory = sqlite3.Row
            return conn
        except Exception:
            return None

    def frame_daily(self, since_ts: float) -> list[sqlite3.Row]:
        conn = self._frame_conn()
        if conn is None:
            return []
        try:
            return list(conn.execute(
                """SELECT date(start_time, 'unixepoch', 'localtime') AS d,
                          COUNT(*) AS turns,
                          SUM(token_input_other) AS in_other,
                          SUM(token_input_cached) AS in_cached,
                          SUM(token_output) AS out_tok
                   FROM provider_stats WHERE start_time >= ? GROUP BY d ORDER BY d""",
                (since_ts,)))
        except Exception:
            return []
        finally:
            conn.close()

    def frame_by_session(self, since_ts: float) -> list[sqlite3.Row]:
        conn = self._frame_conn()
        if conn is None:
            return []
        try:
            return list(conn.execute(
                """SELECT umo, provider_model, COUNT(*) AS turns,
                          SUM(token_input_other) AS in_other,
                          SUM(token_input_cached) AS in_cached,
                          SUM(token_output) AS out_tok,
                          MAX(token_input_other + token_input_cached) AS max_ctx
                   FROM provider_stats WHERE start_time >= ?
                   GROUP BY umo, provider_model ORDER BY in_other + in_cached DESC""",
                (since_ts,)))
        except Exception:
            return []
        finally:
            conn.close()

    def frame_top_turns(self, since_ts: float, limit: int = 5) -> list[sqlite3.Row]:
        conn = self._frame_conn()
        if conn is None:
            return []
        try:
            return list(conn.execute(
                """SELECT start_time, umo, provider_model, status,
                          token_input_other AS in_other, token_input_cached AS in_cached,
                          token_output AS out_tok
                   FROM provider_stats WHERE start_time >= ?
                   ORDER BY token_input_other + token_input_cached DESC LIMIT ?""",
                (since_ts, limit)))
        except Exception:
            return []
        finally:
            conn.close()

    def frame_export(self, since_ts: float) -> list[sqlite3.Row]:
        conn = self._frame_conn()
        if conn is None:
            return []
        try:
            return list(conn.execute(
                """SELECT start_time, end_time, umo, provider_model, agent_type, status,
                          token_input_other, token_input_cached, token_output,
                          time_to_first_token
                   FROM provider_stats WHERE start_time >= ? ORDER BY id""",
                (since_ts,)))
        except Exception:
            return []
        finally:
            conn.close()

    def purge_before(self, ts: float) -> int:
        """keep_days>0 时才调用；返回删除行数。"""
        conn = self._conn()
        try:
            n = conn.execute("DELETE FROM req_log WHERE ts < ?", (ts,)).rowcount
            conn.execute("DELETE FROM turn_agg WHERE start_ts < ?", (ts,))
            conn.commit()
            return n
        finally:
            conn.close()
