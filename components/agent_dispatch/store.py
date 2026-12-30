"""SQLite schema and connection helpers for agent_dispatch.

A single SQLite file holds plans, tasks, attempts, receipts, executors, quota
pools and the append-only audit log. Write transactions use ``BEGIN IMMEDIATE``
so concurrent workers cannot claim the same slot or attempt number.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = "1"
ACTIVE_ATTEMPT_STATUSES = ("dispatching", "running", "awaiting_acceptance", "cancelling")
TERMINAL_ATTEMPT_STATUSES = ("passed", "failed", "cancelled", "abandoned", "rework_requested", "stale")
TERMINAL_TASK_STATUSES = ("completed", "failed", "cancelled")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS meta(
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS plans(
        plan_id TEXT PRIMARY KEY,
        subject_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        goal TEXT NOT NULL,
        source TEXT NOT NULL,
        idempotency_key TEXT NOT NULL,
        payload_digest TEXT NOT NULL,
        created_at REAL NOT NULL,
        UNIQUE(subject_id, idempotency_key)
    )""",
    """CREATE TABLE IF NOT EXISTS tasks(
        task_id TEXT PRIMARY KEY,
        plan_id TEXT NOT NULL REFERENCES plans(plan_id),
        subject_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        local_key TEXT NOT NULL,
        parent_task_id TEXT REFERENCES tasks(task_id),
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        deliverables TEXT NOT NULL,
        acceptance_rules TEXT NOT NULL,
        additional_requirements TEXT NOT NULL DEFAULT '[]',
        required_capabilities TEXT NOT NULL,
        required_tools TEXT NOT NULL,
        allowed_executors TEXT NOT NULL,
        priority INTEGER NOT NULL,
        deadline REAL,
        timeout_seconds REAL NOT NULL,
        pinned_executor_id TEXT,
        requirement_version INTEGER NOT NULL DEFAULT 1,
        revision INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL,
        block_reason TEXT,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        attempts_count INTEGER NOT NULL DEFAULT 0,
        ready_since REAL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        completed_at REAL,
        UNIQUE(plan_id, local_key)
    )""",
    """CREATE INDEX IF NOT EXISTS tasks_ready
        ON tasks(subject_id, status, priority, created_at)""",
    """CREATE TABLE IF NOT EXISTS task_dependencies(
        task_id TEXT NOT NULL REFERENCES tasks(task_id),
        depends_on_task_id TEXT NOT NULL REFERENCES tasks(task_id),
        PRIMARY KEY(task_id, depends_on_task_id)
    )""",
    """CREATE TABLE IF NOT EXISTS attempts(
        attempt_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES tasks(task_id),
        subject_id TEXT NOT NULL,
        project_id TEXT NOT NULL,
        attempt_no INTEGER NOT NULL CHECK(attempt_no BETWEEN 1 AND 3),
        executor_id TEXT NOT NULL,
        quota_pool_id TEXT,
        quota_slot_percent REAL NOT NULL DEFAULT 0,
        job_id TEXT,
        idempotency_key TEXT NOT NULL UNIQUE,
        payload_digest TEXT NOT NULL,
        requirement_version INTEGER NOT NULL,
        lease_token TEXT NOT NULL,
        lease_until REAL NOT NULL,
        status TEXT NOT NULL,
        may_dispatch INTEGER NOT NULL DEFAULT 0,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        poll_interval_seconds REAL NOT NULL DEFAULT 0,
        poll_count INTEGER NOT NULL DEFAULT 0,
        execution_ms REAL,
        result_digest TEXT,
        result_json TEXT,
        reason TEXT NOT NULL DEFAULT '',
        submitted_at REAL,
        finished_at REAL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        UNIQUE(task_id, attempt_no)
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS attempts_first_three_unique
        ON attempts(task_id, attempt_no) WHERE attempt_no BETWEEN 1 AND 3""",
    """CREATE INDEX IF NOT EXISTS attempts_active ON attempts(subject_id, status, executor_id)""",
    """CREATE TABLE IF NOT EXISTS result_receipts(
        result_key TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        subject_id TEXT NOT NULL,
        accepted INTEGER NOT NULL,
        outcome TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        body_digest TEXT NOT NULL,
        receipt_json TEXT NOT NULL,
        received_at REAL NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS result_receipts_attempt ON result_receipts(attempt_id)""",
    """CREATE TABLE IF NOT EXISTS executors(
        subject_id TEXT NOT NULL,
        executor_id TEXT NOT NULL,
        platform TEXT NOT NULL,
        model TEXT NOT NULL,
        capabilities TEXT NOT NULL,
        tools TEXT NOT NULL,
        authorized_projects TEXT NOT NULL,
        max_concurrency INTEGER NOT NULL,
        online_state TEXT NOT NULL,
        heartbeat_at REAL,
        quota_pool_id TEXT,
        remaining_percent REAL,
        reset_at REAL,
        reserve_percent REAL,
        source TEXT NOT NULL,
        updated_at REAL NOT NULL,
        adapter_kind TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(subject_id, executor_id)
    )""",
    """CREATE TABLE IF NOT EXISTS quota_pools(
        subject_id TEXT NOT NULL,
        pool_id TEXT NOT NULL,
        remaining_percent REAL,
        reset_at REAL,
        reserve_percent REAL NOT NULL,
        slot_percent REAL NOT NULL,
        source TEXT NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY(subject_id, pool_id)
    )""",
    """CREATE TABLE IF NOT EXISTS audit_events(
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL,
        subject_id TEXT NOT NULL,
        project_id TEXT,
        task_id TEXT,
        attempt_id TEXT,
        actor TEXT NOT NULL,
        event TEXT NOT NULL,
        detail TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS audit_events_task ON audit_events(subject_id, task_id, seq)""",
)


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = str(db_path)
    conn = sqlite3.connect(path, timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    if path != ":memory:":
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            pass
    return conn


def initialize(db_path: str | Path) -> None:
    """Create schema for a new database and verify an existing one."""
    path = Path(db_path)
    if str(db_path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "meta" in existing:
            row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row is None or row[0] != SCHEMA_VERSION:
                version = None if row is None else row[0]
                raise ValueError(f"unsupported agent_dispatch schema version: {version!r}")
        for statement in SCHEMA:
            conn.execute(statement)
        conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
            (SCHEMA_VERSION,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection, *, immediate: bool = True) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    else:
        conn.commit()
