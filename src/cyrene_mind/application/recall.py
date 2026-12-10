"""Hybrid recall ranking and the ``source_refs`` exit gate (S3-03).

Recall used to be "whatever the repository returned, in whatever order": the
adapter owned ordering and scoring, so the Core could neither explain nor
improve recall quality, and records without provenance were injected into the
context as if they were sourced.

This module moves both decisions into the application layer without touching
the frozen Ports:

* :class:`HybridRanker` fuses three explainable channels into one
  deterministic order — keyword hit ratio, time freshness and optional vector
  similarity. Each channel is normalised to ``0..1`` before fusion.
* :class:`QueryIntent` adds a deterministic query-intent channel. It does not
  add a fourth score: it only redistributes the existing three weights, with
  the same formula. ``EARLIEST`` gives freshness a small negative weight so
  "earliest" questions rank older records first; ``LATEST`` amplifies
  freshness; ``NEUTRAL`` keeps the weights untouched.
* :class:`RecallWeights` adds an optional CJK single-character keyword channel.
  Bigrams remain the primary signal; single characters are down-weighted and
  stop characters are ignored. ``char_weight=0.0`` restores the old keyword
  score exactly.
* :class:`RecallGate` is the fixed exit check: a record whose ``source_refs``
  is empty never reaches downstream injection. Blocked records are not silently
  dropped; they are counted and their ``record_id`` values are kept for audit.

Pipeline order is fixed and non-negotiable: ``HybridRanker.rank`` sorts first,
``RecallGate.apply`` filters second, and only the gated result is returned for
injection. Both classes are pure: no repository, no clock of their own, no I/O.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from cyrene_mind.domain.models import MemoryRecord
from cyrene_mind.domain.text import query_terms as _shared_query_terms

__all__ = [
    "DEFAULT_CHAR_WEIGHT",
    "DEFAULT_FRESHNESS_HALF_LIFE",
    "DEFAULT_INTENT_WEIGHTS",
    "DEFAULT_RECALL_WEIGHTS",
    "DEFAULT_WEIGHTS",
    "AppliedWeights",
    "FusionWeights",
    "HybridRanker",
    "IntentWeights",
    "QueryIntent",
    "RankedItem",
    "RankedRecall",
    "RecallGate",
    "RecallStats",
    "RecallWeights",
    "classify_intent",
]

DEFAULT_FRESHNESS_HALF_LIFE: Final = timedelta(days=30)
"""Age at which the freshness channel halves, unless the ranker is told otherwise."""


@dataclass(frozen=True, slots=True)
class FusionWeights:
    """Relative weight of the three recall channels.

    Weights need not sum to one: the ranker normalises them, so callers can pass
    ratios such as ``FusionWeights(2, 1, 1)``. Negative or non-finite values are
    rejected because they would invert or poison the ranking.
    """

    keyword: float = 0.45
    freshness: float = 0.25
    vector: float = 0.30

    def __post_init__(self) -> None:
        for name, value in (
            ("keyword", self.keyword),
            ("freshness", self.freshness),
            ("vector", self.vector),
        ):
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"weight {name!r} must be a finite number >= 0")
        if self.total() <= 0.0:
            raise ValueError("at least one fusion weight must be positive")

    def total(self) -> float:
        """Return the raw sum used as the normalisation denominator."""
        return self.keyword + self.freshness + self.vector

    def normalized(self) -> FusionWeights:
        """Return an equivalent weight set whose components sum to one."""
        total = self.total()
        return FusionWeights(
            keyword=self.keyword / total,
            freshness=self.freshness / total,
            vector=self.vector / total,
        )


DEFAULT_WEIGHTS: Final = FusionWeights()
"""Fixed fusion weights: keyword 0.45, freshness 0.25, vector 0.30."""


class QueryIntent(StrEnum):
    """Temporal intent parsed from the query text, without a model."""

    EARLIEST = "earliest"
    LATEST = "latest"
    NEUTRAL = "neutral"


_EARLIEST_RE: Final = re.compile(
    r"最早|第一次|初次|之前|原来|当初|一开始|曾经的|起初"
)
_LATEST_RE: Final = re.compile(r"最新|现在|目前|最近|如今|当前|改成了|变成")


def classify_intent(query: str) -> QueryIntent:
    """Classify temporal intent with deterministic regexes.

    If both vocabularies appear, the query is ambiguous and the result is
    ``NEUTRAL``: the ranker refuses to guess a direction.
    """
    earliest = _EARLIEST_RE.search(query) is not None
    latest = _LATEST_RE.search(query) is not None
    if earliest and latest:
        return QueryIntent.NEUTRAL
    if earliest:
        return QueryIntent.EARLIEST
    if latest:
        return QueryIntent.LATEST
    return QueryIntent.NEUTRAL


@dataclass(frozen=True, slots=True)
class AppliedWeights:
    """Channel weights actually used for one ranking call.

    Unlike :class:`FusionWeights` these may be negative: ``EARLIEST`` applies a
    small negative freshness weight so older records outrank newer ones with
    identical content. The three components always sum to ``1.0``.
    """

    keyword: float
    freshness: float
    vector: float

    def total(self) -> float:
        return self.keyword + self.freshness + self.vector


@dataclass(frozen=True, slots=True)
class IntentWeights:
    """Centralised modulation for the three intent classes.

    ``earliest_freshness_ratio`` is a *signed* multiplier on the base freshness
    weight. The default is negative: "earliest" must actively prefer older
    records, not merely prefer them a little less. The weight removed from /
    added to freshness is redistributed between keyword and vector in their
    original proportions, so the total stays ``1.0``.
    """

    earliest_freshness_ratio: float = -0.20
    latest_freshness_ratio: float = 1.60

    def __post_init__(self) -> None:
        for name, value in (
            ("earliest_freshness_ratio", self.earliest_freshness_ratio),
            ("latest_freshness_ratio", self.latest_freshness_ratio),
        ):
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if not -1.0 <= self.earliest_freshness_ratio <= 0.0:
            raise ValueError("earliest_freshness_ratio must be in [-1, 0]")
        if not 1.0 <= self.latest_freshness_ratio <= 3.0:
            raise ValueError("latest_freshness_ratio must be in [1, 3]")

    def resolve(self, intent: QueryIntent, base: FusionWeights) -> AppliedWeights:
        """Return the applied weights for ``intent`` on top of ``base``.

        ``NEUTRAL`` returns the base weights field for field, which is what
        keeps intent-neutral queries byte-identical to the pre-intent ranker.
        """
        if intent is QueryIntent.NEUTRAL:
            return AppliedWeights(
                keyword=base.keyword,
                freshness=base.freshness,
                vector=base.vector,
            )
        ratio = (
            self.earliest_freshness_ratio
            if intent is QueryIntent.EARLIEST
            else self.latest_freshness_ratio
        )
        target_freshness = base.freshness * ratio
        remaining = base.keyword + base.vector
        if remaining <= 0.0:
            # The base put all weight on freshness; there is nothing to
            # redistribute from, so keep a valid simplex.
            if target_freshness <= 1.0:
                half = (1.0 - target_freshness) / 2.0
                return AppliedWeights(keyword=half, freshness=target_freshness, vector=half)
            return AppliedWeights(keyword=0.0, freshness=1.0, vector=0.0)
        saved = base.freshness - target_freshness
        keyword = base.keyword + saved * (base.keyword / remaining)
        vector = base.vector + saved * (base.vector / remaining)
        total = math.fsum((keyword, target_freshness, vector))
        if total <= 0.0:
            return AppliedWeights(keyword=base.keyword, freshness=base.freshness, vector=base.vector)
        # Renormalise only for non-neutral intents; NEUTRAL already returned
        # above without touching a single field.
        return AppliedWeights(
            keyword=keyword / total,
            freshness=target_freshness / total,
            vector=vector / total,
        )


DEFAULT_INTENT_WEIGHTS: Final = IntentWeights()
"""Default modulation: EARLIEST freshness x -0.20, LATEST freshness x 1.60."""


DEFAULT_CHAR_WEIGHT: Final = 0.15
"""CJK single-character share of the keyword channel (bigrams keep 0.85)."""


@dataclass(frozen=True, slots=True)
class RecallWeights:
    """Fusion weights plus the optional CJK character sub-channel.

    ``char_weight=0.0`` disables the character channel and reproduces the old
    keyword score exactly. Values above ``0.5`` would make single characters
    dominate bigrams, so the field is validated to stay below that line.
    """

    keyword: float = 0.45
    freshness: float = 0.25
    vector: float = 0.30
    char_weight: float = DEFAULT_CHAR_WEIGHT

    def __post_init__(self) -> None:
        for name, value in (
            ("keyword", self.keyword),
            ("freshness", self.freshness),
            ("vector", self.vector),
        ):
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"weight {name!r} must be a finite number >= 0")
        if self.total() <= 0.0:
            raise ValueError("at least one fusion weight must be positive")
        if not math.isfinite(self.char_weight) or not 0.0 <= self.char_weight < 0.5:
            raise ValueError("char_weight must be finite and in [0, 0.5)")

    def total(self) -> float:
        return self.keyword + self.freshness + self.vector

    def fusion(self) -> FusionWeights:
        """Return the three-channel portion as a validated ``FusionWeights``."""
        return FusionWeights(
            keyword=self.keyword,
            freshness=self.freshness,
            vector=self.vector,
        )


DEFAULT_RECALL_WEIGHTS: Final = RecallWeights()
"""Default weights with the character channel enabled at 0.15."""


@dataclass(frozen=True, slots=True)
class RankedItem:
    """One candidate with its total score and per-channel explanation."""

    record: MemoryRecord
    score: float
    keyword_score: float
    freshness_score: float
    vector_score: float
    matched_terms: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RecallStats:
    """Counters and average channel scores behind one recall result.

    ``mean_*`` values are averaged over the items that survive the gate, i.e.
    over what is actually eligible for injection. A channel's weighted
    contribution is its mean multiplied by the matching field of
    ``effective_weights``.
    """

    candidate_count: int = 0
    returned_count: int = 0
    dropped_no_refs: int = 0
    dropped_record_ids: tuple[str, ...] = ()
    mean_keyword: float = 0.0
    mean_freshness: float = 0.0
    mean_vector: float = 0.0
    effective_weights: FusionWeights | AppliedWeights = DEFAULT_WEIGHTS
    intent: QueryIntent = QueryIntent.NEUTRAL


@dataclass(frozen=True, slots=True)
class RankedRecall:
    """Ranked candidates plus the stats describing how they got there."""

    items: tuple[RankedItem, ...] = ()
    stats: RecallStats = field(default_factory=RecallStats)


_CJK_RANGES: Final = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_TERM_RE: Final = re.compile(rf"[a-z0-9]+|[{_CJK_RANGES}]+")


def _query_terms(query: str) -> tuple[str, ...]:
    """Split ``query`` into deterministic, de-duplicated matching terms.

    实现下沉到 :mod:`cyrene_mind.domain.text`：适配器取候选时用的是同一套
    分词，两处各写一套会在中文上分叉（整句 vs 二元组）。
    """
    return _shared_query_terms(query)


def _is_cjk(run: str) -> bool:
    first = run[0]
    return (
        "\u3400" <= first <= "\u4dbf"
        or "\u4e00" <= first <= "\u9fff"
        or "\uf900" <= first <= "\ufaff"
    )


def _cjk_bigrams(run: str) -> tuple[str, ...]:
    if len(run) < 2:
        return (run,)
    return tuple(run[index : index + 2] for index in range(len(run) - 1))


def _term_in_content(term: str, folded_content: str) -> bool:
    if term.isascii():
        pattern = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
        return re.search(pattern, folded_content) is not None
    return term in folded_content


_STOP_CHARS: Final = frozenset("的了是我你他她它们这那在有也就都而及与着过吧吗呢啊呀哦嗯很更最不没")


def _char_terms(query: str) -> tuple[str, ...]:
    """Return de-duplicated, non-stop CJK single characters from ``query``."""
    terms: list[str] = []
    seen: set[str] = set()
    for match in _TERM_RE.finditer(query.casefold()):
        run = match.group(0)
        if not _is_cjk(run):
            continue
        for char in run:
            if char not in _STOP_CHARS and char not in seen:
                seen.add(char)
                terms.append(char)
    return tuple(terms)


def _char_hit(content: str, chars: Sequence[str]) -> tuple[float, tuple[str, ...]]:
    if not chars:
        return 0.0, ()
    folded = content.casefold()
    matched = tuple(char for char in chars if char in folded)
    return len(matched) / len(chars), matched


def _keyword_hit(
    content: str,
    terms: Sequence[str],
    char_terms: Sequence[str] = (),
    char_weight: float = 0.0,
) -> tuple[float, tuple[str, ...]]:
    """Return ``(matched_ratio, matched_terms)`` for one record.

    Bigrams (``terms``) are the primary signal. When ``char_weight`` is
    positive, non-stop single characters blend in as a strictly smaller share:
    ``(1 - w) * bigram_ratio + w * char_ratio``. With ``w == 0`` this is exactly
    the pre-character-channel score.
    """
    if not terms and not char_terms:
        return 0.0, ()
    folded = content.casefold()
    matched_bigrams = tuple(term for term in terms if _term_in_content(term, folded))
    bigram_ratio = len(matched_bigrams) / len(terms) if terms else 0.0
    if char_terms and char_weight > 0.0:
        char_ratio, matched_chars = _char_hit(content, char_terms)
        keyword = (1.0 - char_weight) * bigram_ratio + char_weight * char_ratio
        return keyword, tuple(dict.fromkeys((*matched_bigrams, *matched_chars)))
    return bigram_ratio, matched_bigrams


def _freshness(created_at: datetime, anchor: datetime, half_life: timedelta) -> float:
    """Return ``0.5 ** (age / half_life)``, clamped to ``0..1``."""
    age_seconds = (anchor - created_at).total_seconds()
    if age_seconds <= 0.0:
        return 1.0
    return math.pow(0.5, age_seconds / half_life.total_seconds())


def _vector_score(record_id: str, vector_scores: Mapping[str, float] | None) -> float:
    """Read and clamp one vector similarity; a missing entry counts as zero."""
    if vector_scores is None:
        return 0.0
    raw = vector_scores.get(record_id)
    if raw is None:
        return 0.0
    value = float(raw)
    if not math.isfinite(value):
        return 0.0
    return min(1.0, max(0.0, value))


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _stats_for(
    items: Sequence[RankedItem],
    *,
    candidate_count: int,
    effective_weights: FusionWeights | AppliedWeights,
    intent: QueryIntent = QueryIntent.NEUTRAL,
    dropped_ids: tuple[str, ...] = (),
) -> RecallStats:
    return RecallStats(
        candidate_count=candidate_count,
        returned_count=len(items),
        dropped_no_refs=len(dropped_ids),
        dropped_record_ids=dropped_ids,
        mean_keyword=_mean([item.keyword_score for item in items]),
        mean_freshness=_mean([item.freshness_score for item in items]),
        mean_vector=_mean([item.vector_score for item in items]),
        effective_weights=effective_weights,
        intent=intent,
    )


def _sort_key(item: RankedItem) -> tuple[float, float, str]:
    """Total score desc, then time desc, then ``record_id`` asc."""
    return (-item.score, -item.record.created_at.timestamp(), item.record.record_id)


class HybridRanker:
    """Rank recall candidates with three explainable, deterministic channels.

    Args:
        weights: Relative channel weights. Defaults to :data:`DEFAULT_WEIGHTS`.
        half_life: Freshness half-life. Defaults to 30 days.
        min_score: Relevance floor. When positive, a top1 fused score below it
            makes :meth:`rank` return no items at all (the "say I don't know"
            path); ``0.0`` keeps every candidate.

    The freshness anchor is the newest candidate's ``created_at`` unless
    ``now`` is passed explicitly. Anchoring to the batch keeps repeated calls
    on the same input bit-for-bit identical; pass ``now`` when absolute
    freshness against a clock is required.
    """

    def __init__(
        self,
        *,
        weights: FusionWeights | RecallWeights | None = None,
        half_life: timedelta = DEFAULT_FRESHNESS_HALF_LIFE,
        intent_weights: IntentWeights = DEFAULT_INTENT_WEIGHTS,
        min_score: float = 0.0,
    ) -> None:
        if half_life <= timedelta(0):
            raise ValueError("half_life must be positive")
        if not math.isfinite(min_score) or min_score < 0.0:
            raise ValueError("min_score must be a finite number >= 0")
        # ``None`` keeps the historical default path byte-identical for
        # NEUTRAL queries. Passing ``RecallWeights`` explicitly opts into the
        # character channel even for NEUTRAL queries, which is useful when a
        # caller wants the CJK fix without any intent vocabulary.
        explicit_char = isinstance(weights, RecallWeights)
        resolved = DEFAULT_RECALL_WEIGHTS if weights is None else weights
        if isinstance(resolved, RecallWeights):
            self._weights = resolved.fusion()
            self._char_weight = resolved.char_weight
        else:
            self._weights = resolved
            self._char_weight = 0.0
        self._char_for_neutral = explicit_char
        self._half_life = half_life
        self._intent_weights = intent_weights
        self._min_score = min_score

    def rank(
        self,
        query: str,
        candidates: Sequence[MemoryRecord],
        vector_scores: Mapping[str, float] | None = None,
        *,
        now: datetime | None = None,
        intent: QueryIntent | None = None,
    ) -> RankedRecall:
        """Return candidates ordered by fused score; the gate has not run yet.

        ``intent`` defaults to :func:`classify_intent(query)`. Sorting is fully
        specified: total score descending, then ``created_at`` descending, then
        ``record_id`` ascending. Python's stable sort keeps the input order only
        when all three keys tie, so equal inputs always yield equal output.
        """
        records = tuple(candidates)
        terms = _query_terms(query)
        char_terms = _char_terms(query)
        resolved_intent = intent if intent is not None else classify_intent(query)
        anchor = now if now is not None else _latest(records)
        base_weights = self._effective_weights(has_vector=vector_scores is not None)
        weights = self._intent_weights.resolve(resolved_intent, base_weights)
        # NEUTRAL must stay field-for-field identical to the pre-intent ranker.
        # The character channel therefore only runs when an intent was
        # recognised, or when the caller explicitly opted in with RecallWeights.
        # `char_weight=0.0` disables it everywhere.
        char_weight = (
            self._char_weight
            if resolved_intent is not QueryIntent.NEUTRAL or self._char_for_neutral
            else 0.0
        )

        items: list[RankedItem] = []
        for record in records:
            keyword_score, matched = _keyword_hit(
                record.content, terms, char_terms, char_weight
            )
            freshness_score = (
                _freshness(record.created_at, anchor, self._half_life)
                if anchor is not None
                else 0.0
            )
            vector_score = _vector_score(record.record_id, vector_scores)
            items.append(
                RankedItem(
                    record=record,
                    score=(
                        keyword_score * weights.keyword
                        + freshness_score * weights.freshness
                        + vector_score * weights.vector
                    ),
                    keyword_score=keyword_score,
                    freshness_score=freshness_score,
                    vector_score=vector_score,
                    matched_terms=matched,
                )
            )

        items.sort(key=_sort_key)
        if self._min_score > 0.0 and items and items[0].score < self._min_score:
            # Relevance floor: no candidate is good enough, so say nothing
            # instead of injecting the least-bad record.
            return RankedRecall(
                items=(),
                stats=_stats_for(
                    (),
                    candidate_count=len(records),
                    effective_weights=weights,
                    intent=resolved_intent,
                ),
            )
        return RankedRecall(
            items=tuple(items),
            stats=_stats_for(
                items,
                candidate_count=len(records),
                effective_weights=weights,
                intent=resolved_intent,
            ),
        )

    def _effective_weights(self, *, has_vector: bool) -> FusionWeights:
        """Redistribute the vector share when no vector channel was supplied.

        With a vector channel the weights are simply normalised. Without one,
        the vector share is split proportionally between keyword and freshness
        so no weight is attached to an empty channel. A degenerate
        keyword/freshness ratio falls back to an even split rather than leaving
        both at zero.
        """
        if has_vector:
            return self._weights.normalized()
        remaining = self._weights.keyword + self._weights.freshness
        if remaining <= 0.0:
            return FusionWeights(keyword=0.5, freshness=0.5, vector=0.0)
        return FusionWeights(
            keyword=self._weights.keyword / remaining,
            freshness=self._weights.freshness / remaining,
            vector=0.0,
        )


class RecallGate:
    """Fixed exit check: no provenance, no injection.

    The gate runs after ranking and before the result leaves the application.
    Records with empty ``source_refs`` are removed from ``items``; their
    ``record_id`` values are preserved in ``stats.dropped_record_ids`` so the
    drop can be audited instead of disappearing.
    """

    def apply(self, ranked: RankedRecall) -> RankedRecall:
        """Return ``ranked`` with unsourced records removed and counted."""
        kept: list[RankedItem] = []
        dropped_ids: list[str] = []
        for item in ranked.items:
            if item.record.source_refs:
                kept.append(item)
            else:
                dropped_ids.append(item.record.record_id)

        return RankedRecall(
            items=tuple(kept),
            stats=_stats_for(
                kept,
                candidate_count=ranked.stats.candidate_count,
                effective_weights=ranked.stats.effective_weights,
                intent=ranked.stats.intent,
                dropped_ids=tuple(dropped_ids),
            ),
        )


def _latest(records: Sequence[MemoryRecord]) -> datetime | None:
    if not records:
        return None
    return max(record.created_at for record in records)
