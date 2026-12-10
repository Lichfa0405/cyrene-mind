"""SQLite-adapter specific tests: pragmas, schema, batch diagnostics, threads.

Behaviour shared with the fakes is covered by ``test_store_contract.py``; this
module only asserts the properties that only a real database can have.
"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from cyrene_mind.adapters.sqlite_schema import CURRENT_SCHEMA_VERSION
from cyrene_mind.adapters.sqlite_store import BatchWriteError, SQLiteStore
from cyrene_mind.domain.models import (
    MemoryKind,
    MemoryRecord,
    ProfileSnapshot,
    RecallQuery,
    SourceRef,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _memory(record_id: str, *, content: str | None = None) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id="cyrene",
        kind=MemoryKind.SEMANTIC,
        content=content or f"content for {record_id}",
        created_at=NOW,
        source_refs=(SourceRef("chat_jsonl", record_id),),
    )


def test_wal_busy_timeout_and_foreign_keys_are_enabled(tmp_path):
    store = SQLiteStore(tmp_path / "pragmas.db")
    try:
        assert store.journal_mode == "wal"
        assert store.busy_timeout_ms == 10_000
        assert store.foreign_keys_enabled is True
        assert store.schema_version == CURRENT_SCHEMA_VERSION
    finally:
        store.close()


def test_explicit_busy_timeout_overrides_the_default(tmp_path):
    store = SQLiteStore(tmp_path / "timeout.db", busy_timeout_ms=2_500)
    try:
        assert store.busy_timeout_ms == 2_500
    finally:
        store.close()


def test_all_required_tables_and_indexes_exist(tmp_path):
    path = tmp_path / "schema.db"
    store = SQLiteStore(path)
    store.close()

    conn = sqlite3.connect(path)
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
    finally:
        conn.close()

    assert {
        "events",
        "memories",
        "profile_snapshots",
        "schema_version",
        "source_refs",
    } <= tables
    assert {
        "idx_memories_subject_created",
        "idx_events_subject_occurred",
        "idx_memories_content_sha",
    } <= indexes


def test_timestamps_are_stored_as_utc_z_strings(tmp_path):
    path = tmp_path / "time.db"
    store = SQLiteStore(path)
    store.save_memory(_memory("mem-time"), idempotency_key="k-time")
    store.close()

    conn = sqlite3.connect(path)
    try:
        created_at = conn.execute(
            "SELECT created_at FROM memories WHERE id = 'mem-time'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert isinstance(created_at, str)
    assert created_at.endswith("Z")
    assert created_at == "2026-12-03T12:00:00Z"


def test_save_many_reports_the_failing_index_and_record(tmp_path, make_memory):
    store = SQLiteStore(tmp_path / "batch.db")
    try:
        store.save_memory(make_memory(record_id="mem-seed"), idempotency_key="seed")
        batch = [
            (make_memory(record_id="mem-a"), "key-a"),
            (make_memory(record_id="mem-b", content="different"), "seed"),
        ]

        with pytest.raises(BatchWriteError) as excinfo:
            store.save_many(batch)

        error = excinfo.value
        assert error.index == 1
        assert error.record_id == "mem-b"
        assert "reused with a different payload" in error.reason
        assert store.count_memories() == 1
    finally:
        store.close()


def test_profile_snapshot_round_trip_returns_latest_version(tmp_path):
    store = SQLiteStore(tmp_path / "profile.db")
    try:
        older = ProfileSnapshot(
            subject_id="cyrene", version=1, attributes={"tone": "calm"}, updated_at=NOW
        )
        newer = ProfileSnapshot(
            subject_id="cyrene",
            version=2,
            attributes={"tone": "warm", "language": "zh"},
            updated_at=NOW,
        )
        store.save_profile(older)
        store.save_profile(newer)

        assert store.get_profile("cyrene") == newer
        assert store.get_profile("someone-else") is None
    finally:
        store.close()


def test_events_have_no_update_or_delete_surface(tmp_path):
    store = SQLiteStore(tmp_path / "append-only.db")
    try:
        assert not hasattr(store, "update_event")
        assert not hasattr(store, "delete_event")
    finally:
        store.close()


def test_concurrent_writers_serialise_instead_of_failing(tmp_path):
    store = SQLiteStore(tmp_path / "threads.db")
    try:

        def write(index: int) -> None:
            store.save_memory(
                _memory(f"mem-{index:03d}"),
                idempotency_key=f"key-{index:03d}",
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(write, range(80)))

        assert store.count_memories() == 80
        hits = store.recall(RecallQuery(subject_id="cyrene", query="", limit=100))
        assert len(hits) == 80
    finally:
        store.close()
