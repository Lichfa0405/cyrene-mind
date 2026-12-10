"""Deterministic offline consolidation planning (S3-05).

Memory currently only grows: L1 keeps every recent working item, L2 keeps every
event, and nothing ever leaves. Recall scoring hides the problem for a while,
but important old items are pushed out by mere recency and unimportant new items
accumulate forever.

This module is the *planning* half of consolidation. It reads one snapshot of
L1/L2 entries plus an explicit ``as_of`` and returns three kinds of actions:

* ``promote``: an L1 entry whose decayed score clears ``promote_threshold`` and
  which is not short-term task state moves to L2.
* ``archive``: an L2 entry whose decayed score has fallen below the archive
  threshold *and* for which a newer version of the same kind exists is moved to
  the archive layer.
* ``keep``: everything else is explicitly retained, including entries protected
  by ``min_keep_per_kind``.

Nothing is written, deleted or mutated here. The planner has no repository and
no clock: every timestamp comes from :class:`ConsolidationState`, so the same
state always produces the same plan. Stats are returned with the plan so a
batch can be audited without re-deriving why each entry moved.

Thresholds are deliberately explicit:

* ``archive_threshold = promote_threshold * archive_ratio`` (0.75 * 0.2 = 0.15
  by default). The gap between promotion and archiving is hysteresis: a score
  that wobbles around 0.75 must not cause promote/archive churn.
* Decay is ``score = importance * 0.5 ** (age_days / decay_half_life)``.
  ``age_days`` is measured from the entry's ``created_at``; a negative age
  (``as_of`` before ``created_at``) is treated as zero so a bad timestamp cannot
  inflate a score above its importance.
* ``l1_capacity`` bounds how many promotions one batch may perform. Promotion
  is how a working-memory item leaves L1, so without a bound a large backlog
  would be dumped into L2 in one pass. Entries that clear the threshold but
  exceed the batch bound stay in L1 and are retried next pass.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from cyrene_mind.domain.models import MemoryKind

__all__ = [
    "DEFAULT_ARCHIVE_RATIO",
    "DEFAULT_DECAY_HALF_LIFE",
    "DEFAULT_L1_CAPACITY",
    "DEFAULT_MIN_KEEP_PER_KIND",
    "DEFAULT_POLICY",
    "DEFAULT_PROMOTE_THRESHOLD",
    "ActionType",
    "ConsolidationAction",
    "ConsolidationEntry",
    "ConsolidationPlan",
    "ConsolidationPlanner",
    "ConsolidationPolicy",
    "ConsolidationState",
    "ConsolidationStats",
    "decayed_score",
    "plan",
]

DEFAULT_L1_CAPACITY: Final = 20
DEFAULT_PROMOTE_THRESHOLD: Final = 0.75
DEFAULT_ARCHIVE_RATIO: Final = 0.2
DEFAULT_DECAY_HALF_LIFE: Final = timedelta(days=7)
DEFAULT_MIN_KEEP_PER_KIND: Final = 1


def _require_utc(value: datetime, field_name: str) -> None:
    offset = value.utcoffset()
    if value.tzinfo is None or offset is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    if offset.total_seconds() != 0:
        raise ValueError(f"{field_name} must be UTC")


def _require_ratio(value: float, field_name: str, *, allow_zero: bool = True) -> None:
    if isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError(f"{field_name} must be a finite number")
    low_ok = value >= 0.0 if allow_zero else value > 0.0
    if not low_ok or value > 1.0:
        bound = "[0, 1]" if allow_zero else "(0, 1]"
        raise ValueError(f"{field_name} must be in {bound}")


class ActionType(StrEnum):
    """The three decisions a consolidation pass can make."""

    PROMOTE = "promote"
    ARCHIVE = "archive"
    KEEP = "keep"


@dataclass(frozen=True, slots=True)
class ConsolidationEntry:
    """Read-side projection of one L1 or L2 entry.

    The frozen domain DTO has no importance or task-state fields, and the
    domain model is out of scope for this task, so consolidation takes the small
    set of values it actually needs. ``created_at`` is the only age input; a
    caller that tracks a separate "last refreshed" time should pass that value
    here when it wants decay measured from the refresh.
    """

    record_id: str
    kind: MemoryKind
    importance: float
    created_at: datetime
    is_short_term: bool = False
    superseded_by: str | None = None

    def __post_init__(self) -> None:
        if not self.record_id.strip():
            raise ValueError("record_id must not be blank")
        if isinstance(self.importance, bool) or not math.isfinite(float(self.importance)):
            raise ValueError("importance must be a finite number")
        if not 0.0 <= float(self.importance) <= 1.0:
            raise ValueError("importance must be between 0 and 1")
        _require_utc(self.created_at, "created_at")
        if not isinstance(self.is_short_term, bool):
            raise ValueError("is_short_term must be a bool")
        if self.superseded_by is not None and not self.superseded_by.strip():
            raise ValueError("superseded_by must be None or a non-blank id")


@dataclass(frozen=True, slots=True)
class ConsolidationState:
    """One snapshot to consolidate. ``as_of`` is the only clock input."""

    as_of: datetime
    l1: tuple[ConsolidationEntry, ...] = ()
    l2: tuple[ConsolidationEntry, ...] = ()

    def __post_init__(self) -> None:
        _require_utc(self.as_of, "as_of")


@dataclass(frozen=True, slots=True)
class ConsolidationPolicy:
    """Thresholds and hard limits for one consolidation pass.

    ``l1_capacity`` is a per-batch promotion bound, not a target layer size: the
    planner never deletes, so entries above capacity stay in L1 for the next
    pass instead of being dropped.
    """

    l1_capacity: int = DEFAULT_L1_CAPACITY
    promote_threshold: float = DEFAULT_PROMOTE_THRESHOLD
    archive_ratio: float = DEFAULT_ARCHIVE_RATIO
    decay_half_life: timedelta = DEFAULT_DECAY_HALF_LIFE
    min_keep_per_kind: int = DEFAULT_MIN_KEEP_PER_KIND

    def __post_init__(self) -> None:
        if isinstance(self.l1_capacity, bool) or not isinstance(self.l1_capacity, int):
            raise ValueError("l1_capacity must be an int >= 0")
        if self.l1_capacity < 0:
            raise ValueError("l1_capacity must be an int >= 0")
        _require_ratio(self.promote_threshold, "promote_threshold")
        _require_ratio(self.archive_ratio, "archive_ratio", allow_zero=False)
        if self.decay_half_life <= timedelta(0):
            raise ValueError("decay_half_life must be positive")
        if isinstance(self.min_keep_per_kind, bool) or not isinstance(
            self.min_keep_per_kind, int
        ):
            raise ValueError("min_keep_per_kind must be an int >= 0")
        if self.min_keep_per_kind < 0:
            raise ValueError("min_keep_per_kind must be an int >= 0")

    @property
    def archive_threshold(self) -> float:
        """Score below which an L2 entry becomes an archive candidate."""
        return self.promote_threshold * self.archive_ratio


DEFAULT_POLICY: Final = ConsolidationPolicy()


@dataclass(frozen=True, slots=True)
class ConsolidationAction:
    """One planned move with the score and the reason behind it."""

    action: ActionType
    entry: ConsolidationEntry
    score: float
    rationale: str

    def __post_init__(self) -> None:
        if not self.rationale.strip():
            raise ValueError("rationale must not be blank")


@dataclass(frozen=True, slots=True)
class ConsolidationStats:
    """Counters describing one complete pass.

    ``total_after`` subtracts only archives: a promotion changes layer, not the
    number of live entries. ``protected_by_min_keep`` counts L2 entries that
    would otherwise be archived but were retained by the per-kind floor.
    """

    l1_before: int = 0
    l2_before: int = 0
    total_before: int = 0
    promote_count: int = 0
    archive_count: int = 0
    keep_count: int = 0
    total_after: int = 0
    protected_by_min_keep: int = 0
    mean_decayed_score: float = 0.0


@dataclass(frozen=True, slots=True)
class ConsolidationPlan:
    """Actions grouped by kind; every input entry appears exactly once."""

    promote: tuple[ConsolidationAction, ...] = ()
    archive: tuple[ConsolidationAction, ...] = ()
    keep: tuple[ConsolidationAction, ...] = ()
    stats: ConsolidationStats = field(default_factory=ConsolidationStats)


def decayed_score(
    entry: ConsolidationEntry, as_of: datetime, half_life: timedelta
) -> float:
    """Return ``importance * 0.5 ** (age_days / half_life)`` for ``entry``.

    ``as_of`` and ``entry.created_at`` are the only time inputs. An age at or
    below zero returns the raw importance, so a clock skew cannot reward an
    entry with a score above its own importance.
    """
    if half_life <= timedelta(0):
        raise ValueError("half_life must be positive")
    age = as_of - entry.created_at
    if age <= timedelta(0):
        return entry.importance
    exponent = age.total_seconds() / half_life.total_seconds()
    return entry.importance * math.pow(0.5, exponent)


class ConsolidationPlanner:
    """Pure planner: same state and policy in, same plan out, no I/O."""

    def __init__(self, policy: ConsolidationPolicy = DEFAULT_POLICY) -> None:
        self._policy = policy

    def plan(self, state: ConsolidationState) -> ConsolidationPlan:
        """Return promote/archive/keep decisions for ``state``.

        Ordering is fully specified so repeated calls are byte-identical: L1
        actions follow L1 input order, L2 actions follow L2 input order, and
        every internal selection sorts by score descending, ``created_at``
        ascending, then ``record_id`` ascending.
        """
        policy = self._policy
        l1_scores = [
            decayed_score(entry, state.as_of, policy.decay_half_life)
            for entry in state.l1
        ]
        l2_scores = [
            decayed_score(entry, state.as_of, policy.decay_half_life)
            for entry in state.l2
        ]

        promote_actions, keep_l1_actions = self._promote(state, l1_scores)
        archive_actions, keep_l2_actions, protected = self._archive(state, l2_scores)

        keep_actions = keep_l1_actions + keep_l2_actions
        all_scores = l1_scores + l2_scores
        total_before = len(state.l1) + len(state.l2)
        stats = ConsolidationStats(
            l1_before=len(state.l1),
            l2_before=len(state.l2),
            total_before=total_before,
            promote_count=len(promote_actions),
            archive_count=len(archive_actions),
            keep_count=len(keep_actions),
            total_after=total_before - len(archive_actions),
            protected_by_min_keep=protected,
            mean_decayed_score=(
                math.fsum(all_scores) / len(all_scores) if all_scores else 0.0
            ),
        )
        return ConsolidationPlan(
            promote=promote_actions,
            archive=archive_actions,
            keep=keep_actions,
            stats=stats,
        )

    def _promote(
        self, state: ConsolidationState, scores: list[float]
    ) -> tuple[tuple[ConsolidationAction, ...], tuple[ConsolidationAction, ...]]:
        """Split L1 into promotions and explicit keeps."""
        policy = self._policy
        candidates = [
            index
            for index, entry in enumerate(state.l1)
            if not entry.is_short_term and scores[index] >= policy.promote_threshold
        ]
        candidates.sort(
            key=lambda index: (
                -scores[index],
                state.l1[index].created_at,
                state.l1[index].record_id,
                index,
            )
        )
        promoted = set(candidates[: policy.l1_capacity])

        promote_actions: list[ConsolidationAction] = []
        keep_actions: list[ConsolidationAction] = []
        for index, entry in enumerate(state.l1):
            score = scores[index]
            if index in promoted:
                rationale = (
                    f"decayed score {score:.4f} >= promote threshold "
                    f"{policy.promote_threshold:.4f} and entry is not short-term; "
                    "promote L1 -> L2"
                )
                promote_actions.append(
                    ConsolidationAction(
                        action=ActionType.PROMOTE,
                        entry=entry,
                        score=score,
                        rationale=rationale,
                    )
                )
                continue
            keep_actions.append(
                ConsolidationAction(
                    action=ActionType.KEEP,
                    entry=entry,
                    score=score,
                    rationale=self._l1_keep_reason(entry, score, index in candidates),
                )
            )
        return tuple(promote_actions), tuple(keep_actions)

    def _l1_keep_reason(
        self, entry: ConsolidationEntry, score: float, qualified: bool
    ) -> str:
        policy = self._policy
        if entry.is_short_term:
            return "short-term task state is excluded from promotion; keep in L1"
        if qualified:
            return (
                f"decayed score {score:.4f} met threshold but promotion batch "
                f"capacity {policy.l1_capacity} is full; keep in L1 for next pass"
            )
        return (
            f"decayed score {score:.4f} < promote threshold "
            f"{policy.promote_threshold:.4f}; keep in L1"
        )

    def _archive(
        self, state: ConsolidationState, scores: list[float]
    ) -> tuple[
        tuple[ConsolidationAction, ...],
        tuple[ConsolidationAction, ...],
        int,
    ]:
        """Split L2 into archives, protected fallbacks and other keeps."""
        policy = self._policy
        newest_by_kind: dict[MemoryKind, datetime] = {}
        for entry in state.l2:
            current = newest_by_kind.get(entry.kind)
            if current is None or entry.created_at > current:
                newest_by_kind[entry.kind] = entry.created_at

        def has_newer_version(entry: ConsolidationEntry) -> bool:
            if entry.superseded_by is not None:
                return True
            newest = newest_by_kind.get(entry.kind)
            return newest is not None and newest > entry.created_at

        eligible = {
            index
            for index, entry in enumerate(state.l2)
            if scores[index] < policy.archive_threshold and has_newer_version(entry)
        }

        protected = self._protect_floor(state, scores, eligible)
        archived = eligible - protected

        archive_actions: list[ConsolidationAction] = []
        keep_actions: list[ConsolidationAction] = []
        for index, entry in enumerate(state.l2):
            score = scores[index]
            if index in archived:
                archive_actions.append(
                    ConsolidationAction(
                        action=ActionType.ARCHIVE,
                        entry=entry,
                        score=score,
                        rationale=(
                            f"decayed score {score:.4f} < archive threshold "
                            f"{policy.archive_threshold:.4f} and a newer "
                            f"{entry.kind.value} version exists; archive L2"
                        ),
                    )
                )
                continue
            keep_actions.append(
                ConsolidationAction(
                    action=ActionType.KEEP,
                    entry=entry,
                    score=score,
                    rationale=self._l2_keep_reason(
                        entry,
                        score,
                        protected=index in protected,
                        has_newer=has_newer_version(entry),
                    ),
                )
            )
        return tuple(archive_actions), tuple(keep_actions), len(protected)

    def _protect_floor(
        self, state: ConsolidationState, scores: list[float], eligible: set[int]
    ) -> set[int]:
        """Choose archive candidates that must stay to satisfy the per-kind floor."""
        policy = self._policy
        if policy.min_keep_per_kind == 0 or not eligible:
            return set()

        protected: set[int] = set()
        kinds = sorted({entry.kind for entry in state.l2}, key=lambda kind: kind.value)
        for kind in kinds:
            group = [
                index for index, entry in enumerate(state.l2) if entry.kind == kind
            ]
            remaining = len(group) - sum(1 for index in group if index in eligible)
            needed = policy.min_keep_per_kind - remaining
            if needed <= 0:
                continue
            fallback = [index for index in group if index in eligible]
            fallback.sort(
                key=lambda index: (
                    -scores[index],
                    state.l2[index].created_at,
                    state.l2[index].record_id,
                    index,
                )
            )
            protected.update(fallback[:needed])
        return protected

    def _l2_keep_reason(
        self,
        entry: ConsolidationEntry,
        score: float,
        *,
        protected: bool,
        has_newer: bool,
    ) -> str:
        policy = self._policy
        if protected:
            return (
                f"kind {entry.kind.value} must keep at least "
                f"{policy.min_keep_per_kind} entr"
                f"{'y' if policy.min_keep_per_kind == 1 else 'ies'} in L2; "
                "fallback keep"
            )
        if score >= policy.archive_threshold:
            return (
                f"decayed score {score:.4f} >= archive threshold "
                f"{policy.archive_threshold:.4f}; keep in L2"
            )
        if not has_newer:
            return (
                f"no newer {entry.kind.value} version exists; keep in L2 "
                "rather than archive a unique record"
            )
        return "retained by consolidation policy; keep in L2"


def plan(
    state: ConsolidationState, policy: ConsolidationPolicy = DEFAULT_POLICY
) -> ConsolidationPlan:
    """Module-level convenience wrapper around :class:`ConsolidationPlanner`."""
    return ConsolidationPlanner(policy).plan(state)
