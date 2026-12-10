"""Pipeline configuration and trace types for the S3-20 wiring.

The seven Stage 3 modules were pure logic with no caller. This module holds the
small amount of glue the service needs so the wiring itself stays readable and
testable:

* :class:`PipelineConfig` is the rollback surface. Every switch defaults to
  ``False``, so a service built without a config keeps the pre-S3-20 behaviour
  bit for bit. Turning one switch on enables exactly that stage.
* :class:`RecordOutcome` reports what the write pipeline decided. Conflicts and
  per-record write failures are returned, never swallowed.
* :class:`RecallResult` is a real ``tuple[RecallHit, ...]`` (the old recall
  return type) that additionally carries the ranking / gate / budget trace, so
  existing callers keep unpacking a tuple while new callers can audit it.
* :func:`fallback_candidate` builds the "whole event as one memory" record used
  when extraction raises: losing the event trail is worse than storing a coarse
  record.

Nothing here performs I/O. The service owns the repositories; this module owns
the shape of the traces.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Final

from cyrene_mind.application.budget import Block, Trimmed, render
from cyrene_mind.application.dedup import DedupConflict
from cyrene_mind.application.recall import RankedRecall, RecallStats, RecallWeights
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    RecallHit,
    SourceRef,
)

__all__ = [
    "DEFAULT_MAX_CHARS",
    "PipelineConfig",
    "RecallResult",
    "RecordOutcome",
    "WriteFailure",
    "fallback_candidate",
    "untrimmed",
]

DEFAULT_MAX_CHARS: Final = 3500
"""Budget used when :class:`PipelineConfig` does not override it."""

_FALLBACK_TEXT_KEYS: Final = ("content", "text", "message")


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    """Per-stage switches for the two pipelines.

    Every switch defaults to ``False`` so the rollout is opt-in and a caller can
    roll back one stage at a time. With all switches off, ``record()`` and
    ``recall()`` reproduce the pre-S3-20 implementation.
    """

    enable_extraction: bool = False
    enable_dedup: bool = False
    enable_ranking: bool = False
    enable_gate: bool = False
    enable_budget: bool = False
    max_chars: int = DEFAULT_MAX_CHARS
    # 取候选阶段向仓库要多少条。仓库负责粗筛并截断，若直接用 query.limit
    # （通常 10）当上限，精排拿到的永远只有 10 条候选，排得再准也救不回
    # 被截掉的那批。128 是小库安全值，大库另议。
    candidate_pool: int = 128
    # None 保持历史默认：HybridRanker 走 keyword/freshness 两路，NEUTRAL 不启用
    # 单字通道，与 S3-03 的行为逐位一致。显式传入 RecallWeights 才会改变融合权重。
    recall_weights: RecallWeights | None = None
    # 相关性下限：融合后 top1 分数低于该值时返回空列表（0 表示关闭）。
    min_top_score: float = 0.0

    @property
    def write_enabled(self) -> bool:
        """Whether ``record()`` should run the multi-candidate write pipeline."""
        return self.enable_extraction or self.enable_dedup

    @property
    def recall_enabled(self) -> bool:
        """Whether ``recall()`` should run the rank/gate/budget pipeline."""
        return self.enable_ranking or self.enable_gate or self.enable_budget


@dataclass(frozen=True, slots=True)
class WriteFailure:
    """One candidate that the repository refused to store."""

    memory: MemoryRecord
    message: str
    retryable: bool = True


@dataclass(frozen=True, slots=True)
class RecordOutcome:
    """Result of one write pipeline run.

    ``kept`` contains only the records actually written; ``dropped`` are
    deduplicated candidates; ``conflicts`` are the dedup kind-mismatch groups;
    ``write_failures`` are per-record storage errors that did not roll back the
    successful writes. ``rejected_no_refs`` is the provenance gate at write
    time, counted instead of silently discarded.
    """

    candidates: tuple[MemoryRecord, ...] = ()
    kept: tuple[MemoryRecord, ...] = ()
    dropped: tuple[MemoryRecord, ...] = ()
    conflicts: tuple[DedupConflict, ...] = ()
    write_failures: tuple[WriteFailure, ...] = ()
    rejected_no_refs: tuple[MemoryRecord, ...] = ()
    extraction_error: str | None = None


class RecallResult(tuple[RecallHit, ...]):
    """Final recall hits plus the trace of how they were produced.

    It subclasses ``tuple`` on purpose: the pre-S3-20 ``recall()`` returned a
    tuple of :class:`RecallHit`, and callers (including the shadow adapter)
    still iterate, index, ``len()`` and compare it as a tuple. The extra
    attributes expose the individual stages without changing that surface.
    """

    ranked: RankedRecall
    gated: RankedRecall
    trimmed: Trimmed
    stats: RecallStats

    def __new__(
        cls,
        hits: tuple[RecallHit, ...] = (),
        *,
        ranked: RankedRecall,
        gated: RankedRecall,
        trimmed: Trimmed,
        stats: RecallStats,
    ) -> RecallResult:
        result = super().__new__(cls, hits)
        result.ranked = ranked
        result.gated = gated
        result.trimmed = trimmed
        result.stats = stats
        return result


def _event_text(event: EventEnvelope) -> str:
    """Return the event's human text, falling back to a canonical payload dump."""
    for key in _FALLBACK_TEXT_KEYS:
        value = event.payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return json.dumps(event.payload, ensure_ascii=False, sort_keys=True, default=str)


def fallback_candidate(event: EventEnvelope) -> MemoryRecord:
    """Turn a whole event into one coarse memory when extraction fails.

    The record always carries a ``source_refs`` entry pointing at the event, so
    the original text stays traceable even though the extractor could not run.
    """
    text = _event_text(event)
    digest = hashlib.sha256(
        f"{event.event_id}\x1ffallback\x1f{text}".encode()
    ).hexdigest()
    refs: list[SourceRef] = [
        SourceRef(
            source_system="event",
            source_id=event.event_id,
            content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            session_id=_session_id(event),
        )
    ]
    for ref in event.source_refs:
        if ref not in refs:
            refs.append(ref)
    return MemoryRecord(
        record_id=f"mem-{digest[:24]}",
        subject_id=event.subject_id,
        kind=MemoryKind.EPISODIC,
        content=text,
        created_at=event.occurred_at,
        source_refs=tuple(refs),
        confidence=0.3,
        metadata={"rule": "extraction_fallback", "event_id": event.event_id},
    )


def _session_id(event: EventEnvelope) -> str | None:
    value = event.payload.get("session_id")
    return value if isinstance(value, str) and value.strip() else None


def untrimmed(blocks: tuple[Block, ...]) -> Trimmed:
    """Return the unlimited-budget rendering, for when the budget is disabled."""
    text = render(blocks)
    return Trimmed(text=text, used_chars=len(text), total_chars_before=len(text))
