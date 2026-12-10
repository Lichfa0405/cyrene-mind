"""Tests for offline consolidation planning (``application/consolidation.py``).

The suite locks the contract from the dispatch:

* entries above ``promote_threshold`` leave L1 for L2, short-term task state
  never does;
* L2 entries below the archive threshold are archived only when a newer version
  of the same kind exists;
* the per-kind floor always wins over archiving, so a kind is never emptied;
* decay is ``importance * 0.5 ** (age / half_life)`` and is stable at 0, 1 and
  7 days;
* the planner reads no clock, never mutates its input, and is byte-for-byte
  reproducible;
* every action carries a non-empty rationale and empty layers do not raise.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from cyrene_mind.application.consolidation import (
    ActionType,
    ConsolidationAction,
    ConsolidationEntry,
    ConsolidationPlan,
    ConsolidationPlanner,
    ConsolidationPolicy,
    ConsolidationState,
    decayed_score,
    plan,
)
from cyrene_mind.domain.models import MemoryKind

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
HALF_LIFE = timedelta(days=7)


def _entry(
    record_id: str,
    *,
    kind: MemoryKind = MemoryKind.SEMANTIC,
    importance: float = 0.5,
    created_at: datetime = NOW,
    is_short_term: bool = False,
    superseded_by: str | None = None,
) -> ConsolidationEntry:
    return ConsolidationEntry(
        record_id=record_id,
        kind=kind,
        importance=importance,
        created_at=created_at,
        is_short_term=is_short_term,
        superseded_by=superseded_by,
    )


def _state(
    *,
    l1: tuple[ConsolidationEntry, ...] = (),
    l2: tuple[ConsolidationEntry, ...] = (),
    as_of: datetime = NOW,
) -> ConsolidationState:
    return ConsolidationState(as_of=as_of, l1=l1, l2=l2)


def _ids(actions: tuple[ConsolidationAction, ...]) -> list[str]:
    return [action.entry.record_id for action in actions]


# --- policy defaults -------------------------------------------------------


def test_policy_defaults_match_the_dispatch() -> None:
    policy = ConsolidationPolicy()

    assert policy.l1_capacity == 20
    assert policy.promote_threshold == pytest.approx(0.75)
    assert policy.archive_ratio == pytest.approx(0.2)
    assert policy.decay_half_life == timedelta(days=7)
    assert policy.min_keep_per_kind == 1
    assert policy.archive_threshold == pytest.approx(0.15)


# --- promotion -------------------------------------------------------------


def test_entry_at_or_above_threshold_is_promoted() -> None:
    result = plan(_state(l1=(_entry("strong", importance=0.9),)))

    assert _ids(result.promote) == ["strong"]
    assert result.archive == ()
    assert result.keep == ()
    assert result.promote[0].action is ActionType.PROMOTE
    assert result.stats.promote_count == 1
    assert result.stats.total_before == 1
    assert result.stats.total_after == 1


def test_entry_below_threshold_stays_in_l1() -> None:
    result = plan(_state(l1=(_entry("weak", importance=0.5),)))

    assert result.promote == ()
    assert _ids(result.keep) == ["weak"]
    assert result.keep[0].action is ActionType.KEEP
    assert "promote threshold" in result.keep[0].rationale


def test_short_term_task_state_is_never_promoted() -> None:
    result = plan(
        _state(l1=(_entry("task", importance=1.0, is_short_term=True),))
    )

    assert result.promote == ()
    assert _ids(result.keep) == ["task"]
    assert "short-term" in result.keep[0].rationale


def test_promotion_batch_is_bounded_by_l1_capacity() -> None:
    policy = ConsolidationPolicy(l1_capacity=1)
    result = plan(
        _state(
            l1=(
                _entry("weaker", importance=0.80),
                _entry("stronger", importance=0.95),
            )
        ),
        policy,
    )

    assert _ids(result.promote) == ["stronger"]
    assert _ids(result.keep) == ["weaker"]
    assert "capacity 1" in result.keep[0].rationale


# --- decay -----------------------------------------------------------------


def test_decay_formula_at_zero_one_and_seven_days() -> None:
    entry = _entry("decay", importance=1.0, created_at=NOW)

    assert decayed_score(entry, NOW, HALF_LIFE) == pytest.approx(1.0)
    assert decayed_score(entry, NOW + timedelta(days=1), HALF_LIFE) == pytest.approx(
        0.5 ** (1 / 7)
    )
    assert decayed_score(entry, NOW + timedelta(days=7), HALF_LIFE) == pytest.approx(0.5)


def test_decay_multiplies_importance_and_advancing_as_of_lowers_score() -> None:
    entry = _entry("decay", importance=0.8, created_at=NOW)
    later = NOW + timedelta(days=3)

    assert decayed_score(entry, NOW, HALF_LIFE) == pytest.approx(0.8)
    assert decayed_score(entry, later, HALF_LIFE) < 0.8
    assert decayed_score(entry, later, HALF_LIFE) == pytest.approx(
        0.8 * 0.5 ** (3 / 7)
    )


def test_advancing_as_of_changes_a_promotion_decision() -> None:
    entry = _entry("borderline", importance=0.8, created_at=NOW)

    fresh = plan(_state(l1=(entry,), as_of=NOW))
    stale = plan(_state(l1=(entry,), as_of=NOW + timedelta(days=7)))

    assert _ids(fresh.promote) == ["borderline"]
    assert _ids(stale.keep) == ["borderline"]
    assert stale.keep[0].score < fresh.promote[0].score


# --- archiving -------------------------------------------------------------


def test_low_score_with_a_newer_version_is_archived() -> None:
    old = _entry("old", importance=0.1, created_at=NOW - timedelta(days=7))
    new = _entry("new", importance=0.9, created_at=NOW)

    result = plan(_state(l2=(old, new)))

    assert _ids(result.archive) == ["old"]
    assert _ids(result.keep) == ["new"]
    assert result.archive[0].action is ActionType.ARCHIVE
    assert "archive threshold" in result.archive[0].rationale
    assert result.stats.archive_count == 1
    assert result.stats.total_before == 2
    assert result.stats.total_after == 1


def test_low_score_without_a_newer_version_is_not_archived() -> None:
    only = _entry("only", importance=0.1, created_at=NOW - timedelta(days=7))

    result = plan(_state(l2=(only,)))

    assert result.archive == ()
    assert _ids(result.keep) == ["only"]
    assert "no newer" in result.keep[0].rationale


def test_entry_above_archive_threshold_is_not_archived_even_with_a_newer_version() -> None:
    old = _entry("old", importance=0.8, created_at=NOW - timedelta(days=7))
    new = _entry("new", importance=0.9, created_at=NOW)

    result = plan(_state(l2=(old, new)))

    assert result.archive == ()
    assert _ids(result.keep) == ["old", "new"]


def test_superseded_by_marks_a_newer_version_outside_the_batch() -> None:
    replaced = _entry(
        "replaced",
        importance=0.01,
        created_at=NOW - timedelta(days=30),
        superseded_by="replacement",
    )

    result = plan(_state(l2=(replaced,)), ConsolidationPolicy(min_keep_per_kind=0))

    assert _ids(result.archive) == ["replaced"]


# --- per-kind floor --------------------------------------------------------


def test_single_entry_kind_is_protected_from_archiving() -> None:
    only = _entry("only", importance=0.0, superseded_by="newer-outside-batch")

    result = plan(_state(l2=(only,)))

    assert result.archive == ()
    assert _ids(result.keep) == ["only"]
    assert result.stats.protected_by_min_keep == 1
    assert "at least 1 entry" in result.keep[0].rationale


def test_floor_keeps_the_highest_scoring_candidate_of_a_kind() -> None:
    low = _entry(
        "low", importance=0.01, created_at=NOW - timedelta(days=7), superseded_by="v2"
    )
    high = _entry(
        "high", importance=0.10, created_at=NOW - timedelta(days=7), superseded_by="v3"
    )

    result = plan(_state(l2=(low, high)))

    assert _ids(result.archive) == ["low"]
    assert _ids(result.keep) == ["high"]
    assert result.stats.protected_by_min_keep == 1


def test_floor_applies_per_kind() -> None:
    semantic = _entry(
        "semantic",
        kind=MemoryKind.SEMANTIC,
        importance=0.0,
        superseded_by="v2",
    )
    episodic = _entry(
        "episodic",
        kind=MemoryKind.EPISODIC,
        importance=0.0,
        superseded_by="v2",
    )

    result = plan(_state(l2=(semantic, episodic)))

    assert result.archive == ()
    assert _ids(result.keep) == ["semantic", "episodic"]
    assert result.stats.protected_by_min_keep == 2


# --- completeness, stats, replay -------------------------------------------


def test_every_entry_appears_in_exactly_one_action_group() -> None:
    result = plan(
        _state(
            l1=(
                _entry("l1-promote", importance=0.9),
                _entry("l1-keep", importance=0.2),
            ),
            l2=(
                _entry("l2-archive", importance=0.05, created_at=NOW - timedelta(days=7)),
                _entry("l2-new", importance=0.9),
            ),
        )
    )

    grouped = result.promote + result.archive + result.keep
    assert len(grouped) == result.stats.total_before == 4
    assert set(_ids(grouped)) == {"l1-promote", "l1-keep", "l2-archive", "l2-new"}
    assert all(action.rationale.strip() for action in grouped)
    assert result.stats.promote_count + result.stats.archive_count + result.stats.keep_count == 4


def test_stats_report_action_counts_totals_and_mean_score() -> None:
    result = plan(
        _state(
            l1=(_entry("strong", importance=1.0),),
            l2=(
                _entry("old", importance=0.1, created_at=NOW - timedelta(days=7)),
                _entry("new", importance=0.5),
            ),
        )
    )

    stats = result.stats
    assert (stats.l1_before, stats.l2_before, stats.total_before) == (1, 2, 3)
    assert (stats.promote_count, stats.archive_count, stats.keep_count) == (1, 1, 1)
    assert stats.total_after == 2
    expected_mean = (1.0 + 0.05 + 0.5) / 3
    assert stats.mean_decayed_score == pytest.approx(expected_mean)


def test_repeated_calls_are_byte_identical() -> None:
    state = _state(
        l1=(_entry("a", importance=0.9), _entry("b", importance=0.1)),
        l2=(
            _entry("c", importance=0.05, created_at=NOW - timedelta(days=7)),
            _entry("d", importance=0.9),
        ),
    )
    planner = ConsolidationPlanner()

    first = planner.plan(state)
    second = planner.plan(state)

    assert first == second
    assert repr(first) == repr(second)
    assert state == _state(
        l1=(_entry("a", importance=0.9), _entry("b", importance=0.1)),
        l2=(
            _entry("c", importance=0.05, created_at=NOW - timedelta(days=7)),
            _entry("d", importance=0.9),
        ),
    )


def test_empty_state_returns_an_empty_plan() -> None:
    result = plan(_state())

    assert result == ConsolidationPlan()
    assert result.stats.total_before == 0
    assert result.stats.total_after == 0
    assert result.stats.mean_decayed_score == 0.0


def test_empty_l1_or_empty_l2_does_not_raise() -> None:
    l2_only = plan(_state(l2=(_entry("l2", importance=0.9),)))
    l1_only = plan(_state(l1=(_entry("l1", importance=0.9),)))

    assert _ids(l2_only.keep) == ["l2"]
    assert _ids(l1_only.promote) == ["l1"]


# --- validation ------------------------------------------------------------


def test_importance_outside_the_unit_interval_is_rejected() -> None:
    with pytest.raises(ValueError):
        _entry("bad", importance=1.2)


def test_naive_as_of_is_rejected() -> None:
    with pytest.raises(ValueError):
        ConsolidationState(as_of=datetime(2026, 12, 4, 9, 0))


def test_non_positive_half_life_is_rejected() -> None:
    with pytest.raises(ValueError):
        ConsolidationPolicy(decay_half_life=timedelta(0))
