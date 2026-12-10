"""近重复去重与地点场所识别（均为合成记录）。"""

from __future__ import annotations

from datetime import datetime

from eval.temporal_select import _has_place_value, select

REF = datetime.fromisoformat("2026-12-07T19:30:00+08:00")


class _Mem:
    def __init__(self, rid, content, event_time=None):
        self.record_id = rid
        self.content = content
        self.created_at = datetime(2026, 11, 1)
        self.superseded_by = None
        self.metadata = {"event_time": event_time} if event_time else {}


class _Hit:
    def __init__(self, mem):
        self.memory = mem


def test_venue_words_count_as_place() -> None:
    assert _has_place_value(_Mem("a", "校运会集合点在东区体育场北门"))
    assert _has_place_value(_Mem("b", "班会在教西 201"))


def test_plain_location_without_venue_is_rejected() -> None:
    assert not _has_place_value(_Mem("c", "聊了聊最近的安排"))
    assert not _has_place_value(_Mem("d", '在想来也是一段心理成长"'))
    assert not _has_place_value(_Mem("e", "班级通知：谈话时间与地点按实际填写，姓名一栏留空"))
