"""Integration tests for the S3-20 pipelines (``record`` / ``recall``).

Each test pins one acceptance point from the dispatch: extraction, same-batch
dedup, extractor failure fallback, the ``source_refs`` gate on both sides,
correlated conflicts, per-record write failures, deterministic ranking,
rank-before-trim, token-safe budgeting, the optional vector channel and the
all-switches-off legacy path.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from cyrene_mind.adapters.fakes import FakeClock, FakeEventRepository, FakeMemoryRepository
from cyrene_mind.application.dedup import DedupConflict
from cyrene_mind.application.pipeline import PipelineConfig, RecordOutcome
from cyrene_mind.application.recall import RecallWeights
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    RecallHit,
    RecallQuery,
    SourceRef,
)
from cyrene_mind.errors import StorageError

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
SUBJECT = "cyrene"
ALL_ON = PipelineConfig(
    enable_extraction=True,
    enable_dedup=True,
    enable_ranking=True,
    enable_gate=True,
    enable_budget=True,
)


def _event(
    text: str,
    *,
    event_id: str = "evt-1",
    refs: bool = True,
    occurred_at: datetime = NOW,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id,
        subject_id=SUBJECT,
        event_type="chat.message",
        occurred_at=occurred_at,
        recorded_at=occurred_at,
        source_refs=(SourceRef("chat_jsonl", "msg-1"),) if refs else (),
        payload={"text": text, "role": "user"},
    )


def _memory(
    *,
    record_id: str = "mem-1",
    content: str = "prefers concise summaries",
    kind: MemoryKind = MemoryKind.SEMANTIC,
    refs: bool = True,
    created_at: datetime = NOW,
) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id=SUBJECT,
        kind=kind,
        content=content,
        created_at=created_at,
        source_refs=(SourceRef("chat_jsonl", record_id),) if refs else (),
    )


def _service(
    config: PipelineConfig = ALL_ON,
    *,
    memories: FakeMemoryRepository | None = None,
    events: FakeEventRepository | None = None,
    extractor: object | None = None,
    clock: FakeClock | None = None,
) -> tuple[MemoryApplicationService, FakeMemoryRepository, FakeEventRepository]:
    store = memories if memories is not None else FakeMemoryRepository()
    trail = events if events is not None else FakeEventRepository()
    service = MemoryApplicationService(
        memories=store,
        events=trail,
        config=config,
        extractor=extractor,  # type: ignore[arg-type]
        clock=clock,
    )
    return service, store, trail


class _StaticExtractor:
    """Extractor stub that returns a fixed batch, or raises a fixed error."""

    def __init__(
        self,
        records: tuple[MemoryRecord, ...] = (),
        error: Exception | None = None,
    ) -> None:
        self._records = records
        self._error = error

    def extract(self, event: EventEnvelope) -> tuple[MemoryRecord, ...]:
        if self._error is not None:
            raise self._error
        return self._records


class _UnsortedMemoryRepository:
    """Return hits in the given order, bypassing the fake's own sorting."""

    def __init__(self, hits: tuple[RecallHit, ...]) -> None:
        self._hits = hits

    def save_memory(self, memory: MemoryRecord, *, idempotency_key: str) -> None:
        return None

    def recall(self, query: RecallQuery) -> tuple[RecallHit, ...]:
        return self._hits

    def get_profile(self, subject_id: str) -> None:
        return None


class _FailOneRecordRepository(FakeMemoryRepository):
    """Reject exactly one ``record_id`` so a partial batch can be observed."""

    def __init__(self, fail_record_id: str) -> None:
        super().__init__()
        self._fail_record_id = fail_record_id

    def save_memory(self, memory: MemoryRecord, *, idempotency_key: str) -> None:
        if memory.record_id == self._fail_record_id:
            raise StorageError("disk rejected this record")
        super().save_memory(memory, idempotency_key=idempotency_key)


# --- record: extraction ---------------------------------------------------


def test_self_fact_event_extracts_and_writes_one_candidate() -> None:
    service, _memories, events = _service()

    outcome = service.record(_event("我叫###，学 CS"), idempotency_key="k-1")

    assert isinstance(outcome, RecordOutcome)
    assert len(outcome.candidates) == 1
    assert outcome.kept == outcome.candidates
    assert outcome.dropped == ()
    assert outcome.conflicts == ()
    assert outcome.write_failures == ()
    assert outcome.extraction_error is None
    assert events.get_event("evt-1") is not None, "事件必须先落库"

    hits = service.recall(RecallQuery(subject_id=SUBJECT, query="###"))
    assert [hit.memory.record_id for hit in hits] == [outcome.kept[0].record_id]


def test_whitespace_only_duplicates_drop_one_in_the_same_batch() -> None:
    service, _memories, _events = _service()

    outcome = service.record(
        _event("我喜欢  猫。我喜欢 猫。", event_id="evt-ws"),
        idempotency_key="k-ws",
    )

    assert len(outcome.candidates) == 2, "规则应抽出两条仅空白不同的候选"
    assert len(outcome.kept) == 1
    assert len(outcome.dropped) == 1
    assert outcome.kept[0].content != outcome.dropped[0].content
    assert outcome.kept[0].content.replace(" ", "") == outcome.dropped[0].content.replace(" ", "")


def test_extractor_failure_still_writes_the_event_and_a_fallback() -> None:
    service, _memories, events = _service(
        extractor=_StaticExtractor(error=RuntimeError("extractor exploded"))
    )

    outcome = service.record(_event("原始事件正文"), idempotency_key="k-boom")

    assert events.get_event("evt-1") is not None, "抽取失败不得阻断原始事件"
    assert outcome.extraction_error is not None
    assert "extractor exploded" in outcome.extraction_error
    assert len(outcome.kept) == 1
    assert outcome.kept[0].source_refs, "退化记录仍须可追溯"


def test_candidate_without_source_refs_is_not_written_but_counted() -> None:
    no_ref = _memory(record_id="mem-noref", refs=False)
    service, _memories, events = _service(extractor=_StaticExtractor((no_ref,)))

    outcome = service.record(_event("任意事件"), idempotency_key="k-noref")

    assert outcome.kept == ()
    assert outcome.rejected_no_refs == (no_ref,)
    assert events.get_event("evt-1") is not None
    assert service.recall(RecallQuery(subject_id=SUBJECT, query="prefers")) == ()


def test_dedup_conflicts_are_returned_not_swallowed() -> None:
    first = _memory(record_id="mem-a", content="same text", kind=MemoryKind.SEMANTIC)
    second = _memory(record_id="mem-b", content="same text", kind=MemoryKind.EPISODIC)
    service, _memories, _events = _service(
        extractor=_StaticExtractor((first, second))
    )

    outcome = service.record(_event("任意事件"), idempotency_key="k-conflict")

    assert len(outcome.conflicts) == 1
    conflict = outcome.conflicts[0]
    assert isinstance(conflict, DedupConflict)
    assert conflict.kinds == (MemoryKind.EPISODIC, MemoryKind.SEMANTIC)
    assert len(outcome.kept) == 2, "不同 kind 不算重复，仍各保留一条"


def test_partial_write_failure_is_reported_without_rollback() -> None:
    good = _memory(record_id="mem-ok", content="alpha")
    bad = _memory(record_id="mem-bad", content="beta")
    memories = _FailOneRecordRepository(fail_record_id="mem-bad")
    service, _store, events = _service(
        memories=memories,
        extractor=_StaticExtractor((good, bad)),
    )

    outcome = service.record(_event("任意事件"), idempotency_key="k-partial")

    assert outcome.kept == (good,)
    assert len(outcome.write_failures) == 1
    failure = outcome.write_failures[0]
    assert failure.memory == bad
    assert "disk rejected" in failure.message
    assert events.get_event("evt-1") is not None
    assert [hit.memory.record_id for hit in memories.recall(
        RecallQuery(subject_id=SUBJECT, query="")
    )] == ["mem-ok"], "成功写入必须保留，不得整体回滚"


# --- recall: ranking ------------------------------------------------------


def test_equal_score_candidates_sort_stably_by_time_then_id() -> None:
    memories = FakeMemoryRepository()
    for record_id in ("mem-c", "mem-a", "mem-b"):
        memories.save_memory(
            _memory(record_id=record_id, content="same content"),
            idempotency_key=record_id,
        )
    service = MemoryApplicationService(memories=memories, events=FakeEventRepository(), config=ALL_ON)

    hits = service.recall(RecallQuery(subject_id=SUBJECT, query="same content"))

    assert [hit.memory.record_id for hit in hits] == ["mem-a", "mem-b", "mem-c"]

    # A newer record wins at equal keyword score, before the id tie-break runs.
    memories.save_memory(
        _memory(
            record_id="mem-new",
            content="same content",
            created_at=datetime(2026, 12, 4, 12, 0, tzinfo=UTC),
        ),
        idempotency_key="mem-new",
    )
    newer = service.recall(RecallQuery(subject_id=SUBJECT, query="same content"))
    assert newer[0].memory.record_id == "mem-new"


def test_recall_sorts_before_trimming() -> None:
    low = RecallHit(
        memory=_memory(record_id="a", content="noise"),
        score=0.1,
        explanation="repository order put me first",
        source_refs=_memory(record_id="a", content="noise").source_refs,
    )
    high_memory = _memory(record_id="b", content="target")
    high = RecallHit(
        memory=high_memory,
        score=0.9,
        explanation="repository order put me second",
        source_refs=high_memory.source_refs,
    )
    service = MemoryApplicationService(
        memories=_UnsortedMemoryRepository((low, high)),
        events=FakeEventRepository(),
        config=PipelineConfig(
            enable_ranking=True,
            enable_gate=True,
            enable_budget=True,
            max_chars=12,
        ),
    )

    result = service.recall(RecallQuery(subject_id=SUBJECT, query="target"))

    # Only one block fits a 12-character budget. If the implementation trimmed
    # before ranking it would keep ``noise`` (repository order) and drop
    # ``target``; the correct order keeps the higher-ranked block.
    assert "target" in result.trimmed.text
    assert "noise" not in result.trimmed.text
    assert result.trimmed.text == "[b]\ntarget"
    assert [hit.memory.record_id for hit in result] == ["b"]


def test_vector_scores_are_optional_and_reweight_the_ranker() -> None:
    memories = FakeMemoryRepository()
    memories.save_memory(_memory(record_id="mem-vec", content="neutral words"), idempotency_key="v")
    service = MemoryApplicationService(memories=memories, events=FakeEventRepository(), config=ALL_ON)

    without = service.recall(RecallQuery(subject_id=SUBJECT, query="anything"))
    assert without.stats.effective_weights.vector == 0.0

    with_vector = service.recall(
        RecallQuery(subject_id=SUBJECT, query="anything"),
        vector_scores={"mem-vec": 0.9},
    )
    assert with_vector.stats.effective_weights.vector > 0.0
    assert with_vector[0].memory.record_id == "mem-vec"


def test_clock_is_the_freshness_anchor_when_injected() -> None:
    old = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    memories = FakeMemoryRepository()
    memories.save_memory(_memory(record_id="mem-old", content="alpha", created_at=old), idempotency_key="o")
    service = MemoryApplicationService(
        memories=memories,
        events=FakeEventRepository(),
        config=PipelineConfig(enable_ranking=True),
        clock=FakeClock(NOW),
    )

    anchored = service.recall(RecallQuery(subject_id=SUBJECT, query="alpha"))
    batch_anchored = MemoryApplicationService(
        memories=memories,
        events=FakeEventRepository(),
        config=PipelineConfig(enable_ranking=True),
    ).recall(RecallQuery(subject_id=SUBJECT, query="alpha"))

    assert anchored.stats.mean_freshness < 0.5
    assert batch_anchored.stats.mean_freshness == 1.0


# --- recall: gate + budget ------------------------------------------------


def test_gate_drops_records_without_source_refs_and_counts_them() -> None:
    memories = FakeMemoryRepository()
    memories.save_memory(_memory(record_id="mem-ref", content="concise answer"), idempotency_key="r")
    memories.save_memory(
        _memory(record_id="mem-noref", content="concise answer", refs=False),
        idempotency_key="n",
    )
    service = MemoryApplicationService(memories=memories, events=FakeEventRepository(), config=ALL_ON)

    result = service.recall(RecallQuery(subject_id=SUBJECT, query="concise answer"))

    assert [hit.memory.record_id for hit in result] == ["mem-ref"]
    assert result.gated.stats.dropped_no_refs == 1
    assert result.gated.stats.dropped_record_ids == ("mem-noref",)


def test_budget_ten_chars_keeps_output_short_and_token_whole() -> None:
    token = "/srv/cyrene/data/app.db"
    memories = FakeMemoryRepository()
    memories.save_memory(
        _memory(record_id="r", content=f"路径 {token} 在这里。"),
        idempotency_key="r",
    )
    service = MemoryApplicationService(
        memories=memories,
        events=FakeEventRepository(),
        config=PipelineConfig(
            enable_ranking=True,
            enable_gate=True,
            enable_budget=True,
            max_chars=10,
        ),
    )

    result = service.recall(RecallQuery(subject_id=SUBJECT, query="路径"))

    assert len(result.trimmed.text) <= 10
    assert token not in result.trimmed.text, "10 字符装不下整条路径，只能不输出"
    assert not any(
        token[:length] in result.trimmed.text for length in range(1, len(token))
    ), "绝不能输出半个路径 token"
    assert result.trimmed.trimmed_blocks == ("r",)


# --- empty paths ----------------------------------------------------------


def test_empty_paths_return_empty_structures_without_raising() -> None:
    service, _memories, _events = _service()

    # Extraction yields nothing: the event is still written, no memory is.
    outcome = service.record(_event("hello", event_id="evt-greeting"), idempotency_key="k-greet")
    assert outcome.candidates == ()
    assert outcome.kept == ()

    # Empty store, everything gated, and a zero budget all stay empty.
    assert service.recall(RecallQuery(subject_id=SUBJECT, query="anything")) == ()
    assert isinstance(service.recall(RecallQuery(subject_id=SUBJECT, query="anything")), tuple)

    no_ref_memories = FakeMemoryRepository()
    no_ref_memories.save_memory(
        _memory(record_id="mem-noref", refs=False),
        idempotency_key="seed-noref",
    )
    no_ref_service = MemoryApplicationService(
        memories=no_ref_memories,
        events=FakeEventRepository(),
        config=ALL_ON,
    )
    gated = no_ref_service.recall(RecallQuery(subject_id=SUBJECT, query="prefers"))
    assert gated == ()
    assert gated.gated.stats.dropped_no_refs == 1

    memories = FakeMemoryRepository()
    memories.save_memory(_memory(record_id="mem-x"), idempotency_key="x")
    zero = MemoryApplicationService(
        memories=memories,
        events=FakeEventRepository(),
        config=PipelineConfig(
            enable_ranking=True,
            enable_gate=True,
            enable_budget=True,
            max_chars=0,
        ),
    ).recall(RecallQuery(subject_id=SUBJECT, query="prefers"))
    assert zero == ()
    assert zero.trimmed.text == ""
    assert zero.trimmed.dropped_blocks == ("mem-x",)


# --- all switches off -----------------------------------------------------


def test_all_switches_off_matches_legacy_record_and_recall() -> None:
    config = PipelineConfig()
    assert not config.write_enabled
    assert not config.recall_enabled

    memories = FakeMemoryRepository()
    events = FakeEventRepository()
    service = MemoryApplicationService(memories=memories, events=events, config=config)
    memory = _memory(record_id="mem-legacy", content="prefers concise summaries")
    event = _event("legacy payload", event_id="evt-legacy")

    outcome = service.record(memory, event, idempotency_key="k-legacy")

    assert outcome.candidates == (memory,)
    assert outcome.kept == (memory,)
    assert events.get_event("evt-legacy") == event

    query = RecallQuery(subject_id=SUBJECT, query="concise", limit=1)
    expected = tuple(sorted(memories.recall(query), key=lambda hit: hit.score, reverse=True)[:1])
    hits = service.recall(query)
    assert isinstance(hits, tuple)
    assert hits == expected
    for got, want in zip(hits, expected, strict=True):
        assert got.memory == want.memory
        assert got.score == want.score
        assert got.explanation == want.explanation
        assert got.source_refs == want.source_refs


def test_legacy_record_keeps_composed_idempotency_and_partial_semantics() -> None:
    service, memories, events = _service(PipelineConfig())
    memory = _memory()
    event = _event("legacy payload", event_id="evt-1")

    memories.fail_next_save()
    with pytest.raises(StorageError) as excinfo:
        service.record(memory, event, idempotency_key="k-retry")

    assert excinfo.value.partial == {
        "completed": ["event"],
        "pending": ["memory"],
        "idempotency_key": "k-retry",
    }
    assert events.get_event("evt-1") is not None

    service.record(memory, event, idempotency_key="k-retry")
    assert [hit.memory.record_id for hit in service.recall(
        RecallQuery(subject_id=SUBJECT, query="")
    )] == ["mem-1"]


# --- S3-28 ranking weights and relevance floor -----------------------------


def _weight_race_service(config: PipelineConfig) -> MemoryApplicationService:
    """Old record matching half the query vs a fresh record matching nothing."""
    memories = FakeMemoryRepository()
    memories.save_memory(
        _memory(
            record_id="mem-old",
            content="alpha beta",
            created_at=NOW.replace(year=NOW.year - 1),
        ),
        idempotency_key="old",
    )
    memories.save_memory(
        _memory(record_id="mem-fresh", content="unrelated"), idempotency_key="fresh"
    )
    return MemoryApplicationService(
        memories=memories,
        events=FakeEventRepository(),
        config=config,
    )


def test_keyword_weight_is_passed_from_pipeline_config_to_ranker() -> None:
    query = RecallQuery(
        subject_id=SUBJECT,
        query="alpha beta gamma delta",
    )
    fresh_first = _weight_race_service(PipelineConfig(enable_ranking=True)).recall(query)
    keyword_only = RecallWeights(keyword=1.0, freshness=0.0, vector=0.0, char_weight=0.0)
    keyword_first = _weight_race_service(
        PipelineConfig(enable_ranking=True, recall_weights=keyword_only)
    ).recall(query)

    assert [hit.memory.record_id for hit in fresh_first] == ["mem-fresh", "mem-old"]
    assert [hit.memory.record_id for hit in keyword_first] == ["mem-old", "mem-fresh"]


def test_relevance_floor_returns_empty_when_top1_is_below_it() -> None:
    query = RecallQuery(
        subject_id=SUBJECT,
        query="alpha gamma delta epsilon",
    )
    service = _weight_race_service(PipelineConfig(enable_ranking=True, min_top_score=0.6))

    assert service.recall(query) == ()


def test_relevance_floor_zero_keeps_legacy_return() -> None:
    query = RecallQuery(
        subject_id=SUBJECT,
        query="alpha gamma delta epsilon",
    )
    service = _weight_race_service(PipelineConfig(enable_ranking=True, min_top_score=0.0))

    assert len(service.recall(query)) == 2

