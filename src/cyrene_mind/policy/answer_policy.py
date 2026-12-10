"""生成侧留白口径：把时序判定翻译成「怎么答 / 怎么问 / 怎么留白」。

这一层不生成文案，只给策略：允许引用哪些证据、必须说明缺什么、是否需要先澄清。
生成模型按策略写句子，写多写少不影响这里的判定。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from cyrene_mind.domain.models import RecallHit
from cyrene_mind.policy.temporal_select import TemporalOption, select


@dataclass(frozen=True)
class AnswerPlan:
    kind: str  # answer / clarify / blank
    evidence_ids: tuple[str, ...] = field(default_factory=tuple)
    must_state: tuple[str, ...] = field(default_factory=tuple)
    ask: str | None = None
    options: tuple[TemporalOption, ...] = field(default_factory=tuple)
    reason: str = ""


_LABEL_ZH = {
    "time_start": "开始时间",
    "time_end": "结束时间",
    "time_clock": "具体时刻",
    "time_date": "日期",
    "time_when": "时间",
    "location": "地点",
    "location_number": "楼号",
    "person": "人员（带队老师等）",
    "topic": "主题",
}


def _zh(label: str) -> str:
    return _LABEL_ZH.get(label, label)


def _ask_from_options(options: Sequence[TemporalOption]) -> str | None:
    dates = []
    for option in options:
        if option.event_time:
            dates.append(option.event_time[:10])
    if not dates:
        return None
    return "你指的是哪一场？可选：" + "、".join(dict.fromkeys(dates))


def plan_answer(
    question: str, hits: Iterable[RecallHit], reference_time: datetime
) -> AnswerPlan:
    decision = select(question, hits, reference_time)

    if decision.verdict == "supported":
        return AnswerPlan("answer", evidence_ids=decision.evidence_ids, reason="唯一适用证据")

    if decision.verdict == "partial":
        missing = "、".join(_zh(item) for item in decision.missing) or "未知字段"
        return AnswerPlan(
            "answer",
            evidence_ids=decision.evidence_ids,
            must_state=(f"必须说明缺少：{missing}",),
            reason="部分字段有证据",
        )

    if decision.verdict == "clarify":
        must_state = ["列候选时只能引用给定证据", "不得自行选一场作答"]
        if decision.missing:
            must_state.append("必须说明缺少：" + "、".join(_zh(item) for item in decision.missing))
        return AnswerPlan(
            "clarify",
            ask=_ask_from_options(decision.options),
            must_state=tuple(must_state),
            options=decision.options,
            reason=decision.reason,
        )

    return AnswerPlan("blank", must_state=("不得推测任何未给出的值",), reason=decision.reason)


__all__ = ["AnswerPlan", "plan_answer"]
