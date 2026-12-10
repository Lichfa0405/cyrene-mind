"""Tests for content-hash pre-deduplication (``application/dedup.py``).

The suite locks the four rules in the module docstring plus the reporting
contract: normalisation must collapse whitespace / punctuation / width / case
differences without collapsing digit-bearing text, dedup must stay inside one
``subject_id`` and one ``kind``, the survivor is chosen by importance then
recency, and the plan itself never writes anything.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from cyrene_mind.application.dedup import (
    DedupPlan,
    DedupPlanner,
    content_hash,
    normalize_text,
)
from cyrene_mind.domain.models import MemoryKind, MemoryRecord

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
SUBJECT = "cyrene"


def _record(
    record_id: str,
    *,
    content: str = "prefers concise summaries",
    subject_id: str = SUBJECT,
    kind: MemoryKind = MemoryKind.SEMANTIC,
    created_at: datetime = NOW,
    confidence: float = 0.5,
    importance: float | None = None,
) -> MemoryRecord:
    metadata = {} if importance is None else {"importance": importance}
    return MemoryRecord(
        record_id=record_id,
        subject_id=subject_id,
        kind=kind,
        content=content,
        created_at=created_at,
        confidence=confidence,
        metadata=metadata,
    )


def _plan(*records: MemoryRecord) -> DedupPlan:
    return DedupPlanner().plan(list(records))


def _ids(records: tuple[MemoryRecord, ...]) -> list[str]:
    return [record.record_id for record in records]


# --- normalisation and hashing --------------------------------------------


def test_normalize_collapses_whitespace_and_punctuation() -> None:
    assert normalize_text("  Hello,   world!  ") == normalize_text("hello world")


def test_normalize_folds_fullwidth_characters() -> None:
    assert normalize_text("Ｐｒｅｆｅｒｓ　Ｃｏｎｃｉｓｅ　Ｓｕｍｍａｒｉｅｓ") == (
        "prefers concise summaries"
    )


def test_normalize_keeps_numeric_punctuation_between_digits() -> None:
    assert normalize_text("released 2026-12-04 at 09:30, v3.14") == (
        "released 2026-12-04 at 09:30 v3.14"
    )


def test_content_hash_is_sha256_of_the_normalised_text() -> None:
    expected = hashlib.sha256(normalize_text("Hello, World!").encode("utf-8")).hexdigest()

    assert content_hash("Hello, World!") == expected
    assert content_hash("  hello   world  ") == expected
    assert len(expected) == 64


# --- R1: same subject + same hash + same kind ------------------------------


def test_identical_records_keep_one() -> None:
    plan = _plan(_record("m-1"), _record("m-2"))

    assert _ids(plan.keep) == ["m-1"]
    assert _ids(plan.drop) == ["m-2"]
    assert (plan.stats.input_count, plan.stats.kept, plan.stats.dropped) == (2, 1, 1)
    assert plan.stats.by_kind[MemoryKind.SEMANTIC].input_count == 2
    assert plan.stats.by_kind[MemoryKind.SEMANTIC].kept == 1
    assert plan.stats.by_kind[MemoryKind.SEMANTIC].dropped == 1


def test_whitespace_and_punctuation_differences_are_duplicates() -> None:
    plan = _plan(
        _record("m-1", content="Hello, world!"),
        _record("m-2", content="  hello   world  "),
        _record("m-3", content="hello,\tworld"),
    )

    assert _ids(plan.keep) == ["m-1"]
    assert _ids(plan.drop) == ["m-2", "m-3"]


def test_fullwidth_and_case_differences_are_duplicates() -> None:
    plan = _plan(
        _record("m-1", content="Prefers CONCISE summaries"),
        _record("m-2", content="ｐｒｅｆｅｒｓ　ｃｏｎｃｉｓｅ　ｓｕｍｍａｒｉｅｓ"),
    )

    assert _ids(plan.keep) == ["m-1"]
    assert _ids(plan.drop) == ["m-2"]


def test_digits_that_differ_only_by_punctuation_are_not_duplicates() -> None:
    plan = _plan(
        _record("m-1", content="timeout is 3.14 seconds"),
        _record("m-2", content="timeout is 314 seconds"),
    )

    assert _ids(plan.keep) == ["m-1", "m-2"]
    assert plan.drop == ()


# --- R2: survivor selection ------------------------------------------------


def test_higher_importance_wins() -> None:
    plan = _plan(
        _record("m-early", importance=0.2, created_at=NOW - timedelta(days=1)),
        _record("m-late", importance=0.9, created_at=NOW),
    )

    assert _ids(plan.keep) == ["m-late"]
    assert _ids(plan.drop) == ["m-early"]


def test_importance_falls_back_to_confidence() -> None:
    plan = _plan(_record("m-1", confidence=0.3), _record("m-2", confidence=0.8))

    assert _ids(plan.keep) == ["m-2"]
    assert _ids(plan.drop) == ["m-1"]


def test_out_of_range_importance_falls_back_to_confidence() -> None:
    plan = _plan(_record("m-1", confidence=0.9, importance=7.5), _record("m-2", confidence=0.1))

    assert _ids(plan.keep) == ["m-1"]


def test_equal_importance_keeps_the_earlier_record() -> None:
    plan = _plan(
        _record("m-late", created_at=NOW),
        _record("m-early", created_at=NOW - timedelta(minutes=5)),
    )

    assert _ids(plan.keep) == ["m-early"]
    assert _ids(plan.drop) == ["m-late"]


def test_equal_importance_and_time_break_the_tie_by_record_id() -> None:
    plan = _plan(_record("m-b"), _record("m-a"))

    assert _ids(plan.keep) == ["m-a"]
    assert _ids(plan.drop) == ["m-b"]


# --- R3: same hash, different kind ----------------------------------------


def test_different_kind_is_not_a_duplicate() -> None:
    plan = _plan(
        _record("m-semantic", kind=MemoryKind.SEMANTIC),
        _record("m-episodic", kind=MemoryKind.EPISODIC),
    )

    assert _ids(plan.keep) == ["m-semantic", "m-episodic"]
    assert plan.drop == ()
    assert len(plan.conflicts) == 1
    conflict = plan.conflicts[0]
    assert conflict.subject_id == SUBJECT
    assert conflict.content_hash == content_hash("prefers concise summaries")
    assert conflict.kinds == (MemoryKind.EPISODIC, MemoryKind.SEMANTIC)
    assert conflict.record_ids == ("m-semantic", "m-episodic")
    assert plan.stats.conflicts == 1


def test_kind_mismatch_still_drops_duplicates_inside_a_kind() -> None:
    plan = _plan(
        _record("m-s1", kind=MemoryKind.SEMANTIC, importance=0.4),
        _record("m-s2", kind=MemoryKind.SEMANTIC, importance=0.8),
        _record("m-e1", kind=MemoryKind.EPISODIC),
    )

    assert _ids(plan.keep) == ["m-s2", "m-e1"]
    assert _ids(plan.drop) == ["m-s1"]
    assert plan.stats.conflicts == 1


def test_three_kinds_report_one_conflict() -> None:
    plan = _plan(
        _record("m-1", kind=MemoryKind.SEMANTIC),
        _record("m-2", kind=MemoryKind.EPISODIC),
        _record("m-3", kind=MemoryKind.RELATIONAL),
    )

    assert _ids(plan.keep) == ["m-1", "m-2", "m-3"]
    assert len(plan.conflicts) == 1
    assert plan.conflicts[0].kinds == (
        MemoryKind.EPISODIC,
        MemoryKind.RELATIONAL,
        MemoryKind.SEMANTIC,
    )


# --- R4: cross-subject -----------------------------------------------------


def test_cross_subject_is_never_deduplicated() -> None:
    plan = _plan(
        _record("m-1", subject_id="cyrene"),
        _record("m-2", subject_id="alice"),
    )

    assert _ids(plan.keep) == ["m-1", "m-2"]
    assert plan.drop == ()
    assert plan.conflicts == ()
    assert plan.stats.conflicts == 0


# --- stats, ordering, emptiness -------------------------------------------


def test_empty_batch_returns_empty_plan() -> None:
    plan = _plan()

    assert plan == DedupPlan()
    assert plan.keep == ()
    assert plan.drop == ()
    assert plan.conflicts == ()
    assert plan.stats.input_count == 0
    assert plan.stats.by_kind == {}


def test_stats_cover_totals_and_each_kind() -> None:
    plan = _plan(
        _record("s1", content="alpha", kind=MemoryKind.SEMANTIC),
        _record("s2", content="alpha", kind=MemoryKind.SEMANTIC),
        _record("s3", content="beta", kind=MemoryKind.SEMANTIC),
        _record("e1", content="alpha", kind=MemoryKind.EPISODIC),
    )

    stats = plan.stats
    assert (stats.input_count, stats.kept, stats.dropped) == (4, 3, 1)
    assert stats.kept + stats.dropped == stats.input_count
    assert stats.by_kind[MemoryKind.SEMANTIC].input_count == 3
    assert stats.by_kind[MemoryKind.SEMANTIC].kept == 2
    assert stats.by_kind[MemoryKind.SEMANTIC].dropped == 1
    assert stats.by_kind[MemoryKind.EPISODIC].input_count == 1
    assert stats.by_kind[MemoryKind.EPISODIC].kept == 1
    assert stats.by_kind[MemoryKind.EPISODIC].dropped == 0
    assert stats.conflicts == 1


def test_plan_preserves_input_order() -> None:
    plan = _plan(
        _record("m-1", content="beta"),
        _record("m-2", content="alpha"),
        _record("m-3", content="beta"),
        _record("m-4", content="alpha"),
    )

    assert _ids(plan.keep) == ["m-1", "m-2"]
    assert _ids(plan.drop) == ["m-3", "m-4"]


def test_planning_is_pure_and_repeatable() -> None:
    batch = [_record("m-1"), _record("m-2")]
    planner = DedupPlanner()

    first = planner.plan(batch)
    second = planner.plan(batch)

    assert first == second
    assert batch == [_record("m-1"), _record("m-2")]
