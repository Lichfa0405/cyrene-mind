"""实体近似命中必须配上更高的主题重合度。"""

from __future__ import annotations

from datetime import datetime

from eval.temporal_select import _entity_strength, select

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


def test_exact_hit_beats_approx() -> None:
    assert _entity_strength(("班会",), "10月29日 16:00 开班会") == "exact"
    assert _entity_strength(("班级通知",), "班级群通知：16:00 开班会") == "approx"
    assert _entity_strength(("班级通知",), "聊了聊最近的安排") is None


def test_approx_only_record_does_not_answer_place() -> None:
    """问地点，但近似的同主题记录里没有地点值 → 应留白，不得硬答。"""
    hits = [_Hit(_Mem("other", "用户收到班级群通知：10月29日 16:00 开班会，地点教西", "2026-10-29T16:00:00+08:00"))]
    decision = select("班级通知：谈过话的同学需自行地点在哪", hits, REF)
    assert decision.verdict != "supported"
    assert decision.evidence_ids == ()
