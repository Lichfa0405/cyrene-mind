"""Tests for hybrid recall ranking and the ``source_refs`` exit gate (S3-03).

The suite locks the contract from the dispatch: the three channels must be
normalised and fused with fixed weights, missing vector scores must be
redistributed rather than left as an empty channel, ordering must be
deterministic across three tie-break levels, and unsourced records must never
leave the gate while still being countable and auditable.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from cyrene_mind.application.recall import (
    DEFAULT_FRESHNESS_HALF_LIFE,
    DEFAULT_WEIGHTS,
    FusionWeights,
    HybridRanker,
    RankedRecall,
    RecallGate,
)
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, SourceRef

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
REF = (SourceRef("chat_jsonl", "msg-1"),)
NO_REF: tuple[SourceRef, ...] = ()


def _record(
    record_id: str,
    *,
    content: str = "alpha",
    created_at: datetime = NOW,
    source_refs: tuple[SourceRef, ...] = REF,
) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id="cyrene",
        kind=MemoryKind.SEMANTIC,
        content=content,
        created_at=created_at,
        source_refs=source_refs,
    )


def _ids(result: RankedRecall) -> list[str]:
    return [item.record.record_id for item in result.items]


# --- keyword channel -------------------------------------------------------


def test_keyword_match_ranks_first() -> None:
    result = HybridRanker().rank(
        "python async",
        [
            _record("r-miss", content="gardening notes"),
            _record("r-match", content="python async patterns"),
        ],
    )

    assert _ids(result) == ["r-match", "r-miss"]
    by_id = {item.record.record_id: item for item in result.items}
    assert by_id["r-match"].keyword_score == pytest.approx(1.0)
    assert by_id["r-match"].matched_terms == ("python", "async")
    assert by_id["r-miss"].keyword_score == 0.0
    assert by_id["r-miss"].matched_terms == ()


def test_keyword_score_is_matched_term_ratio() -> None:
    result = HybridRanker().rank(
        "alpha beta gamma",
        [
            _record("r-partial", content="alpha only"),
            _record("r-full", content="alpha beta gamma"),
        ],
    )

    by_id = {item.record.record_id: item for item in result.items}
    assert by_id["r-partial"].keyword_score == pytest.approx(1 / 3)
    assert by_id["r-partial"].matched_terms == ("alpha",)
    assert by_id["r-full"].keyword_score == pytest.approx(1.0)
    assert _ids(result) == ["r-full", "r-partial"]


def test_keyword_match_is_case_insensitive_and_word_aware() -> None:
    result = HybridRanker().rank(
        "async",
        [
            _record("r-substring", content="asyncio helper"),
            _record("r-word", content="ASYNC task"),
        ],
    )

    by_id = {item.record.record_id: item for item in result.items}
    assert by_id["r-word"].keyword_score == pytest.approx(1.0)
    assert by_id["r-substring"].keyword_score == 0.0


def test_keyword_matches_unspaced_chinese_bigrams() -> None:
    result = HybridRanker().rank(
        "简洁 总结",
        [
            _record("r-miss", content="我喜欢冗长的说明"),
            _record("r-match", content="我喜欢简洁的总结"),
        ],
    )

    by_id = {item.record.record_id: item for item in result.items}
    assert by_id["r-match"].keyword_score == pytest.approx(1.0)
    assert by_id["r-miss"].keyword_score == 0.0
    assert _ids(result) == ["r-match", "r-miss"]


def test_empty_query_scores_zero_without_raising() -> None:
    result = HybridRanker().rank("   !!!  ", [_record("r-1")])

    assert result.items[0].keyword_score == 0.0
    assert result.items[0].matched_terms == ()


# --- freshness channel -----------------------------------------------------


def test_newer_record_ranks_higher_when_keyword_is_equal() -> None:
    result = HybridRanker().rank(
        "alpha",
        [
            _record("r-old", created_at=NOW - DEFAULT_FRESHNESS_HALF_LIFE),
            _record("r-new", created_at=NOW),
        ],
    )

    assert _ids(result) == ["r-new", "r-old"]
    by_id = {item.record.record_id: item for item in result.items}
    assert by_id["r-new"].freshness_score == pytest.approx(1.0)
    assert by_id["r-old"].freshness_score == pytest.approx(0.5)


def test_half_life_is_configurable() -> None:
    result = HybridRanker(half_life=timedelta(days=10)).rank(
        "alpha",
        [
            _record("r-fresh", created_at=NOW),
            _record("r-decayed", created_at=NOW - timedelta(days=10)),
        ],
    )

    by_id = {item.record.record_id: item for item in result.items}
    assert by_id["r-decayed"].freshness_score == pytest.approx(0.5)
    assert _ids(result) == ["r-fresh", "r-decayed"]


def test_invalid_half_life_is_rejected() -> None:
    with pytest.raises(ValueError, match="half_life"):
        HybridRanker(half_life=timedelta(0))


# --- vector channel --------------------------------------------------------


def test_vector_scores_break_an_otherwise_equal_pair() -> None:
    candidates = [_record("r-a"), _record("r-z")]
    plain = HybridRanker().rank("alpha", candidates)
    vectored = HybridRanker().rank("alpha", candidates, {"r-z": 0.9, "r-a": 0.1})

    assert _ids(plain) == ["r-a", "r-z"]
    assert _ids(vectored) == ["r-z", "r-a"]


def test_missing_vector_entry_counts_as_zero() -> None:
    result = HybridRanker().rank("alpha", [_record("r-1")], {})

    assert result.items[0].vector_score == 0.0
    assert result.stats.effective_weights.vector > 0.0


def test_vector_scores_are_clamped_to_unit_interval() -> None:
    result = HybridRanker().rank(
        "alpha",
        [_record("r-hi"), _record("r-lo")],
        {"r-hi": 1.7, "r-lo": -0.2},
    )

    by_id = {item.record.record_id: item for item in result.items}
    assert by_id["r-hi"].vector_score == 1.0
    assert by_id["r-lo"].vector_score == 0.0


def test_custom_weights_can_make_keyword_dominate() -> None:
    result = HybridRanker(weights=FusionWeights(keyword=1.0, freshness=0.0, vector=0.0)).rank(
        "alpha",
        [
            _record("r-miss", content="beta", created_at=NOW),
            _record("r-match", content="alpha", created_at=NOW - timedelta(days=5)),
        ],
    )

    assert _ids(result) == ["r-match", "r-miss"]


# --- weight redistribution -------------------------------------------------


def test_missing_vector_channel_redistributes_weight() -> None:
    result = HybridRanker().rank("alpha beta", [_record("r-1", content="alpha only")])

    effective = result.stats.effective_weights
    remaining = DEFAULT_WEIGHTS.keyword + DEFAULT_WEIGHTS.freshness
    assert effective.vector == 0.0
    assert effective.keyword == pytest.approx(DEFAULT_WEIGHTS.keyword / remaining)
    assert effective.freshness == pytest.approx(DEFAULT_WEIGHTS.freshness / remaining)
    assert effective.keyword + effective.freshness == pytest.approx(1.0)

    item = result.items[0]
    expected = 0.5 * effective.keyword + 1.0 * effective.freshness
    assert item.score == pytest.approx(expected)


def test_vector_channel_keeps_its_weight_when_supplied() -> None:
    result = HybridRanker().rank("alpha", [_record("r-1")], {"r-1": 0.5})

    effective = result.stats.effective_weights
    total = DEFAULT_WEIGHTS.total()
    assert effective.vector == pytest.approx(DEFAULT_WEIGHTS.vector / total)
    assert effective.keyword + effective.freshness + effective.vector == pytest.approx(1.0)


# --- deterministic ordering ------------------------------------------------


def test_equal_scores_break_the_tie_by_time_descending() -> None:
    keyword_only = FusionWeights(keyword=1.0, freshness=0.0, vector=0.0)
    result = HybridRanker(weights=keyword_only).rank(
        "alpha",
        [_record("r-a", created_at=NOW - timedelta(hours=1)), _record("r-z", created_at=NOW)],
    )

    assert result.items[0].score == result.items[1].score
    assert _ids(result) == ["r-z", "r-a"]


def test_equal_scores_and_time_break_the_tie_by_record_id() -> None:
    keyword_only = FusionWeights(keyword=1.0, freshness=0.0, vector=0.0)
    result = HybridRanker(weights=keyword_only).rank(
        "alpha",
        [_record("r-b"), _record("r-a")],
    )

    assert result.items[0].score == result.items[1].score
    assert _ids(result) == ["r-a", "r-b"]


def test_score_descending_is_the_primary_order() -> None:
    result = HybridRanker().rank(
        "alpha beta",
        [
            _record("r-low", content="alpha", created_at=NOW - timedelta(days=20)),
            _record("r-high", content="alpha beta", created_at=NOW),
        ],
    )

    assert _ids(result) == ["r-high", "r-low"]


def test_repeated_calls_are_bit_for_bit_identical() -> None:
    candidates = [
        _record("r-1", content="alpha beta", created_at=NOW),
        _record("r-2", content="alpha", created_at=NOW - timedelta(days=3)),
        _record("r-3", content="beta", created_at=NOW - timedelta(days=30)),
    ]
    ranker = HybridRanker()
    gate = RecallGate()
    scores = {"r-1": 0.2, "r-2": 0.8}

    first_rank = ranker.rank("alpha beta", candidates, scores)
    second_rank = ranker.rank("alpha beta", candidates, scores)
    first_gate = gate.apply(first_rank)
    second_gate = gate.apply(second_rank)

    assert first_rank == second_rank
    assert first_gate == second_gate
    assert [item.score for item in first_rank.items] == [
        item.score for item in second_rank.items
    ]


# --- source_refs gate ------------------------------------------------------


def test_gate_blocks_records_without_source_refs() -> None:
    ranked = HybridRanker().rank(
        "alpha beta",
        [
            _record("r-top", content="alpha beta", source_refs=NO_REF),
            _record("r-mid", content="alpha"),
            _record("r-low", content="beta", created_at=NOW - timedelta(hours=1)),
        ],
    )
    assert _ids(ranked) == ["r-top", "r-mid", "r-low"]

    gated = RecallGate().apply(ranked)

    assert _ids(gated) == ["r-mid", "r-low"]
    assert gated.stats.candidate_count == 3
    assert gated.stats.returned_count == 2
    assert gated.stats.dropped_no_refs == 1
    assert gated.stats.dropped_record_ids == ("r-top",)


def test_gate_preserves_ranked_order_for_survivors() -> None:
    ranked = HybridRanker().rank(
        "alpha",
        [
            _record("r-1", content="alpha"),
            _record("r-2", content="alpha", source_refs=NO_REF),
            _record("r-3", content="alpha", created_at=NOW - timedelta(hours=1)),
        ],
    )

    gated = RecallGate().apply(ranked)

    assert _ids(gated) == ["r-1", "r-3"]
    assert gated.stats.dropped_record_ids == ("r-2",)


def test_all_candidates_blocked_returns_empty_without_error() -> None:
    ranked = HybridRanker().rank(
        "alpha",
        [
            _record("r-b", source_refs=NO_REF),
            _record("r-a", source_refs=NO_REF),
        ],
    )

    gated = RecallGate().apply(ranked)

    assert gated.items == ()
    assert gated.stats.candidate_count == 2
    assert gated.stats.returned_count == 0
    assert gated.stats.dropped_no_refs == 2
    assert gated.stats.dropped_record_ids == ("r-a", "r-b")
    assert gated.stats.mean_keyword == 0.0
    assert gated.stats.mean_freshness == 0.0
    assert gated.stats.mean_vector == 0.0


def test_empty_candidates_return_empty_result() -> None:
    ranker = HybridRanker()
    ranked = ranker.rank("alpha", [])
    gated = RecallGate().apply(ranked)

    assert ranked.items == ()
    assert ranked.stats.candidate_count == 0
    assert ranked.stats.returned_count == 0
    assert ranked.stats.effective_weights.vector == 0.0
    assert gated.items == ()
    assert gated.stats.dropped_no_refs == 0


# --- stats -----------------------------------------------------------------


def test_stats_count_candidates_and_average_surviving_channels() -> None:
    ranked = HybridRanker().rank(
        "alpha beta",
        [
            _record("r-full", content="alpha beta"),
            _record("r-partial", content="alpha", created_at=NOW - timedelta(days=30)),
            _record("r-blocked", content="beta", source_refs=NO_REF),
        ],
    )

    gated = RecallGate().apply(ranked)
    stats = gated.stats

    assert stats.candidate_count == 3
    assert stats.returned_count == 2
    assert stats.dropped_no_refs == 1
    assert stats.dropped_record_ids == ("r-blocked",)
    assert stats.mean_keyword == pytest.approx(0.75)
    assert stats.mean_freshness == pytest.approx(0.75)
    assert stats.mean_vector == 0.0
    assert stats.effective_weights.vector == 0.0


# --- relevance floor -------------------------------------------------------


def test_min_score_drops_every_item_when_top1_is_below_the_floor() -> None:
    ranked = HybridRanker(min_score=0.9).rank(
        "alpha beta gamma delta",
        [_record("r-partial", content="alpha")],
    )

    assert ranked.items == ()
    assert ranked.stats.candidate_count == 1
    assert ranked.stats.returned_count == 0


def test_min_score_keeps_items_when_top1_reaches_the_floor() -> None:
    ranked = HybridRanker(min_score=0.5).rank(
        "alpha",
        [_record("r-match", content="alpha")],
    )

    assert _ids(ranked) == ["r-match"]


def test_min_score_zero_keeps_every_candidate() -> None:
    ranked = HybridRanker(min_score=0.0).rank(
        "alpha",
        [_record("r-miss", content="beta")],
    )

    assert _ids(ranked) == ["r-miss"]


def test_invalid_min_score_is_rejected() -> None:
    with pytest.raises(ValueError, match="min_score"):
        HybridRanker(min_score=-0.1)

