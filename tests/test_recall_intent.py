"""Intent modulation and CJK character-channel tests (S3-21b).

The tests are written so that the three required mutations turn red:

* reversing the EARLIEST freshness direction breaks
  :func:`test_earliest_ranks_early_above_late_with_identical_content`;
* replacing the NEUTRAL weights with the EARLIEST ones breaks
  :func:`test_neutral_matches_the_pre_intent_formula_field_by_field`;
* making the character weight as large as the bigram share breaks
  :func:`test_character_channel_is_strictly_down_weighted`.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from cyrene_mind.application.recall import (
    DEFAULT_RECALL_WEIGHTS,
    DEFAULT_WEIGHTS,
    FusionWeights,
    HybridRanker,
    IntentWeights,
    QueryIntent,
    RecallWeights,
    classify_intent,
)
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, SourceRef

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _record(
    record_id: str,
    content: str = "alpha",
    created_at: datetime = NOW,
) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id="subj-a",
        kind=MemoryKind.SEMANTIC,
        content=content,
        created_at=created_at,
        source_refs=(SourceRef("test", f"src-{record_id}"),),
    )


def _by_id(result) -> dict[str, object]:
    return {item.record.record_id: item for item in result.items}


# --- classification -------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    ["最早", "第一次", "初次", "之前", "原来", "当初", "一开始", "曾经的", "起初"],
)
def test_earliest_vocabulary_classifies_as_earliest(query: str) -> None:
    assert classify_intent(f"我{query}说的是什么") is QueryIntent.EARLIEST


@pytest.mark.parametrize(
    "query",
    ["最新", "现在", "目前", "最近", "如今", "当前", "改成了", "变成"],
)
def test_latest_vocabulary_classifies_as_latest(query: str) -> None:
    assert classify_intent(f"我{query}的答案是什么") is QueryIntent.LATEST


@pytest.mark.parametrize(
    "query",
    [
        "我最早和最新的答案分别是什么",
        "之前是A，现在变成了B",
        "普通的问题",
        "hello world",
    ],
)
def test_both_or_neither_vocabulary_is_neutral(query: str) -> None:
    assert classify_intent(query) is QueryIntent.NEUTRAL


# --- direction ------------------------------------------------------------


def test_earliest_ranks_early_above_late_with_identical_content() -> None:
    early = _record("r-early", created_at=NOW - timedelta(days=30))
    late = _record("r-late", created_at=NOW)

    result = HybridRanker().rank("最早 alpha", [late, early])

    by_id = _by_id(result)
    assert result.stats.intent is QueryIntent.EARLIEST
    # Strictly higher, not merely tied: this is what the mutation flips.
    assert by_id["r-early"].score > by_id["r-late"].score
    assert [item.record.record_id for item in result.items] == ["r-early", "r-late"]


def test_latest_ranks_late_above_early_with_identical_content() -> None:
    early = _record("r-early", created_at=NOW - timedelta(days=30))
    late = _record("r-late", created_at=NOW)

    result = HybridRanker().rank("现在 alpha", [early, late])

    by_id = _by_id(result)
    assert result.stats.intent is QueryIntent.LATEST
    assert by_id["r-late"].score > by_id["r-early"].score
    assert [item.record.record_id for item in result.items] == ["r-late", "r-early"]


# --- weight conservation --------------------------------------------------


@pytest.mark.parametrize(
    "intent", [QueryIntent.EARLIEST, QueryIntent.LATEST, QueryIntent.NEUTRAL]
)
def test_applied_weights_sum_to_one(intent: QueryIntent) -> None:
    base = FusionWeights().normalized()
    applied = IntentWeights().resolve(intent, base)
    assert math.isclose(applied.total(), 1.0, rel_tol=0.0, abs_tol=1e-12)


def test_neutral_and_earliest_weights_are_different() -> None:
    base = FusionWeights().normalized()
    neutral = IntentWeights().resolve(QueryIntent.NEUTRAL, base)
    earliest = IntentWeights().resolve(QueryIntent.EARLIEST, base)
    assert neutral.freshness != earliest.freshness
    assert neutral.keyword != earliest.keyword


# --- NEUTRAL equivalence --------------------------------------------------


def test_neutral_matches_the_pre_intent_formula_field_by_field() -> None:
    early = _record("r-early", created_at=NOW - timedelta(days=30))
    late = _record("r-late", created_at=NOW)

    result = HybridRanker(weights=RecallWeights(char_weight=0.0)).rank(
        "alpha", [late, early]
    )

    # Pre-intent effective weights when no vector channel is supplied.
    remaining = DEFAULT_WEIGHTS.keyword + DEFAULT_WEIGHTS.freshness
    keyword_weight = DEFAULT_WEIGHTS.keyword / remaining
    freshness_weight = DEFAULT_WEIGHTS.freshness / remaining
    by_id = _by_id(result)
    assert result.stats.intent is QueryIntent.NEUTRAL
    assert result.stats.effective_weights.keyword == pytest.approx(keyword_weight)
    assert result.stats.effective_weights.freshness == pytest.approx(freshness_weight)
    assert result.stats.effective_weights.vector == 0.0
    # keyword 1.0; freshness 0.5 for the 30-day-old record and 1.0 for the new one.
    assert by_id["r-early"].score == pytest.approx(keyword_weight + 0.5 * freshness_weight)
    assert by_id["r-late"].score == pytest.approx(keyword_weight + 1.0 * freshness_weight)


# --- CJK character channel ------------------------------------------------


def test_explicit_recall_weights_enable_char_on_neutral_query() -> None:
    # The cited P2 example is NEUTRAL. An explicit RecallWeights opts into the
    # character channel even without intent vocabulary.
    result = HybridRanker(weights=RecallWeights(char_weight=0.15)).rank(
        "我养什么宠物",
        [_record("r-cat", content="我现在养猫")],
    )

    assert result.stats.intent is QueryIntent.NEUTRAL
    assert result.items[0].keyword_score > 0.0


def test_default_ranker_keeps_neutral_query_bigram_only() -> None:
    # The default path must stay byte-identical for NEUTRAL queries, so the
    # character channel is not active there unless explicitly opted in.
    result = HybridRanker().rank(
        "我养什么宠物",
        [_record("r-cat", content="我现在养猫")],
    )

    assert result.stats.intent is QueryIntent.NEUTRAL
    assert result.items[0].keyword_score == 0.0


def test_char_weight_zero_reproduces_bigram_only_score() -> None:
    # Bigrams of this query do not occur contiguously in the content.
    result = HybridRanker(weights=RecallWeights(char_weight=0.0)).rank(
        "我养什么宠物",
        [_record("r-cat", content="我现在养猫")],
        intent=QueryIntent.LATEST,
    )

    assert result.items[0].keyword_score == 0.0


def test_char_weight_positive_recovers_partial_cjk_match() -> None:
    result = HybridRanker(weights=RecallWeights(char_weight=0.15)).rank(
        "我养什么宠物",
        [_record("r-cat", content="我现在养猫")],
        intent=QueryIntent.LATEST,
    )

    assert result.items[0].keyword_score > 0.0


def test_stop_characters_do_not_contribute() -> None:
    # Bigram "我的" misses; "我" and "的" are stop characters, so the character
    # channel must contribute nothing even though "我" is present in the content.
    result = HybridRanker(weights=RecallWeights(char_weight=0.4)).rank(
        "我的",
        [_record("r-1", content="我书")],
        intent=QueryIntent.LATEST,
    )

    assert result.items[0].keyword_score == 0.0


def test_character_channel_is_strictly_down_weighted() -> None:
    # The first record matches one bigram; the second matches only characters.
    # With char_weight < 0.5 the bigram record must still win. Setting the
    # character weight equal to the bigram share reverses this assertion.
    ranker = HybridRanker(weights=RecallWeights(char_weight=0.15))
    result = ranker.rank(
        "甲乙丙丁",
        [
            _record("r-bigram", content="甲乙"),
            _record("r-char", content="甲x乙x丙x丁"),
        ],
        intent=QueryIntent.LATEST,
    )

    by_id = _by_id(result)
    assert by_id["r-bigram"].keyword_score > by_id["r-char"].keyword_score > 0.0
    assert DEFAULT_RECALL_WEIGHTS.char_weight < 0.5


def test_turning_the_character_channel_off_is_accepted() -> None:
    assert RecallWeights(char_weight=0.0).char_weight == 0.0
    with pytest.raises(ValueError, match="char_weight"):
        RecallWeights(char_weight=0.5)

def test_char_channel_is_weighted_below_the_bigram_channel() -> None:
    """The character channel must stay a minority share of the keyword score.

    Without this pin ``char_weight`` could be promoted to bigram-ish weight and
    nothing would notice: the extra single-character noise only shows up as
    slightly worse ordering on real queries, which no unit test reads.
    """
    from cyrene_mind.application.recall import DEFAULT_CHAR_WEIGHT, RecallWeights

    assert RecallWeights().char_weight == DEFAULT_CHAR_WEIGHT
    assert DEFAULT_CHAR_WEIGHT < 0.25, "单字通道不得接近 bigram 的分量"
    # 校验器本身必须挡住越界值
    for bad in (0.5, 0.9):
        with pytest.raises(ValueError):
            RecallWeights(char_weight=bad)


def test_char_weight_zero_switches_the_channel_off() -> None:
    """``char_weight=0.0`` must be accepted and mean "bigram only"."""
    from cyrene_mind.application.recall import RecallWeights

    weights = RecallWeights(char_weight=0.0)
    assert weights.char_weight == 0.0
