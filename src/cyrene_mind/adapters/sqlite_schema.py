"""SQLite schema, indexes and forward migrations for the S3-23 store.

The schema version lives in its own ``schema_version`` table so the adapter can
refuse to open a database written by a newer build *before* touching any data
table. Migrations are forward-only and applied one version at a time inside a
single transaction; see :data:`MIGRATIONS`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Final

from cyrene_mind.errors import StorageError

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "MIGRATIONS",
    "SCHEMA_V1",
    "SchemaVersionError",
    "create_schema_v1",
    "migrate",
    "read_schema_version",
]

CURRENT_SCHEMA_VERSION: Final = 1

#: Tables required by the dispatch plus two provenance tables that carry every
#: field of ``SourceRef``. ``events`` is append-only by API design: the adapter
#: exposes no update/delete method for it.
SCHEMA_V1: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS memories (
        id TEXT PRIMARY KEY,
        subject_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        content TEXT NOT NULL,
        importance REAL,
        created_at TEXT NOT NULL,
        superseded_by TEXT,
        idempotency_key TEXT NOT NULL UNIQUE,
        content_sha256 TEXT NOT NULL,
        confidence REAL NOT NULL,
        valid_from TEXT,
        valid_to TEXT,
        metadata_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS source_refs (
        memory_id TEXT NOT NULL REFERENCES memories(id),
        source_system TEXT NOT NULL,
        source_id TEXT NOT NULL,
        content_hash TEXT,
        session_id TEXT,
        message_id TEXT,
        PRIMARY KEY (memory_id, source_system, source_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS events (
        id TEXT PRIMARY KEY,
        subject_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        content TEXT NOT NULL DEFAULT '',
        occurred_at TEXT NOT NULL,
        source_system TEXT,
        source_id TEXT,
        idempotency_key TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS event_source_refs (
        event_id TEXT NOT NULL REFERENCES events(id),
        source_system TEXT NOT NULL,
        source_id TEXT NOT NULL,
        content_hash TEXT,
        session_id TEXT,
        message_id TEXT,
        PRIMARY KEY (event_id, source_system, source_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS profile_snapshots (
        subject_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (subject_id, version)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_memories_subject_created "
    "ON memories (subject_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_events_subject_occurred "
    "ON events (subject_id, occurred_at)",
    "CREATE INDEX IF NOT EXISTS idx_memories_content_sha "
    "ON memories (content_sha256)",
)

#: ``MIGRATIONS[target]`` upgrades a database from ``target - 1`` to ``target``.
#: Version 1 is the initial schema, so there is nothing to migrate yet; a future
#: version adds one callable here and bumps ``CURRENT_SCHEMA_VERSION``.
MIGRATIONS: Final[dict[int, Callable[[sqlite3.Connection], None]]] = {}


class SchemaVersionError(StorageError):
    """The database's schema version is not one this build can serve."""

    def __init__(self, stored: object, supported: int) -> None:
        super().__init__(
            f"schema_version {stored!r} is not supported by this build "
            f"(supported: {supported}); refusing to start",
            retryable=False,
        )
        self.stored = stored
        self.supported = supported


def read_schema_version(conn: sqlite3.Connection) -> int | None:
    """Return the single stored version, ``None`` for a fresh database.

    More than one row means the table was tampered with; that is a hard error
    rather than a guess, because picking one row could silently run migrations
    against a schema we do not understand.
    """
    rows = [int(row[0]) for row in conn.execute("SELECT version FROM schema_version")]
    if not rows:
        return None
    if len(rows) != 1:
        raise SchemaVersionError(f"multiple rows: {rows}", CURRENT_SCHEMA_VERSION)
    return rows[0]


def create_schema_v1(conn: sqlite3.Connection) -> None:
    """Create every v1 table and index idempotently."""
    for statement in SCHEMA_V1:
        conn.execute(statement)


def migrate(conn: sqlite3.Connection, from_version: int) -> int:
    """Apply forward migrations until :data:`CURRENT_SCHEMA_VERSION`.

    The caller owns the transaction. A missing migration step is reported as
    :class:`SchemaVersionError` instead of silently skipping a version.
    """
    version = from_version
    while version < CURRENT_SCHEMA_VERSION:
        target = version + 1
        migration = MIGRATIONS.get(target)
        if migration is None:
            raise SchemaVersionError(version, CURRENT_SCHEMA_VERSION)
        migration(conn)
        conn.execute("UPDATE schema_version SET version = ?", (target,))
        version = target
    return version
