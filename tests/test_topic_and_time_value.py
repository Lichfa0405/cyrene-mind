"""P0 两项：对象匹配收紧、时间字段认 event_time。"""

from __future__ import annotations

from datetime import datetime

from eval.temporal_select import TOPIC_MIN, _bigrams, _has_time_value, _topic_overlap, select


class _Mem:
    def __init__(self, content: str, event_time: str | None = None) -> None:
        self.record_id = "x"
        self.content = content
        self.created_at = datetime(2026, 12, 1)
        self.superseded_by = None
        self.metadata = {"event_time": event_time} if event_time else {}


def test_topic_overlap_rejects_unrelated_record() -> None:
    assert _topic_overlap("给自己设了每天的睡觉闹钟几点", "Desktop Touch MCP 接入完成并修复端口冲突") < TOPIC_MIN


def test_topic_overlap_accepts_same_topic() -> None:
    assert _topic_overlap("给自己设了每天的睡觉闹钟几点", "给自己设了每天 22:30 的睡觉闹钟") >= TOPIC_MIN


def test_question_fillers_do_not_create_overlap() -> None:
    assert _topic_overlap("什么时候", "任意记录内容") < TOPIC_MIN


def test_time_value_accepts_metadata_event_time() -> None:
    assert _has_time_value(_Mem("多智能体协作的第一波跑通了", "2026-11-30T21:10:00+08:00"))


def test_time_value_rejects_record_without_any_time() -> None:
    assert not _has_time_value(_Mem("换掉失效的代理订阅后"))


def test_bigrams_strip_punctuation() -> None:
    assert "睡觉" in _bigrams("睡觉，闹钟！")


def test_select_answers_when_record_has_event_time_only() -> None:
    class _Hit:
        def __init__(self, mem: _Mem) -> None:
            self.memory = mem

    hits = [_Hit(_Mem("准备执行 FTS 495 条回填", "2026-11-30T20:00:00+08:00"))]
    decision = select("准备执行 FTS 495 条是什么时候", hits, datetime.fromisoformat("2026-12-07T19:30:00+08:00"))
    assert decision.verdict == "supported"
