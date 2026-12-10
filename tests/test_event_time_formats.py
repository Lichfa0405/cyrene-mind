"""元数据时间格式：ISO 与数字 epoch 必须走同一条解析。"""

from __future__ import annotations

from datetime import datetime, timezone

from eval.temporal_select import _event_time, _has_time_for_role, select

REF = datetime.fromisoformat("2026-12-07T19:30:00+08:00")
ISO = "2026-10-29T16:00:00+08:00"
EPOCH = int(datetime.fromisoformat(ISO).timestamp())          # 秒
EPOCH_MS = EPOCH * 1000


class _Mem:
    def __init__(self, rid, content, event_time=None):
        self.record_id = rid
        self.content = content
        self.created_at = datetime(2026, 11, 1)
        self.superseded_by = None
        self.metadata = {"event_time": event_time} if event_time is not None else {}


class _Hit:
    def __init__(self, mem):
        self.memory = mem


def test_epoch_and_iso_parse_to_same_instant() -> None:
    assert _event_time(_Mem("a", "x", EPOCH)) == _event_time(_Mem("b", "x", ISO))
    assert _event_time(_Mem("c", "x", EPOCH_MS)) == _event_time(_Mem("b", "x", ISO))


def test_epoch_counts_as_time_value() -> None:
    assert _has_time_for_role(_Mem("a", "班会 地点教西", EPOCH), "start")


def test_epoch_record_is_selectable_by_latest() -> None:
    hits = [_Hit(_Mem("epoch", "班会 16:00", EPOCH)), _Hit(_Mem("iso", "班会 18:30", "2026-11-05T18:30:00+08:00"))]
    decision = select("最近一次班会几点", hits, REF)
    assert decision.verdict == "supported"
    assert decision.evidence_ids == ("iso",)


def test_epoch_record_passes_hour_filter() -> None:
    hits = [_Hit(_Mem("epoch", "班会", EPOCH))]
    decision = select("下午班会几点", hits, REF)
    assert decision.verdict == "supported"
    assert decision.evidence_ids == ("epoch",)
