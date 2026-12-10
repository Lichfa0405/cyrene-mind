"""Issue #8 acceptance: offline L0 profile projection in a temporary SQLite DB.

The suite pins the four delivery checks:

* two subjects with the same key and the same local source id stay isolated;
* repeating the same input grows neither the version nor the row count, while a
  real revision adds a version and keeps the old one traceable;
* late old values do not overwrite the current value, same-time/identity and
  same-version conflicts are locatable and never written, and a failing write
  rolls the subject's batch back;
* a legacy flat snapshot still reads through ``get_profile`` and the projected
  entries keep their source fields.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.profile_projection import (
    ENTRY_SCHEMA,
    FindingKind,
    L0ProfileRow,
    ProfileProjectionError,
    apply_subject,
    parse_row,
)
from cyrene_mind.domain.models import ProfileSnapshot
from cyrene_mind.errors import Conflict, StorageError

NOW = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)
REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "tools" / "l0_profile_projection.py"


def _row(
    *,
    subject_id: str = "s1",
    key: str = "tone",
    value: str = "calm",
    updated_at: datetime | None = NOW,
    source_pk: str = "1",
    category: str | None = "preference",
    line_no: int = 1,
) -> L0ProfileRow:
    return L0ProfileRow(
        subject_id=subject_id,
        key=key,
        value=value,
        category=category,
        source_table="l0_profile",
        source_pk=source_pk,
        updated_at=updated_at,
        line_no=line_no,
    )


def _entry(
    snapshot: ProfileSnapshot, key: str, category: str | None = "preference"
) -> dict[str, object]:
    attr_key = key if category is None else f"{category}:{key}"
    raw = snapshot.attributes[attr_key]
    assert isinstance(raw, dict)
    return raw


def _seed_legacy_snapshot(path: Path, subject_id: str = "s1") -> None:
    store = SQLiteStore(path)
    store.close()
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO profile_snapshots "
            "(subject_id, version, payload_json, created_at) VALUES (?, ?, ?, ?)",
            (subject_id, 1, '{"tone":"calm"}', "2026-12-01T00:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()


# --- 1. subject isolation --------------------------------------------------


def test_two_subjects_with_same_key_and_source_id_are_isolated(tmp_path):
    store = SQLiteStore(tmp_path / "isolated.db")
    try:
        left = apply_subject(
            store, "alice", [_row(subject_id="alice", value="left", source_pk="7")]
        )
        right = apply_subject(
            store, "bob", [_row(subject_id="bob", value="right", source_pk="7")]
        )

        assert left.new_version == 1
        assert right.new_version == 1

        alice = store.get_profile("alice")
        bob = store.get_profile("bob")
        assert alice is not None and bob is not None
        assert _entry(alice, "tone")["value"] == "left"
        assert _entry(bob, "tone")["value"] == "right"
        # The same local source id is allowed to exist under both subjects.
        assert _entry(alice, "tone")["source_pk"] == "7"
        assert _entry(bob, "tone")["source_pk"] == "7"
        assert [snapshot.version for snapshot in store.get_profile_history("alice")] == [1]
        assert [snapshot.version for snapshot in store.get_profile_history("bob")] == [1]
    finally:
        store.close()


def test_missing_subject_and_invalid_time_are_reported(tmp_path):
    with pytest.raises(ProfileProjectionError) as missing_subject:
        parse_row(
            {"source_table": "l0_profile", "source_pk": "1", "key": "tone", "value": "x"},
            line_no=3,
            source_table="l0_profile",
        )
    assert "missing subject_id/user_id" in missing_subject.value.message
    assert missing_subject.value.line_no == 3

    with pytest.raises(ProfileProjectionError) as invalid_time:
        parse_row(
            {
                "source_table": "l0_profile",
                "user_id": "s1",
                "source_pk": "1",
                "key": "tone",
                "value": "x",
                "updated_at": "not-a-time",
            },
            line_no=4,
            source_table="l0_profile",
        )
    assert "not a timestamp" in invalid_time.value.message
    assert invalid_time.value.subject_id == "s1"
    assert invalid_time.value.key == "tone"

    with pytest.raises(ProfileProjectionError) as wrong_table:
        parse_row(
            {
                "source_table": "event_stream",
                "user_id": "s1",
                "source_pk": "1",
                "key": "tone",
                "value": "x",
            },
            line_no=5,
            source_table="l0_profile",
        )
    assert "unexpected source_table" in wrong_table.value.message


def test_extractor_content_shape_is_accepted():
    # ``s3_22_extract.py`` maps the plugin's ``value`` column to ``content``.
    parsed = parse_row(
        {
            "source_table": "l0_profile",
            "source_pk": "130",
            "user_id": "alice",
            "category": "preference",
            "key": "tone",
            "content": "concise",
            "content_sha256": "abc123",
            "updated_at": 1765000000,
        },
        line_no=1,
        source_table="l0_profile",
    )
    assert parsed.value == "concise"
    assert parsed.category == "preference"
    assert parsed.updated_at is not None


def test_value_and_content_that_disagree_are_rejected():
    with pytest.raises(ProfileProjectionError) as excinfo:
        parse_row(
            {
                "source_table": "l0_profile",
                "source_pk": "1",
                "user_id": "alice",
                "key": "tone",
                "value": "calm",
                "content": "warm",
            },
            line_no=1,
            source_table="l0_profile",
        )
    assert "value and content disagree" in excinfo.value.message


def test_value_and_content_that_agree_are_accepted():
    parsed = parse_row(
        {
            "source_table": "l0_profile",
            "source_pk": "1",
            "user_id": "alice",
            "key": "tone",
            "value": "calm",
            "content": "calm",
        },
        line_no=1,
        source_table="l0_profile",
    )
    assert parsed.value == "calm"


# --- 2. re-run stability, revisions, late old values -----------------------


def test_repeating_the_same_input_does_not_grow_version_or_rows(tmp_path):
    store = SQLiteStore(tmp_path / "repeat.db")
    try:
        rows = [
            _row(key="tone", value="calm", source_pk="1"),
            _row(key="lang", value="zh", source_pk="2", line_no=2),
        ]
        first = apply_subject(store, "s1", rows)
        rows_after_first = len(store.get_profile_history("s1"))
        second = apply_subject(store, "s1", rows)

        assert first.new_version == 1
        assert second.new_version is None
        assert rows_after_first == 1
        assert len(store.get_profile_history("s1")) == 1
        assert store.get_profile("s1") == store.get_profile_history("s1")[0]
    finally:
        store.close()


def test_new_revision_adds_a_version_and_old_version_stays_traceable(tmp_path):
    store = SQLiteStore(tmp_path / "revision.db")
    try:
        older = _row(value="calm", source_pk="1")
        newer = _row(
            value="warm",
            source_pk="2",
            updated_at=NOW + timedelta(hours=1),
            line_no=2,
        )
        first = apply_subject(store, "s1", [older])
        second = apply_subject(store, "s1", [newer])

        assert first.new_version == 1
        assert second.new_version == 2
        history = store.get_profile_history("s1")
        assert [snapshot.version for snapshot in history] == [1, 2]
        assert _entry(history[0], "tone")["value"] == "calm"
        assert _entry(history[1], "tone")["value"] == "warm"
        assert store.get_profile("s1") == history[-1]
    finally:
        store.close()


def test_late_older_value_does_not_overwrite_the_current_value(tmp_path):
    store = SQLiteStore(tmp_path / "late.db")
    try:
        apply_subject(store, "s1", [_row(value="calm")])
        apply_subject(
            store,
            "s1",
            [_row(value="warm", updated_at=NOW + timedelta(hours=2), source_pk="2")],
        )

        late = apply_subject(
            store,
            "s1",
            [_row(value="older", updated_at=NOW + timedelta(hours=1), source_pk="3")],
        )

        assert late.new_version is None
        assert late.counts()[FindingKind.STALE.value] == 1
        current = store.get_profile("s1")
        assert current is not None
        assert _entry(current, "tone")["value"] == "warm"
        assert len(store.get_profile_history("s1")) == 2
    finally:
        store.close()


def test_later_same_value_observation_blocks_a_late_different_value(tmp_path):
    # A@t1 -> A@t3 -> B@t2: the t3 observation of the same value is the latest
    # evidence, so the late t2 value must not overwrite A.
    store = SQLiteStore(tmp_path / "observed.db")
    t1 = NOW
    t2 = NOW + timedelta(hours=1)
    t3 = NOW + timedelta(hours=2)
    try:
        apply_subject(store, "s1", [_row(value="A", updated_at=t1, source_pk="1")])
        observed = apply_subject(
            store, "s1", [_row(value="A", updated_at=t3, source_pk="2", line_no=2)]
        )
        late = apply_subject(
            store, "s1", [_row(value="B", updated_at=t2, source_pk="3", line_no=3)]
        )

        assert observed.new_version == 2
        assert observed.counts()[FindingKind.OBSERVED.value] == 1
        assert late.new_version is None
        assert late.counts()[FindingKind.STALE.value] == 1

        current = store.get_profile("s1")
        assert current is not None
        assert _entry(current, "tone")["value"] == "A"
        assert _entry(current, "tone")["updated_at"] == "2026-12-06T10:00:00Z"
        assert [snapshot.version for snapshot in store.get_profile_history("s1")] == [1, 2]
    finally:
        store.close()


def test_same_key_with_different_categories_are_separate_entries(tmp_path):
    store = SQLiteStore(tmp_path / "categories.db")
    try:
        first = apply_subject(
            store,
            "s1",
            [
                _row(category="preference", value="calm", source_pk="1"),
                _row(category="identity", value="formal", source_pk="2", line_no=2),
            ],
        )
        assert first.new_version == 1
        assert first.counts()[FindingKind.ADDED.value] == 2
        assert first.counts().get(FindingKind.CONFLICT.value, 0) == 0

        current = store.get_profile("s1")
        assert current is not None
        assert set(current.attributes) == {"preference:tone", "identity:tone"}
        assert _entry(current, "tone", category="preference")["value"] == "calm"
        assert _entry(current, "tone", category="identity")["value"] == "formal"

        revised = apply_subject(
            store,
            "s1",
            [
                _row(
                    category="preference",
                    value="concise",
                    updated_at=NOW + timedelta(hours=1),
                    source_pk="3",
                )
            ],
        )
        assert revised.new_version == 2
        current = store.get_profile("s1")
        assert current is not None
        assert _entry(current, "tone", category="preference")["value"] == "concise"
        assert _entry(current, "tone", category="identity")["value"] == "formal"
    finally:
        store.close()


def test_same_time_different_values_is_a_conflict_and_is_not_written(tmp_path):
    store = SQLiteStore(tmp_path / "same-time.db")
    try:
        apply_subject(store, "s1", [_row(value="calm")])
        instant = NOW + timedelta(hours=1)
        result = apply_subject(
            store,
            "s1",
            [
                _row(value="warm", updated_at=instant, source_pk="2"),
                _row(value="hot", updated_at=instant, source_pk="3", line_no=2),
            ],
        )

        assert result.new_version is None
        assert result.counts()[FindingKind.CONFLICT.value] == 1
        current = store.get_profile("s1")
        assert current is not None
        assert _entry(current, "tone")["value"] == "calm"
        assert len(store.get_profile_history("s1")) == 1
    finally:
        store.close()


def test_initial_batch_with_same_time_conflict_writes_nothing(tmp_path):
    store = SQLiteStore(tmp_path / "initial-conflict.db")
    try:
        result = apply_subject(
            store,
            "s1",
            [
                _row(value="left", updated_at=NOW, source_pk="1"),
                _row(value="right", updated_at=NOW, source_pk="2", line_no=2),
            ],
        )

        assert result.new_version is None
        assert result.counts()[FindingKind.CONFLICT.value] == 1
        assert store.get_profile("s1") is None
        assert store.get_profile_history("s1") == ()
    finally:
        store.close()


def test_new_entry_without_time_is_reported_and_not_written(tmp_path):
    store = SQLiteStore(tmp_path / "new-without-time.db")
    try:
        result = apply_subject(store, "s1", [_row(value="calm", updated_at=None)])

        assert result.new_version is None
        assert result.counts()[FindingKind.ERROR.value] == 1
        assert store.get_profile("s1") is None
    finally:
        store.close()


def test_missing_time_with_a_different_value_is_a_conflict(tmp_path):
    store = SQLiteStore(tmp_path / "missing-time.db")
    try:
        apply_subject(store, "s1", [_row(value="calm")])
        result = apply_subject(store, "s1", [_row(value="warm", updated_at=None)])

        assert result.new_version is None
        assert result.counts()[FindingKind.CONFLICT.value] == 1
        current = store.get_profile("s1")
        assert current is not None
        assert _entry(current, "tone")["value"] == "calm"
    finally:
        store.close()


# --- 3. same-version conflict and transaction scope ------------------------


def test_same_version_with_a_different_payload_is_rejected(tmp_path):
    store = SQLiteStore(tmp_path / "version-conflict.db")
    try:
        original = ProfileSnapshot(
            subject_id="s1", version=1, attributes={"tone": "calm"}, updated_at=NOW
        )
        store.save_profile(original)
        # Replaying the exact payload is a no-op, not a conflict.
        store.save_profile(original)

        with pytest.raises(Conflict):
            store.save_profile(
                ProfileSnapshot(
                    subject_id="s1",
                    version=1,
                    attributes={"tone": "warm"},
                    updated_at=NOW,
                )
            )

        assert store.get_profile("s1") == original
        assert len(store.get_profile_history("s1")) == 1
    finally:
        store.close()


def test_failing_write_rolls_back_the_subject_batch(tmp_path, monkeypatch):
    store = SQLiteStore(tmp_path / "rollback.db")
    try:
        original_save = store.save_profile

        def save_then_fail(snapshot: ProfileSnapshot) -> None:
            original_save(snapshot)
            raise StorageError("boom after insert")

        monkeypatch.setattr(store, "save_profile", save_then_fail)
        with pytest.raises(StorageError):
            apply_subject(
                store,
                "s1",
                [_row(key="tone", value="calm"), _row(key="lang", value="zh", line_no=2)],
            )

        # The whole subject transaction rolled back: no half snapshot.
        assert store.get_profile("s1") is None
        assert store.get_profile_history("s1") == ()
    finally:
        store.close()


# --- 4. legacy read path and source fields ---------------------------------


def test_legacy_flat_snapshot_is_still_readable(tmp_path):
    path = tmp_path / "legacy.db"
    _seed_legacy_snapshot(path)
    store = SQLiteStore(path)
    try:
        legacy = store.get_profile("s1")
        assert legacy is not None
        assert legacy.attributes == {"tone": "calm"}
        assert legacy.version == 1

        # A no-category row addresses the legacy bare key directly.
        unchanged = apply_subject(
            store, "s1", [_row(value="calm", updated_at=NOW, category=None)]
        )
        assert unchanged.new_version is None
        assert len(store.get_profile_history("s1")) == 1

        # A legacy value has no verifiable time, so a different value cannot be
        # ordered against it and must not silently overwrite it.
        conflicting = apply_subject(
            store, "s1", [_row(value="warm", updated_at=NOW, category=None)]
        )
        assert conflicting.new_version is None
        assert conflicting.counts()[FindingKind.CONFLICT.value] == 1
        current = store.get_profile("s1")
        assert current is not None
        assert current.attributes == {"tone": "calm"}
    finally:
        store.close()


def test_legacy_flat_key_same_value_is_promoted_with_category(tmp_path):
    path = tmp_path / "legacy-promote.db"
    _seed_legacy_snapshot(path)
    store = SQLiteStore(path)
    try:
        result = apply_subject(
            store,
            "s1",
            [_row(category="preference", value="calm", updated_at=NOW)],
        )

        assert result.new_version == 2
        assert result.counts()[FindingKind.PROMOTED.value] == 1
        current = store.get_profile("s1")
        assert current is not None
        assert set(current.attributes) == {"preference:tone"}
        assert _entry(current, "tone")["value"] == "calm"
        history = store.get_profile_history("s1")
        assert history[0].attributes == {"tone": "calm"}
    finally:
        store.close()


def test_legacy_flat_key_different_value_is_a_conflict(tmp_path):
    path = tmp_path / "legacy-different.db"
    _seed_legacy_snapshot(path)
    store = SQLiteStore(path)
    try:
        result = apply_subject(
            store,
            "s1",
            [_row(category="preference", value="concise", updated_at=NOW)],
        )

        assert result.new_version is None
        assert result.counts()[FindingKind.CONFLICT.value] == 1
        conflict = next(
            finding
            for finding in result.findings
            if finding.kind is FindingKind.CONFLICT
        )
        assert "legacy flat key" in conflict.detail
        current = store.get_profile("s1")
        assert current is not None
        assert current.attributes == {"tone": "calm"}
        assert "preference:tone" not in current.attributes
        assert len(store.get_profile_history("s1")) == 1
    finally:
        store.close()


def test_legacy_flat_key_with_multiple_categories_is_ambiguous(tmp_path):
    path = tmp_path / "legacy-ambiguous.db"
    _seed_legacy_snapshot(path)
    store = SQLiteStore(path)
    try:
        result = apply_subject(
            store,
            "s1",
            [
                _row(category="preference", value="calm", source_pk="2"),
                _row(
                    category="identity",
                    value="calm",
                    source_pk="3",
                    line_no=2,
                ),
            ],
        )

        assert result.new_version is None
        assert result.counts()[FindingKind.CONFLICT.value] == 2
        assert all(
            "cannot be uniquely mapped" in finding.detail
            for finding in result.findings
            if finding.kind is FindingKind.CONFLICT
        )
        current = store.get_profile("s1")
        assert current is not None
        assert current.attributes == {"tone": "calm"}
        assert set(current.attributes) == {"tone"}
    finally:
        store.close()


def test_legacy_flat_key_same_value_without_time_stays_legacy(tmp_path):
    path = tmp_path / "legacy-no-time.db"
    _seed_legacy_snapshot(path)
    store = SQLiteStore(path)
    try:
        result = apply_subject(
            store,
            "s1",
            [_row(category="preference", value="calm", updated_at=None)],
        )

        assert result.new_version is None
        assert result.counts()[FindingKind.UNCHANGED.value] == 1
        current = store.get_profile("s1")
        assert current is not None
        assert current.attributes == {"tone": "calm"}
    finally:
        store.close()


def test_projected_entries_keep_source_fields_readable_via_get_profile(tmp_path):
    store = SQLiteStore(tmp_path / "source-fields.db")
    try:
        apply_subject(
            store,
            "s1",
            [
                _row(
                    key="tone",
                    value="concise",
                    category="preference",
                    source_pk="130",
                    updated_at=NOW,
                )
            ],
        )
        snapshot = store.get_profile("s1")
        assert snapshot is not None
        entry = _entry(snapshot, "tone")
        assert entry["schema"] == ENTRY_SCHEMA
        assert entry["key"] == "tone"
        assert entry["value"] == "concise"
        assert entry["category"] == "preference"
        assert entry["source_table"] == "l0_profile"
        assert entry["source_pk"] == "130"
        assert entry["updated_at"] == "2026-12-06T08:00:00Z"
    finally:
        store.close()


# --- concurrency -----------------------------------------------------------


def test_concurrent_identical_projections_keep_one_version(tmp_path):
    path = tmp_path / "concurrent.db"
    # Create the schema and WAL once; concurrent first-open of a fresh file can
    # race on PRAGMA journal_mode before any busy handler is installed.
    seed = SQLiteStore(path)
    seed.close()
    rows = [_row(value="calm", source_pk="1")]

    def worker(_: int) -> int | None:
        store = SQLiteStore(path)
        try:
            return apply_subject(store, "s1", rows).new_version
        finally:
            store.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(worker, range(4)))

    store = SQLiteStore(path)
    try:
        assert sum(result is not None for result in results) == 1
        assert [snapshot.version for snapshot in store.get_profile_history("s1")] == [1]
    finally:
        store.close()


# --- CLI / reproducible drill ---------------------------------------------


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _db_state(path: Path) -> dict[str, object]:
    """Inspect tables, columns, schema version and journal mode read-only."""

    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        tables = tuple(
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        )
        columns = {
            table: tuple(
                str(row[1])
                for row in conn.execute(f'PRAGMA table_info("{table}")')
            )
            for table in tables
        }
        version: object = None
        if "schema_version" in tables:
            version = tuple(
                int(row[0])
                for row in conn.execute("SELECT version FROM schema_version")
            )
        journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        return {
            "tables": tables,
            "columns": columns,
            "schema_version": version,
            "journal": journal,
        }
    finally:
        conn.close()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _schema_objects(path: Path) -> tuple[tuple[str, str], ...]:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return tuple(
            (str(row[0]), str(row[1]))
            for row in conn.execute(
                "SELECT type, name FROM sqlite_master ORDER BY type, name"
            )
        )
    finally:
        conn.close()


def _seed_plugin_database(path: Path) -> None:
    """Create a synthetic plugin database with no Core identity."""

    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE l0_profile (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
                category TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
                confidence REAL DEFAULT 0.8, created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE memory_atoms (id TEXT PRIMARY KEY, content TEXT);
            """
        )
        conn.execute("INSERT INTO meta VALUES ('schema_version', '2')")
        conn.execute(
            "INSERT INTO l0_profile "
            "(user_id, category, key, value, created_at, updated_at) "
            "VALUES ('alice', 'preference', 'tone', 'calm', 1, 2)"
        )
        conn.execute("INSERT INTO memory_atoms VALUES ('a1', 'plugin data')")
        conn.commit()
    finally:
        conn.close()


def _seed_fake_current_version_database(path: Path) -> None:
    """Mimic schema_version=1 and profile_snapshots without the Core tables."""

    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE schema_version (version INTEGER NOT NULL);
            INSERT INTO schema_version VALUES (1);
            CREATE TABLE profile_snapshots (
                subject_id TEXT NOT NULL, version INTEGER NOT NULL,
                payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY (subject_id, version)
            );
            CREATE TABLE memories (id TEXT PRIMARY KEY);
            INSERT INTO profile_snapshots VALUES
                ('alice', 1, '{"preference:tone":"old"}',
                 '2026-12-01T00:00:00Z');
            """
        )
        conn.commit()
    finally:
        conn.close()


def _assert_untouched(
    path: Path, before_hash: str, before_state: dict[str, object], before_files: list[str]
) -> None:
    assert _sha256(path) == before_hash
    assert _db_state(path) == before_state
    assert sorted(item.name for item in path.parent.iterdir()) == before_files


def test_cli_write_refuses_a_plugin_database_without_touching_it(tmp_path):
    db_path = tmp_path / "cyrene_memory.db"
    _seed_plugin_database(db_path)
    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)
    before_hash = _sha256(db_path)
    before_state = _db_state(db_path)
    before_files = sorted(item.name for item in tmp_path.iterdir())
    assert "memories" not in before_state["tables"]

    result = _run_cli("--input", str(input_path), "--db", str(db_path), "--write")

    assert result.returncode == 2
    assert "unsupported target schema" in result.stderr
    assert "not a Core database" in result.stderr
    _assert_untouched(db_path, before_hash, before_state, before_files)

    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM l0_profile").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM memory_atoms").fetchone()[0] == 1
    finally:
        conn.close()


def test_cli_write_refuses_a_fake_current_version_database(tmp_path):
    db_path = tmp_path / "fake-core.db"
    _seed_fake_current_version_database(db_path)
    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)
    before_hash = _sha256(db_path)
    before_state = _db_state(db_path)
    before_files = sorted(item.name for item in tmp_path.iterdir())

    result = _run_cli("--input", str(input_path), "--db", str(db_path), "--write")

    assert result.returncode == 2
    assert "unsupported target schema" in result.stderr
    assert "not a Core database" in result.stderr
    assert "missing Core table(s)" in result.stderr
    _assert_untouched(db_path, before_hash, before_state, before_files)

    conn = sqlite3.connect(db_path)
    try:
        payload = conn.execute(
            "SELECT payload_json FROM profile_snapshots WHERE subject_id = 'alice'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert payload == '{"preference:tone":"old"}'


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE sqliteXnotes (id INTEGER PRIMARY KEY, note TEXT);"
        "INSERT INTO sqliteXnotes VALUES (1, 'keep');",
        "CREATE VIEW notes_view AS SELECT 1 AS id;",
    ],
)
def test_cli_write_does_not_treat_lookalike_table_or_view_only_db_as_empty(
    tmp_path, sql: str
):
    db_path = tmp_path / "not-empty.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()
    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)
    before_hash = _sha256(db_path)
    before_state = _db_state(db_path)
    before_objects = _schema_objects(db_path)
    before_files = sorted(item.name for item in tmp_path.iterdir())
    assert before_objects

    result = _run_cli("--input", str(input_path), "--db", str(db_path), "--write")

    assert result.returncode == 2
    assert "unsupported target schema" in result.stderr
    assert "not a Core database" in result.stderr
    _assert_untouched(db_path, before_hash, before_state, before_files)
    assert _schema_objects(db_path) == before_objects


def test_cli_write_accepts_a_real_core_database(tmp_path):
    db_path = tmp_path / "core.db"
    SQLiteStore(db_path).close()
    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)

    result = _run_cli("--input", str(input_path), "--db", str(db_path), "--write")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "target=v1" in result.stdout
    store = SQLiteStore(db_path)
    try:
        snapshot = store.get_profile("alice")
    finally:
        store.close()
    assert snapshot is not None
    assert _entry(snapshot, "tone")["value"] == "calm"


def test_cli_write_initialises_an_existing_empty_database(tmp_path):
    db_path = tmp_path / "empty.db"
    db_path.touch()
    assert db_path.stat().st_size == 0
    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)

    result = _run_cli("--input", str(input_path), "--db", str(db_path), "--write")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "target=empty" in result.stdout
    store = SQLiteStore(db_path)
    try:
        snapshot = store.get_profile("alice")
    finally:
        store.close()
    assert snapshot is not None


def test_cli_write_initialises_a_missing_target(tmp_path):
    db_path = tmp_path / "new-core.db"
    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)
    assert not db_path.exists()

    result = _run_cli("--input", str(input_path), "--db", str(db_path), "--write")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "target=created" in result.stdout
    assert db_path.exists()


def test_cli_dry_run_plans_and_write_is_repeatable(tmp_path):
    input_path = tmp_path / "rows.jsonl"
    db_path = tmp_path / "core.db"
    report_path = tmp_path / "report.json"
    _write_jsonl(
        input_path,
        [
            {
                "source_table": "l0_profile",
                "source_pk": "1",
                "user_id": "alice",
                "category": "preference",
                "key": "tone",
                "value": "calm",
                "updated_at": "2026-12-06T08:00:00Z",
            },
            {
                "source_table": "l0_profile",
                "source_pk": "2",
                "user_id": "bob",
                "category": "preference",
                "key": "tone",
                "value": "warm",
                "updated_at": "2026-12-06T09:00:00Z",
            },
        ],
    )

    dry = _run_cli("--input", str(input_path), "--db", str(db_path))
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert "target=missing" in dry.stdout
    assert "dry-run: no snapshot written" in dry.stdout
    assert "subject=alice" in dry.stdout and "subject=bob" in dry.stdout
    assert not db_path.exists()

    first = _run_cli(
        "--input", str(input_path), "--db", str(db_path), "--write",
        "--json", str(report_path),
    )
    assert first.returncode == 0, first.stdout + first.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert {subject["new_version"] for subject in report["subjects"]} == {1}
    assert all(subject["readback"]["ok"] for subject in report["subjects"])

    second = _run_cli(
        "--input", str(input_path), "--db", str(db_path), "--write",
        "--json", str(report_path),
    )
    assert second.returncode == 0, second.stdout + second.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert {subject["new_version"] for subject in report["subjects"]} == {None}

    conn = sqlite3.connect(db_path)
    try:
        counts = dict(
            conn.execute(
                "SELECT subject_id, COUNT(*) FROM profile_snapshots GROUP BY subject_id"
            ).fetchall()
        )
    finally:
        conn.close()
    assert counts == {"alice": 1, "bob": 1}


def _write_one_valid_row(path: Path) -> None:
    _write_jsonl(
        path,
        [
            {
                "source_table": "l0_profile",
                "source_pk": "1",
                "user_id": "alice",
                "category": "preference",
                "key": "tone",
                "value": "calm",
                "updated_at": "2026-12-06T08:00:00Z",
            }
        ],
    )


def test_cli_dry_run_does_not_create_a_missing_target(tmp_path):
    input_path = tmp_path / "rows.jsonl"
    db_path = tmp_path / "missing.db"
    _write_one_valid_row(input_path)

    result = _run_cli("--input", str(input_path), "--db", str(db_path))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "target=missing" in result.stdout
    assert not db_path.exists()
    assert not Path(str(db_path) + "-wal").exists()
    assert not Path(str(db_path) + "-shm").exists()


def test_cli_dry_run_does_not_create_sidecar_files_for_existing_db(tmp_path):
    db_path = tmp_path / "existing.db"
    store = SQLiteStore(db_path)
    store.close()
    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)
    before_files = {path.name for path in tmp_path.iterdir()}
    assert before_files == {db_path.name, input_path.name}

    result = _run_cli("--input", str(input_path), "--db", str(db_path))

    assert result.returncode == 0, result.stdout + result.stderr
    assert {path.name for path in tmp_path.iterdir()} == before_files


def test_cli_dry_run_preserves_existing_schema_and_journal_mode(tmp_path):
    db_path = tmp_path / "existing.db"
    store = SQLiteStore(db_path)
    store.close()
    before = _db_state(db_path)
    assert before["journal"] == "wal"

    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)
    result = _run_cli("--input", str(input_path), "--db", str(db_path))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "target=v1" in result.stdout
    assert _db_state(db_path) == before


def _seed_old_schema(path: Path, *, with_version: bool) -> None:
    conn = sqlite3.connect(path)
    try:
        if with_version:
            conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
            conn.execute("INSERT INTO schema_version (version) VALUES (0)")
        conn.execute(
            "CREATE TABLE profile_snapshots ("
            "subject_id TEXT, version INTEGER, payload_json TEXT, created_at TEXT)"
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("with_version", "expected"),
    [
        (True, "schema_version 0 is not supported"),
        (False, "no schema_version"),
    ],
)
def test_cli_dry_run_reports_unsupported_old_schema_without_migrating(
    tmp_path, with_version: bool, expected: str
):
    db_path = tmp_path / "old-schema.db"
    _seed_old_schema(db_path, with_version=with_version)
    before = _db_state(db_path)

    input_path = tmp_path / "rows.jsonl"
    _write_one_valid_row(input_path)
    result = _run_cli("--input", str(input_path), "--db", str(db_path))

    assert result.returncode == 2
    assert "unsupported target schema" in result.stderr
    assert expected in result.stderr
    assert _db_state(db_path) == before


def test_cli_reports_missing_subject_and_invalid_time(tmp_path):
    input_path = tmp_path / "bad.jsonl"
    db_path = tmp_path / "core.db"
    _write_jsonl(
        input_path,
        [
            {
                "source_table": "l0_profile",
                "source_pk": "1",
                "key": "tone",
                "value": "calm",
                "updated_at": "2026-12-06T08:00:00Z",
            },
            {
                "source_table": "l0_profile",
                "source_pk": "2",
                "user_id": "alice",
                "key": "tone",
                "value": "warm",
                "updated_at": "not-a-time",
            },
        ],
    )

    result = _run_cli("--input", str(input_path), "--db", str(db_path))
    assert result.returncode == 1
    assert "missing subject_id/user_id" in result.stdout + result.stderr
    assert "not a timestamp" in result.stdout + result.stderr


def _make_extractor_source(path: Path) -> None:
    """Create a source DB with the three tables the S3-22 extractor reads."""

    now = time.time()
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE event_stream (
                id TEXT, session TEXT, user_id TEXT, kind TEXT, role TEXT,
                content TEXT, sha256 TEXT, ref TEXT, source TEXT,
                created_at REAL
            );
            CREATE TABLE l2_events (
                id TEXT, user_id TEXT, event_time REAL, content TEXT,
                sentiment TEXT, tags TEXT, importance REAL, created_at REAL,
                emotion_note TEXT
            );
            CREATE TABLE l0_profile (
                id INTEGER, user_id TEXT, category TEXT, key TEXT, value TEXT,
                confidence REAL, created_at REAL, updated_at REAL
            );
            """
        )
        conn.execute(
            "INSERT INTO event_stream VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("e1", "sess", "alice", "chat", "user", "event text", "h1", "ref", "chat", now),
        )
        conn.execute(
            "INSERT INTO l2_events VALUES (?,?,?,?,?,?,?,?,?)",
            ("l2-1", "alice", now, "l2 text", "neutral", "", 0.5, now, ""),
        )
        conn.execute(
            "INSERT INTO l0_profile VALUES (?,?,?,?,?,?,?,?)",
            (1, "alice", "preference", "tone", "calm", 0.9, now - 100, now - 50),
        )
        conn.execute(
            "INSERT INTO l0_profile VALUES (?,?,?,?,?,?,?,?)",
            (2, "bob", "identity", "name", "Bob", 0.9, now - 100, now - 40),
        )
        conn.commit()
    finally:
        conn.close()


def test_real_extractor_output_projects_only_l0_rows(tmp_path):
    source_db = tmp_path / "source.db"
    out_dir = tmp_path / "extract"
    target_db = tmp_path / "core.db"
    report_path = tmp_path / "report.json"
    _make_extractor_source(source_db)

    extract = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools" / "s3_22_extract.py"),
            "--cyrene-db",
            str(source_db),
            "--days",
            "3650",
            "--limit",
            "10",
            "--write",
            "--out-dir",
            str(out_dir),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert extract.returncode == 0, extract.stdout + extract.stderr
    extract_file = out_dir / "s322_extract.jsonl"
    extracted = [
        json.loads(line)
        for line in extract_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert {row["source_table"] for row in extracted} == {
        "event_stream",
        "l2_events",
        "l0_profile",
    }
    l0_rows = [row for row in extracted if row["source_table"] == "l0_profile"]
    assert l0_rows and all("content" in row for row in l0_rows)
    assert all("value" not in row for row in l0_rows)

    projection = _run_cli(
        "--input",
        str(extract_file),
        "--db",
        str(target_db),
        "--write",
        "--json",
        str(report_path),
    )
    assert projection.returncode == 0, projection.stdout + projection.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["rows_skipped_other_sources"] == 2
    assert report["rows_rejected"] == 0
    assert {subject["subject_id"] for subject in report["subjects"]} == {"alice", "bob"}
    assert all(subject["readback"]["ok"] for subject in report["subjects"])

    store = SQLiteStore(target_db)
    try:
        alice = store.get_profile("alice")
        bob = store.get_profile("bob")
        assert alice is not None and bob is not None
        assert _entry(alice, "tone")["value"] == "calm"
        assert _entry(bob, "name", category="identity")["value"] == "Bob"
        assert _entry(alice, "tone")["source_table"] == "l0_profile"
        assert _entry(alice, "tone")["source_pk"] == "1"
    finally:
        store.close()
