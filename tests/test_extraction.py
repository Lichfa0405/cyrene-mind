"""Behavioural tests for the rule-first ``MemoryExtractor`` (S3-01).

The suite covers:

* four positive rule families (self fact, preference, plan, relationship),
  at least two cases each;
* the four required rejection families (greetings, questions, quoted or
  hypothetical speech, non-user roles), at least two cases each;
* candidate metadata: kind, content, importance, source refs and the rule name;
* determinism across repeated runs;
* the optional LLM callback: it is invoked when injected, can supplement rules,
  and pure rules work without it.
"""

from __future__ import annotations

from typing import Any

import pytest

from cyrene_mind.application.extraction import MemoryExtractor
from cyrene_mind.domain.models import EventEnvelope, MemoryKind

USER = "user"


def _event(
    make_event: Any,
    text: str,
    *,
    role: str = USER,
    **overrides: Any,
) -> EventEnvelope:
    payload = {"role": role, "content": text, "session_id": "session-1"}
    return make_event(payload=payload, **overrides)


def _rules(records: tuple) -> list[str]:
    return [record.metadata["rule"] for record in records]


# --- positive: self facts -------------------------------------------------


@pytest.mark.parametrize(
    ("text", "trigger"),
    [
        ("我叫小林", "self_fact"),
        ("我住在杭州", "self_fact"),
        ("我在上海工作", "self_fact"),
        ("我的生日是六月一日", "self_fact"),
    ],
)
def test_self_fact_rule(make_event, text: str, trigger: str) -> None:
    records = MemoryExtractor().extract(_event(make_event, text))

    assert len(records) == 1
    record = records[0]
    assert record.kind is MemoryKind.SEMANTIC
    assert record.content == text
    assert record.metadata["rule"] == trigger
    assert record.metadata["explanation"]
    assert 0.0 <= record.metadata["importance"] <= 1.0
    assert 0.0 <= record.confidence <= 1.0


# --- positive: preferences ------------------------------------------------


@pytest.mark.parametrize(
    ("text", "trigger"),
    [
        ("我喜欢喝美式咖啡", "preference"),
        ("我讨厌香菜", "preference"),
        ("我不喜欢太吵的地方", "preference"),
        ("我偏爱安静的环境", "preference"),
    ],
)
def test_preference_rule(make_event, text: str, trigger: str) -> None:
    records = MemoryExtractor().extract(_event(make_event, text))

    assert len(records) == 1
    assert records[0].kind is MemoryKind.AFFECTIVE
    assert records[0].content == text
    assert records[0].metadata["rule"] == trigger


# --- positive: plans and deadlines ---------------------------------------


@pytest.mark.parametrize(
    ("text", "trigger"),
    [
        ("明天下午三点开会", "plan"),
        ("下周三截止交报告", "plan"),
        ("下个月去一趟成都", "plan"),
        ("年底之前要完成迁移", "plan"),
    ],
)
def test_plan_rule(make_event, text: str, trigger: str) -> None:
    records = MemoryExtractor().extract(_event(make_event, text))

    assert len(records) == 1
    assert records[0].kind is MemoryKind.PROSPECTIVE
    assert records[0].content == text
    assert records[0].metadata["rule"] == trigger


# --- positive: relationships and identities -------------------------------


@pytest.mark.parametrize(
    ("text", "trigger"),
    [
        ("我妈是中学老师", "relation"),
        ("我室友叫阿杰", "relation"),
        ("我女朋友在北京读书", "relation"),
        ("我老师姓周", "relation"),
    ],
)
def test_relation_rule(make_event, text: str, trigger: str) -> None:
    records = MemoryExtractor().extract(_event(make_event, text))

    assert len(records) == 1
    assert records[0].kind is MemoryKind.RELATIONAL
    assert records[0].content == text
    assert records[0].metadata["rule"] == trigger


# --- negative: greetings --------------------------------------------------


@pytest.mark.parametrize("text", ["在吗", "好的", "哈哈哈", "嗯嗯", "收到", "hello"])
def test_greetings_produce_no_candidates(make_event, text: str) -> None:
    assert MemoryExtractor().extract(_event(make_event, text)) == ()


# --- negative: questions --------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "你吃饭了吗",
        "你喜欢猫吗",
        "明天开会吗",
        "我是谁？",
        "我们下周去哪里",
    ],
)
def test_questions_produce_no_candidates(make_event, text: str) -> None:
    assert MemoryExtractor().extract(_event(make_event, text)) == ()


# --- negative: quoted others and hypotheticals ----------------------------


@pytest.mark.parametrize(
    "text",
    [
        "他说我喜欢猫",
        "我妈妈说我喜欢熬夜",
        "听说我明天要加班",
        "据报道我喜欢安静",
    ],
)
def test_quoted_third_party_produces_no_candidates(make_event, text: str) -> None:
    assert MemoryExtractor().extract(_event(make_event, text)) == ()


@pytest.mark.parametrize(
    "text",
    [
        "如果我是医生，我明天就请假",
        "假如我住在北京",
        "要是我喜欢跑步就好了",
        "万一我是老板",
    ],
)
def test_hypothetical_produces_no_candidates(make_event, text: str) -> None:
    assert MemoryExtractor().extract(_event(make_event, text)) == ()


# --- negative: assistant messages ----------------------------------------


@pytest.mark.parametrize("role", ["assistant", "bot", "system"])
@pytest.mark.parametrize("text", ["我喜欢猫", "我叫小林", "明天开会"])
def test_non_user_role_produces_no_candidates(make_event, role: str, text: str) -> None:
    assert MemoryExtractor().extract(_event(make_event, text, role=role)) == ()


# --- candidate shape ------------------------------------------------------


def test_candidate_points_back_to_event(make_event) -> None:
    event = _event(make_event, "我叫小林")

    record = MemoryExtractor().extract(event)[0]

    assert record.subject_id == event.subject_id
    assert record.created_at == event.occurred_at
    assert any(
        ref.source_system == "event" and ref.source_id == event.event_id
        for ref in record.source_refs
    )
    assert record.metadata["event_id"] == event.event_id
    assert record.metadata["importance"] == pytest.approx(record.confidence)


def test_message_with_multiple_clauses_keeps_text_order(make_event) -> None:
    records = MemoryExtractor().extract(_event(make_event, "我叫小林，我喜欢喝咖啡"))

    assert _rules(records) == ["self_fact", "preference"]
    assert [record.content for record in records] == ["我叫小林", "我喜欢喝咖啡"]


def test_empty_or_missing_text_produces_nothing(make_event) -> None:
    assert MemoryExtractor().extract(make_event(payload={})) == ()
    assert MemoryExtractor().extract(make_event(payload={"content": "   "})) == ()


# --- determinism ----------------------------------------------------------


def test_same_event_twice_yields_identical_candidates(make_event) -> None:
    extractor = MemoryExtractor()
    event = _event(make_event, "我叫小林，我住在杭州")

    first = extractor.extract(event)
    second = extractor.extract(event)

    assert first == second
    assert [record.record_id for record in first] == [
        record.record_id for record in second
    ]


# --- optional LLM hook ----------------------------------------------------


def test_llm_callback_is_invoked_and_supplements_rules(make_event) -> None:
    calls: list[str] = []

    def fake_llm(text: str) -> list[dict[str, Any]]:
        calls.append(text)
        return [
            {
                "kind": "episodic",
                "content": "用户昨晚失眠",
                "importance": 0.9,
                "explanation": "llm found an episode",
            }
        ]

    event = _event(make_event, "我叫小林，昨晚一直没睡着")

    records = MemoryExtractor(llm_extract=fake_llm).extract(event)

    assert calls == ["我叫小林，昨晚一直没睡着"]
    assert _rules(records) == ["self_fact", "llm_extract"]
    llm_record = records[1]
    assert llm_record.kind is MemoryKind.EPISODIC
    assert llm_record.content == "用户昨晚失眠"
    assert llm_record.metadata["importance"] == pytest.approx(0.9)
    assert llm_record.metadata["explanation"] == "llm found an episode"


def test_rule_candidate_wins_when_llm_returns_same_content(make_event) -> None:
    def fake_llm(_text: str) -> list[dict[str, Any]]:
        return [{"kind": "semantic", "content": "我叫小林", "importance": 0.1}]

    records = MemoryExtractor(llm_extract=fake_llm).extract(_event(make_event, "我叫小林"))

    assert len(records) == 1
    assert records[0].metadata["rule"] == "self_fact"
    assert records[0].metadata["importance"] == pytest.approx(0.8)


def test_llm_is_not_called_for_rejected_messages(make_event) -> None:
    calls: list[str] = []

    def fake_llm(text: str) -> list[dict[str, Any]]:
        calls.append(text)
        return [{"content": "不应出现"}]

    assert MemoryExtractor(llm_extract=fake_llm).extract(_event(make_event, "在吗")) == ()
    assert MemoryExtractor(llm_extract=fake_llm).extract(
        _event(make_event, "我喜欢猫", role="assistant")
    ) == ()
    assert calls == []


def test_pure_rules_work_without_llm(make_event) -> None:
    records = MemoryExtractor().extract(_event(make_event, "我喜欢喝咖啡"))

    assert len(records) == 1
    assert records[0].metadata["rule"] == "preference"


# --- 验收方补充：反例守卫必须被独立锁住，不能靠「规则恰好没命中」混过去 ---
#
# 背景：原先 greeting / question 两类守卫删掉后测试仍然全绿，因为「在吗」「我叫什么？」
# 这些句子不命中任何规则，等于守卫有没有都一样。下面两条用例让守卫成为唯一防线：
# 句子本身能命中规则（self_fact），只有问句守卫能拦住它。


def test_question_guard_blocks_rule_match(make_event) -> None:
    from cyrene_mind.application.extraction import _is_question

    # 「我叫…」能命中 self_fact 规则，但这里是问句，必须被拦住
    assert _is_question("我叫什么？") is True
    assert MemoryExtractor().extract(_event(make_event, "我叫什么？")) == ()


def test_greeting_guard_is_asserted_directly(make_event) -> None:
    from cyrene_mind.application.extraction import _is_greeting

    for text in ("在吗", "哈哈哈", "你好", "早上好"):
        assert _is_greeting(text) is True
        assert MemoryExtractor().extract(_event(make_event, text)) == ()
