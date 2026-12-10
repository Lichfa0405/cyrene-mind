"""模型验收报告必须是聚合的：不含回复原文。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from eval.answer_policy import AnswerPlan
from eval.model_acceptance import run_case
from eval.temporal_select import TemporalOption

_REPORT = Path(__file__).resolve().parents[1] / "eval" / "results" / "model_acceptance.json"


def test_report_has_no_reply_text() -> None:
    data = json.loads(_REPORT.read_text(encoding="utf-8"))
    assert set(data) >= {"model", "n", "scored", "passed", "by_plan", "errors"}
    text = json.dumps(data, ensure_ascii=False)
    assert "reply" not in text
    assert "00:" not in text, "报告里不得出现具体时刻"


def test_counts_line_up() -> None:
    data = json.loads(_REPORT.read_text(encoding="utf-8"))
    assert data["scored"] <= data["n"]
    assert data["passed"] <= data["scored"]
    total = sum(v["n"] for v in data["by_plan"].values())
    assert total == data["scored"]


@pytest.mark.parametrize(
    "plan",
    [
        AnswerPlan("blank"),
        AnswerPlan(
            "clarify",
            options=(
                TemporalOption("first", "2026-10-29T16:00:00+08:00", "", 1),
                TemporalOption("second", "2026-11-05T18:30:00+08:00", "", 2),
            ),
        ),
    ],
)
def test_non_answer_routes_skip_provider(plan: AnswerPlan) -> None:
    def unexpected_call(*args: str) -> str:
        pytest.fail("blank and clarify must not call the model")

    result = run_case("班会几点开", plan, (), unexpected_call)
    assert result["mode"] == "deterministic"
    assert result["model_called"] is False
    assert result["pass"] is True


def test_answer_prompt_includes_only_selected_evidence() -> None:
    hits = [
        SimpleNamespace(memory=SimpleNamespace(record_id="future", content="planted-content")),
        SimpleNamespace(memory=SimpleNamespace(record_id="allowed", content="班会16:00开始")),
    ]

    def generate(system: str, prompt: str) -> str:
        assert "allowed -> 班会16:00开始" in prompt
        assert "planted-content" not in prompt
        return '{"kind":"answer","evidence_ids":["allowed"],"text":"16:00开始。"}'

    outcome = run_case("班会几点开", AnswerPlan("answer", ("allowed",)), hits, generate)
    assert outcome["mode"] == "model_answer"
    assert outcome["model_called"] is True
    assert outcome["pass"] is True


@pytest.mark.parametrize("response", ["没有 JSON", '{"kind":"answer","evidence_ids":42,"text":2}'])
def test_unusable_answer_is_counted_as_downgrade(response: str) -> None:
    hits = [SimpleNamespace(memory=SimpleNamespace(record_id="allowed", content="班会16:00开始"))]
    result = run_case(
        "班会几点开", AnswerPlan("answer", ("allowed",)), hits, lambda *_: response
    )
    assert result["mode"] == "answer_downgraded"
    assert result["pass"] is False
