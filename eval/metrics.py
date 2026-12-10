"""Pure metric functions for the memory evaluation harness.

Every function has a hand-computed unit test (``tests/test_eval_metrics.py``):
the expected value is written next to the input, not inferred from the
implementation. Nothing here touches the clock, the filesystem or the Core —
except :func:`budget_hit`, whose input is the Core's immutable ``Trimmed``
report.

Conventions that the rest of the harness relies on:

* Expected ids / refs are treated as a set; duplicates in the answer key do not
  inflate the denominator.
* An empty answer key returns ``0.0`` for recall / MRR / coverage because there
  is nothing to hit. The runner excludes refusal questions from those averages
  instead of letting them drag the score down.
* ``false_memory_rate`` counts a hit as false when it carries no source ref, or
  when none of its sources is in the supplied evidence table. The evidence table
  is the set of trusted source ids; one trusted ref is enough to make the hit
  traceable.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Protocol

from cyrene_mind.application.budget import Trimmed
from cyrene_mind.domain.models import SourceRef

__all__ = [
    "budget_hit",
    "evidence_coverage",
    "false_memory_rate",
    "injected_chars",
    "latency_ms",
    "mrr",
    "percentile",
    "recall_at_k",
]


def recall_at_k(
    expected_ids: Sequence[str], returned_ids: Sequence[str], k: int
) -> float:
    """Fraction of expected ids present in the first ``k`` returned ids.

    ``k`` must be positive. The denominator is the number of distinct expected
    ids, so recalling one of two required memories scores ``0.5``.
    """
    if isinstance(k, bool) or not isinstance(k, int):
        raise TypeError("k must be an int")
    if k < 1:
        raise ValueError("k must be >= 1")
    expected = tuple(dict.fromkeys(expected_ids))
    if not expected:
        return 0.0
    top_k = set(returned_ids[:k])
    hits = sum(1 for record_id in expected if record_id in top_k)
    return hits / len(expected)


def mrr(expected_ids: Sequence[str], returned_ids: Sequence[str]) -> float:
    """Reciprocal rank of the first returned id that is in the answer key.

    Returns ``0.0`` when the answer key is empty or nothing hits.
    """
    expected = set(expected_ids)
    if not expected:
        return 0.0
    for rank, record_id in enumerate(returned_ids, start=1):
        if record_id in expected:
            return 1.0 / rank
    return 0.0


def evidence_coverage(
    expected_refs: Sequence[str], hit_source_refs: Sequence[str]
) -> float:
    """Fraction of expected source ids that appear in the returned sources."""
    expected = tuple(dict.fromkeys(expected_refs))
    if not expected:
        return 0.0
    returned = set(hit_source_refs)
    covered = sum(1 for source_id in expected if source_id in returned)
    return covered / len(expected)


class _HasSourceRefs(Protocol):
    """Minimal interface shared by ``RecallHit`` and ``MemoryRecord``."""

    @property
    def source_refs(self) -> Sequence[SourceRef]: ...


def false_memory_rate(
    hits: Sequence[_HasSourceRefs], evidence: Iterable[str]
) -> float:
    """Fraction of hits that are unsourced or have no trusted source.

    ``evidence`` is an iterable of trusted source ids (not memory ids). An empty
    hit list has a rate of ``0.0`` by definition: nothing false was injected.
    """
    trusted = set(evidence)
    if not hits:
        return 0.0
    false = 0
    for hit in hits:
        refs = hit.source_refs
        if not refs or not any(ref.source_id in trusted for ref in refs):
            false += 1
    return false / len(hits)


def injected_chars(text: str) -> int:
    """Number of characters in the rendered injection block."""
    return len(text)


def budget_hit(trimmed: Trimmed, max_chars: int) -> bool:
    """Whether the pre-trim rendering exceeded the character budget.

    ``max_chars`` is clamped at zero, matching ``budget.fit``. A legacy run with
    no budget never calls this; the runner reports ``False`` there.
    """
    if isinstance(max_chars, bool) or not isinstance(max_chars, int):
        raise TypeError("max_chars must be an int")
    return trimmed.total_chars_before > max(0, max_chars)


def latency_ms(started: float, finished: float) -> float:
    """Convert two ``perf_counter()`` readings into milliseconds."""
    return (finished - started) * 1000.0


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile (``p`` in ``[0, 100]``).

    The nearest-rank definition is used because it is easy to verify by hand:
    ``percentile([10, 20, 30, 40], 50) == 20`` and
    ``percentile([10, 20, 30, 40], 95) == 40``.
    """
    if not values:
        return 0.0
    if isinstance(p, bool) or not isinstance(p, (int, float)):
        raise TypeError("p must be a number")
    if not math.isfinite(float(p)) or not 0.0 <= float(p) <= 100.0:
        raise ValueError("p must be in [0, 100]")
    ordered = sorted(values)
    rank = max(1, math.ceil(float(p) / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]
