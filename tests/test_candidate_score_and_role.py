"""两处复核修：候选分数不再错配，时间角色不再绕过。"""

from __future__ import annotations

from datetime import datetime

from eval.temporal_select import select

REF = datetime.fromisoformat("2026-12-07T19:30:00+08:00")


class _Mem:
    def __init__(self, rid, content, event_time=None, metadata=None):
        self.record_id = rid
        self.content = content
        self.created_at = datetime(2026, 11, 1)
        self.superseded_by = None
        self.metadata = metadata if metadata is not None else ({"event_time": event_time} if event_time else {})


class _Hit:
    def __init__(self, mem):
        self.memory = mem


def test_date_filter_drops_top_score_and_keeps_lower_one() -> None:
    """最高分候选因日期不符被淘汰，剩下的候选仍能入选。"""
    hits = [
        _Hit(_Mem("loud", "班会 班会 班会 班会 16:00", "2026-11-05T16:00:00+08:00")),
        _Hit(_Mem("quiet", "10月29日班会 16:00", "2026-10-29T16:00:00+08:00")),
    ]
    decision = select("10月29日班会几点开", hits, REF)
    assert decision.verdict == "supported"
    assert decision.evidence_ids == ("quiet",)


def test_end_role_does_not_borrow_start_time() -> None:
    hits = [_Hit(_Mem("only-start", "10月29日班会 16:00 开始", "2026-10-29T16:00:00+08:00"))]
    decision = select("班会几点结束", hits, REF)
    assert decision.verdict == "insufficient"


def test_start_role_still_answers() -> None:
    hits = [_Hit(_Mem("only-start", "10月29日班会 16:00 开始", "2026-10-29T16:00:00+08:00"))]
    decision = select("班会几点开始", hits, REF)
    assert decision.verdict == "supported"


def test_end_pending_is_not_answerable() -> None:
    """「18:00 开始，结束时间待定」不能回答结束时间。"""
    hits = [_Hit(_Mem("pending", "10月29日班会 18:00 开始，结束时间待定", "2026-10-29T18:00:00+08:00"))]
    decision = select("班会几点结束", hits, REF)
    assert decision.verdict == "insufficient"


def test_start_word_without_clock_is_not_answerable() -> None:
    hits = [_Hit(_Mem("vague", "会议开始时间另行通知"))]
    decision = select("班会几点开始", hits, REF)
    assert decision.verdict == "insufficient"


def test_range_satisfies_end_role() -> None:
    hits = [_Hit(_Mem("range", "10月29日班会 8:30-12:00"))]
    decision = select("班会几点结束", hits, REF)
    assert decision.verdict == "supported"
