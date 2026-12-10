from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

import pytest

from cyrene_mind.adapters.astrbot_shadow import (
    STAGE_COMPARE,
    STAGE_CONVERT,
    STAGE_RECALL,
    AstrBotShadowAdapter,
)
from cyrene_mind.adapters.fakes import FakeEventRepository, FakeMemoryRepository
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import (
    MemoryKind,
    MemoryRecord,
    RecallHit,
    RecallQuery,
    SourceRef,
)

NOW = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)
SESSION_ID = "astrbot:private:10001"
CONTENT = "concise summaries"


def _message(**overrides: object) -> dict[str, object]:
    message: dict[str, object] = {
        "session_id": SESSION_ID,
        "sender_id": "10001",
        "sender_name": "阿娓",
        "content": CONTENT,
        "timestamp": 1796281200,
        "message_type": "FriendMessage",
    }
    message.update(overrides)
    return message


def _memory(
    *,
    record_id: str = "mem-1",
    subject_id: str = SESSION_ID,
    content: str = CONTENT,
    source_refs: tuple[SourceRef, ...] = (),
) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id=subject_id,
        kind=MemoryKind.SEMANTIC,
        content=content,
        created_at=NOW,
        source_refs=source_refs,
    )


def _source_ref() -> SourceRef:
    return SourceRef("astrbot", "evt-1", session_id=SESSION_ID)


class _StubService:
    def __init__(
        self,
        hits: tuple[RecallHit, ...] = (),
        error: Exception | None = None,
    ) -> None:
        self.hits = hits
        self.error = error
        self.queries: list[RecallQuery] = []

    def recall(self, query: RecallQuery) -> tuple[RecallHit, ...]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.hits


@pytest.fixture
def service() -> MemoryApplicationService:
    memories = FakeMemoryRepository()
    memories.save_memory(_memory(source_refs=(_source_ref(),)), idempotency_key="seed")
    return MemoryApplicationService(memories=memories, events=FakeEventRepository())


def test_mapped_message_can_be_recalled_and_compared(
    service: MemoryApplicationService,
) -> None:
    adapter = AstrBotShadowAdapter(service, enabled=True)

    diff = adapter.compare(_message(), [CONTENT, "legacy only"])

    assert diff is not None
    assert diff.event_id.startswith("astrbot:")
    assert diff.subject_id == SESSION_ID
    assert diff.query == CONTENT
    assert diff.shadow == (CONTENT,)
    assert diff.legacy == (CONTENT, "legacy only")
    assert diff.common == (CONTENT,)
    assert diff.only_legacy == ("legacy only",)
    assert diff.only_shadow == ()
    assert diff.order_equal is False
    assert diff.dropped_missing_source_refs == 0
    assert adapter.failure_counts() == {"total": 0}


def test_diff_record_is_json_serialisable(service: MemoryApplicationService) -> None:
    adapter = AstrBotShadowAdapter(service, enabled=True)

    diff = adapter.compare(_message(), [CONTENT])
    assert diff is not None

    payload = json.loads(json.dumps(diff.to_dict(), ensure_ascii=False))

    assert payload["event"] == "shadow_diff"
    assert payload["legacy_count"] == 1
    assert payload["shadow_count"] == 1
    assert payload["order_equal"] is True
    assert isinstance(payload["only_legacy"], list)


def test_shadow_is_off_by_default() -> None:
    stub = _StubService()
    adapter = AstrBotShadowAdapter(stub)

    assert adapter.enabled is False
    assert adapter.compare(_message(), [CONTENT]) is None
    assert stub.queries == []
    assert adapter.failure_counts() == {"total": 0}


def test_disable_stops_comparison(service: MemoryApplicationService) -> None:
    stub = _StubService()
    adapter = AstrBotShadowAdapter(stub, enabled=True)

    assert adapter.compare(_message(), []) is not None
    adapter.disable()
    assert adapter.enabled is False
    assert adapter.compare(_message(), []) is None
    assert len(stub.queries) == 1

    adapter.enable()
    assert adapter.compare(_message(), []) is not None
    assert len(stub.queries) == 2


def test_convert_failure_is_isolated_and_logged(
    service: MemoryApplicationService, caplog: pytest.LogCaptureFixture
) -> None:
    adapter = AstrBotShadowAdapter(service, enabled=True)
    broken = _message()
    del broken["content"]

    with caplog.at_level(logging.WARNING):
        assert adapter.compare(broken, ["legacy"]) is None

    assert adapter.failure_counts() == {STAGE_CONVERT: 1, "total": 1}
    record = json.loads(caplog.records[-1].getMessage())
    assert record["event"] == "shadow_failure"
    assert record["stage"] == STAGE_CONVERT
    assert record["error_type"] == "ValidationError"
    assert record["stage_count"] == 1
    assert record["total_count"] == 1


def test_recall_failure_does_not_affect_legacy_candidates() -> None:
    stub = _StubService(error=RuntimeError("core down"))
    adapter = AstrBotShadowAdapter(stub, enabled=True)
    legacy = ["legacy answer"]

    assert adapter.compare(_message(), legacy) is None

    assert legacy == ["legacy answer"]
    assert adapter.failure_counts() == {STAGE_RECALL: 1, "total": 1}
    assert len(stub.queries) == 1


def test_compare_failure_is_isolated(service: MemoryApplicationService) -> None:
    adapter = AstrBotShadowAdapter(service, enabled=True)

    assert adapter.compare(_message(), None) is None  # type: ignore[arg-type]

    assert adapter.failure_counts() == {STAGE_COMPARE: 1, "total": 1}


def test_hit_without_source_refs_is_dropped() -> None:
    hit = RecallHit(
        memory=_memory(source_refs=(_source_ref(),)),
        score=0.9,
        explanation="looks relevant",
        source_refs=(),
    )
    adapter = AstrBotShadowAdapter(_StubService(hits=(hit,)), enabled=True)

    diff = adapter.compare(_message(), ["legacy answer"])

    assert diff is not None
    assert diff.shadow == ()
    assert diff.dropped_missing_source_refs == 1
    assert diff.only_legacy == ("legacy answer",)
    assert adapter.failure_counts() == {"total": 0}


def test_hit_with_source_refs_is_kept() -> None:
    ref = _source_ref()
    hit = RecallHit(
        memory=_memory(source_refs=(ref,)),
        score=0.9,
        explanation="looks relevant",
        source_refs=(ref,),
    )
    adapter = AstrBotShadowAdapter(_StubService(hits=(hit,)), enabled=True)

    diff = adapter.compare(_message(), [CONTENT])

    assert diff is not None
    assert diff.shadow == (CONTENT,)
    assert diff.dropped_missing_source_refs == 0


def test_legacy_exception_is_not_caught_or_rewritten(
    service: MemoryApplicationService,
) -> None:
    adapter = AstrBotShadowAdapter(service, enabled=True)

    def legacy_pipeline() -> None:
        adapter.compare(_message(), [CONTENT])
        raise RuntimeError("legacy boom")

    with pytest.raises(RuntimeError, match="legacy boom"):
        legacy_pipeline()

    # Shadow succeeded; the legacy exception is neither counted nor swallowed.
    assert adapter.failure_counts() == {"total": 0}


def test_failure_counts_accumulate_per_stage(service: MemoryApplicationService) -> None:
    stub = _StubService(error=RuntimeError("core down"))
    adapter = AstrBotShadowAdapter(stub, enabled=True)
    broken = _message()
    del broken["session_id"]

    for _ in range(2):
        assert adapter.compare(broken, []) is None
    assert adapter.compare(_message(), []) is None

    assert adapter.failure_counts() == {STAGE_CONVERT: 2, STAGE_RECALL: 1, "total": 3}
