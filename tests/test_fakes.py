"""Behavioural tests for the in-memory fakes (contract v1 §3.8 and §4)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from cyrene_mind.adapters.fakes import FakeClock, FakeEventRepository, FakeMemoryRepository
from cyrene_mind.domain.models import MemoryKind, ProfileSnapshot, RecallQuery
from cyrene_mind.errors import Conflict, StorageError

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


# --- FakeMemoryRepository -------------------------------------------------


def test_save_memory_is_idempotent_for_same_key_and_payload(make_memory):
    repo = FakeMemoryRepository()
    memory = make_memory()
    repo.save_memory(memory, idempotency_key="idem-1")
    repo.save_memory(memory, idempotency_key="idem-1")

    hits = repo.recall(RecallQuery(subject_id="cyrene", query="summaries"))
    assert len(hits) == 1
    assert hits[0].memory == memory
    assert hits[0].source_refs == memory.source_refs


def test_save_memory_raises_conflict_for_same_key_with_different_payload(make_memory):
    repo = FakeMemoryRepository()
    repo.save_memory(make_memory(), idempotency_key="idem-1")

    with pytest.raises(Conflict) as excinfo:
        repo.save_memory(
            make_memory(content="a completely different memory"),
            idempotency_key="idem-1",
        )
    assert excinfo.value.retryable is False


def test_get_profile_returns_preset_snapshot():
    profile = ProfileSnapshot(
        subject_id="cyrene",
        version=2,
        attributes={"tone": "calm"},
        updated_at=NOW,
    )
    repo = FakeMemoryRepository(profile=profile)

    assert repo.get_profile("cyrene") == profile


def test_get_profile_returns_none_when_not_preset_or_subject_unknown():
    assert FakeMemoryRepository().get_profile("cyrene") is None

    profile = ProfileSnapshot(subject_id="cyrene", version=0, attributes={}, updated_at=NOW)
    repo = FakeMemoryRepository(profile=profile)
    assert repo.get_profile("someone-else") is None


def test_fail_next_save_fails_once_then_recovers(make_memory):
    repo = FakeMemoryRepository()
    memory = make_memory()
    repo.fail_next_save()

    with pytest.raises(StorageError) as excinfo:
        repo.save_memory(memory, idempotency_key="idem-1")
    assert excinfo.value.retryable is True

    repo.save_memory(memory, idempotency_key="idem-1")
    hits = repo.recall(RecallQuery(subject_id="cyrene", query="summaries"))
    assert len(hits) == 1


def test_fail_next_save_supports_multiple_failures_and_reset(make_memory):
    repo = FakeMemoryRepository()
    repo.fail_next_save(times=2)

    with pytest.raises(StorageError):
        repo.save_memory(make_memory(), idempotency_key="idem-1")
    with pytest.raises(StorageError):
        repo.save_memory(make_memory(), idempotency_key="idem-1")
    repo.save_memory(make_memory(), idempotency_key="idem-1")

    repo.fail_next_save(times=3)
    repo.reset_failures()
    repo.save_memory(make_memory(record_id="mem-2"), idempotency_key="idem-2")


def test_recall_filters_by_subject_kind_and_limit(make_memory):
    repo = FakeMemoryRepository()
    repo.save_memory(make_memory(record_id="m-1"), idempotency_key="k-1")
    repo.save_memory(
        make_memory(record_id="m-2", kind=MemoryKind.EPISODIC),
        idempotency_key="k-2",
    )
    repo.save_memory(
        make_memory(record_id="m-3", subject_id="other"),
        idempotency_key="k-3",
    )

    semantic = repo.recall(
        RecallQuery(
            subject_id="cyrene",
            query="prefers",
            kinds=(MemoryKind.SEMANTIC,),
        )
    )
    assert [hit.memory.record_id for hit in semantic] == ["m-1"]

    limited = repo.recall(RecallQuery(subject_id="cyrene", query="prefers", limit=1))
    assert [hit.memory.record_id for hit in limited] == ["m-1"]


# --- FakeEventRepository --------------------------------------------------


def test_append_event_is_idempotent_for_same_key_and_payload(make_event):
    repo = FakeEventRepository()
    event = make_event()
    repo.append_event(event, idempotency_key="idem-1")
    repo.append_event(event, idempotency_key="idem-1")

    assert repo.get_event(event.event_id) == event


def test_append_event_raises_conflict_for_same_key_with_different_payload(make_event):
    repo = FakeEventRepository()
    repo.append_event(make_event(), idempotency_key="idem-1")

    with pytest.raises(Conflict):
        repo.append_event(
            make_event(event_id="evt-2"),
            idempotency_key="idem-1",
        )


def test_get_event_returns_none_when_missing():
    assert FakeEventRepository().get_event("missing") is None


def test_fail_next_append_fails_once_then_recovers(make_event):
    repo = FakeEventRepository()
    event = make_event()
    repo.fail_next_append()

    with pytest.raises(StorageError):
        repo.append_event(event, idempotency_key="idem-1")

    repo.append_event(event, idempotency_key="idem-1")
    assert repo.get_event(event.event_id) == event


def test_fail_next_append_supports_multiple_failures_and_reset(make_event):
    repo = FakeEventRepository()
    repo.fail_next_append(times=2)

    with pytest.raises(StorageError):
        repo.append_event(make_event(), idempotency_key="idem-1")
    with pytest.raises(StorageError):
        repo.append_event(make_event(), idempotency_key="idem-1")

    repo.append_event(make_event(), idempotency_key="idem-1")

    repo.fail_next_append(times=3)
    repo.reset_failures()
    repo.append_event(make_event(event_id="evt-2"), idempotency_key="idem-2")


# --- FakeClock ------------------------------------------------------------


def test_fake_clock_returns_injected_time(fake_clock):
    assert fake_clock.now_utc() == NOW


def test_fake_clock_accepts_any_explicit_utc_time():
    moment = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert FakeClock(moment).now_utc() == moment


# --- Protocol completeness ------------------------------------------------


def test_fakes_implement_every_port_method(make_memory, make_event):
    memories = FakeMemoryRepository()
    events = FakeEventRepository()
    memory = make_memory()
    event = make_event()

    memories.save_memory(memory, idempotency_key="idem-1")
    events.append_event(event, idempotency_key="idem-1")

    assert events.get_event(event.event_id) == event
    assert memories.get_profile("cyrene") is None
    hits = memories.recall(RecallQuery(subject_id="cyrene", query="summaries"))
    assert [hit.memory for hit in hits] == [memory]
