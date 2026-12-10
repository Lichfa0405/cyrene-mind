"""The packaged answer policy exposes all four host-facing outcomes."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from cyrene_mind.domain.models import MemoryKind, MemoryRecord, RecallHit, SourceRef
from cyrene_mind.policy import AnswerDecision, AnswerKind, decide_answer

_REF = datetime(2026, 12, 7, 19, 30, tzinfo=UTC)


def _hit(record_id: str, content: str, event_time: str | None = None) -> RecallHit:
    record = MemoryRecord(
        record_id=record_id,
        subject_id="stage3_policy",
        kind=MemoryKind.SEMANTIC,
        content=content,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        source_refs=(SourceRef(source_system="fixture", source_id=record_id),),
        metadata={"event_time": event_time} if event_time else {},
    )
    return RecallHit(memory=record, score=1.0, explanation="fixture")


_A = _hit("t-a", "10月29日（周四）16:00 开班会，地点教西二楼", "2026-10-29T16:00:00+08:00")
_B = _hit("t-b", "11月5日（周四）16:00 开班会，地点教西二楼", "2026-11-05T16:00:00+08:00")
_NO_TIME = _hit("t-c", "班会改到教学楼开，时间待定")


@pytest.mark.parametrize(
    ("question", "hits", "expected"),
    [
        ("10月29日班会几点开始", [_A], AnswerKind.ANSWER),
        ("10月29日班会几点开始、带队老师是谁", [_A], AnswerKind.PARTIAL),
        ("班会几点开", [_A, _B], AnswerKind.CLARIFY),
        ("班会几点开", [_NO_TIME], AnswerKind.BLANK),
    ],
)
def test_decide_answer_returns_all_four_outcomes(
    question: str, hits: list[RecallHit], expected: AnswerKind
) -> None:
    decision = decide_answer(question, hits, _REF)

    assert isinstance(decision, AnswerDecision)
    assert decision.kind is expected


def test_answer_and_partial_carry_scoped_evidence() -> None:
    answer = decide_answer("10月29日班会几点开始", [_A], _REF)
    partial = decide_answer("10月29日班会几点开始、带队老师是谁", [_A], _REF)

    assert answer.evidence_ids == ("t-a",)
    assert partial.evidence_ids == ("t-a",)
    assert answer.must_state == ()
    assert any("缺" in item for item in partial.must_state)


def test_clarify_and_blank_never_cite_or_guess() -> None:
    clarify = decide_answer("班会几点开", [_A, _B], _REF)
    blank = decide_answer("班会几点开", [_NO_TIME], _REF)

    assert clarify.evidence_ids == ()
    assert clarify.ask is not None and "哪一场" in clarify.ask
    assert blank.evidence_ids == ()
    assert blank.ask is None
