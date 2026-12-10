"""Baseline definitions and the in-memory repository the harness runs against.

The four baselines are the dispatch's comparison matrix:

===========  =================================================================
``legacy``   every ``PipelineConfig`` switch off — the pre-S3-20 direct path
``pipeline`` every switch on (extraction + dedup + ranking + gate + budget)
``no_gate``  pipeline with the ``source_refs`` exit gate disabled
``no_rank``  pipeline with the hybrid ranker disabled
===========  =================================================================

The harness owns a tiny repository instead of reusing ``FakeMemoryRepository``
for one reason: the fake applies ``query.limit`` *inside* ``recall()`` after its
own naive score sort. That would pre-select candidates before the Core's ranker
ever sees them and make the ranking baseline meaningless. :class:`EvalMemoryRepository`
returns every candidate for the subject and leaves ordering to the Core.

Its ``score`` is a deliberately simple, deterministic unigram overlap (ASCII
words and individual CJK characters). That is what a pre-S3-20 adapter could
reasonably have produced without a tokenizer dependency, and it gives the
``legacy`` baseline a real, non-zero lexical signal instead of a strawman.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final

from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.domain.models import (
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
)

__all__ = [
    "BASELINES",
    "EVAL_MAX_CHARS",
    "Baseline",
    "EvalMemoryRepository",
    "build_repository",
    "select_baselines",
]

EVAL_MAX_CHARS: Final = 240
"""Budget used by the eval pipeline baselines.

The default 3500-char budget is realistic for a host prompt but far larger than
a synthetic corpus, so ``budget_hit`` would never fire. 240 keeps the budget
mechanism measurable without changing the Core's default.
"""

LEGACY_CONFIG: Final = PipelineConfig()
PIPELINE_CONFIG: Final = PipelineConfig(
    enable_extraction=True,
    enable_dedup=True,
    enable_ranking=True,
    enable_gate=True,
    enable_budget=True,
    max_chars=EVAL_MAX_CHARS,
)
NO_GATE_CONFIG: Final = replace(PIPELINE_CONFIG, enable_gate=False)
NO_RANK_CONFIG: Final = replace(PIPELINE_CONFIG, enable_ranking=False)


@dataclass(frozen=True, slots=True)
class Baseline:
    """One named configuration in the comparison table."""

    name: str
    description: str
    config: PipelineConfig


BASELINES: Final[tuple[Baseline, ...]] = (
    Baseline(
        name="legacy",
        description="全部开关关闭：按仓库分数直进直出，无排序/门/预算",
        config=LEGACY_CONFIG,
    ),
    Baseline(
        name="pipeline",
        description="全部开关打开：抽取+去重+混合排序+出口门+预算",
        config=PIPELINE_CONFIG,
    ),
    Baseline(
        name="no_gate",
        description="管线全开但关闭 source_refs 出口门",
        config=NO_GATE_CONFIG,
    ),
    Baseline(
        name="no_rank",
        description="管线全开但关闭混合排序",
        config=NO_RANK_CONFIG,
    ),
)

_TERM_RE: Final = re.compile(r"[a-z0-9]+|[\u3400-\u4dbf\u4e00-\u9fff]")


def _legacy_terms(query: str) -> tuple[str, ...]:
    """Return distinct ASCII words and CJK unigrams from ``query``."""
    terms: list[str] = []
    seen: set[str] = set()
    for match in _TERM_RE.finditer(query.casefold()):
        term = match.group(0)
        if term not in seen:
            seen.add(term)
            terms.append(term)
    return tuple(terms)


class EvalMemoryRepository:
    """In-memory ``MemoryRepository`` that returns every candidate.

    ``recall()`` does not honour ``query.limit``: limiting before ranking is the
    adapter behaviour this harness is trying to measure, not inherit. The
    service applies ``limit`` after the pipeline stages.
    """

    def __init__(self) -> None:
        self._records: dict[str, MemoryRecord] = {}

    def add(self, memory: MemoryRecord) -> None:
        """Seed one record. Seeding bypasses the write pipeline on purpose."""
        self._records[memory.record_id] = memory

    def save_memory(self, memory: MemoryRecord, *, idempotency_key: str) -> None:
        # The harness never exercises record(); kept so the object satisfies the
        # MemoryRepository protocol the service is typed against.
        self._records[memory.record_id] = memory

    def recall(self, query: RecallQuery) -> tuple[RecallHit, ...]:
        terms = _legacy_terms(query.query)
        hits: list[RecallHit] = []
        for memory in self._records.values():
            if memory.subject_id != query.subject_id:
                continue
            if query.kinds and memory.kind not in query.kinds:
                continue
            folded = memory.content.casefold()
            matched = sum(1 for term in terms if term in folded)
            score = matched / len(terms) if terms else 0.0
            hits.append(
                RecallHit(
                    memory=memory,
                    score=score,
                    explanation=f"legacy unigram overlap {matched}/{len(terms)}",
                    source_refs=memory.source_refs,
                )
            )
        hits.sort(key=lambda hit: (-hit.score, hit.memory.record_id))
        return tuple(hits)

    def get_profile(self, subject_id: str) -> ProfileSnapshot | None:
        return None


def build_repository(memories: Sequence[MemoryRecord]) -> EvalMemoryRepository:
    """Build a seeded repository from one corpus."""
    repository = EvalMemoryRepository()
    for memory in memories:
        repository.add(memory)
    return repository


def select_baselines(names: Sequence[str]) -> tuple[Baseline, ...]:
    """Return baselines by name, preserving the requested order.

    ``("all",)`` returns every baseline. Unknown names raise ``ValueError`` so a
    typo never silently shrinks the comparison table.
    """
    if len(names) == 1 and names[0] == "all":
        return BASELINES
    known = {baseline.name: baseline for baseline in BASELINES}
    selected: list[Baseline] = []
    seen: set[str] = set()
    for name in names:
        cleaned = name.strip()
        if not cleaned:
            continue
        if cleaned not in known:
            raise ValueError(f"unknown baseline {cleaned!r}; choose from {sorted(known)}")
        if cleaned in seen:
            raise ValueError(f"duplicate baseline {cleaned!r}")
        seen.add(cleaned)
        selected.append(known[cleaned])
    if not selected:
        raise ValueError("no baseline selected")
    return tuple(selected)
