"""SQLite persistence adapter for the frozen v1 repositories (S3-23).

Two Protocols, one connection:

* :class:`MemoryRepository` -- ``save_memory`` / ``recall`` / ``get_profile``
* :class:`EventRepository` -- ``append_event`` / ``get_event``

Design points the dispatch calls out explicitly:

* **Idempotency** is keyed by ``idempotency_key``, never by content. Replaying
  the same key with the same payload is a no-op; reusing it with a different
  payload raises :class:`~cyrene_mind.errors.Conflict`.
* **WAL + busy_timeout + foreign_keys=ON** so readers do not block the writer
  and concurrent writers wait instead of failing with ``database is locked``.
* **Single writer lock**: every write transaction is serialised by an
  ``RLock`` inside the process. SQLite itself is still the source of truth.
* **Explicit transaction boundary**: one ``save_memory`` / ``append_event`` is
  one transaction; callers define a batch with :meth:`SQLiteStore.transaction`
  or :meth:`SQLiteStore.save_many`.
* **Honest partial failure**: a failing item in a batch rolls the whole batch
  back and raises :class:`BatchWriteError` naming the index and record id.
* **Append-only events**: no update/delete method exists for ``events``.
* **Write-once profile versions**: re-saving the same ``(subject, version)``
  with the same payload is a no-op; a different payload raises
  :class:`~cyrene_mind.errors.Conflict`. Older versions stay readable through
  :meth:`SQLiteStore.get_profile_history`, so a correction is traceable.
* **Schema version gate**: a database from a newer build is refused with the
  stored and supported versions spelled out.

The adapter uses only the standard library ``sqlite3`` module.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

from cyrene_mind.adapters.redaction import redact_payload
from cyrene_mind.adapters.sqlite_schema import (
    CURRENT_SCHEMA_VERSION,
    SchemaVersionError,
    create_schema_v1,
    migrate,
    read_schema_version,
)
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
    SourceRef,
)
from cyrene_mind.domain.text import keyword_score, query_terms
from cyrene_mind.errors import Conflict, CyreneError, StorageError

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "BatchWriteError",
    "SQLiteStore",
    "SchemaVersionError",
    "utc_from_text",
    "utc_to_text",
]

DEFAULT_BUSY_TIMEOUT_MS: Final = 10_000

_MEMORY_COLUMNS: Final = (
    "id, subject_id, kind, content, created_at, superseded_by, confidence, "
    "valid_from, valid_to, metadata_json"
)
_EVENT_COLUMNS: Final = (
    "id, subject_id, kind, occurred_at, created_at, payload_json"
)
_REF_COLUMNS: Final = (
    "source_system, source_id, content_hash, session_id, message_id"
)


class BatchWriteError(StorageError):
    """A batch failed and was rolled back; this says which item and why."""

    def __init__(self, *, index: int, record_id: str, reason: str) -> None:
        super().__init__(
            f"batch write rolled back at index {index} "
            f"(record_id={record_id!r}): {reason}"
        )
        self.index = index
        self.record_id = record_id
        self.reason = reason


class SQLiteStore:
    """SQLite-backed implementation of both frozen v1 repositories."""

    def __init__(
        self,
        path: str | Path,
        *,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    ) -> None:
        if busy_timeout_ms < 1:
            raise ValueError("busy_timeout_ms must be positive")
        self.path = str(path)
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._closed = False
        self._busy_timeout_ms = busy_timeout_ms
        self._conn = sqlite3.connect(
            self.path,
            check_same_thread=False,
            isolation_level=None,  # transactions are explicit
            timeout=busy_timeout_ms / 1_000,
        )
        self._conn.row_factory = sqlite3.Row
        try:
            self._apply_pragmas()
            self._initialise_schema()
        except BaseException:
            self._conn.close()
            raise

    # --- lifecycle --------------------------------------------------------

    def __enter__(self) -> SQLiteStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def schema_version(self) -> int:
        with self._lock:
            return read_schema_version(self._conn) or 0

    @property
    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0]).lower()

    @property
    def busy_timeout_ms(self) -> int:
        with self._lock:
            row = self._conn.execute("PRAGMA busy_timeout").fetchone()
        return int(row[0])

    @property
    def foreign_keys_enabled(self) -> bool:
        with self._lock:
            row = self._conn.execute("PRAGMA foreign_keys").fetchone()
        return int(row[0]) == 1

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run a block as one write transaction.

        Nested calls join the outer transaction rather than committing early.
        On any exception the whole block is rolled back and the exception is
        re-raised, so a caller can never observe a half batch.
        """
        with self._lock:
            if self._tx_depth:
                self._tx_depth += 1
                try:
                    yield
                finally:
                    self._tx_depth -= 1
                return
            self._conn.execute("BEGIN IMMEDIATE")
            self._tx_depth = 1
            try:
                yield
            except BaseException:
                self._conn.rollback()
                raise
            else:
                self._conn.commit()
            finally:
                self._tx_depth = 0

    # --- setup ------------------------------------------------------------

    def _apply_pragmas(self) -> None:
        # PRAGMA values cannot be bound as parameters; the value is an int we
        # validated in __init__.
        self._conn.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms}")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")

    def _initialise_schema(self) -> None:
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)"
        )
        stored = read_schema_version(self._conn)
        if stored is None:
            with self.transaction():
                create_schema_v1(self._conn)
                self._conn.execute(
                    "INSERT INTO schema_version (version) VALUES (?)",
                    (CURRENT_SCHEMA_VERSION,),
                )
            return
        if stored == CURRENT_SCHEMA_VERSION:
            return
        if stored > CURRENT_SCHEMA_VERSION:
            raise SchemaVersionError(stored, CURRENT_SCHEMA_VERSION)
        if stored <= 0:
            raise SchemaVersionError(stored, CURRENT_SCHEMA_VERSION)
        with self.transaction():
            create_schema_v1(self._conn)
            migrate(self._conn, stored)

    # --- MemoryRepository -------------------------------------------------

    def save_memory(self, memory: MemoryRecord, *, idempotency_key: str) -> None:
        with self._lock:
            if self._tx_depth:
                self._save_memory_locked(memory, idempotency_key)
            else:
                with self.transaction():
                    self._save_memory_locked(memory, idempotency_key)

    def recall(self, query: RecallQuery) -> Sequence[RecallHit]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_MEMORY_COLUMNS} FROM memories "
                "WHERE subject_id = ? ORDER BY id",
                (query.subject_id,),
            ).fetchall()
            records = [self._memory_from_row(row) for row in rows]

        # 打分用共享分词（中文重叠二元组）。只按空白切的话，一整句中文会变成
        # 一个词，几乎不可能命中；分数全 0 后排序退化成按 id 字典序，
        # 于是「召回的十条」与问题毫无关系。
        terms = query_terms(query.query)
        hits: list[RecallHit] = []
        for memory in records:
            if query.kinds and memory.kind not in query.kinds:
                continue
            if terms:
                score, matched = keyword_score(memory.content, terms)
                explanation = f"matched {len(matched)} of {len(terms)} query terms"
            else:
                score = 0.0
                explanation = "no query terms"
            hits.append(
                RecallHit(
                    memory=memory,
                    score=score,
                    explanation=explanation,
                    source_refs=memory.source_refs,
                )
            )
        hits.sort(key=lambda hit: (-hit.score, hit.memory.record_id))
        return tuple(hits[: query.limit])

    def get_profile(self, subject_id: str) -> ProfileSnapshot | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT subject_id, version, payload_json, created_at "
                "FROM profile_snapshots WHERE subject_id = ? "
                "ORDER BY version DESC LIMIT 1",
                (subject_id,),
            ).fetchone()
        if row is None:
            return None
        return self._profile_from_row(row)

    def _profile_from_row(self, row: sqlite3.Row) -> ProfileSnapshot:
        return ProfileSnapshot(
            subject_id=cast(str, row["subject_id"]),
            version=cast(int, row["version"]),
            attributes=cast(dict[str, Any], json.loads(cast(str, row["payload_json"]))),
            updated_at=utc_from_text(cast(str, row["created_at"])),
        )

    def get_profile_history(
        self, subject_id: str
    ) -> tuple[ProfileSnapshot, ...]:
        """Return every stored version for ``subject_id``, oldest first.

        ``get_profile`` only exposes the latest version. Keeping the older rows
        readable is what makes a correction traceable: a new revision adds a
        version instead of rewriting the previous payload in place.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT subject_id, version, payload_json, created_at "
                "FROM profile_snapshots WHERE subject_id = ? "
                "ORDER BY version ASC",
                (subject_id,),
            ).fetchall()
        return tuple(self._profile_from_row(row) for row in rows)

    def save_profile(self, snapshot: ProfileSnapshot) -> None:
        """Store a profile snapshot (not part of the frozen Port).

        ``get_profile`` only reads, so the adapter needs a writer for the
        ``profile_snapshots`` table. Higher versions win at read time.

        The same ``(subject_id, version)`` is write-once: replaying the exact
        payload is a no-op, while a different payload raises
        :class:`~cyrene_mind.errors.Conflict` instead of silently overwriting the
        stored snapshot. The projection relies on this to keep re-runs and
        concurrent writers from replacing a version in place.
        """
        payload = _canonical_json(snapshot.attributes)
        with self._lock:
            with self.transaction():
                row = self._conn.execute(
                    "SELECT payload_json FROM profile_snapshots "
                    "WHERE subject_id = ? AND version = ?",
                    (snapshot.subject_id, snapshot.version),
                ).fetchone()
                if row is not None:
                    existing = _canonical_json(
                        json.loads(cast(str, row["payload_json"]))
                    )
                    if existing != payload:
                        raise Conflict(
                            f"profile snapshot {snapshot.subject_id!r} "
                            f"v{snapshot.version} already stored with a different payload"
                        )
                    return
                self._conn.execute(
                    "INSERT INTO profile_snapshots "
                    "(subject_id, version, payload_json, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        snapshot.subject_id,
                        snapshot.version,
                        payload,
                        utc_to_text(snapshot.updated_at),
                    ),
                )

    # --- EventRepository --------------------------------------------------

    def append_event(self, event: EventEnvelope, *, idempotency_key: str) -> None:
        with self._lock:
            if self._tx_depth:
                self._append_event_locked(event, idempotency_key)
            else:
                with self.transaction():
                    self._append_event_locked(event, idempotency_key)

    def get_event(self, event_id: str) -> EventEnvelope | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_EVENT_COLUMNS} FROM events WHERE id = ?",
                (event_id,),
            ).fetchone()
            if row is None:
                return None
            return self._event_from_row(row)

    # --- batch ------------------------------------------------------------

    def save_many(self, items: Iterable[tuple[MemoryRecord, str]]) -> int:
        """Write ``(memory, idempotency_key)`` pairs as one transaction.

        Returns the number of newly inserted rows (idempotent replays are 0).
        Any failure rolls the whole batch back and raises
        :class:`BatchWriteError` with the failing index and record id.
        """
        inserted = 0
        with self.transaction():
            for index, (memory, idempotency_key) in enumerate(items):
                try:
                    if self._save_memory_locked(memory, idempotency_key):
                        inserted += 1
                except CyreneError as exc:
                    raise BatchWriteError(
                        index=index,
                        record_id=memory.record_id,
                        reason=exc.message,
                    ) from exc
                except sqlite3.Error as exc:
                    raise BatchWriteError(
                        index=index,
                        record_id=memory.record_id,
                        reason=str(exc),
                    ) from exc
        return inserted

    # --- read helpers used by the importer's reconciliation ----------------

    def count_memories(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()
        return int(row[0])

    def count_events(self) -> int:
        """Row count of the append-only event log."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM events").fetchone()
        return int(row[0])

    def stored_event_idempotency_keys(self) -> set[str]:
        """Idempotency keys already present in the event log."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT idempotency_key FROM events"
            ).fetchall()
        return {cast(str, row[0]) for row in rows}

    def stored_idempotency_keys(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT idempotency_key FROM memories"
            ).fetchall()
        return {cast(str, row[0]) for row in rows}

    def summarize_keys(
        self, idempotency_keys: Sequence[str]
    ) -> tuple[set[str], set[str], dict[str, int], set[str]]:
        """Return stored keys, content hashes, per-source counts and memory ids.

        Only rows matching ``idempotency_keys`` are inspected, so a target
        database that already holds unrelated memories does not skew the
        reconciliation. ``source_system`` is the import's ``source_table``.
        """
        stored: set[str] = set()
        hashes: set[str] = set()
        pairs: set[tuple[str, str]] = set()
        memory_ids: set[str] = set()
        unique = tuple(dict.fromkeys(idempotency_keys))
        with self._lock:
            for start in range(0, len(unique), 500):
                chunk = unique[start : start + 500]
                marks = ",".join("?" for _ in chunk)
                rows = self._conn.execute(
                    "SELECT m.id, m.idempotency_key, m.content_sha256, "
                    "r.source_system FROM memories AS m "
                    "LEFT JOIN source_refs AS r ON r.memory_id = m.id "
                    f"WHERE m.idempotency_key IN ({marks})",
                    chunk,
                ).fetchall()
                for row in rows:
                    key = cast(str, row["idempotency_key"])
                    stored.add(key)
                    hashes.add(cast(str, row["content_sha256"]))
                    memory_id = cast(str, row["id"])
                    memory_ids.add(memory_id)
                    source = cast(str | None, row["source_system"])
                    if source is not None:
                        pairs.add((source, memory_id))
        counts: dict[str, int] = {}
        for source, _ in pairs:
            counts[source] = counts.get(source, 0) + 1
        return stored, hashes, counts, memory_ids

    # --- internals --------------------------------------------------------

    def _save_memory_locked(self, memory: MemoryRecord, idempotency_key: str) -> bool:
        row = self._conn.execute(
            "SELECT id FROM memories WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if row is not None:
            existing = self._load_memory(cast(str, row["id"]))
            if _memory_fingerprint(existing) != _memory_fingerprint(memory):
                raise Conflict(
                    f"idempotency key {idempotency_key!r} reused with a different payload"
                )
            return False

        row = self._conn.execute(
            "SELECT id FROM memories WHERE id = ?", (memory.record_id,)
        ).fetchone()
        if row is not None:
            existing = self._load_memory(memory.record_id)
            if _memory_fingerprint(existing) != _memory_fingerprint(memory):
                raise Conflict(
                    f"memory id {memory.record_id!r} already stored "
                    "with a different payload"
                )
            return False

        self._conn.execute(
            "INSERT INTO memories (id, subject_id, kind, content, importance, "
            "created_at, superseded_by, idempotency_key, content_sha256, "
            "confidence, valid_from, valid_to, metadata_json) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                memory.record_id,
                memory.subject_id,
                memory.kind.value,
                memory.content,
                utc_to_text(memory.created_at),
                memory.superseded_by,
                idempotency_key,
                hashlib.sha256(memory.content.encode()).hexdigest(),
                memory.confidence,
                _optional_text(memory.valid_from),
                _optional_text(memory.valid_to),
                _canonical_json(memory.metadata),
            ),
        )
        for ref in memory.source_refs:
            self._conn.execute(
                "INSERT OR IGNORE INTO source_refs "
                "(memory_id, source_system, source_id, content_hash, "
                "session_id, message_id) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    memory.record_id,
                    ref.source_system,
                    ref.source_id,
                    ref.content_hash,
                    ref.session_id,
                    ref.message_id,
                ),
            )
        return True

    def _append_event_locked(self, event: EventEnvelope, idempotency_key: str) -> bool:
        row = self._conn.execute(
            "SELECT id FROM events WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if row is not None:
            existing = self._load_event(cast(str, row["id"]))
            if _event_fingerprint(existing) != _event_fingerprint(event):
                raise Conflict(
                    f"idempotency key {idempotency_key!r} reused with a different payload"
                )
            return False

        row = self._conn.execute(
            "SELECT id FROM events WHERE id = ?", (event.event_id,)
        ).fetchone()
        if row is not None:
            existing = self._load_event(event.event_id)
            if _event_fingerprint(existing) != _event_fingerprint(event):
                raise Conflict(
                    f"event id {event.event_id!r} already stored "
                    "with a different payload"
                )
            return False

        first = event.source_refs[0] if event.source_refs else None
        self._conn.execute(
            "INSERT INTO events (id, subject_id, kind, content, occurred_at, "
            "source_system, source_id, idempotency_key, created_at, "
            "payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.event_id,
                event.subject_id,
                event.event_type,
                _event_content(event),
                utc_to_text(event.occurred_at),
                first.source_system if first is not None else None,
                first.source_id if first is not None else None,
                idempotency_key,
                utc_to_text(event.recorded_at),
                _canonical_json(event.payload),
            ),
        )
        for ref in event.source_refs:
            self._conn.execute(
                "INSERT OR IGNORE INTO event_source_refs "
                "(event_id, source_system, source_id, content_hash, "
                "session_id, message_id) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    ref.source_system,
                    ref.source_id,
                    ref.content_hash,
                    ref.session_id,
                    ref.message_id,
                ),
            )
        return True

    def _load_memory(self, record_id: str) -> MemoryRecord:
        row = self._conn.execute(
            f"SELECT {_MEMORY_COLUMNS} FROM memories WHERE id = ?",
            (record_id,),
        ).fetchone()
        if row is None:  # pragma: no cover - callers only pass ids they just read
            raise StorageError(
                f"memory {record_id!r} disappeared inside a transaction",
                retryable=True,
            )
        return self._memory_from_row(row)

    def _memory_from_row(self, row: sqlite3.Row) -> MemoryRecord:
        record_id = cast(str, row["id"])
        refs = self._refs_for("source_refs", "memory_id", record_id)
        return MemoryRecord(
            record_id=record_id,
            subject_id=cast(str, row["subject_id"]),
            kind=MemoryKind(cast(str, row["kind"])),
            content=cast(str, row["content"]),
            created_at=utc_from_text(cast(str, row["created_at"])),
            source_refs=refs,
            confidence=cast(float, row["confidence"]),
            valid_from=_optional_utc(cast(str | None, row["valid_from"])),
            valid_to=_optional_utc(cast(str | None, row["valid_to"])),
            superseded_by=cast(str | None, row["superseded_by"]),
            metadata=cast(dict[str, Any], json.loads(cast(str, row["metadata_json"]))),
        )

    def _load_event(self, event_id: str) -> EventEnvelope:
        row = self._conn.execute(
            f"SELECT {_EVENT_COLUMNS} FROM events WHERE id = ?",
            (event_id,),
        ).fetchone()
        if row is None:  # pragma: no cover - callers only pass ids they just read
            raise StorageError(
                f"event {event_id!r} disappeared inside a transaction",
                retryable=True,
            )
        return self._event_from_row(row)

    def _event_from_row(self, row: sqlite3.Row) -> EventEnvelope:
        event_id = cast(str, row["id"])
        refs = self._refs_for("event_source_refs", "event_id", event_id)
        return EventEnvelope(
            event_id=event_id,
            subject_id=cast(str, row["subject_id"]),
            event_type=cast(str, row["kind"]),
            occurred_at=utc_from_text(cast(str, row["occurred_at"])),
            recorded_at=utc_from_text(cast(str, row["created_at"])),
            source_refs=refs,
            payload=redact_payload(
                cast(dict[str, Any], json.loads(cast(str, row["payload_json"])))
            ),
        )

    def _refs_for(self, table: str, key_column: str, key: str) -> tuple[SourceRef, ...]:
        rows = self._conn.execute(
            f"SELECT {_REF_COLUMNS} FROM {table} WHERE {key_column} = ? "
            "ORDER BY rowid",
            (key,),
        ).fetchall()
        return tuple(
            SourceRef(
                source_system=cast(str, row["source_system"]),
                source_id=cast(str, row["source_id"]),
                content_hash=cast(str | None, row["content_hash"]),
                session_id=cast(str | None, row["session_id"]),
                message_id=cast(str | None, row["message_id"]),
            )
            for row in rows
        )


# --- value conversion -----------------------------------------------------


def utc_to_text(value: datetime) -> str:
    """Render an aware datetime as UTC ISO8601 ending in ``Z``."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def utc_from_text(value: str) -> datetime:
    """Parse a stored ISO8601 string back into an aware UTC datetime."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise StorageError(f"stored timestamp {value!r} is not timezone-aware")
    return parsed.astimezone(UTC)


def _optional_text(value: datetime | None) -> str | None:
    return None if value is None else utc_to_text(value)


def _optional_utc(value: str | None) -> datetime | None:
    return None if value is None else utc_from_text(value)


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _ref_payload(ref: SourceRef) -> dict[str, str | None]:
    return {
        "source_system": ref.source_system,
        "source_id": ref.source_id,
        "content_hash": ref.content_hash,
        "session_id": ref.session_id,
        "message_id": ref.message_id,
    }


def _memory_fingerprint(memory: MemoryRecord) -> str:
    """Canonical payload digest used to decide replay vs conflict.

    Comparing dataclasses directly would trip on JSON-normalised values (a
    tuple in ``metadata`` comes back as a list). Canonical JSON makes the
    comparison about meaning, not Python container types.
    """
    payload = {
        "record_id": memory.record_id,
        "subject_id": memory.subject_id,
        "kind": memory.kind.value,
        "content": memory.content,
        "created_at": utc_to_text(memory.created_at),
        "source_refs": [_ref_payload(ref) for ref in memory.source_refs],
        "confidence": memory.confidence,
        "valid_from": _optional_text(memory.valid_from),
        "valid_to": _optional_text(memory.valid_to),
        "superseded_by": memory.superseded_by,
        "metadata": memory.metadata,
    }
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


def _event_fingerprint(event: EventEnvelope) -> str:
    payload = {
        "event_id": event.event_id,
        "subject_id": event.subject_id,
        "event_type": event.event_type,
        "occurred_at": utc_to_text(event.occurred_at),
        "recorded_at": utc_to_text(event.recorded_at),
        "source_refs": [_ref_payload(ref) for ref in event.source_refs],
        "payload": event.payload,
    }
    return hashlib.sha256(_canonical_json(payload).encode()).hexdigest()


def _event_content(event: EventEnvelope) -> str:
    for key in ("content", "text", "message"):
        value = event.payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""
