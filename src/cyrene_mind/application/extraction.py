"""Rule-first extraction of memory candidates from one event (S3-01).

Stage 2 forbids turning every chat message into a memory. This module is the
missing entry layer: it reads one :class:`EventEnvelope` and returns zero or
more **candidate** :class:`MemoryRecord` values. It never writes anything, and
it never depends on a clock or a random source, so the same event always yields
the same candidates.

The extractor is rule-first and deliberately conservative ("宁可少不可滥"):

* four explicit rules: self facts, preferences, plans/deadlines, relationships;
* explicit guards reject greetings, questions, hypotheticals, quoted third
  parties and anything whose ``role`` is not the user;
* an optional ``llm_extract`` callback may *add* candidates, but rules always
  run first and their results take precedence when content collides.

Every candidate carries the triggering rule in ``metadata`` so it can be
audited later. ``importance`` (0-1) lives in metadata because the frozen
``MemoryRecord`` does not have that field.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    SourceRef,
)

#: Optional LLM hook: message text in, raw candidate mappings out.
LlmExtract = Callable[[str], Sequence[Mapping[str, Any]]]

_RULE_SELF_FACT: Final = "self_fact"
_RULE_PREFERENCE: Final = "preference"
_RULE_PLAN: Final = "plan"
_RULE_RELATION: Final = "relation"
_RULE_LLM: Final = "llm_extract"

_KIND_BY_RULE: Final[dict[str, MemoryKind]] = {
    _RULE_SELF_FACT: MemoryKind.SEMANTIC,
    _RULE_PREFERENCE: MemoryKind.AFFECTIVE,
    _RULE_PLAN: MemoryKind.PROSPECTIVE,
    _RULE_RELATION: MemoryKind.RELATIONAL,
}

_IMPORTANCE_BY_RULE: Final[dict[str, float]] = {
    _RULE_SELF_FACT: 0.8,
    _RULE_PREFERENCE: 0.7,
    _RULE_PLAN: 0.75,
    _RULE_RELATION: 0.7,
}

_DEFAULT_LLM_IMPORTANCE: Final = 0.6

_USER_ROLES: Final = frozenset({"user", "human"})
_TEXT_KEYS: Final = ("content", "text", "message")

_GREETINGS: Final = frozenset(
    {
        "在吗", "在么", "在不在", "好的", "好", "嗯", "嗯嗯", "哦", "噢",
        "哈", "哈哈", "哈哈哈", "呵呵", "嘿嘿", "收到", "谢谢", "谢谢你",
        "晚安", "早安", "早", "hi", "hello", "hey", "ok", "okay", "行",
        "可以", "没问题", "辛苦了",
        # 验收方补充：常见问候语原先漏收，「你好」「早上好」这类句子不命中任何规则，
        # 所以没被误抽，但守卫本身应当认识它们
        "你好", "您好", "早上好", "早安好", "中午好", "下午好", "晚上好",
        "嗨", "哈喽", "hello呀",
    }
)

_LAUGH_RE: Final = re.compile(r"[哈呵嘿嘻h]+")

_CLAUSE_SPLIT_RE: Final = re.compile(r"[。！!；;\n\r，,]+")

_QUESTION_ENDINGS: Final = ("吗", "呢", "么")
_QUESTION_TOKENS: Final = (
    "请问", "谁", "什么", "怎么", "为什么", "哪儿", "哪里", "哪个", "哪些",
    "多少", "几点", "几号", "是否", "是不是", "能不能", "可不可以",
)

_HYPOTHETICAL_RE: Final = re.compile(
    r"如果|假如|假若|假设|要是|若是|倘若|万一|if\s+i\s+(?:were|was|am)",
    re.IGNORECASE,
)

#: A third party is speaking or being quoted, so the clause is not a self fact.
_QUOTED_OTHER_RE: Final = re.compile(
    r"(?:他|她|他们|她们|别人|人家|朋友|同事|同学|老师|妈妈|妈|爸爸|爸)"
    r"[^，。！？,.!?]{0,6}(?:说|讲|表示|告诉|提到|认为|觉得|抱怨)"
    r"|据说|听说|据报道"
)

#: Terms that make a preference belong to someone other than the user.
_THIRD_PARTY_RE: Final = re.compile(
    r"他|她|它|他们|她们|它们|别人|人家|大家|"
    r"妈妈|妈|爸爸|爸|父母|哥哥|姐|姐姐|弟弟|妹妹|"
    r"室友|朋友|同事|同学|老师|老板|领导|"
    r"男朋友|女朋友|老公|老婆|孩子|儿子|女儿"
)

_PREFERENCE_RE: Final = re.compile(r"(?:不)?喜欢|讨厌|偏爱|最爱|更爱|反感")

_PLAN_TIME_RE: Final = re.compile(
    r"明天|后天|大后天|"
    r"下(?:个)?(?:周|星期)[一二三四五六日天]?|"
    r"下下(?:个)?(?:周|星期)|下个月|明年|月底|年底|"
    r"截止(?:日期)?|deadline",
    re.IGNORECASE,
)

_RELATION_RE: Final = re.compile(
    r"我(?:的)?(?:妈妈|妈|爸爸|爸|父亲|母亲|哥哥|哥|姐姐|姐|弟弟|弟|"
    r"妹妹|妹|室友|朋友|好朋友|同事|同学|老师|班主任|老板|领导|"
    r"男朋友|女朋友|老公|老婆|爱人|对象|孩子|儿子|女儿|家人|闺蜜|兄弟|"
    r"导师|教练)"
)

_SELF_FACT_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"我(?:的)?[^，。！？,.!?\s]{1,20}?是[^，。！？,.!?]+"), "attribute"),
    (re.compile(r"我叫[^，。！？,.!?\s]{1,12}"), "name"),
    (re.compile(r"我住(?:在)?[^，。！？,.!?]+"), "residence"),
    (re.compile(r"我在[^，。！？,.!?]+"), "location"),
    (re.compile(r"我是[^，。！？,.!?]+"), "identity"),
)


class MemoryExtractor:
    """Turn one event into zero or more memory candidates.

    Args:
        llm_extract: Optional callback invoked with the raw message text. It
            returns a sequence of mappings with at least ``content`` and
            optionally ``kind``, ``importance`` and ``explanation``. Passing
            ``None`` (the default) keeps extraction purely rule-based.
    """

    def __init__(self, llm_extract: LlmExtract | None = None) -> None:
        self._llm_extract = llm_extract

    def extract(self, event: EventEnvelope) -> tuple[MemoryRecord, ...]:
        """Return deterministic candidates for ``event``; never writes them."""
        text = _event_text(event)
        if text is None:
            return ()
        if _event_role(event) not in _USER_ROLES:
            return ()

        stripped = text.strip()
        if not stripped or _is_greeting(stripped):
            return ()
        # Hypothetical wording poisons the whole message: a plan in the second
        # clause ("如果我是老师，我明天就请假") is still not a real plan.
        if _HYPOTHETICAL_RE.search(stripped):
            return ()

        candidates: list[MemoryRecord] = []
        seen: set[tuple[MemoryKind, str]] = set()
        for raw_clause in _CLAUSE_SPLIT_RE.split(stripped):
            clause = raw_clause.strip()
            if not clause or _is_question(clause) or _QUOTED_OTHER_RE.search(clause):
                continue
            matched = _match_rule(clause)
            if matched is None:
                continue
            rule, trigger = matched
            kind = _KIND_BY_RULE[rule]
            key = (kind, clause)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(
                _build_record(
                    event,
                    kind=kind,
                    content=clause,
                    importance=_IMPORTANCE_BY_RULE[rule],
                    rule=rule,
                    explanation=f"{rule} rule matched {trigger!r}",
                )
            )

        # Rule candidates always come first; the optional LLM only supplements
        # them and never replaces a rule hit with the same kind/content.
        if self._llm_extract is not None:
            for item in self._llm_extract(text):
                record = _record_from_llm(item, event)
                if record is None:
                    continue
                key = (record.kind, record.content)
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(record)

        return tuple(candidates)


def _event_text(event: EventEnvelope) -> str | None:
    for key in _TEXT_KEYS:
        value = event.payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _event_role(event: EventEnvelope) -> str:
    value = event.payload.get("role", "user")
    if isinstance(value, str) and value.strip():
        return value.strip().casefold()
    return "user"


def _is_greeting(text: str) -> bool:
    compact = re.sub(r"[\s，。！？,.!?~～…]+", "", text).casefold()
    if not compact:
        return True
    if compact in _GREETINGS:
        return True
    return _LAUGH_RE.fullmatch(compact) is not None


def _is_question(clause: str) -> bool:
    if clause.endswith(("？", "?")) or clause.endswith(_QUESTION_ENDINGS):
        return True
    return any(token in clause for token in _QUESTION_TOKENS)


def _match_rule(clause: str) -> tuple[str, str] | None:
    """Return ``(rule_name, trigger)`` using a fixed, deterministic priority."""
    plan = _PLAN_TIME_RE.search(clause)
    if plan is not None:
        return _RULE_PLAN, plan.group(0)

    preference = _PREFERENCE_RE.search(clause)
    if preference is not None and not _THIRD_PARTY_RE.search(clause[: preference.start()]):
        return _RULE_PREFERENCE, preference.group(0)

    relation = _RELATION_RE.search(clause)
    if relation is not None:
        return _RULE_RELATION, relation.group(0)

    for pattern, label in _SELF_FACT_PATTERNS:
        self_fact = pattern.search(clause)
        if self_fact is not None:
            return _RULE_SELF_FACT, label
    return None


def _build_record(
    event: EventEnvelope,
    *,
    kind: MemoryKind,
    content: str,
    importance: float,
    rule: str,
    explanation: str,
) -> MemoryRecord:
    return MemoryRecord(
        record_id=_record_id(event.event_id, rule, content),
        subject_id=event.subject_id,
        kind=kind,
        content=content,
        created_at=event.occurred_at,
        source_refs=_source_refs(event, content),
        confidence=importance,
        metadata={
            "rule": rule,
            "importance": importance,
            "explanation": explanation,
            "event_id": event.event_id,
        },
    )


def _record_from_llm(
    item: Mapping[str, Any],
    event: EventEnvelope,
) -> MemoryRecord | None:
    raw_content = item.get("content")
    if not isinstance(raw_content, str) or not raw_content.strip():
        return None
    content = raw_content.strip()
    importance = _coerce_importance(item.get("importance"), _DEFAULT_LLM_IMPORTANCE)
    raw_explanation = item.get("explanation")
    explanation = (
        raw_explanation.strip()
        if isinstance(raw_explanation, str) and raw_explanation.strip()
        else f"{_RULE_LLM} callback"
    )
    return _build_record(
        event,
        kind=_coerce_kind(item.get("kind")),
        content=content,
        importance=importance,
        rule=_RULE_LLM,
        explanation=explanation,
    )


def _coerce_kind(value: Any) -> MemoryKind:
    if isinstance(value, MemoryKind):
        return value
    try:
        return MemoryKind(str(value))
    except ValueError:
        return MemoryKind.SEMANTIC


def _coerce_importance(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = float(value)
    if not math.isfinite(number):
        return default
    return min(1.0, max(0.0, number))


def _record_id(event_id: str, rule: str, content: str) -> str:
    digest = hashlib.sha256(
        "\x1f".join((event_id, rule, content)).encode("utf-8")
    ).hexdigest()
    return f"mem-{digest[:24]}"


def _source_refs(event: EventEnvelope, content: str) -> tuple[SourceRef, ...]:
    """Always point at the originating event, then keep its original refs."""
    refs: list[SourceRef] = [
        SourceRef(
            source_system="event",
            source_id=event.event_id,
            content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            session_id=_session_id(event),
        )
    ]
    for ref in event.source_refs:
        if ref not in refs:
            refs.append(ref)
    return tuple(refs)


def _session_id(event: EventEnvelope) -> str | None:
    value = event.payload.get("session_id")
    return value if isinstance(value, str) and value.strip() else None


__all__ = ["LlmExtract", "MemoryExtractor"]
