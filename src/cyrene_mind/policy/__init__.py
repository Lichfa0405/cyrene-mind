"""Public answer-policy entry point for hosts and plugins.

The Stage 3 answer strategy is shipped inside the Core wheel from here:

* :func:`decide_answer` is the stable entry. It returns exactly one of four
  outcomes — ``answer``, ``partial``, ``clarify`` or ``blank``.
* :func:`plan_answer` keeps the accepted three-way plan (``answer`` / ``clarify``
  / ``blank``) where a partial answer is an ``answer`` with ``must_state``.
  Hosts that need the four-way outcome should call :func:`decide_answer`.

No host SDK, model client or I/O is imported here; callers pass recall hits and
a reference time and consume the returned decision.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from cyrene_mind.domain.models import RecallHit
from cyrene_mind.policy.answer_policy import AnswerPlan, plan_answer
from cyrene_mind.policy.structured_reply import (
    SCHEMA_HINT,
    fallback_text,
    parse_reply,
    structured_system_prompt,
    validate,
)
from cyrene_mind.policy.temporal_select import TemporalDecision, TemporalOption, select


class AnswerKind(StrEnum):
    """The four outcomes a host may receive from :func:`decide_answer`."""

    ANSWER = "answer"
    PARTIAL = "partial"
    CLARIFY = "clarify"
    BLANK = "blank"


@dataclass(frozen=True, slots=True)
class AnswerDecision:
    """Host-facing answer decision.

    ``evidence_ids`` is non-empty only for ``answer`` and ``partial``.
    ``must_state`` carries the accepted plan constraints, including the missing
    fields a partial answer has to state. ``ask`` and ``options`` are populated
    for ``clarify``; ``blank`` carries neither a citation nor a guess.
    """

    kind: AnswerKind
    evidence_ids: tuple[str, ...] = ()
    must_state: tuple[str, ...] = ()
    ask: str | None = None
    options: tuple[TemporalOption, ...] = ()
    reason: str = ""


def decide_answer(
    question: str,
    hits: Iterable[RecallHit],
    reference_time: datetime,
) -> AnswerDecision:
    """Run the accepted answer strategy and return one of four outcomes.

    ``partial`` is the accepted plan's ``answer`` carrying ``must_state``
    (the fields that could not be supported). A plain ``answer`` has no
    ``must_state``. ``insufficient`` and ``unrecognized`` both become
    ``blank``, matching :func:`plan_answer`.
    """
    plan = plan_answer(question, hits, reference_time)
    if plan.kind == "answer":
        kind = AnswerKind.PARTIAL if plan.must_state else AnswerKind.ANSWER
    elif plan.kind == "clarify":
        kind = AnswerKind.CLARIFY
    else:
        kind = AnswerKind.BLANK

    return AnswerDecision(
        kind=kind,
        evidence_ids=plan.evidence_ids,
        must_state=plan.must_state,
        ask=plan.ask,
        options=plan.options,
        reason=plan.reason,
    )


__all__ = [
    "SCHEMA_HINT",
    "AnswerDecision",
    "AnswerKind",
    "AnswerPlan",
    "TemporalDecision",
    "TemporalOption",
    "decide_answer",
    "fallback_text",
    "parse_reply",
    "plan_answer",
    "select",
    "structured_system_prompt",
    "validate",
]
