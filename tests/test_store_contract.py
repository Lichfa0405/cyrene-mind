"""One contract suite, two implementations: fakes and SQLite (S3-23).

The dispatch is explicit that testing only the real adapter would let the fakes
drift, while every upper-layer test still runs against the fakes. Every test in
this module is therefore parameterised over both stores; the two SQLite-only
properties (persistence across reopen and the schema-version gate) live at the
bottom and say so in their names.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from cyrene_mind.adapters.fakes import FakeEventRepository, FakeMemoryRepository
from cyrene_mind.adapters.sqlite_schema import SchemaVersionError
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import MemoryKind, RecallQuery, SourceRef
from cyrene_mind.errors import Conflict, CyreneError

NOW = datetime(2026, 12, 3, 12, 0, 0, 123456, tzinfo=UTC)


@pytest.fixture(params=["fake", "sqlite"])
def repos(request, tmp_path):
    """Yield ``(memory_repo, event_repo)`` for each implementation.

    For SQLite both ports are served by one :class:`SQLiteStore`; for the fake
    they are two separate in-memory objects.
    """
    if request.param == "fake":
        yield FakeMemoryRepository(), FakeEventRepository()
        return
    store = SQLiteStore(tmp_path / "contract.db")
    try:
        yield store, store
    finally:
        store.close()


def _recall_all(memories, *, subject_id: str = "cyrene", limit: int = 50):
    return memories.recall(RecallQuery(subject_id=subject_id, query="", limit=limit))


# --- memory round-trip ----------------------------------------------------


def test_save_recall_round_trip_keeps_every_field(repos, make_memory):
    memories, _ = repos
    memory = make_memory(
        record_id="mem-roundtrip",
        kind=MemoryKind.SEMANTIC,
        content="prefers concise summaries",
        created_at=NOW,
        source_refs=(
            SourceRef(
                "chat_jsonl",
                "msg-1",
                content_hash="abc123",
                session_id="sess-1",
                message_id="msg-1",
            ),
            SourceRef("l0_profile", "7", content_hash="def456"),
        ),
        confidence=0.87,
        valid_from=datetime(2026, 12, 1, tzinfo=UTC),
        valid_to=datetime(2026, 12, 31, tzinfo=UTC),
        superseded_by="mem-newer",
        metadata={"tone": "calm", "nested": {"tags": ["a", "b"]}},
    )

    memories.save_memory(memory, idempotency_key="idem-roundtrip")

    hits = _recall_all(memories)
    assert len(hits) == 1
    hit = hits[0]
    assert hit.memory == memory
    assert hit.source_refs == memory.source_refs
    assert hit.memory.created_at.tzinfo is not None
    assert hit.memory.created_at.utcoffset() == UTC.utcoffset(None)
    assert hit.memory.created_at == NOW
    assert hit.memory.valid_from == datetime(2026, 12, 1, tzinfo=UTC)


def test_same_key_twice_stores_one_record(repos, make_memory):
    memories, _ = repos
    memory = make_memory(record_id="mem-once")

    memories.save_memory(memory, idempotency_key="idem-1")
    memories.save_memory(memory, idempotency_key="idem-1")

    hits = _recall_all(memories)
    assert [hit.memory.record_id for hit in hits] == ["mem-once"]


def test_same_key_with_different_payload_is_a_conflict(repos, make_memory):
    memories, _ = repos
    memories.save_memory(make_memory(record_id="mem-1"), idempotency_key="idem-1")

    with pytest.raises(Conflict):
        memories.save_memory(
            make_memory(record_id="mem-1", content="a completely different memory"),
            idempotency_key="idem-1",
        )

    # The original payload must still be the one that is stored.
    assert _recall_all(memories)[0].memory.content == "prefers concise summaries"


def test_different_keys_with_same_content_store_two_records(repos, make_memory):
    memories, _ = repos
    memories.save_memory(
        make_memory(record_id="mem-a", content="identical body"),
        idempotency_key="key-a",
    )
    memories.save_memory(
        make_memory(record_id="mem-b", content="identical body"),
        idempotency_key="key-b",
    )

    ids = sorted(hit.memory.record_id for hit in _recall_all(memories))
    assert ids == ["mem-a", "mem-b"]


def test_recall_filters_by_subject_kind_and_limit(repos, make_memory):
    memories, _ = repos
    memories.save_memory(make_memory(record_id="mem-s"), idempotency_key="k-1")
    memories.save_memory(
        make_memory(record_id="mem-e", kind=MemoryKind.EPISODIC),
        idempotency_key="k-2",
    )
    memories.save_memory(
        make_memory(record_id="mem-other", subject_id="someone-else"),
        idempotency_key="k-3",
    )

    semantic = memories.recall(
        RecallQuery(subject_id="cyrene", query="", kinds=(MemoryKind.SEMANTIC,))
    )
    assert [hit.memory.record_id for hit in semantic] == ["mem-s"]

    limited = memories.recall(RecallQuery(subject_id="cyrene", query="", limit=1))
    assert len(limited) == 1

    assert _recall_all(memories, subject_id="nobody") == ()


def test_empty_store_recall_is_empty_and_does_not_raise(repos):
    memories, _ = repos
    assert _recall_all(memories) == ()


def test_recall_blocks_records_without_source_refs(repos, make_memory):
    """The S3-03 exit gate is the same contract for both stores.

    The repository returns candidate hits; the application layer's gate drops
    those with empty ``source_refs``. Running the gate through the service for
    both implementations keeps the fakes and SQLite on the same behavioural
    contract (the in-memory fakes must keep returning raw candidates so the gate
    can count them).
    """
    memories, events = repos
    memories.save_memory(
        make_memory(record_id="mem-noref", source_refs=()),
        idempotency_key="idem-noref",
    )
    service = MemoryApplicationService(
        memories=memories,
        events=events,
        config=PipelineConfig(enable_gate=True),
    )

    result = service.recall(RecallQuery(subject_id="cyrene", query="prefers"))

    assert result == ()
    assert result.gated.stats.dropped_no_refs == 1


# --- events ---------------------------------------------------------------


def test_get_event_hit_and_miss(repos, make_event):
    _, events = repos
    event = make_event()
    events.append_event(event, idempotency_key="idem-event")

    assert events.get_event(event.event_id) == event
    assert events.get_event("no-such-event") is None


def test_append_event_is_idempotent_and_conflicts_on_reuse(repos, make_event):
    _, events = repos
    event = make_event()
    events.append_event(event, idempotency_key="idem-event")
    events.append_event(event, idempotency_key="idem-event")

    assert events.get_event(event.event_id) == event

    with pytest.raises(Conflict):
        events.append_event(
            make_event(event_id="evt-2"), idempotency_key="idem-event"
        )


# --- batch ----------------------------------------------------------------


def test_batch_failure_rolls_back_the_whole_batch(repos, make_memory):
    memories, _ = repos
    memories.save_memory(make_memory(record_id="mem-seed"), idempotency_key="seed")

    batch = [
        (make_memory(record_id="mem-ok"), "key-ok"),
        # Reusing the seeded key with a different payload must fail mid-batch.
        (make_memory(record_id="mem-bad", content="different body"), "seed"),
    ]
    with pytest.raises(CyreneError):
        memories.save_many(batch)

    ids = [hit.memory.record_id for hit in _recall_all(memories)]
    assert ids == ["mem-seed"], "a failed batch must leave no partial writes"


def test_batch_replay_inserts_zero(repos, make_memory):
    memories, _ = repos
    batch = [
        (make_memory(record_id="mem-a"), "key-a"),
        (make_memory(record_id="mem-b", content="another body"), "key-b"),
    ]
    assert memories.save_many(batch) == 2
    assert memories.save_many(batch) == 0


# --- SQLite-only properties ------------------------------------------------


def test_sqlite_data_survives_close_and_reopen(tmp_path, make_memory):
    path = tmp_path / "persistent.db"
    memory = make_memory(record_id="mem-persist")

    first = SQLiteStore(path)
    first.save_memory(memory, idempotency_key="idem-persist")
    first.close()

    second = SQLiteStore(path)
    try:
        hits = _recall_all(second)
        assert [hit.memory for hit in hits] == [memory]
    finally:
        second.close()


def test_sqlite_refuses_a_newer_schema_version(tmp_path):
    path = tmp_path / "future.db"
    store = SQLiteStore(path)
    store.close()

    conn = sqlite3.connect(path)
    try:
        conn.execute("UPDATE schema_version SET version = 999")
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(SchemaVersionError) as excinfo:
        SQLiteStore(path)
    message = str(excinfo.value)
    assert "999" in message
    assert "1" in message
