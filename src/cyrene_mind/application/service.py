"""Application use cases. No host SDK or concrete database dependency.

S3-20 wires the previously unused application modules into the two use cases:

* ``record()`` extracts candidates from one event (rule-first), deduplicates the
  same batch by content hash, and writes what survives. A failed write is
  reported per record instead of rolling the batch back; conflicts are returned
  to the caller, never swallowed.
* ``recall()`` ranks with the hybrid scorer, applies the ``source_refs`` exit
  gate, then fits the surviving blocks into the character budget — in that
  order, always.

Every stage is behind :class:`PipelineConfig`. All switches default to
``False``, so a caller that does not opt in gets the pre-S3-20 behaviour exactly
(one event + one caller-supplied memory, repository order for recall).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from cyrene_mind.application.budget import Block, Trimmed, fit
from cyrene_mind.application.dedup import DedupPlan, DedupPlanner
from cyrene_mind.application.extraction import MemoryExtractor
from cyrene_mind.application.pipeline import (
    PipelineConfig,
    RecallResult,
    RecordOutcome,
    WriteFailure,
    fallback_candidate,
    untrimmed,
)
from cyrene_mind.application.ports import Clock, EventRepository, MemoryRepository
from cyrene_mind.application.recall import (
    HybridRanker,
    RankedItem,
    RankedRecall,
    RecallGate,
    RecallStats,
)
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
)
from cyrene_mind.errors import (
    Conflict,
    NotFound,
    PartialProgress,
    StorageError,
)

_ZERO_CHANNEL_SCORE = 0.0
"""Explicit channel score for a trace built without the hybrid ranker."""


@dataclass(frozen=True, slots=True)
class _BoundPayload:
    """The Event + candidate batch a single idempotency key was bound to."""

    event: EventEnvelope
    candidates: tuple[MemoryRecord, ...]
    outcome: RecordOutcome


class MemoryApplicationService:
    def __init__(
        self,
        memories: MemoryRepository,
        events: EventRepository,
        config: PipelineConfig | None = None,
        *,
        extractor: MemoryExtractor | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._memories = memories
        self._events = events
        self._config = config if config is not None else PipelineConfig()
        self._extractor = extractor if extractor is not None else MemoryExtractor()
        self._clock = clock
        # Composed idempotency lives in the service, not in the stores: the
        # frozen Ports can only dedupe by key, so a store that ignores payload
        # differences would otherwise dedupe silently. The binding is
        # process-local because no Port can look a key up again after a restart.
        self._bound_payloads: dict[str, _BoundPayload] = {}

    @property
    def config(self) -> PipelineConfig:
        """The stage switches this service runs with; read-only."""
        return self._config

    # --- record -----------------------------------------------------------

    def record(
        self,
        memory: MemoryRecord | EventEnvelope | None = None,
        event: EventEnvelope | None = None,
        *,
        idempotency_key: str,
    ) -> RecordOutcome:
        """Persist one event and the memory candidates derived from it.

        Accepted call shapes:

        * ``record(memory, event, idempotency_key=...)`` — the pre-S3-20 form.
          With every pipeline switch off this is the exact legacy write path.
        * ``record(event, idempotency_key=...)`` / ``record(event=event, ...)``
          — the extraction form. Candidates come from the event.

        When ``enable_extraction`` is on, the event is the source of truth and a
        supplied ``memory`` is ignored. When it is off, a supplied ``memory`` is
        the trusted legacy payload.

        Write order is fixed: the event trail is appended first (it is the
        recovery anchor), then the memories. There is no cross-store
        transaction; per-record failures are collected in
        :attr:`RecordOutcome.write_failures` and successful writes are kept.
        """
        if isinstance(memory, EventEnvelope):
            if event is not None:
                raise TypeError("record() received two events; pass one EventEnvelope")
            event = memory
            memory = None
        if event is None:
            raise TypeError("record() requires an EventEnvelope")
        if memory is not None and not isinstance(memory, MemoryRecord):
            raise TypeError("record() memory must be a MemoryRecord or None")

        if self._config.write_enabled:
            return self._record_pipeline(memory, event, idempotency_key)
        return self._record_legacy(memory, event, idempotency_key)

    def _record_legacy(
        self,
        memory: MemoryRecord | None,
        event: EventEnvelope,
        idempotency_key: str,
    ) -> RecordOutcome:
        """Pre-S3-20 behaviour: one event, one caller-supplied memory."""
        candidates: tuple[MemoryRecord, ...] = () if memory is None else (memory,)
        bound = self._bound_payloads.get(idempotency_key)
        if bound is not None:
            if bound.event != event or bound.candidates != candidates:
                raise Conflict(
                    f"idempotency key {idempotency_key!r} was already bound "
                    "to a different event/memory payload"
                )
            return bound.outcome

        # 1) Event first. A failure here leaves nothing written, so the retry is
        #    a clean first attempt and the original StorageError propagates.
        self._events.append_event(event, idempotency_key=idempotency_key)

        # 2) Memory second. A failure here is a recoverable partial write: the
        #    event is durable and the memory is still pending. The key stays
        #    unbound so a retry with the same payload can complete it.
        if memory is not None:
            try:
                self._memories.save_memory(memory, idempotency_key=idempotency_key)
            except StorageError as exc:
                partial: PartialProgress = {
                    "completed": ["event"],
                    "pending": ["memory"],
                    "idempotency_key": idempotency_key,
                }
                raise StorageError(
                    exc.message, retryable=exc.retryable, partial=partial
                ) from exc

        # Both writes succeeded: bind the key to the exact payload just stored.
        # Conflict from either store is not caught on purpose: reusing a key
        # with a different payload must surface as Conflict and never be
        # reported as a successful (or silently half-completed) write.
        outcome = RecordOutcome(candidates=candidates, kept=candidates)
        self._bound_payloads[idempotency_key] = _BoundPayload(
            event=event, candidates=candidates, outcome=outcome
        )
        return outcome

    def _record_pipeline(
        self,
        memory: MemoryRecord | None,
        event: EventEnvelope,
        idempotency_key: str,
    ) -> RecordOutcome:
        candidates, extraction_error = self._candidates(memory, event)

        bound = self._bound_payloads.get(idempotency_key)
        if bound is not None:
            if bound.event != event or bound.candidates != candidates:
                raise Conflict(
                    f"idempotency key {idempotency_key!r} was already bound "
                    "to a different event/memory payload"
                )
            return bound.outcome

        # The event trail is the recovery anchor; it is always written first.
        self._events.append_event(event, idempotency_key=idempotency_key)

        plan = (
            DedupPlanner().plan(candidates)
            if self._config.enable_dedup
            else DedupPlan(keep=candidates)
        )
        accepted, rejected = self._provenance(plan.keep)

        written: list[MemoryRecord] = []
        failures: list[WriteFailure] = []
        for record in accepted:
            try:
                self._memories.save_memory(
                    record,
                    idempotency_key=self._memory_key(idempotency_key, record),
                )
            except StorageError as exc:
                failures.append(
                    WriteFailure(
                        memory=record,
                        message=exc.message,
                        retryable=exc.retryable,
                    )
                )
            else:
                written.append(record)

        outcome = RecordOutcome(
            candidates=candidates,
            kept=tuple(written),
            dropped=plan.drop,
            conflicts=plan.conflicts,
            write_failures=tuple(failures),
            rejected_no_refs=rejected,
            extraction_error=extraction_error,
        )
        # Only a fully successful batch is bound. A partial batch stays unbound
        # so the same key can retry and converge; successful records are already
        # idempotent under their derived keys.
        if not failures:
            self._bound_payloads[idempotency_key] = _BoundPayload(
                event=event, candidates=candidates, outcome=outcome
            )
        return outcome

    def _candidates(
        self, memory: MemoryRecord | None, event: EventEnvelope
    ) -> tuple[tuple[MemoryRecord, ...], str | None]:
        """Return the candidate batch and, if extraction failed, its error.

        An extractor failure never blocks the event: the whole event becomes one
        coarse candidate so the original text stays traceable.
        """
        if not self._config.enable_extraction:
            return (() if memory is None else (memory,)), None
        try:
            return tuple(self._extractor.extract(event)), None
        except Exception as exc:  # noqa: BLE001 - a broken extractor is reported, not raised
            message = str(exc).strip()
            error = f"{type(exc).__name__}: {message}" if message else type(exc).__name__
            return (fallback_candidate(event),), error

    def _provenance(
        self, records: Sequence[MemoryRecord]
    ) -> tuple[tuple[MemoryRecord, ...], tuple[MemoryRecord, ...]]:
        """Split candidates by the ``source_refs`` exit gate.

        The gate belongs to extraction-produced candidates; a caller-supplied
        legacy memory is trusted as-is so the old API keeps its behaviour.
        """
        if not self._config.enable_extraction:
            return tuple(records), ()
        accepted = tuple(record for record in records if record.source_refs)
        rejected = tuple(record for record in records if not record.source_refs)
        return accepted, rejected

    @staticmethod
    def _memory_key(idempotency_key: str, record: MemoryRecord) -> str:
        """Derive a per-record key so a batch never collides on one key."""
        return f"{idempotency_key}::{record.record_id}"

    # --- migration (restore) writes ---------------------------------------

    def import_events(
        self, items: Sequence[tuple[EventEnvelope, str]]
    ) -> int:
        """Restore historical events, returning how many were newly inserted.

        This is the *restore* path, not the live path: the caller already knows
        the event and owns the idempotency key, so nothing is extracted or
        deduped here. Keys are passed through untouched — the importer's keys
        are already in the store from earlier direct-write runs, and deriving
        new ones would make a rerun insert duplicates instead of converging.

        Unlike :meth:`record`, a restore is allowed to span a whole batch: the
        adapter writes it in one transaction when it supports batching.
        """
        appended = 0
        for event, idempotency_key in items:
            self._events.append_event(event, idempotency_key=idempotency_key)
            appended += 1
        return appended

    def import_memories(self, items: Sequence[tuple[MemoryRecord, str]]) -> int:
        """Restore historical memories, returning how many were newly inserted.

        Same contract as :meth:`import_events`: keys are passed through
        verbatim so a rerun converges. Batching is delegated to the repository
        when it exposes ``save_many`` — the SQLite adapter writes one
        transaction instead of 268, which is the difference between "fast" and
        "importer feels hung".
        """
        pairs = list(items)
        batch_save = getattr(self._memories, "save_many", None)
        if callable(batch_save):
            return int(batch_save(pairs))
        inserted = 0
        for memory, idempotency_key in pairs:
            self._memories.save_memory(memory, idempotency_key=idempotency_key)
            inserted += 1
        return inserted

    # --- recall -----------------------------------------------------------

    def recall(
        self,
        query: RecallQuery,
        *,
        vector_scores: Mapping[str, float] | None = None,
        max_chars: int | None = None,
    ) -> RecallResult:
        """Return hits after ranking, the provenance gate and the budget.

        The stage order is fixed: rank -> gate -> budget. Trimming before
        ranking would let the budget decide relevance, which is exactly the
        mistake this pipeline exists to avoid.

        ``vector_scores`` is optional; when omitted the ranker redistributes the
        vector weight across keyword and freshness. A tuple of
        :class:`RecallHit` is returned (with the stage trace attached), so the
        pre-S3-20 callers keep working.
        """
        # 先按候选池取粗筛结果，再精排；直接用 query.limit 会让仓库先截断，
        # 精排只能在 10 条里挑，中文整句失效时会退化成「字典序前十」。
        pool = max(query.limit, self._config.candidate_pool)
        found = list(self._memories.recall(replace(query, limit=pool)))
        if query.kinds:
            found = [hit for hit in found if hit.memory.kind in query.kinds]

        if not self._config.recall_enabled:
            return self._recall_legacy(found, query)

        ranked, originals = self._rank(found, query, vector_scores)
        gated = RecallGate().apply(ranked) if self._config.enable_gate else ranked
        items = gated.items[: query.limit]

        blocks = self._blocks(items)
        budget = self._config.max_chars if max_chars is None else max_chars
        trimmed = fit(blocks, budget) if self._config.enable_budget else untrimmed(blocks)

        dropped = set(trimmed.dropped_blocks)
        hits = tuple(
            self._as_hit(item, originals)
            for item in items
            if item.record.record_id not in dropped
        )
        return RecallResult(
            hits,
            ranked=ranked,
            gated=gated,
            trimmed=trimmed,
            stats=gated.stats,
        )

    def _recall_legacy(
        self, found: Sequence[RecallHit], query: RecallQuery
    ) -> RecallResult:
        """Pre-S3-20 behaviour: repository order, score sort, limit."""
        ordered = sorted(found, key=lambda hit: hit.score, reverse=True)
        hits = tuple(ordered[: query.limit])
        ranked = _ranked_from_hits(hits)
        empty = Trimmed(text="", used_chars=0, total_chars_before=0)
        return RecallResult(
            hits,
            ranked=ranked,
            gated=ranked,
            trimmed=empty,
            stats=ranked.stats,
        )

    def _rank(
        self,
        found: Sequence[RecallHit],
        query: RecallQuery,
        vector_scores: Mapping[str, float] | None,
    ) -> tuple[RankedRecall, dict[str, RecallHit]]:
        """Rank the candidates, or keep the legacy score order when disabled."""
        if not self._config.enable_ranking:
            ordered = sorted(found, key=lambda hit: hit.score, reverse=True)
            return _ranked_from_hits(ordered), {
                hit.memory.record_id: hit for hit in ordered
            }

        ranker = HybridRanker(
            weights=self._config.recall_weights,
            min_score=self._config.min_top_score,
        )
        now = self._clock.now_utc() if self._clock is not None else None
        ranked = ranker.rank(
            query.query,
            [hit.memory for hit in found],
            vector_scores,
            now=now,
        )
        return ranked, {hit.memory.record_id: hit for hit in found}

    def _blocks(self, items: Sequence[RankedItem]) -> tuple[Block, ...]:
        """Render ranked items as budget blocks in rank order."""
        return tuple(
            Block(
                section=item.record.record_id,
                text=item.record.content,
                priority=max(0, 100 - index),
            )
            for index, item in enumerate(items)
        )

    def _as_hit(
        self, item: RankedItem, originals: Mapping[str, RecallHit]
    ) -> RecallHit:
        """Convert one ranked item to the public hit shape."""
        if not self._config.enable_ranking:
            original = originals.get(item.record.record_id)
            if original is not None and original.memory == item.record:
                return original
        return RecallHit(
            memory=item.record,
            score=item.score,
            explanation=(
                f"hybrid rank: keyword={item.keyword_score:.3f} "
                f"freshness={item.freshness_score:.3f} "
                f"vector={item.vector_score:.3f}"
            ),
            source_refs=item.record.source_refs,
        )

    # --- profile ----------------------------------------------------------

    def get_profile(self, subject_id: str) -> ProfileSnapshot:
        """Return the profile snapshot, turning the port's ``None`` into NotFound."""
        profile = self._memories.get_profile(subject_id)
        if profile is None:
            raise NotFound(f"profile for subject {subject_id!r} not found")
        return profile


def _ranked_from_hits(hits: Sequence[RecallHit]) -> RankedRecall:
    """Build a rank trace from plain repository hits (stage disabled)."""
    items = tuple(
        RankedItem(
            record=hit.memory,
            score=hit.score,
            keyword_score=_ZERO_CHANNEL_SCORE,
            freshness_score=_ZERO_CHANNEL_SCORE,
            vector_score=_ZERO_CHANNEL_SCORE,
        )
        for hit in hits
    )
    return RankedRecall(
        items=items,
        stats=RecallStats(candidate_count=len(items), returned_count=len(items)),
    )
