"""结构化回复的校验与兜底。"""

from __future__ import annotations

from eval.answer_policy import AnswerPlan
from eval.structured_reply import fallback_text, parse_reply, validate


def _plan(kind: str, ids=(), must_state=(), ask=None) -> AnswerPlan:
    return AnswerPlan(kind=kind, evidence_ids=tuple(ids), must_state=tuple(must_state), ask=ask)


def test_kind_mismatch_falls_back() -> None:
    ok, reason, text = validate(_plan("blank"), {"kind": "answer", "evidence_ids": [], "text": "12月20日16:00"})
    assert not ok and reason == "kind_mismatch"
    assert "猜" in text


def test_blank_leaking_value_falls_back() -> None:
    ok, reason, _ = validate(_plan("blank"), {"kind": "blank", "evidence_ids": [], "text": "是12月20日16:00"})
    assert not ok and reason == "blank_leaks_value"


def test_clarify_must_ask() -> None:
    ok, reason, _ = validate(_plan("clarify"), {"kind": "clarify", "evidence_ids": [], "text": "12月10日16:00"})
    assert not ok and reason == "clarify_missing_ask"

    ok, reason, _ = validate(_plan("clarify"), {"kind": "clarify", "evidence_ids": [],
                                                "text": "你指的是哪一场？10月29日还是11月5日？"})
    assert ok and reason == "ok"


def test_citation_must_stay_in_scope() -> None:
    plan = _plan("answer", ids=("s322-a",))
    ok, reason, _ = validate(plan, {"kind": "answer", "evidence_ids": ["s322-b"], "text": "16:00"})
    assert not ok and reason == "citation_out_of_scope"

    ok, reason, _ = validate(plan, {"kind": "answer", "evidence_ids": ["s322-a"], "text": "16:00 开班会"})
    assert ok and reason == "ok"


def test_parse_reply_tolerates_prose_wrapper() -> None:
    assert parse_reply('好的：{"kind": "blank", "text": "没有记录"} 完毕')["kind"] == "blank"
    assert parse_reply("没有 JSON") is None


def test_fallback_text_never_invents_value() -> None:
    for plan in (_plan("blank"), _plan("clarify"), _plan("answer", must_state=("16:00 开班会",))):
        assert fallback_text(plan)
