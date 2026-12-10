"""候选过滤：已被纠正覆盖的记录不再单独参选，除非问「最早」或「现在」。"""

from __future__ import annotations

from datetime import datetime

from eval.temporal_select import select

REF = datetime.fromisoformat("2026-12-07T19:30:00+08:00")


class _Mem:
    def __init__(self, rid, content, event_time=None, superseded_by=None):
        self.record_id = rid
        self.content = content
        self.created_at = datetime(2026, 11, 1)
        self.superseded_by = superseded_by
        self.metadata = {"event_time": event_time} if event_time else {}


class _Hit:
    def __init__(self, mem):
        self.memory = mem


def _hits():
    return [
        _Hit(_Mem("old", "班会地点在教西二楼", superseded_by="new")),
        _Hit(_Mem("new", "班会地点改到教东 301 教室", "2026-11-05T10:00:00+08:00")),
    ]


def test_current_question_uses_live_record_only() -> None:
    decision = select("现在班会地点在哪", _hits(), REF)
    assert decision.verdict == "supported"
    assert decision.evidence_ids == ("new",)


def test_earliest_keeps_superseded_record() -> None:
    decision = select("最早一次班会地点在哪", _hits(), REF)
    assert decision.verdict == "supported"
    assert decision.evidence_ids == ("old",)
