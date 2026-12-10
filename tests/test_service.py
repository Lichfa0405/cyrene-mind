"""Behavioural tests for ``MemoryApplicationService`` (record / recall / get_profile).

Covers the three primary use cases and the failure semantics fixed by S2-03:

* ``record`` writes the event first and the memory second; a memory failure is a
  recoverable partial write that converges when retried with the same key.
* Reusing an idempotency key with a different Event + Memory payload is a
  ``Conflict`` and must never leave a half-written second payload behind.
* ``recall`` filters by kind, caps by limit, sorts by score descending, and
  returns an empty tuple (not ``None``) when nothing matches.
* ``get_profile`` turns the port's ``None`` into ``NotFound`` and otherwise
  returns the snapshot unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from cyrene_mind.adapters.fakes import FakeEventRepository, FakeMemoryRepository
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import MemoryKind, ProfileSnapshot, RecallQuery
from cyrene_mind.errors import Conflict, NotFound, StorageError

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
SUBJECT = "cyrene"


@pytest.fixture
def core() -> tuple[MemoryApplicationService, FakeMemoryRepository, FakeEventRepository]:
    memories = FakeMemoryRepository()
    events = FakeEventRepository()
    service = MemoryApplicationService(memories=memories, events=events)
    return service, memories, events


def _recall_all(service: MemoryApplicationService) -> tuple:
    return service.recall(RecallQuery(subject_id=SUBJECT, query="", limit=100))


# --- record: normal path --------------------------------------------------


def test_record_writes_event_and_memory(core, make_memory, make_event) -> None:
    service, _memories, events = core
    memory = make_memory()
    event = make_event()

    outcome = service.record(memory, event, idempotency_key="idem-1")

    assert outcome.candidates == (memory,)
    assert outcome.kept == (memory,), "默认关闭管线时仍应写入调用方提供的记忆"
    assert events.get_event("evt-1") == event
    hits = service.recall(RecallQuery(subject_id=SUBJECT, query="summaries"))
    assert [hit.memory for hit in hits] == [memory]


def test_record_appends_event_before_memory(core, make_memory, make_event) -> None:
    """An event failure leaves nothing written: memory must not be attempted first."""
    service, _memories, events = core
    events.fail_next_append()

    with pytest.raises(StorageError) as excinfo:
        service.record(make_memory(), make_event(), idempotency_key="idem-1")

    assert excinfo.value.partial is None, "event failure happens before any partial write"
    assert events.get_event("evt-1") is None
    assert _recall_all(service) == ()


# --- record: composed idempotency ----------------------------------------


def test_record_same_key_same_payload_is_idempotent(core, make_memory, make_event) -> None:
    service, _memories, _events = core
    memory = make_memory()
    event = make_event()

    service.record(memory, event, idempotency_key="idem-dup")
    service.record(memory, event, idempotency_key="idem-dup")

    assert len(_recall_all(service)) == 1, "重复提交不应产生第二条记忆"


def test_record_same_key_different_memory_raises_conflict_without_half_write(
    core, make_memory, make_event
) -> None:
    """Event dedupe succeeds, but a different memory payload must Conflict, not write."""
    service, _memories, _events = core
    first = make_memory(record_id="mem-1", content="prefers concise summaries")
    second = make_memory(record_id="mem-2", content="prefers verbose essays")
    event = make_event()
    service.record(first, event, idempotency_key="idem-conflict")

    with pytest.raises(Conflict):
        service.record(second, event, idempotency_key="idem-conflict")

    hits = _recall_all(service)
    assert [hit.memory.record_id for hit in hits] == ["mem-1"], "冲突后不得留下第二份载荷"
    assert hits[0].memory == first

    # The key is not burned: retrying the original payload still succeeds idempotently.
    service.record(first, event, idempotency_key="idem-conflict")
    assert len(_recall_all(service)) == 1


def test_record_same_key_different_event_raises_conflict(core, make_memory, make_event) -> None:
    service, _memories, events = core
    memory = make_memory()
    service.record(memory, make_event(event_id="evt-1"), idempotency_key="idem-ev")

    with pytest.raises(Conflict):
        service.record(memory, make_event(event_id="evt-2"), idempotency_key="idem-ev")

    assert events.get_event("evt-2") is None
    assert len(_recall_all(service)) == 1


def test_record_different_keys_do_not_interfere(core, make_memory, make_event) -> None:
    """两个不同的 key 各自绑定各自载荷，互不影响。"""
    service, _memories, _events = core
    first = make_memory(record_id="mem-1", content="prefers concise summaries")
    second = make_memory(record_id="mem-2", content="prefers verbose essays")

    service.record(first, make_event(event_id="evt-1"), idempotency_key="idem-a")
    service.record(second, make_event(event_id="evt-2"), idempotency_key="idem-b")

    hits = _recall_all(service)
    assert {hit.memory.record_id for hit in hits} == {"mem-1", "mem-2"}


# --- record: retry convergence -------------------------------------------


def test_record_memory_failure_raises_storage_error_with_partial(
    core, make_memory, make_event
) -> None:
    service, memories, events = core
    memories.fail_next_save()

    with pytest.raises(StorageError) as excinfo:
        service.record(make_memory(), make_event(), idempotency_key="idem-retry")

    error = excinfo.value
    assert error.code == "storage_error"
    assert error.retryable is True
    assert error.partial == {
        "completed": ["event"],
        "pending": ["memory"],
        "idempotency_key": "idem-retry",
    }
    assert events.get_event("evt-1") is not None, "event 应先落库作为恢复锚点"
    assert _recall_all(service) == (), "memory 尚未写入"


def test_record_retry_with_same_key_converges(core, make_memory, make_event) -> None:
    service, memories, events = core
    memory = make_memory()
    event = make_event()
    memories.fail_next_save()

    with pytest.raises(StorageError):
        service.record(memory, event, idempotency_key="idem-retry")

    # Retry with the same key: event dedupes, memory completes.
    service.record(memory, event, idempotency_key="idem-retry")

    assert events.get_event("evt-1") == event
    hits = _recall_all(service)
    assert [hit.memory for hit in hits] == [memory]

    # A further retry stays idempotent on both sides.
    service.record(memory, event, idempotency_key="idem-retry")
    assert len(_recall_all(service)) == 1


# --- recall ---------------------------------------------------------------


def test_recall_empty_store_returns_empty_tuple(core) -> None:
    result = core[0].recall(RecallQuery(subject_id=SUBJECT, query="anything"))
    assert result == ()
    assert isinstance(result, tuple)


def test_recall_filters_by_kinds(core, make_memory, make_event) -> None:
    service, _memories, _events = core
    service.record(
        make_memory(record_id="m-semantic"),
        make_event(event_id="e-1"),
        idempotency_key="k-1",
    )
    service.record(
        make_memory(record_id="m-episodic", kind=MemoryKind.EPISODIC),
        make_event(event_id="e-2"),
        idempotency_key="k-2",
    )

    hits = service.recall(
        RecallQuery(subject_id=SUBJECT, query="prefers", kinds=(MemoryKind.EPISODIC,))
    )

    assert [hit.memory.record_id for hit in hits] == ["m-episodic"]


def test_recall_orders_by_score_descending_and_respects_limit(
    core, make_memory, make_event
) -> None:
    service, _memories, _events = core
    service.record(
        make_memory(record_id="m-gamma", content="gamma"),
        make_event(event_id="e-1"),
        idempotency_key="k-1",
    )
    service.record(
        make_memory(record_id="m-both", content="alpha beta"),
        make_event(event_id="e-2"),
        idempotency_key="k-2",
    )
    service.record(
        make_memory(record_id="m-alpha", content="alpha only"),
        make_event(event_id="e-3"),
        idempotency_key="k-3",
    )

    hits = service.recall(RecallQuery(subject_id=SUBJECT, query="alpha beta", limit=2))

    assert [hit.memory.record_id for hit in hits] == ["m-both", "m-alpha"]
    assert hits[0].score > hits[1].score

    top = service.recall(RecallQuery(subject_id=SUBJECT, query="alpha beta", limit=1))
    assert [hit.memory.record_id for hit in top] == ["m-both"]


# --- get_profile ----------------------------------------------------------


def test_get_profile_missing_raises_not_found(core) -> None:
    service, _memories, _events = core

    with pytest.raises(NotFound) as excinfo:
        service.get_profile("nobody")

    assert excinfo.value.code == "not_found"
    assert excinfo.value.retryable is False


def test_get_profile_returns_snapshot_unchanged() -> None:
    profile = ProfileSnapshot(
        subject_id=SUBJECT,
        version=3,
        attributes={"tone": "concise"},
        updated_at=NOW,
    )
    memories = FakeMemoryRepository(profile=profile)
    service = MemoryApplicationService(memories=memories, events=FakeEventRepository())

    result = service.get_profile(SUBJECT)

    assert result is profile
    assert result.version == 3
    assert result.attributes["tone"] == "concise"
