#!/usr/bin/env python3
"""EXP-04 / Fix02 独立备份与恢复演练原型（仅 Python 标准库）。

做什么：
  1. 在本次演练自己生成的目录里造两个合成 SQLite 库（memory / aux），启动写入线程持续写入；
  2. 用 SQLite backup API 分别给每个库取快照，记录库版本、逻辑行数、文件摘要、创建时间与校验结果；
  3. 标明跨库快照是否同一时点（并发模式 = 否；停写模式 = 是，且需要完整停写证明）；
  4. 整组原子恢复：先做与 verify 共用的准入校验，再在独占创建的临时目录内恢复并复验，
     发布前重新检查整个临时目录的数据库集合与完整性，全部通过才整目录发布；
  5. 恢复与清理共用演练目录级 fcntl.flock 互斥锁（`.restore.lock` 只是持有者元数据）；
     活跃恢复期间 cleanup 明确拒绝，进程异常退出后可安全清理并重新恢复；
  6. 清理只删除“标记、演练身份、恢复令牌、目录结构全部确认属于本工具本次恢复”的遗留物，
     其它内容一律保留并报告，不做递归删除。

边界：只操作 `--root` 下由本工具新建的 `drill-*` 目录；不读取任何真实聊天、凭据、生产库；
只使用自建合成数据。子命令见 `--help`。
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import platform
import random
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

try:  # POSIX 跨进程文件锁；非 POSIX 平台缺此模块时给出明确拒绝而不是静默退化
    import fcntl
except ImportError:  # pragma: no cover - 非 POSIX 平台
    fcntl = None  # type: ignore[assignment]

TOOL_NAME = "restore_drill.py"
TOOL_VERSION = "1.2.0"
MANIFEST_FORMAT_VERSION = 1
SUPPORTED_MANIFEST_VERSIONS = (1,)
SCHEMA_TAG = "exp04-synthetic-v1"
USER_VERSION = 1
DRILL_PREFIX = "drill-"
DB_ORDER = ("memory", "aux")
EXPECTED_DATABASES = DB_ORDER
SNAPSHOT_REL = "backups"
SOURCE_REL = "source"
RESTORE_REL = "restore"
STAGING_PREFIX = ".restore-staging-"
STAGING_MARKER = ".staging.json"
LOCK_NAME = ".restore.lock"
FAULT_ENV = "EXP04_FAULT"
_DRILL_ID_RE = re.compile(r"^drill-\d{8}t\d{6}z-[0-9a-f]{8}$")

# 错误码 -> 进程退出码（0 表示成功）
EXIT_CODES = {
    "OVERWRITE_REFUSED": 2,
    "PATH_OUTSIDE_DRILL": 3,
    "TARGET_EXISTS": 4,
    "SNAPSHOT_INVALID": 5,
    "VERIFY_FAILED": 6,
    "BAD_INPUT": 7,
    "MANIFEST_MISSING": 8,
    "MANIFEST_CORRUPT": 8,
    "MANIFEST_FIELD_MISSING": 9,
    "MANIFEST_TYPE_ERROR": 10,
    "MANIFEST_VERSION_UNSUPPORTED": 11,
    "TOOL_MISMATCH": 12,
    "SYNTHETIC_FLAG_INVALID": 13,
    "DRILL_IDENTITY_INVALID": 14,
    "DATABASE_SET_INVALID": 15,
    "STRUCTURE_INVALID": 16,
    "SYMLINK_REJECTED": 17,
    "CROSS_DB_INCONSISTENT": 18,
    "TARGET_BUSY": 19,
    "RESTORE_WRITE_FAILED": 20,
    "MANIFEST_FIELD_INVALID": 21,
    "STAGING_INVALID": 22,
}


class DrillError(Exception):
    """带错误码的可预期拒绝/失败；CLI 会转成固定退出码。"""

    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


def _fault() -> str:
    """故障注入开关（仅测试用，见 README）。"""
    return os.environ.get(FAULT_ENV, "")


# --------------------------------------------------------------------------- #
# 时间 / 摘要 / 路径护栏
# --------------------------------------------------------------------------- #

def utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def parse_utc(ts: str) -> float:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC).timestamp()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_inside(drill_dir: Path, relative: str) -> Path:
    """把相对路径解析到演练目录内；绝对路径、`..`、`~`、符号链接一律拒绝。"""
    if not relative or not isinstance(relative, str) or os.path.isabs(relative) or relative.startswith("~"):
        raise DrillError("PATH_OUTSIDE_DRILL", f"只接受演练目录内的相对路径: {relative!r}")
    root = Path(os.path.realpath(drill_dir))
    cur = root
    for part in Path(relative).parts:
        if part in ("", "."):
            continue
        cur = cur / part
        if os.path.islink(cur):
            raise DrillError("SYMLINK_REJECTED", f"路径包含符号链接，拒绝: {relative!r}")
    candidate = Path(os.path.realpath(os.path.join(root, relative)))
    try:
        inside = os.path.commonpath([str(root), str(candidate)]) == str(root)
    except ValueError:
        inside = False
    if not inside or candidate == root:
        raise DrillError("PATH_OUTSIDE_DRILL", f"路径逃出演练目录，拒绝: {relative!r}")
    return candidate


def _mkdir_new(path: Path) -> Path:
    """新建目录；已存在则拒绝覆盖。"""
    try:
        path.mkdir(parents=False, exist_ok=False)
    except FileExistsError as exc:
        raise DrillError("TARGET_EXISTS", f"目录已存在，拒绝覆盖: {path}") from exc
    return path


def _dir_bytes(path: Path) -> int:
    """统计目录下普通文件总字节数（不跟随符号链接）。"""
    total = 0
    for base, dirs, files in os.walk(path, followlinks=False):
        dirs.sort()
        for name in files:
            full = os.path.join(base, name)
            if os.path.islink(full):
                continue
            try:
                total += os.path.getsize(full)
            except OSError:
                continue
    return total


class _DrillMutex:
    """演练目录级跨进程互斥锁（restore 与 cleanup 共用同一个稳定锁对象）。

    Linux 上对演练目录本身（稳定 inode，永不删除、永不改名）加 fcntl.flock 排他锁；
    目录内的 `.restore.lock` 只是持有者元数据文件，不参与互斥，因此删除/重建该文件
    不会产生两个独立锁。进程异常退出（含被强杀）时内核自动释放 flock，遗留的元数据
    文件与临时目录由 cleanup 在拿到同一把锁并核对令牌后清理。
    """

    def __init__(self, drill_dir: Path):
        self.drill_dir = Path(drill_dir)
        self._fd: int | None = None

    def acquire(self, action: str) -> None:
        if fcntl is None:  # pragma: no cover - 非 POSIX 平台
            raise DrillError(
                "BAD_INPUT",
                f"需要 POSIX fcntl.flock 才能保证恢复与清理互斥，当前平台无法{action}",
            )
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        try:
            fd = os.open(self.drill_dir, flags)
        except OSError as exc:
            raise DrillError("BAD_INPUT", f"无法打开演练目录以加锁，拒绝{action}: {exc}") from exc
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise DrillError(
                    "TARGET_BUSY",
                    f"演练目录正被另一恢复/清理进程占用（flock 互斥），拒绝{action}",
                ) from exc
            raise DrillError("BAD_INPUT", f"无法对演练目录加锁，拒绝{action}: {exc}") from exc
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            if fcntl is not None:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


# --------------------------------------------------------------------------- #
# 合成库（全部为自建数据）
# --------------------------------------------------------------------------- #

_LOGS_DDL = """
CREATE TABLE write_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    writer TEXT NOT NULL,
    table_name TEXT NOT NULL,
    note TEXT,
    written_at TEXT NOT NULL
);
"""

_SCHEMAS = {
    "memory": {
        "tables": ("l0_profile", "l1_working", "l2_events", "auto_facts"),
        "ddl": """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE l0_profile (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, content TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE l1_working (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE l2_events (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE auto_facts (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, content TEXT NOT NULL, source_event_id INTEGER NOT NULL, created_at TEXT NOT NULL);
""" + _LOGS_DDL,
        # 每个快照前预置的合成基线行数
        "baseline": {"l0_profile": 12, "l1_working": 18, "l2_events": 30, "auto_facts": 9},
    },
    "aux": {
        "tables": ("tasks", "relationship_state"),
        "ddl": """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, status TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE relationship_state (id INTEGER PRIMARY KEY AUTOINCREMENT, person TEXT NOT NULL, trust INTEGER NOT NULL, updated_at TEXT NOT NULL);
""" + _LOGS_DDL,
        "baseline": {"tasks": 10, "relationship_state": 6},
    },
}

_TOPICS = ("合成主题甲", "合成主题乙", "合成主题丙", "合成主题丁", "合成主题戊")


def create_source_db(path: Path, kind: str, seed: int) -> None:
    """新建一个合成源库（WAL 模式），目标已存在则拒绝。"""
    if os.path.lexists(path):
        raise DrillError("TARGET_EXISTS", f"源库路径已存在，拒绝覆盖: {path}")
    spec = _SCHEMAS[kind]
    rng = random.Random(seed)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(f"PRAGMA user_version = {USER_VERSION}")
        conn.executescript(spec["ddl"])
        now = utcnow()
        conn.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            [("schema_tag", SCHEMA_TAG), ("synthetic", "true"), ("created_by", TOOL_NAME)],
        )
        for table, count in spec["baseline"].items():
            for i in range(count):
                _insert_synthetic(conn, kind, table, i, now, rng)
        conn.commit()
    finally:
        conn.close()


def _insert_synthetic(conn: sqlite3.Connection, kind: str, table: str, i: int, now: str,
                      rng: random.Random) -> None:
    topic = _TOPICS[rng.randrange(len(_TOPICS))]
    if table == "l0_profile":
        conn.execute(
            "INSERT INTO l0_profile(user_id, content, updated_at) VALUES (?,?,?)",
            (f"synth-user-{i % 4}", f"合成画像条目 {i}：{topic}，编号 {rng.randrange(10**6)}", now),
        )
    elif table == "l1_working":
        conn.execute(
            "INSERT INTO l1_working(session, content, created_at) VALUES (?,?,?)",
            (f"synth-session-{i % 3}", f"合成工作记忆 {i}：{topic}", now),
        )
    elif table == "l2_events":
        conn.execute(
            "INSERT INTO l2_events(session, role, content, created_at) VALUES (?,?,?,?)",
            (f"synth-session-{i % 3}", "user" if i % 2 == 0 else "assistant", f"合成事件 {i}：{topic}", now),
        )
    elif table == "auto_facts":
        conn.execute(
            "INSERT INTO auto_facts(kind, content, source_event_id, created_at) VALUES (?,?,?,?)",
            ("synth", f"合成事实 {i}：{topic}", i + 1, now),
        )
    elif table == "tasks":
        conn.execute(
            "INSERT INTO tasks(title, status, updated_at) VALUES (?,?,?)",
            (f"合成任务 {i}：{topic}", "open" if i % 2 else "done", now),
        )
    elif table == "relationship_state":
        conn.execute(
            "INSERT INTO relationship_state(person, trust, updated_at) VALUES (?,?,?)",
            (f"合成人物-{i}", rng.randrange(1, 100), now),
        )
    else:  # pragma: no cover - 防御
        raise DrillError("BAD_INPUT", f"未知合成表: {table}")


class _Writer(threading.Thread):
    """持续写入一个合成库；每次事务同时写 write_log 与对应业务表。"""

    def __init__(self, name: str, db_path: Path, kind: str, stop_event: threading.Event,
                 interval_s: float, seed: int, fault: str = ""):
        super().__init__(name=f"writer-{kind}-{name}", daemon=True)
        self.writer_name = name
        self.db_path = db_path
        self.kind = kind
        self.tables = _SCHEMAS[kind]["tables"]
        self.stop_event = stop_event
        self.interval_s = interval_s
        self.rng = random.Random(seed)
        self.fault = fault
        self.committed = 0      # 已提交的最大 write_log.seq
        self.commits = 0
        self.error: str | None = None
        self._lock = threading.Lock()

    def _should_stop(self) -> bool:
        if self.fault == "join-hang" and self.kind == "aux" and self.writer_name == "w0":
            return False  # 故障注入：无视停写信号，用于制造 join 超时
        return self.stop_event.is_set()

    def run(self) -> None:  # pragma: no cover - 线程内竞态由 selftest 实测
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            i = 0
            while not self._should_stop():
                if self.fault == "writer-error" and i == 2 and self.kind == "memory" \
                        and self.writer_name == "w0":
                    raise RuntimeError("injected writer error")
                now = utcnow()
                table = self.tables[i % len(self.tables)]
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    cur = conn.execute(
                        "INSERT INTO write_log(writer, table_name, note, written_at) VALUES (?,?,?,?)",
                        (self.writer_name, table, f"并发写入 #{i}", now),
                    )
                    seq = int(cur.lastrowid)
                    _insert_synthetic(conn, self.kind, table, 10_000 + i, now, self.rng)
                    conn.execute("COMMIT")
                except sqlite3.OperationalError as exc:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    text = str(exc).lower()
                    if "locked" in text or "busy" in text:
                        time.sleep(0.002)
                        continue
                    raise
                with self._lock:
                    self.committed = seq
                    self.commits += 1
                i += 1
                if self.interval_s > 0:
                    time.sleep(self.interval_s)
        except Exception as exc:  # noqa: BLE001 - 记录到主线程序，由主线程判定失败
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            conn.close()


# --------------------------------------------------------------------------- #
# 检查 / 备份 / 恢复
# --------------------------------------------------------------------------- #

def _ro_connect(path: Path) -> sqlite3.Connection:
    """只读打开活库（源库在写入时用）。"""
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=10.0)


def _immutable_connect(path: Path) -> sqlite3.Connection:
    """只读打开静态数据库文件（快照/恢复件/已 checkpoint 的源库），不产生 -wal/-shm。"""
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro&immutable=1", uri=True)


def inspect_database(path: Path) -> dict:
    """读取一个 SQLite 文件的完整性、库版本、逐表逻辑行数与逻辑摘要。"""
    conn = _immutable_connect(path)
    try:
        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check").fetchall()]
        user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        digest = hashlib.sha256()
        row_counts: dict[str, int] = {}
        total = 0
        for table in tables:
            rows = conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            row_counts[table] = len(rows)
            total += len(rows)
            digest.update(b"table\x00" + table.encode("utf-8") + b"\x00")
            for row in rows:
                digest.update(
                    json.dumps(list(row), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    + b"\n"
                )
        meta: dict[str, str] = {}
        if "meta" in tables:
            meta = {str(k): str(v) for k, v in conn.execute("SELECT key, value FROM meta").fetchall()}
        return {
            "integrity_check": integrity,
            "integrity_ok": integrity == ["ok"],
            "user_version": user_version,
            "schema_tag": meta.get("schema_tag"),
            "tables": tables,
            "logical_row_counts": row_counts,
            "logical_total_rows": total,
            "logical_digest": "sha256:" + digest.hexdigest(),
        }
    finally:
        conn.close()


def max_write_seq(path: Path) -> int | None:
    """从实际数据库文件读取 write_log 的最大 seq（读不到返回 None）。"""
    conn = _immutable_connect(path)
    try:
        ok = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='write_log'").fetchone()
        if not ok:
            return None
        row = conn.execute("SELECT MAX(seq) FROM write_log").fetchone()
        return int(row[0]) if row and row[0] is not None else 0
    except sqlite3.DatabaseError:
        return None
    finally:
        conn.close()


def backup_database(src_path: Path, dst_path: Path) -> dict:
    """用 SQLite backup API 取单库快照。dst 已存在则拒绝覆盖。"""
    if os.path.lexists(dst_path):
        raise DrillError("TARGET_EXISTS", f"备份目标已存在，拒绝覆盖: {dst_path}")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    started_at = utcnow()
    t0 = time.perf_counter()
    src = _ro_connect(src_path)
    dst = sqlite3.connect(str(dst_path))
    try:
        src.backup(dst)  # sqlite3.Connection.backup -> sqlite3_backup_* C API
    finally:
        dst.close()
        src.close()
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    finished_at = utcnow()
    return {
        "backup_api": "sqlite3.Connection.backup (SQLite Online Backup API)",
        "started_at_utc": started_at,
        "finished_at_utc": finished_at,
        "duration_ms": duration_ms,
    }


def verify_snapshot_file(path: Path, expected: dict | None = None) -> dict:
    """校验一个快照（或恢复件）文件；expected 为快照期望记录。

    返回 {"passed": bool, "checks": {...}, "observed": {...}, "error": str|None}；
    损坏文件不会抛异常，而是 passed=False。
    """
    checks: dict[str, bool] = {}
    try:
        file_sha = sha256_file(path)
        size = path.stat().st_size
        info = inspect_database(path)
    except (sqlite3.DatabaseError, OSError) as exc:
        return {
            "passed": False,
            "checks": {"readable_sqlite_file": False},
            "observed": {"file_sha256_unavailable": True},
            "error": f"{type(exc).__name__}: {exc}",
        }
    checks["readable_sqlite_file"] = True
    checks["integrity_check_ok"] = bool(info["integrity_ok"])
    observed = {
        "file_sha256": file_sha,
        "file_size_bytes": size,
        "user_version": info["user_version"],
        "schema_tag": info["schema_tag"],
        "logical_row_counts": info["logical_row_counts"],
        "logical_total_rows": info["logical_total_rows"],
        "logical_digest": info["logical_digest"],
    }
    if expected is not None:
        checks["file_sha256_match"] = file_sha == expected.get("file_sha256")
        checks["logical_digest_match"] = info["logical_digest"] == expected.get("logical_digest")
        checks["logical_row_counts_match"] = info["logical_row_counts"] == expected.get("logical_row_counts")
        checks["logical_total_rows_match"] = info["logical_total_rows"] == expected.get("logical_total_rows")
        checks["user_version_match"] = info["user_version"] == expected.get("user_version")
        checks["schema_tag_match"] = info["schema_tag"] == expected.get("schema_tag")
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "observed": observed,
        "error": None,
    }


def _is_write_failure(exc: BaseException) -> bool:
    """区分“写入/空间不足类失败”和“快照损坏类失败”。"""
    if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO, errno.EROFS):
        return True
    text = str(exc).lower()
    return "disk is full" in text or "disk i/o error" in text or "readonly" in text


def _copy_via_backup_api(src_path: Path, dst_path: Path) -> None:
    """恢复的底层拷贝：SQLite backup API，从不可变只读快照复制到全新目标文件。"""
    src = _immutable_connect(src_path)
    dst = sqlite3.connect(str(dst_path))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def restore_snapshot(snapshot_path: Path, target_path: Path) -> dict:
    """把快照恢复到一个新文件（用 SQLite backup API），目标已存在则拒绝覆盖。"""
    if os.path.lexists(target_path):
        raise DrillError("TARGET_EXISTS", f"恢复目标已存在，拒绝覆盖: {target_path}")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    started_at = utcnow()
    t0 = time.perf_counter()
    try:
        _copy_via_backup_api(snapshot_path, target_path)
    except DrillError:
        raise
    except (sqlite3.DatabaseError, OSError) as exc:
        # 只清理本次自己刚创建、已确认损坏的恢复目标文件
        if os.path.lexists(target_path):
            try:
                target_path.unlink()
            except OSError:
                pass
        if _is_write_failure(exc):
            raise DrillError(
                "RESTORE_WRITE_FAILED",
                f"恢复写入失败（空间不足或写入异常）: {target_path}: {exc}",
            ) from exc
        raise DrillError(
            "SNAPSHOT_INVALID",
            f"从快照恢复失败（快照损坏或不可读）: {snapshot_path}: {exc}",
        ) from exc
    return {
        "restored_at_utc": utcnow(),
        "started_at_utc": started_at,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


# --------------------------------------------------------------------------- #
# 清单（manifest）严格校验
# --------------------------------------------------------------------------- #

def _is_str(v: object) -> bool:
    return isinstance(v, str)


def _is_bool(v: object) -> bool:
    return isinstance(v, bool)


def _is_int(v: object) -> bool:
    return type(v) is int


def _is_num(v: object) -> bool:
    return type(v) in (int, float)


def _is_dict(v: object) -> bool:
    return isinstance(v, dict)


def _is_list(v: object) -> bool:
    return isinstance(v, list)


def _is_str_list(v: object) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _is_hex64(v: object) -> bool:
    return isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)


def _is_digest(v: object) -> bool:
    return isinstance(v, str) and v.startswith("sha256:") and len(v) == 71


def _is_counts(v: object) -> bool:
    return isinstance(v, dict) and all(
        isinstance(k, str) and type(n) is int and n >= 0 for k, n in v.items()
    )


def _is_mode(v: object) -> bool:
    return v in ("concurrent", "quiesced")


def _is_result(v: object) -> bool:
    return v in ("pass", "fail")


def _require(obj: dict, key: str, pred, desc: str, ctx: str):
    if key not in obj:
        raise DrillError("MANIFEST_FIELD_MISSING", f"清单缺字段: {ctx}.{key}")
    value = obj[key]
    if not pred(value):
        raise DrillError("MANIFEST_TYPE_ERROR", f"清单字段类型/取值错误: {ctx}.{key} 应为 {desc}")
    return value


def _expect_exact(value: object, wanted: str, code: str, ctx: str) -> None:
    if value != wanted:
        raise DrillError(code, f"清单字段不符合约定: {ctx} 应为 {wanted!r}，实际 {value!r}")


def _check_manifest_rel(ctx: str, value: str, expected: str) -> None:
    """清单里的文件路径只允许演练目录内约定的相对路径；越界/绝对路径明确报 PATH_OUTSIDE_DRILL。"""
    if os.path.isabs(value) or value.startswith("~") or ".." in Path(value).parts:
        raise DrillError(
            "PATH_OUTSIDE_DRILL",
            f"清单路径越界或为绝对路径，拒绝连接演练范围之外的文件: {ctx}={value!r}",
        )
    if value != expected:
        raise DrillError("STRUCTURE_INVALID", f"清单路径不在约定位置: {ctx} 应为 {expected!r}，实际 {value!r}")


def _validate_snapshot(db: str, snap: object, ctx: str) -> None:
    if not isinstance(snap, dict):
        raise DrillError("MANIFEST_TYPE_ERROR", f"清单字段类型错误: {ctx} 应为 object")
    _check_manifest_rel(f"{ctx}.file", _require(snap, "file", _is_str, "str", ctx),
                        f"{SNAPSHOT_REL}/{db}.db")
    for key in ("started_at_utc", "finished_at_utc", "created_at_utc", "integrity_check"):
        _require(snap, key, _is_str, "str", ctx)
    _require(snap, "duration_ms", _is_num, "number", ctx)
    size = _require(snap, "file_size_bytes", _is_int, "int", ctx)
    if size < 0:
        raise DrillError("MANIFEST_TYPE_ERROR", f"{ctx}.file_size_bytes 不能为负")
    _require(snap, "file_sha256", _is_hex64, "64 位小写十六进制 sha256", ctx)
    _require(snap, "user_version", _is_int, "int（数据库 user_version，不是清单版本）", ctx)
    _require(snap, "schema_tag", _is_str, "str", ctx)
    _require(snap, "logical_row_counts", _is_counts, "dict[str,int]", ctx)
    _require(snap, "logical_total_rows", _is_int, "int", ctx)
    _require(snap, "logical_digest", _is_digest, "sha256:<64hex>", ctx)
    _require(snap, "max_write_seq", _is_int, "int", ctx)
    ver = _require(snap, "verification", _is_dict, "object", ctx)
    _require(ver, "passed", _is_bool, "bool", f"{ctx}.verification")


def _validate_database_entry(db: str, entry: object, ctx: str) -> None:
    if not isinstance(entry, dict):
        raise DrillError("MANIFEST_TYPE_ERROR", f"清单字段类型错误: {ctx} 应为 object")
    if _require(entry, "synthetic", _is_bool, "bool", ctx) is not True:
        raise DrillError("SYNTHETIC_FLAG_INVALID", f"{ctx}.synthetic 必须为 true（只允许合成数据）")
    _check_manifest_rel(f"{ctx}.source_file", _require(entry, "source_file", _is_str, "str", ctx),
                        f"{SOURCE_REL}/{db}.db")
    _require(entry, "user_version", _is_int, "int（库版本）", ctx)
    _require(entry, "schema_tag", _is_str, "str", ctx)
    _require(entry, "tables", _is_str_list, "list[str]", ctx)
    _validate_snapshot(db, _require(entry, "snapshot", _is_dict, "object", ctx), f"{ctx}.snapshot")
    act = _require(entry, "write_activity", _is_dict, "object", ctx)
    for key in ("writer_committed_at_start", "writer_committed_at_finish", "writer_commits_during_backup"):
        _require(act, key, _is_int, "int", f"{ctx}.write_activity")
    for key in ("started_at_utc", "finished_at_utc"):
        _require(act, key, _is_str, "str", f"{ctx}.write_activity")
    restore = _require(entry, "restore", _is_dict, "object", ctx)
    _check_manifest_rel(f"{ctx}.restore.file",
                        _require(restore, "file", _is_str, "str", f"{ctx}.restore"),
                        f"{RESTORE_REL}/{db}.db")
    rver = _require(restore, "verification", _is_dict, "object", f"{ctx}.restore")
    _require(rver, "passed", _is_bool, "bool", f"{ctx}.restore.verification")


def _validate_cross_db(cross: object) -> None:
    ctx = "manifest.cross_db"
    if not isinstance(cross, dict):
        raise DrillError("MANIFEST_TYPE_ERROR", f"清单字段类型错误: {ctx} 应为 object")
    _require(cross, "same_point_in_time", _is_bool, "bool", ctx)
    _require(cross, "basis", _is_str, "str", ctx)
    _require(cross, "skew_ms", _is_num, "number", ctx)
    per = _require(cross, "per_database", _is_dict, "object", ctx)
    if set(per) != set(EXPECTED_DATABASES):
        raise DrillError("DATABASE_SET_INVALID", f"{ctx}.per_database 数据库集合不符: {sorted(per)}")
    for db in DB_ORDER:
        dctx = f"{ctx}.per_database.{db}"
        item = per[db]
        if not isinstance(item, dict):
            raise DrillError("MANIFEST_TYPE_ERROR", f"清单字段类型错误: {dctx} 应为 object")
        for key in ("snapshot_max_write_seq", "writer_committed_at_start",
                    "writer_committed_at_finish", "writer_commits_during_backup"):
            _require(item, key, _is_int, "int", dctx)
        for key in ("snapshot_started_at_utc", "snapshot_finished_at_utc"):
            if key in item:
                _require(item, key, _is_str, "str", dctx)
    stop = _require(cross, "stop_proof", _is_dict, "object", ctx)
    _require(stop, "all_writers_joined", _is_bool, "bool", f"{ctx}.stop_proof")
    _require(stop, "join_timeouts", _is_str_list, "list[str]", f"{ctx}.stop_proof")
    _require(stop, "writer_errors", _is_str_list, "list[str]", f"{ctx}.stop_proof")
    _require(cross, "evidence", _is_dict, "object", ctx)


def validate_manifest_shape(manifest: object, drill_dir: Path) -> dict:
    """校验清单的结构、版本、身份与类型；失败抛明确错误码。"""
    if not isinstance(manifest, dict):
        raise DrillError("MANIFEST_TYPE_ERROR", "清单根节点应为 object")
    ctx = "manifest"
    if "manifest_version" not in manifest:
        raise DrillError(
            "MANIFEST_VERSION_UNSUPPORTED",
            f"清单缺少 manifest_version（清单格式版本），当前仅支持 {list(SUPPORTED_MANIFEST_VERSIONS)}",
        )
    fmt = manifest["manifest_version"]
    if type(fmt) is not int:
        raise DrillError("MANIFEST_VERSION_UNSUPPORTED", f"manifest_version 应为整数: {fmt!r}")
    if fmt not in SUPPORTED_MANIFEST_VERSIONS:
        raise DrillError(
            "MANIFEST_VERSION_UNSUPPORTED",
            f"不支持的清单格式版本 manifest_version={fmt}，当前仅支持 {list(SUPPORTED_MANIFEST_VERSIONS)}"
            "（注意：这与库版本 user_version 不是同一概念）",
        )
    tool = _require(manifest, "tool", _is_dict, "object", ctx)
    name = _require(tool, "name", _is_str, "str", f"{ctx}.tool")
    if name != TOOL_NAME:
        raise DrillError("TOOL_MISMATCH", f"清单工具名不符: 期望 {TOOL_NAME!r}，实际 {name!r}")
    _require(tool, "version", _is_str, "str", f"{ctx}.tool")
    if _require(manifest, "synthetic_data_only", _is_bool, "bool", ctx) is not True:
        raise DrillError("SYNTHETIC_FLAG_INVALID", "synthetic_data_only 必须为 true（只允许合成数据演练）")
    drill_id = _require(manifest, "drill_id", _is_str, "str", ctx)
    if not _DRILL_ID_RE.match(drill_id):
        raise DrillError("DRILL_IDENTITY_INVALID", f"演练身份非法: drill_id={drill_id!r}")
    if _DRILL_ID_RE.match(drill_dir.name) and drill_id != drill_dir.name:
        raise DrillError(
            "DRILL_IDENTITY_INVALID",
            f"演练身份不符: 清单 drill_id={drill_id!r}，目录名={drill_dir.name!r}",
        )
    _require(manifest, "mode", _is_mode, "concurrent|quiesced", ctx)
    _require(manifest, "result", _is_result, "pass|fail", ctx)
    _require(manifest, "failure_reasons", _is_str_list, "list[str]", ctx)
    for key in ("created_at_utc", "finished_at_utc"):
        _require(manifest, key, _is_str, "str", ctx)
    dbs = _require(manifest, "databases", _is_dict, "object", ctx)
    if set(dbs) != set(EXPECTED_DATABASES):
        raise DrillError(
            "DATABASE_SET_INVALID",
            f"清单数据库集合不符: 期望 {list(EXPECTED_DATABASES)}，实际 {sorted(dbs)}",
        )
    for db in DB_ORDER:
        _validate_database_entry(db, dbs[db], f"{ctx}.databases.{db}")
    _validate_cross_db(_require(manifest, "cross_db", _is_dict, "object", ctx))
    act = _require(manifest, "write_activity", _is_dict, "object", ctx)
    _require(act, "all_writers_joined", _is_bool, "bool", f"{ctx}.write_activity")
    _require(act, "join_timeouts", _is_str_list, "list[str]", f"{ctx}.write_activity")
    _require(act, "writer_errors", _is_str_list, "list[str]", f"{ctx}.write_activity")
    _require(manifest, "write_summary", _is_dict, "object", ctx)
    _require(manifest, "timings", _is_dict, "object", ctx)
    _require(manifest, "space", _is_dict, "object", ctx)
    return manifest


def _validate_structure(drill_dir: Path, *, require_restore_dir: bool = True) -> None:
    """校验演练目录结构：必需子目录存在且都不是符号链接。

    require_restore_dir=False 用于恢复准入：历史 `restore/` 目录不是恢复的前提，
    只要求 `source/` 与 `backups/` 完好（若 `restore/` 存在则仍拒绝符号链接）。
    """
    manifest_path = drill_dir / "manifest.json"
    if os.path.islink(manifest_path):
        raise DrillError("SYMLINK_REJECTED", f"manifest.json 是符号链接，拒绝: {manifest_path}")
    if not manifest_path.is_file():
        raise DrillError("MANIFEST_MISSING", f"找不到 manifest.json: {manifest_path}")
    required = (SOURCE_REL, SNAPSHOT_REL, RESTORE_REL) if require_restore_dir else (SOURCE_REL, SNAPSHOT_REL)
    for sub in (SOURCE_REL, SNAPSHOT_REL, RESTORE_REL):
        path = drill_dir / sub
        if os.path.islink(path):
            raise DrillError("SYMLINK_REJECTED", f"演练子目录是符号链接，拒绝: {path}")
        if sub in required and not path.is_dir():
            raise DrillError("STRUCTURE_INVALID", f"演练目录结构不完整，缺少子目录: {sub}/")
    for db in DB_ORDER:
        for sub in (SNAPSHOT_REL, RESTORE_REL):
            path = drill_dir / sub / f"{db}.db"
            if os.path.islink(path):
                raise DrillError("SYMLINK_REJECTED", f"演练文件是符号链接，拒绝: {sub}/{db}.db")


def load_manifest(drill_dir: Path, *, require_restore_dir: bool = True) -> dict:
    """读取并严格校验演练清单；所有失败都带明确错误码。"""
    drill_dir = Path(drill_dir)
    if not drill_dir.is_dir():
        raise DrillError("BAD_INPUT", f"演练目录不存在: {drill_dir}")
    manifest_path = drill_dir / "manifest.json"
    if os.path.islink(manifest_path):
        raise DrillError("SYMLINK_REJECTED", f"manifest.json 是符号链接，拒绝: {manifest_path}")
    if not manifest_path.is_file():
        raise DrillError("MANIFEST_MISSING", f"找不到 manifest.json: {manifest_path}")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DrillError("MANIFEST_CORRUPT", f"清单 JSON 无法解析: {manifest_path}: {exc}") from exc
    manifest = validate_manifest_shape(raw, drill_dir)
    _validate_structure(drill_dir, require_restore_dir=require_restore_dir)
    return manifest


# --------------------------------------------------------------------------- #
# 跨库一致性
# --------------------------------------------------------------------------- #

def _assess_cross_db(mode: str, databases: dict, windows: dict, paused_seq, paused_commits,
                     committed, total_commits, write_activity: dict) -> dict:
    """根据快照窗口与写入进度，标明跨库快照是否对应同一时点。"""
    per_db = {
        db: {
            "snapshot_started_at_utc": windows[db]["started_at_utc"],
            "snapshot_finished_at_utc": windows[db]["finished_at_utc"],
            "snapshot_max_write_seq": databases[db]["snapshot"]["max_write_seq"],
            "writer_committed_at_start": windows[db]["writer_committed_at_start"],
            "writer_committed_at_finish": windows[db]["writer_committed_at_finish"],
            "writer_commits_during_backup": windows[db]["writer_commits_during_backup"],
        }
        for db in DB_ORDER
    }
    skew_ms = round(abs(
        parse_utc(windows[DB_ORDER[0]]["started_at_utc"])
        - parse_utc(windows[DB_ORDER[-1]]["started_at_utc"])
    ) * 1000.0, 3)
    stop_proof = {
        "all_writers_joined": write_activity["all_writers_joined"],
        "join_timeouts": list(write_activity["join_timeouts"]),
        "writer_errors": list(write_activity["writer_errors"]),
        "writers_per_db": write_activity["writers"],
        "join_timeout_s": write_activity["join_timeout_s"],
    }
    stop_ok = (
        stop_proof["all_writers_joined"] is True
        and not stop_proof["join_timeouts"]
        and not stop_proof["writer_errors"]
    )

    if mode == "quiesced":
        paused_ok = paused_seq is not None and all(
            per_db[db]["snapshot_max_write_seq"] == paused_seq[db] for db in DB_ORDER
        )
        no_writes_during = all(per_db[db]["writer_commits_during_backup"] == 0 for db in DB_ORDER)
        same = bool(paused_ok and no_writes_during and stop_ok)
        if same:
            basis = (
                "写入线程在取任何快照之前已停止并 join（无 join 超时、无写入线程异常）；"
                "两个快照之间没有写入提交，快照内 max(write_log.seq) 等于停写时各库已提交的最大 seq，"
                "因此两库对应同一静止时点。两库序号各自校验，不要求机械相等。"
            )
        else:
            bits = []
            if not stop_ok:
                bits.append("停写证明不完整（join 超时或写入线程异常）")
            if not paused_ok:
                bits.append("快照内写入序号与停写时已提交序号不一致")
            if not no_writes_during:
                bits.append("取快照期间仍有写入提交")
            basis = "quiesced 模式下未能证明两库同一时点，故不得声明同一时点：" + "；".join(bits)
        evidence = {
            "paused_seq": paused_seq,
            "paused_commits": paused_commits,
            "snapshot_max_seq_equals_paused": bool(paused_ok),
            "no_writes_committed_during_snapshots": bool(no_writes_during),
            "stop_proof_ok": bool(stop_ok),
        }
    else:
        first, second = DB_ORDER[0], DB_ORDER[-1]
        other_at_first_finish = windows[first][f"{second}_writer_committed_at_this_finish"]
        second_snap_seq = per_db[second]["snapshot_max_write_seq"] or 0
        later_writes_included = second_snap_seq > other_at_first_finish
        first_snap_seq = per_db[first]["snapshot_max_write_seq"] or 0
        same = False
        basis = (
            "两个库分别用 SQLite backup API 顺序取快照；backup API 只保证单库内部一致，"
            "不提供跨库原子事务。取快照期间两库写入线程仍在提交，因此跨库不能视为同一时点："
            "即使偶然后取快照没有多捕获到写入（evidence 里的 later_* 为 false），也只是时序巧合，"
            "不能证明同一瞬间。需要跨库同一时点时请用 quiesced 模式或另加停写协调。"
        )
        evidence = {
            "later_snapshot_contains_writes_after_earlier_finished": later_writes_included,
            f"{first}_snapshot_max_seq": first_snap_seq,
            f"{second}_writer_committed_when_{first}_finished": other_at_first_finish,
            f"{second}_snapshot_max_seq": second_snap_seq,
            "writes_committed_during_snapshots": {
                db: per_db[db]["writer_commits_during_backup"] for db in DB_ORDER
            },
        }
    return {
        "same_point_in_time": same,
        "basis": basis,
        "skew_ms": skew_ms,
        "note": (
            "跨库一致性口径：same_point_in_time=false 表示两库快照各取各自时点，"
            "恢复后不应假定二者可拼成同一瞬间；true 必须同时具备完整停写证明。"
        ),
        "stop_proof": stop_proof,
        "per_database": per_db,
        "evidence": evidence,
    }


def check_cross_db_claims(manifest: dict, actual_seqs: dict[str, int]) -> list[str]:
    """用实际快照重算的写入序号核对清单的跨库声明；返回问题列表（空 = 通过）。

    actual_seqs 只包含能从实际快照读到的库；读不到的库由快照校验单独报错，这里跳过。
    """
    findings: list[str] = []
    cross = manifest["cross_db"]
    mode = manifest["mode"]
    stop = cross.get("stop_proof", {})
    evidence = cross.get("evidence", {})
    per = cross.get("per_database", {})
    first, second = DB_ORDER[0], DB_ORDER[-1]
    same = cross.get("same_point_in_time")

    # 停写证明必须与写入线程的真实记录（write_activity）一致，且本身完整
    wa = manifest.get("write_activity", {})
    if stop.get("all_writers_joined") is not wa.get("all_writers_joined"):
        findings.append("cross_db.stop_proof.all_writers_joined 与 write_activity 不一致")
    if sorted(stop.get("join_timeouts") or []) != sorted(wa.get("join_timeouts") or []):
        findings.append("cross_db.stop_proof.join_timeouts 与 write_activity 不一致")
    if sorted(stop.get("writer_errors") or []) != sorted(wa.get("writer_errors") or []):
        findings.append("cross_db.stop_proof.writer_errors 与 write_activity 不一致")
    if wa.get("writer_errors"):
        findings.append(f"写入线程失败（write_activity.writer_errors={wa.get('writer_errors')}）")
    if wa.get("join_timeouts") or wa.get("all_writers_joined") is not True:
        findings.append("停写证明不完整（写入线程未全部 join 或 join 超时）")

    for db in DB_ORDER:
        if db not in actual_seqs:
            continue
        seq = actual_seqs[db]
        dbs = manifest["databases"][db]
        snap = dbs["snapshot"]
        act = dbs["write_activity"]
        item = per.get(db, {})
        if snap.get("max_write_seq") != seq:
            findings.append(
                f"{db}: 清单 snapshot.max_write_seq={snap.get('max_write_seq')} "
                f"与从实际快照重算的 {seq} 不一致"
            )
        if item.get("snapshot_max_write_seq") != seq:
            findings.append(
                f"{db}: cross_db.per_database.snapshot_max_write_seq="
                f"{item.get('snapshot_max_write_seq')} 与从实际快照重算的 {seq} 不一致"
            )
        for key in ("writer_committed_at_start", "writer_committed_at_finish",
                    "writer_commits_during_backup"):
            if item.get(key) != act.get(key):
                findings.append(f"{db}: cross_db.per_database.{key} 与 write_activity 不一致")
        lo, hi = act.get("writer_committed_at_start"), act.get("writer_committed_at_finish")
        if isinstance(lo, int) and isinstance(hi, int) and not (lo <= seq <= hi):
            findings.append(f"{db}: 实际快照序号 {seq} 不在写入记录区间 [{lo}, {hi}] 内")

    if mode == "concurrent":
        if same is not False:
            findings.append("concurrent 模式不得声明 same_point_in_time=true")
        act_first = manifest["databases"][first]["write_activity"]
        other_at_finish = act_first.get(f"{second}_writer_committed_at_this_finish")
        if second in actual_seqs:
            seq2 = actual_seqs[second]
            if evidence.get(f"{second}_snapshot_max_seq") != seq2:
                findings.append("cross_db.evidence 的第二库快照序号与从实际快照重算的不一致")
            if evidence.get(f"{second}_writer_committed_when_{first}_finished") != other_at_finish:
                findings.append("cross_db.evidence 的另一库写入进度与 write_activity 不一致")
            if isinstance(other_at_finish, int):
                expected_later = seq2 > other_at_finish
                if evidence.get("later_snapshot_contains_writes_after_earlier_finished") is not expected_later:
                    findings.append(
                        "cross_db.evidence.later_snapshot_contains_writes_after_earlier_finished "
                        "与重算结果不一致"
                    )
        writes_during = evidence.get("writes_committed_during_snapshots")
        for db in DB_ORDER:
            if isinstance(writes_during, dict) and writes_during.get(db) != \
                    manifest["databases"][db]["write_activity"].get("writer_commits_during_backup"):
                findings.append(f"{db}: cross_db.evidence 快照期间提交次数与 write_activity 不一致")
    elif mode == "quiesced":
        if same is not True:
            findings.append("quiesced 模式但清单未声明 same_point_in_time=true")
        if not (stop.get("all_writers_joined") is True
                and not stop.get("join_timeouts")
                and not stop.get("writer_errors")):
            findings.append("停写证明不完整（写入线程未全部 join、join 超时或写入线程异常）")
        paused = evidence.get("paused_seq")
        if not isinstance(paused, dict):
            findings.append("cross_db.evidence.paused_seq 缺失或类型错误")
            paused = {}
        for db in DB_ORDER:
            act = manifest["databases"][db]["write_activity"]
            if act.get("writer_commits_during_backup") != 0:
                findings.append(f"{db}: 停写模式下取快照期间仍有写入提交")
            if manifest["databases"][db]["snapshot"].get("source_at_quiesce_matches") is not True:
                findings.append(f"{db}: 快照与静止源库的逻辑摘要不一致")
            if db in actual_seqs and paused.get(db) != actual_seqs[db]:
                findings.append(
                    f"{db}: 停写证明 paused_seq={paused.get(db)} "
                    f"与从实际快照重算的 {actual_seqs[db]} 不一致"
                )
        if evidence.get("snapshot_max_seq_equals_paused") is not True:
            findings.append("cross_db.evidence.snapshot_max_seq_equals_paused 不为 true")
        if evidence.get("no_writes_committed_during_snapshots") is not True:
            findings.append("cross_db.evidence.no_writes_committed_during_snapshots 不为 true")
    else:
        findings.append(f"未知 mode: {mode!r}")

    if manifest.get("result") == "pass" and manifest.get("failure_reasons"):
        findings.append("result=pass 但 failure_reasons 非空")
    if manifest.get("result") != "pass":
        findings.append(
            f"清单 result={manifest.get('result')!r} 不是 pass"
            f"（failure_reasons={manifest.get('failure_reasons')}），拒绝作为恢复来源"
        )
    if manifest.get("result") == "fail":
        if not manifest.get("failure_reasons"):
            findings.append("result=fail 但 failure_reasons 为空")
        if same is not False:
            findings.append("result=fail 但清单仍声明跨库同一时点")
    return findings


# --------------------------------------------------------------------------- #
# 演练目录生命周期
# --------------------------------------------------------------------------- #

def new_drill_dir(root: Path, drill_id: str | None = None) -> tuple[Path, str]:
    """在 root 下独占新建一个 drill-* 目录；同名已存在则拒绝覆盖。"""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if drill_id is None:
        drill_id = f"{DRILL_PREFIX}{utc_stamp().lower()}-{uuid.uuid4().hex[:8]}"
    if not drill_id.startswith(DRILL_PREFIX) or "/" in drill_id or "\\" in drill_id or ".." in drill_id:
        raise DrillError("BAD_INPUT", f"演练目录名必须以 {DRILL_PREFIX!r} 开头且不含路径分隔符: {drill_id!r}")
    drill_dir = root / drill_id
    try:
        os.makedirs(drill_dir, exist_ok=False)
    except FileExistsError as exc:
        raise DrillError("OVERWRITE_REFUSED", f"演练目录已存在，拒绝覆盖: {drill_dir}") from exc
    for sub in (SOURCE_REL, SNAPSHOT_REL):
        _mkdir_new(drill_dir / sub)
    return drill_dir, drill_id


def _checkpoint(path: Path) -> None:
    conn = sqlite3.connect(str(path), timeout=10.0)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.OperationalError:
        pass  # 写线程卡住时 checkpoint 可能忙；静态读取仍可用
    finally:
        conn.close()


def run_drill(root: Path, mode: str = "concurrent", writers: int = 1,
              write_interval_ms: float = 2.0, prewarm_ms: float = 80.0,
              drill_id: str | None = None, join_timeout_s: float = 10.0) -> dict:
    """完整演练：造库 -> 并发/停写取快照 -> 整组原子恢复 -> 校验 -> 写 manifest.json。"""
    if mode not in ("concurrent", "quiesced"):
        raise DrillError("BAD_INPUT", f"mode 只能是 concurrent 或 quiesced: {mode!r}")
    if writers < 1:
        raise DrillError("BAD_INPUT", "writers 必须 >= 1")
    if join_timeout_s < 0:
        raise DrillError("BAD_INPUT", "join_timeout_s 不能为负")
    fault = _fault()
    drill_dir, drill_id = new_drill_dir(Path(root), drill_id)
    created_at = utcnow()

    # 1) 合成源库
    sources: dict[str, Path] = {}
    for idx, db in enumerate(DB_ORDER):
        path = drill_dir / SOURCE_REL / f"{db}.db"
        create_source_db(path, db, seed=20261231 + idx)
        sources[db] = path

    # 2) 写入线程（每个库 writers 个）
    stop_event = threading.Event()
    threads: list[_Writer] = []
    for idx, db in enumerate(DB_ORDER):
        for w in range(writers):
            t = _Writer(f"w{w}", sources[db], db, stop_event, max(write_interval_ms, 0.0) / 1000.0,
                        seed=1000 * (idx + 1) + w, fault=fault)
            t.start()
            threads.append(t)
    if prewarm_ms > 0:
        time.sleep(prewarm_ms / 1000.0)

    def committed(db: str) -> int:
        return max(t.committed for t in threads if t.kind == db)

    def total_commits(db: str) -> int:
        return sum(t.commits for t in threads if t.kind == db)

    join_timeouts: list[str] = []
    paused_seq = paused_commits = None
    if mode == "quiesced":
        stop_event.set()
        for t in threads:
            t.join(timeout=join_timeout_s)
        join_timeouts = [t.name for t in threads if t.is_alive()]
        if not join_timeouts:
            for db in DB_ORDER:
                _checkpoint(sources[db])
        paused_seq = {db: committed(db) for db in DB_ORDER}
        paused_commits = {db: total_commits(db) for db in DB_ORDER}

    # 3) 逐库取快照（顺序执行；backup API 只保证单库内部一致）
    databases: dict[str, dict] = {}
    windows: dict[str, dict] = {}
    for db in DB_ORDER:
        seq_before = committed(db)
        commits_before = total_commits(db)
        snap_path = drill_dir / SNAPSHOT_REL / f"{db}.db"
        timing = backup_database(sources[db], snap_path)
        windows[db] = {
            "started_at_utc": timing["started_at_utc"],
            "finished_at_utc": timing["finished_at_utc"],
            "writer_committed_at_start": seq_before,
            "writer_committed_at_finish": committed(db),
            "writer_commits_during_backup": total_commits(db) - commits_before,
        }
        for other in DB_ORDER:
            if other != db:
                windows[db][f"{other}_writer_committed_at_this_finish"] = committed(other)

        file_sha = sha256_file(snap_path)
        info = inspect_database(snap_path)
        expected = {
            "file_sha256": file_sha,
            "logical_digest": info["logical_digest"],
            "logical_row_counts": info["logical_row_counts"],
            "logical_total_rows": info["logical_total_rows"],
            "user_version": info["user_version"],
            "schema_tag": info["schema_tag"],
        }
        snap_check = verify_snapshot_file(snap_path, expected)
        snap_max_seq = max_write_seq(snap_path)
        databases[db] = {
            "synthetic": True,
            "source_file": f"{SOURCE_REL}/{db}.db",
            "user_version": info["user_version"],
            "schema_tag": info["schema_tag"],
            "tables": info["tables"],
            "snapshot": {
                "file": f"{SNAPSHOT_REL}/{db}.db",
                **timing,
                "created_at_utc": timing["finished_at_utc"],
                "file_size_bytes": snap_path.stat().st_size,
                "file_sha256": file_sha,
                "user_version": info["user_version"],
                "schema_tag": info["schema_tag"],
                "logical_row_counts": info["logical_row_counts"],
                "logical_total_rows": info["logical_total_rows"],
                "logical_digest": info["logical_digest"],
                "integrity_check": "ok" if info["integrity_ok"] else info["integrity_check"],
                "max_write_seq": snap_max_seq,
                "verification": snap_check,
            },
            "write_activity": windows[db],
        }
        if mode == "quiesced":
            src_info = inspect_database(sources[db]) if not join_timeouts else None
            databases[db]["snapshot"]["source_at_quiesce_logical_digest"] = (
                src_info["logical_digest"] if src_info else None
            )
            databases[db]["snapshot"]["source_at_quiesce_matches"] = bool(
                src_info and src_info["logical_digest"] == info["logical_digest"]
            )

    # 4) 停止写入线程并记录停写证明
    stop_event.set()
    for t in threads:
        t.join(timeout=join_timeout_s)
    alive = [t for t in threads if t.is_alive()]
    join_timeouts = sorted(set(join_timeouts) | {t.name for t in alive})
    writer_errors = [f"{t.name}: {t.error}" for t in threads if t.error]
    write_activity = {
        "writers": writers,
        "write_interval_ms": write_interval_ms,
        "prewarm_ms": prewarm_ms,
        "join_timeout_s": join_timeout_s,
        "all_writers_joined": bool(not alive and not join_timeouts),
        "join_timeouts": join_timeouts,
        "writer_errors": writer_errors,
    }

    cross_db = _assess_cross_db(mode, databases, windows, paused_seq, paused_commits,
                                committed, total_commits, write_activity)

    failure_reasons: list[str] = []
    if writer_errors:
        failure_reasons.append("WRITER_FAILED")
    if mode == "quiesced" and not cross_db["same_point_in_time"]:
        failure_reasons.append("STOP_PROOF_FAILED")

    # 5) 整组原子恢复：先全部恢复到独占临时目录并复验，全部通过才发布为 restore/
    expected_by_db = {
        db: {
            "file_sha256": databases[db]["snapshot"]["file_sha256"],
            "logical_digest": databases[db]["snapshot"]["logical_digest"],
            "logical_row_counts": databases[db]["snapshot"]["logical_row_counts"],
            "logical_total_rows": databases[db]["snapshot"]["logical_total_rows"],
            "user_version": databases[db]["user_version"],
            "schema_tag": databases[db]["schema_tag"],
        }
        for db in DB_ORDER
    }
    group_report = _atomic_restore(drill_dir, drill_id, expected_by_db, RESTORE_REL)
    for db in DB_ORDER:
        rec = group_report["databases"][db]
        databases[db]["restore"] = {
            "file": rec["file"],
            "restored_at_utc": rec["restored_at_utc"],
            "started_at_utc": rec["started_at_utc"],
            "duration_ms": rec["duration_ms"],
            "verification": {"passed": rec["passed"], "checks": rec["checks"]},
        }

    for db in DB_ORDER:
        snap = databases[db]["snapshot"]
        if not snap["verification"]["passed"] or not databases[db]["restore"]["verification"]["passed"]:
            if "VERIFY_FAILED" not in failure_reasons:
                failure_reasons.append("VERIFY_FAILED")
        if mode == "quiesced" and not snap.get("source_at_quiesce_matches"):
            if "STOP_PROOF_FAILED" not in failure_reasons:
                failure_reasons.append("STOP_PROOF_FAILED")
    result = "fail" if failure_reasons else "pass"

    finished_at = utcnow()
    timings = {
        "backup_ms": {
            **{db: databases[db]["snapshot"]["duration_ms"] for db in DB_ORDER},
            "total": round(sum(databases[db]["snapshot"]["duration_ms"] for db in DB_ORDER), 3),
        },
        "restore_ms": {
            **{db: databases[db]["restore"]["duration_ms"] for db in DB_ORDER},
            "total": round(sum(databases[db]["restore"]["duration_ms"] for db in DB_ORDER), 3),
        },
        "drill_total_ms": round((parse_utc(finished_at) - parse_utc(created_at)) * 1000.0, 3),
    }
    snapshot_bytes = sum(databases[db]["snapshot"]["file_size_bytes"] for db in DB_ORDER)
    restored_bytes = sum(
        (drill_dir / RESTORE_REL / f"{db}.db").stat().st_size for db in DB_ORDER
    )
    snapshot_rows = sum(databases[db]["snapshot"]["logical_total_rows"] for db in DB_ORDER)
    space = {
        "source_bytes": sum(
            os.path.getsize(sources[db]) + (os.path.getsize(f"{sources[db]}-wal") if os.path.exists(f"{sources[db]}-wal") else 0)
            for db in DB_ORDER
        ),
        "snapshots_bytes": snapshot_bytes,
        "restored_bytes": restored_bytes,
        "snapshots_vs_source_delta_bytes": snapshot_bytes - sum(os.path.getsize(sources[db]) for db in DB_ORDER),
        "drill_dir_bytes": _dir_bytes(drill_dir),
        "snapshot_rows": snapshot_rows,
        "snapshot_bytes_per_row": round(snapshot_bytes / snapshot_rows, 1) if snapshot_rows else None,
    }

    manifest = {
        "drill_id": drill_id,
        "manifest_version": MANIFEST_FORMAT_VERSION,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION},
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "sqlite3_lib": sqlite3.sqlite_version,
        },
        "created_at_utc": created_at,
        "finished_at_utc": finished_at,
        "mode": mode,
        "synthetic_data_only": True,
        "databases": databases,
        "cross_db": cross_db,
        "write_activity": write_activity,
        "write_summary": {
            db: {"committed_seq_at_end": committed(db), "commits": total_commits(db)}
            for db in DB_ORDER
        },
        "failure_reasons": failure_reasons,
        "timings": timings,
        "space": space,
        "result": result,
    }
    manifest_path = resolve_inside(drill_dir, "manifest.json")
    if os.path.lexists(manifest_path):  # 不应发生：目录是新建的
        raise DrillError("OVERWRITE_REFUSED", f"manifest 已存在，拒绝覆盖: {manifest_path}")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest["drill_dir"] = str(drill_dir)
    return manifest


# --------------------------------------------------------------------------- #
# 整组原子恢复
# --------------------------------------------------------------------------- #

def _normalize_to_dir(to_dir: object) -> str:
    if not isinstance(to_dir, str) or not to_dir:
        raise DrillError("BAD_INPUT", f"恢复目标目录名非法: {to_dir!r}")
    if (os.path.isabs(to_dir) or to_dir.startswith("~")
            or to_dir.startswith("../") or "/.." in to_dir):
        raise DrillError("PATH_OUTSIDE_DRILL", f"恢复目标逃出演练目录，拒绝: {to_dir!r}")
    if (to_dir in (".", "..") or "/" in to_dir or "\\" in to_dir or to_dir.startswith(".")
            or ".." in to_dir):
        raise DrillError("BAD_INPUT", f"恢复目标只能是演练目录内的普通子目录名: {to_dir!r}")
    if to_dir in (SOURCE_REL, SNAPSHOT_REL) or to_dir.startswith(DRILL_PREFIX):
        raise DrillError("BAD_INPUT", f"恢复目标名与演练保留目录冲突: {to_dir!r}")
    return to_dir


def _expected_from_entry(entry: dict) -> dict:
    snap = entry["snapshot"]
    return {
        "file_sha256": snap["file_sha256"],
        "logical_digest": snap["logical_digest"],
        "logical_row_counts": snap["logical_row_counts"],
        "logical_total_rows": snap["logical_total_rows"],
        "user_version": entry["user_version"],
        "schema_tag": entry["schema_tag"],
    }


def precheck_restore(drill_dir: Path, manifest: dict) -> dict:
    """恢复前预检：全部快照的存在性、版本、摘要与文件完整性。

    快照缺失/不可读 → 抛 SNAPSHOT_INVALID；
    快照可读但与清单不符 → 返回 passed=False 的逐库记录（不创建任何目标）。
    """
    report: dict = {"passed": True, "databases": {}}
    for db in DB_ORDER:
        entry = manifest["databases"][db]
        rel = f"{SNAPSHOT_REL}/{db}.db"
        rec: dict = {"file": rel, "passed": False, "checks": {}, "error": None}
        path = resolve_inside(drill_dir, rel)  # 符号链接 → SYMLINK_REJECTED；越界 → PATH_OUTSIDE_DRILL
        if not path.is_file():
            raise DrillError("SNAPSHOT_INVALID", f"恢复前预检失败，快照缺失: {rel}")
        check = verify_snapshot_file(path, _expected_from_entry(entry))
        if not check["checks"].get("readable_sqlite_file", False):
            raise DrillError("SNAPSHOT_INVALID", f"恢复前预检失败，快照不可读: {rel}: {check['error']}")
        rec["checks"] = check["checks"]
        rec["error"] = check["error"]
        rec["passed"] = check["passed"]
        report["databases"][db] = rec
        report["passed"] = report["passed"] and check["passed"]
    return report


def evaluate_restore_admission(drill_dir: Path, manifest: dict, *,
                               include_restore_files: bool = False,
                               strict_snapshots: bool = False) -> dict:
    """verify 与 restore 共用的快照及跨库一致性校验（Fix02）。

    - 快照逐库对照清单复验（摘要、行数、库版本、schema_tag、完整性）；
      strict_snapshots=True 时缺失/不可读直接抛 SNAPSHOT_INVALID，否则记为失败；
    - include_restore_files=True 时同时复验恢复目录内的恢复件（verify 用）；
    - 从实际快照重算每库 write_log 最大序号，与清单交叉核对（check_cross_db_claims）：
      拒绝 result=fail 清单、写入线程失败、矛盾/不完整的停写证明、序号不符的跨库声明；
    - 不要求历史 restore/ 目录存在；合法 concurrent 模式（same_point_in_time=false）允许恢复。
    """
    drill_dir = Path(drill_dir)
    dbs: dict[str, dict] = {}
    snap_passed = True
    for db in DB_ORDER:
        entry = manifest["databases"][db]
        expected = _expected_from_entry(entry)
        record: dict = {}
        rel = f"{SNAPSHOT_REL}/{db}.db"
        snap_path = resolve_inside(drill_dir, rel)  # 符号链接/越界直接按错误码拒绝
        if not snap_path.is_file():
            if strict_snapshots:
                raise DrillError("SNAPSHOT_INVALID", f"恢复前预检失败，快照缺失: {rel}")
            record["snapshot"] = {"passed": False, "checks": {}, "error": f"文件缺失: {rel}"}
            snap_passed = False
        else:
            check = verify_snapshot_file(snap_path, expected)
            if not check["checks"].get("readable_sqlite_file", False) and strict_snapshots:
                raise DrillError(
                    "SNAPSHOT_INVALID", f"恢复前预检失败，快照不可读: {rel}: {check['error']}"
                )
            record["snapshot"] = {
                "passed": check["passed"], "checks": check["checks"], "error": check["error"],
            }
            snap_passed = snap_passed and check["passed"]
        if include_restore_files:
            rrel = f"{RESTORE_REL}/{db}.db"
            rpath = resolve_inside(drill_dir, rrel)
            if not rpath.is_file():
                record["restore"] = {"passed": False, "checks": {}, "error": f"文件缺失: {rrel}"}
            else:
                rcheck = verify_snapshot_file(rpath, expected)
                record["restore"] = {
                    "passed": rcheck["passed"], "checks": rcheck["checks"],
                    "error": rcheck["error"],
                }
        dbs[db] = record

    actual_seqs: dict[str, int] = {}
    for db in DB_ORDER:
        snap_path = resolve_inside(drill_dir, f"{SNAPSHOT_REL}/{db}.db")
        if snap_path.is_file():
            seq = max_write_seq(snap_path)
            if seq is not None:
                actual_seqs[db] = seq
    findings = check_cross_db_claims(manifest, actual_seqs)
    restore_files_ok = True
    if include_restore_files:
        restore_files_ok = all(dbs[db]["restore"]["passed"] for db in DB_ORDER)
    return {
        "databases": dbs,
        "snapshots_passed": snap_passed,
        "restore_files_passed": restore_files_ok if include_restore_files else None,
        "actual_seqs": actual_seqs,
        "findings": findings,
        "passed": snap_passed and not findings and restore_files_ok,
    }


def _release_lock(lock_path: Path, token: str) -> None:
    """只释放本进程持有的锁；不是我们的锁绝不动。"""
    if os.path.islink(lock_path) or not lock_path.is_file():
        return
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict) and data.get("token") == token and data.get("tool") == TOOL_NAME:
        try:
            lock_path.unlink()
        except OSError:
            pass


def _verify_staging_before_publish(drill_dir: Path, staging: Path, drill_id: str, token: str,
                                   to_dir: str, expected_by_db: dict[str, dict]) -> None:
    """发布前重新检查整个临时目录：目录身份、标记/令牌、数据库集合与完整性。

    临时目录在发布前消失或被替换时直接终止恢复，绝不自动重建后继续发布。
    """
    root_real = os.path.realpath(drill_dir)
    if (os.path.islink(staging) or not os.path.isdir(staging)
            or os.path.realpath(staging.parent) != root_real):
        raise DrillError(
            "STAGING_INVALID",
            f"临时恢复目录在发布前消失或被替换，终止恢复（不重建）: {staging.name}",
        )
    with os.scandir(staging) as iterator:
        items = sorted(iterator, key=lambda entry: entry.name)
    entries: dict[str, os.DirEntry] = {}
    for item in items:
        if item.is_symlink():
            raise DrillError("STAGING_INVALID", f"临时恢复目录内出现符号链接，终止恢复: {item.name}")
        entries[item.name] = item
    marker = entries.get(STAGING_MARKER)
    if marker is None or not marker.is_file(follow_symlinks=False):
        raise DrillError("STAGING_INVALID", "临时恢复目录缺少有效的 .staging.json 标记，终止恢复")
    try:
        marker_data = json.loads(Path(marker.path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DrillError("STAGING_INVALID", f"临时恢复目录标记损坏，终止恢复: {exc}") from exc
    if not (isinstance(marker_data, dict)
            and marker_data.get("tool") == TOOL_NAME
            and marker_data.get("kind") == "restore-staging"
            and marker_data.get("drill_id") == drill_id
            and marker_data.get("token") == token
            and marker_data.get("target_dir") == to_dir):
        raise DrillError(
            "STAGING_INVALID", "临时恢复目录标记与本进程的演练身份/恢复令牌不符，终止恢复"
        )
    expected_names = {STAGING_MARKER} | {f"{db}.db" for db in DB_ORDER}
    present_names = set(entries)
    if present_names != expected_names:
        missing = sorted(expected_names - present_names)
        extra = sorted(present_names - expected_names)
        raise DrillError(
            "STAGING_INVALID",
            f"临时恢复目录数据库集合不完整或含无关条目，终止恢复: 缺少={missing} 多余={extra}",
        )
    for db in DB_ORDER:
        item = entries[f"{db}.db"]
        if not item.is_file(follow_symlinks=False):
            raise DrillError("STAGING_INVALID", f"临时恢复目录内 {db}.db 不是普通文件，终止恢复")
        check = verify_snapshot_file(Path(item.path), expected_by_db[db])
        if not check["passed"]:
            raise DrillError(
                "VERIFY_FAILED",
                f"发布前检查失败，临时恢复目录内 {db}.db 已损坏或与清单不符，放弃整组发布: "
                f"{check['checks']}",
            )


def _atomic_restore(drill_dir: Path, drill_id: str, expected_by_db: dict[str, dict],
                    to_dir: str) -> dict:
    """整组原子恢复：目录级 flock → 独占临时目录恢复并复验全部库 → 发布前复检 → 整目录 rename 发布。

    失败/中断：最终目标目录不会出现；本次创建的临时目录（带标记）与锁元数据保留，
    由 cleanup 在持有同一把目录锁并核对令牌后清理；既有目标与非本次创建的文件绝不删除。
    """
    drill_dir = Path(drill_dir)
    target_dir = resolve_inside(drill_dir, to_dir)
    if os.path.lexists(target_dir):
        raise DrillError("TARGET_EXISTS", f"恢复目标已存在，拒绝覆盖: {target_dir}")
    lock_path = drill_dir / LOCK_NAME
    if os.path.islink(lock_path):
        raise DrillError("SYMLINK_REJECTED", f"锁文件是符号链接，拒绝: {lock_path}")
    leftover_msg = f"发现遗留的恢复锁元数据（上次恢复中断/失败遗留），请先执行 cleanup 再恢复: {lock_path}"
    if os.path.lexists(lock_path):
        raise DrillError("TARGET_BUSY", leftover_msg)
    token = uuid.uuid4().hex
    mutex = _DrillMutex(drill_dir)
    mutex.acquire("恢复")  # 失败 → TARGET_BUSY（另一恢复/清理进程正持有目录锁）
    staging: Path | None = None
    try:
        # 持有目录锁后二次确认：遗留锁元数据与目标都必须不存在
        if os.path.lexists(lock_path):
            raise DrillError("TARGET_BUSY", leftover_msg)
        if os.path.lexists(target_dir):
            raise DrillError("TARGET_EXISTS", f"恢复目标已存在，拒绝覆盖: {target_dir}")
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise DrillError("TARGET_BUSY", f"恢复锁已被占用: {lock_path}") from exc
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({
                "tool": TOOL_NAME, "tool_version": TOOL_VERSION, "kind": "restore-lock",
                "drill_id": drill_id, "pid": os.getpid(), "token": token, "to_dir": to_dir,
                "created_at_utc": utcnow(),
            }, fh, ensure_ascii=False)
        staging = drill_dir / f"{STAGING_PREFIX}{uuid.uuid4().hex[:12]}"
        os.mkdir(staging)  # 独占新建
        marker = staging / STAGING_MARKER
        marker.write_text(json.dumps({
            "tool": TOOL_NAME, "tool_version": TOOL_VERSION, "kind": "restore-staging",
            "drill_id": drill_id, "target_dir": to_dir, "pid": os.getpid(), "token": token,
            "created_at_utc": utcnow(),
        }, ensure_ascii=False), encoding="utf-8")
        if _fault() == "slow-restore":
            time.sleep(0.4)
        report: dict = {"databases": {}, "passed": True}
        for index, db in enumerate(DB_ORDER):
            if index == len(DB_ORDER) - 1 and _fault() == "crash-after-first-db":
                os._exit(137)  # 故障注入：第一库已在临时目录恢复完成后进程被强杀
            snap_path = resolve_inside(drill_dir, f"{SNAPSHOT_REL}/{db}.db")
            target = staging / f"{db}.db"
            timing = restore_snapshot(snap_path, target)
            check = verify_snapshot_file(target, expected_by_db[db])
            if not check["passed"]:
                raise DrillError(
                    "VERIFY_FAILED",
                    f"临时目录内恢复件复验失败，放弃整组发布: {db}: {check['checks']}",
                )
            report["databases"][db] = {
                "file": f"{to_dir}/{db}.db", **timing, "passed": True, "checks": check["checks"],
            }
            if index == 0 and _fault() == "hold-after-first-db":
                time.sleep(1.2)  # 故障注入：第一库完成后停顿，供测试并发执行 cleanup
        # 发布前重新检查整个临时目录（目录身份、标记/令牌、数据库集合与完整性）
        fault = _fault()
        if fault == "vanish-staging-before-publish":
            shutil.rmtree(staging, ignore_errors=True)
        elif fault == "remove-first-db-before-publish":
            victim = staging / f"{DB_ORDER[0]}.db"
            if os.path.lexists(victim) and not os.path.islink(victim):
                victim.unlink()
        elif fault == "corrupt-first-db-before-publish":
            victim = staging / f"{DB_ORDER[0]}.db"
            if victim.is_file() and not victim.is_symlink():
                size = victim.stat().st_size
                with open(victim, "r+b") as fh:
                    fh.seek(size // 2)
                    fh.write(b"\xff" * 64)
        _verify_staging_before_publish(drill_dir, staging, drill_id, token, to_dir, expected_by_db)
        if os.path.lexists(target_dir):
            raise DrillError("TARGET_EXISTS", f"恢复目标已存在，拒绝覆盖: {target_dir}")
        try:
            os.rename(staging, target_dir)
        except OSError as exc:
            if os.path.lexists(target_dir):
                raise DrillError(
                    "TARGET_EXISTS", f"恢复目标在发布前被其他进程占用，拒绝覆盖: {target_dir}"
                ) from exc
            raise DrillError("RESTORE_WRITE_FAILED", f"发布恢复目录失败: {exc}") from exc
        staging = None  # 已整目录发布
        marker_in_target = target_dir / STAGING_MARKER
        try:
            if marker_in_target.is_file() and not marker_in_target.is_symlink():
                marker_in_target.unlink()
        except OSError:
            pass
        report["published"] = True
        report["target_dir"] = str(target_dir)
        return report
    finally:
        if staging is None:
            # 已发布，或失败发生在创建临时目录之前：移除本进程的锁元数据
            _release_lock(lock_path, token)
        # 否则（失败且临时目录仍在）：保留锁元数据与临时目录，由 cleanup 核对令牌后清理
        mutex.release()


def restore_from_manifest(drill_dir: Path, to_dir: str = RESTORE_REL) -> dict:
    """按清单整组原子恢复；先做与 verify 共用的准入校验。

    - 清单/结构/路径/符号链接/快照缺失或不可读 → 抛对应 DrillError，目标不创建；
    - 快照可读但与清单不符 → 返回 passed=False 的逐库记录（不创建目标）；
    - result=fail、写入线程失败、停写证明矛盾/不完整、跨库序号不符 → CROSS_DB_INCONSISTENT；
    - 不要求历史 restore/ 目录存在，只依赖完整的 backups/ 快照；
    - 合法 concurrent 模式（same_point_in_time=false）允许恢复。
    """
    drill_dir = Path(drill_dir)
    target_name = _normalize_to_dir(to_dir)
    manifest = load_manifest(drill_dir, require_restore_dir=False)
    target_dir = resolve_inside(drill_dir, target_name)
    if os.path.lexists(target_dir):
        raise DrillError("TARGET_EXISTS", f"恢复目标已存在，拒绝覆盖: {target_dir}")
    admission = evaluate_restore_admission(drill_dir, manifest, include_restore_files=False,
                                           strict_snapshots=True)
    if not admission["snapshots_passed"]:
        return {
            "databases": {
                db: {"file": f"{SNAPSHOT_REL}/{db}.db", **admission["databases"][db]["snapshot"]}
                for db in DB_ORDER
            },
            "passed": False,
            "published": False,
            "stage": "precheck",
        }
    if admission["findings"]:
        raise DrillError(
            "CROSS_DB_INCONSISTENT",
            "恢复准入校验未通过，拒绝恢复（最终目录未创建）: " + "；".join(admission["findings"]),
        )
    expected = {db: _expected_from_entry(manifest["databases"][db]) for db in DB_ORDER}
    report = _atomic_restore(drill_dir, manifest["drill_id"], expected, target_name)
    report["admission"] = {
        "mode": manifest["mode"],
        "same_point_in_time": manifest["cross_db"]["same_point_in_time"],
        "recomputed_write_seq": admission["actual_seqs"],
        "findings": [],
    }
    return report


# --------------------------------------------------------------------------- #
# 只读复验 / 遗留清理
# --------------------------------------------------------------------------- #

def verify_drill(drill_dir: Path) -> dict:
    """只读复验一个已有演练目录：清单校验 + 与 restore 共用的快照/恢复件/跨库校验。"""
    drill_dir = Path(drill_dir)
    manifest = load_manifest(drill_dir)
    result = evaluate_restore_admission(drill_dir, manifest, include_restore_files=True,
                                        strict_snapshots=False)
    report: dict = {
        "drill_id": manifest["drill_id"],
        "manifest_version": manifest["manifest_version"],
        "mode": manifest["mode"],
        "databases": result["databases"],
        "cross_db": {"passed": not result["findings"], "findings": result["findings"],
                     "recomputed_write_seq": result["actual_seqs"]},
        "admission": {"passed": not result["findings"]},
        "error_codes": [],
    }
    if result["findings"]:
        report["error_codes"].append("CROSS_DB_INCONSISTENT")
    report["passed"] = result["passed"]
    return report


_STAGING_ALLOWED_ENTRIES = frozenset({STAGING_MARKER, *(f"{db}.db" for db in DB_ORDER)})


def _token_ok(value: object) -> bool:
    """恢复令牌：32 位小写十六进制（uuid4().hex）。"""
    return (isinstance(value, str) and len(value) == 32
            and all(c in "0123456789abcdef" for c in value))


def _staging_cleanup_blocker(entry: Path, drill_dir: Path, root_real: str,
                             lock: dict | None) -> str | None:
    """判断一个 .restore-staging-* 候选能否安全清理；返回 None 表示可以，否则为保留原因。"""
    if entry.is_symlink() or not entry.is_dir():
        return "not-a-plain-directory"
    if os.path.realpath(entry.parent) != root_real:
        return "outside-drill"
    marker = entry / STAGING_MARKER
    if marker.is_symlink() or not marker.is_file():
        return "marker-missing"
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "marker-corrupt"
    if not (isinstance(data, dict) and data.get("tool") == TOOL_NAME
            and data.get("kind") == "restore-staging"
            and data.get("drill_id") == drill_dir.name
            and _token_ok(data.get("token"))
            and isinstance(data.get("target_dir"), str) and bool(data.get("target_dir"))):
        return "not-created-by-this-tool"
    if lock is None:
        return "lock-missing-cannot-confirm-token"
    if data.get("token") != lock["token"]:
        return "token-mismatch"
    if data["target_dir"] != lock["to_dir"]:
        return "target-mismatch"
    with os.scandir(entry) as iterator:
        children = sorted(iterator, key=lambda child: child.name)
    if not children:
        return "staging-empty"
    for child in children:
        if child.is_symlink():
            return "symlink-in-staging"
        if child.name not in _STAGING_ALLOWED_ENTRIES:
            return "unexpected-entries"
        if not child.is_file(follow_symlinks=False):
            return "unexpected-entries"
    return None


def cleanup_leftovers(drill_dir: Path) -> dict:
    """清理本工具遗留的临时恢复目录与锁元数据；只删归属完全确认的内容，不做递归删除。

    与 restore 共用演练目录级 flock 互斥锁：活跃恢复期间直接拒绝（TARGET_BUSY），
    不删除任何临时目录或锁文件。候选临时目录必须同时满足：名字为 .restore-staging-*
    的普通目录（非符号链接、位于演练目录内）；标记 .staging.json 是普通文件且 JSON 合法，
    tool/kind/drill_id 属于本工具本演练，令牌为 32 位十六进制且与锁元数据中的恢复令牌
    一致；目录内只有标记与各库 .db 文件（允许中断时的子集），全部为普通文件（无符号链接、
    无子目录、无额外文件）。任一条件不满足 → 保留现场并在 skipped 中报告原因；只要还有
    临时目录被保留，锁元数据文件也一并保留（skipped 记 kept-because-staging-skipped）。
    """
    drill_dir = Path(drill_dir)
    if not drill_dir.is_dir():
        raise DrillError("BAD_INPUT", f"演练目录不存在: {drill_dir}")
    root_real = os.path.realpath(drill_dir)
    mutex = _DrillMutex(drill_dir)
    mutex.acquire("清理")
    removed: list[str] = []
    skipped: list[dict] = []
    try:
        lock_path = drill_dir / LOCK_NAME
        verified_lock: dict | None = None
        lock_skip_reason: str | None = None
        if os.path.lexists(lock_path):
            if lock_path.is_symlink() or not lock_path.is_file():
                lock_skip_reason = "lock-not-plain-file"
            else:
                try:
                    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    lock_skip_reason = "lock-corrupt"
                else:
                    if (isinstance(lock_data, dict) and lock_data.get("tool") == TOOL_NAME
                            and lock_data.get("drill_id") == drill_dir.name
                            and lock_data.get("kind") == "restore-lock"
                            and isinstance(lock_data.get("to_dir"), str)
                            and lock_data["to_dir"].strip()
                            and _token_ok(lock_data.get("token"))):
                        verified_lock = lock_data
                    else:
                        lock_skip_reason = "lock-not-created-by-this-tool"

        for entry in sorted(drill_dir.iterdir(), key=lambda p: p.name):
            name = entry.name
            if name == LOCK_NAME or not name.startswith(STAGING_PREFIX):
                continue
            reason = _staging_cleanup_blocker(entry, drill_dir, root_real, verified_lock)
            if reason is not None:
                skipped.append({"name": name, "reason": reason})
                continue
            # 归属已逐项确认：只 unlink 已确认的普通文件再 rmdir，不做递归删除
            with os.scandir(entry) as iterator:
                children = sorted(iterator, key=lambda child: child.name)
            for child in children:
                Path(child.path).unlink()
            entry.rmdir()
            removed.append(name)

        if os.path.lexists(lock_path):
            staging_kept = any(item["name"].startswith(STAGING_PREFIX) for item in skipped)
            if staging_kept:
                # 有临时目录因归属/结构无法确认而保留现场：锁元数据也保留，供人工核对
                skipped.append({"name": LOCK_NAME, "reason": "kept-because-staging-skipped"})
            elif verified_lock is not None and lock_path.is_file() and not lock_path.is_symlink():
                lock_path.unlink()
                removed.append(LOCK_NAME)
            elif lock_skip_reason:
                skipped.append({"name": LOCK_NAME, "reason": lock_skip_reason})
    finally:
        mutex.release()
    return {"drill_dir": str(drill_dir), "removed": removed, "skipped": skipped}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _print_summary(manifest: dict) -> None:
    print(f"drill_id: {manifest['drill_id']}")
    print(f"drill_dir: {manifest.get('drill_dir', '(见 --root)')}")
    print(f"manifest_version: {manifest['manifest_version']}  mode: {manifest['mode']}  "
          f"result: {manifest['result']}")
    for db in DB_ORDER:
        entry = manifest["databases"][db]
        snap = entry["snapshot"]
        restore = entry["restore"]
        print(
            f"  [{db}] user_version={entry['user_version']} "
            f"rows={snap['logical_total_rows']} {snap['logical_row_counts']} "
            f"sha256={snap['file_sha256'][:16]}… snap_ok={snap['verification']['passed']} "
            f"restore_ok={restore['verification']['passed']}"
        )
    cross = manifest["cross_db"]
    print(f"  cross_db same_point_in_time={cross['same_point_in_time']} skew_ms={cross['skew_ms']}")
    print(f"  timings_ms backup={manifest['timings']['backup_ms']['total']} "
          f"restore={manifest['timings']['restore_ms']['total']} "
          f"total={manifest['timings']['drill_total_ms']}")
    print(f"  space snapshots_bytes={manifest['space']['snapshots_bytes']} "
          f"restored_bytes={manifest['space']['restored_bytes']} "
          f"drill_dir_bytes={manifest['space']['drill_dir_bytes']}")
    if manifest["failure_reasons"]:
        print(f"  failure_reasons: {manifest['failure_reasons']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EXP-04 独立备份与恢复演练（合成数据，本地替身）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="在 --root 下新建演练目录，完成备份+整组原子恢复+校验")
    p_run.add_argument("--root", required=True, help="存放本次演练目录的父目录（不存在会新建）")
    p_run.add_argument("--mode", choices=("concurrent", "quiesced"), default="concurrent",
                       help="concurrent=写入期间取快照；quiesced=先停写再取快照")
    p_run.add_argument("--writers", type=int, default=1, help="每个库的并发写入线程数")
    p_run.add_argument("--write-interval-ms", type=float, default=2.0, help="写入线程两次事务之间的间隔")
    p_run.add_argument("--prewarm-ms", type=float, default=80.0, help="启动写入线程后、取快照前的预写时长")
    p_run.add_argument("--join-timeout-s", type=float, default=10.0, help="停止写入线程的 join 超时（秒）")
    p_run.add_argument("--json", action="store_true", dest="json_out", help="输出完整 manifest JSON")

    p_verify = sub.add_parser("verify", help="只读复验已有演练目录（清单 + 快照/恢复件 + 跨库声明）")
    p_verify.add_argument("--drill-dir", required=True)

    p_restore = sub.add_parser("restore", help="按清单整组原子恢复快照到演练目录内的新目录")
    p_restore.add_argument("--drill-dir", required=True)
    p_restore.add_argument("--to-dir", default="restore-manual", help="演练目录内的新子目录名")

    p_cleanup = sub.add_parser("cleanup", help="清理本工具中断遗留的临时恢复目录与锁文件")
    p_cleanup.add_argument("--drill-dir", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            manifest = run_drill(Path(args.root), mode=args.mode, writers=args.writers,
                                 write_interval_ms=args.write_interval_ms,
                                 prewarm_ms=args.prewarm_ms, join_timeout_s=args.join_timeout_s)
            if args.json_out:
                print(json.dumps(manifest, ensure_ascii=False, indent=2))
            else:
                _print_summary(manifest)
            return 0 if manifest["result"] == "pass" else EXIT_CODES["VERIFY_FAILED"]
        if args.command == "verify":
            report = verify_drill(Path(args.drill_dir))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if report["passed"]:
                return 0
            if "CROSS_DB_INCONSISTENT" in report["error_codes"]:
                print("[CROSS_DB_INCONSISTENT] 跨库一致性声明与实际快照/写入记录不符:",
                      file=sys.stderr)
                for finding in report["cross_db"]["findings"]:
                    print(f"  - {finding}", file=sys.stderr)
                return EXIT_CODES["CROSS_DB_INCONSISTENT"]
            print("[VERIFY_FAILED] 快照或恢复件校验未通过", file=sys.stderr)
            return EXIT_CODES["VERIFY_FAILED"]
        if args.command == "restore":
            report = restore_from_manifest(Path(args.drill_dir), args.to_dir)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["passed"] else EXIT_CODES["VERIFY_FAILED"]
        if args.command == "cleanup":
            report = cleanup_leftovers(Path(args.drill_dir))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
    except DrillError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_CODES.get(exc.code, 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
