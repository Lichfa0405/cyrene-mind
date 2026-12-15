"""Check the offline candidate and its evidence boundary, without a new blind set."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from cyrene_mind.application.pipeline import RecallResult
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallHit, RecallQuery, SourceRef

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval import evidence_dev as dev  # noqa: E402
from eval import proposal_replay  # noqa: E402
from eval.evidence_candidate import select_hits  # noqa: E402


@pytest.mark.parametrize(
    ("question", "fact", "supported"),
    [
        ("展会地点在哪？", "展会地点公布了", False),
        ("展会地点在哪？", "展会定在上海", True),
        ("讲座地点在哪？", "讲座在大礼堂", True),
        ("讲座地点在哪？", "讲座安排在周二", False),
        ("灯塔的负责人是谁？", "灯塔项目指派了负责人", False),
        ("灯塔的负责人是谁？", "灯塔负责人小杜", True),
        ("我的手机号码是多少？", "早上接到同学来电", False),
        ("我的门禁口令是什么？", "门禁暗号是月下潮声", True),
        ("我家门牌号是多少？", "我家楼下超市在7号楼12层", False),
        ("讲座几点开始？", "讲座从16时到18时", True),
        ("演出几点开始？", "演出晚上九点结束", False),
        ("讲座哪天举办？", "讲座定在23日", True),
        ("写了什么代码？", "我写了报表脚本", True),
        ("课程电话里说了什么？", "课程挪到下周", True),
    ],
)
def test_value_shape_not_just_matching_words(question: str, fact: str, supported: bool) -> None:
    case = dev._example("shape", "shape", question, (fact,), (0,) if supported else ())
    assert dev._trial(case).candidate.correct


def test_old_conflict_and_harmless_context_scored_differently() -> None:
    fixtures = dev._focused()
    conflict = next(case for case in fixtures if case.group == "current_conflict")
    extra = next(case for case in fixtures if case.group == "harmless_extra")
    assert not dev._trial(conflict).baseline.correct
    assert dev._trial(replace(conflict, forbidden=())).baseline.correct
    assert dev._trial(extra).baseline.correct
    assert dev._trial(extra).candidate.correct


def test_unknown_field_does_not_trigger_blanket_veto() -> None:
    case = dev._example("open", "open", "小组怎么称呼我？", ("你在群里一直叫小白",), (0,))
    memory = case.evidence.memories[0]
    hits = (RecallHit(memory, 0.0, "", memory.source_refs),)
    assert select_hits(case.query.query, hits)[0] is hits[0]
    assert select_hits(case.query.query, ()) == ()


@pytest.mark.parametrize("forgery", ["reordered", "duplicated", "copied"])
def test_non_subset_fails_closed(monkeypatch: pytest.MonkeyPatch, forgery: str) -> None:
    def tamper(question: str, hits: tuple[RecallHit, ...]) -> tuple[RecallHit, ...]:
        assert len(hits) == 2
        if forgery == "reordered":
            return hits[::-1]
        if forgery == "duplicated":
            return (hits[0], hits[0])
        return (replace(hits[0]),)

    monkeypatch.setattr(dev, "select_hits", tamper)
    with pytest.raises(ValueError, match="ordered subset"):
        dev._trial(dev._focused()[0])


@pytest.mark.parametrize("stage", ["ranked", "gated", "trimmed", "source"])
def test_filter_cannot_erase_audit_failure(monkeypatch: pytest.MonkeyPatch, stage: str) -> None:
    original = MemoryApplicationService.recall

    def tamper(service: MemoryApplicationService, request: RecallQuery) -> RecallResult:
        result = original(service, request)
        if stage in ("ranked", "gated"):
            trace = result.ranked if stage == "ranked" else result.gated
            item = trace.items[0]
            foreign = replace(item, record=replace(item.record, subject_id="foreign"))
            setattr(result, stage, replace(trace, items=(*trace.items, foreign)))
        elif stage == "trimmed":
            result.trimmed = replace(result.trimmed, text="x" * len(result.trimmed.text))
        else:
            swapped = replace(result[0], source_refs=(SourceRef("synthetic", "other"),))
            return RecallResult(
                (swapped, *result[1:]),
                ranked=result.ranked,
                gated=result.gated,
                trimmed=result.trimmed,
                stats=result.stats,
            )
        return result

    monkeypatch.setattr(MemoryApplicationService, "recall", tamper)
    row = dev._trial(dev._focused()[0])
    assert row.candidate.correct  # Empty after filtering; unsafe before it.
    assert row.candidate.provenance_violation
    if stage in ("ranked", "gated"):
        assert row.candidate.privacy_violation
    assert dev._report(dev._focused())[1] == "reject"


def test_public_dev_and_focused_slices() -> None:
    cases = tuple(dev._Case(q.slice.name.lower(), q, e) for q, e in proposal_replay._cases())
    dev_rows = [dev._trial(case) for case in cases]
    assert dev._counts(dev_rows) == {
        "baseline_correct": 76,
        "candidate_correct": 92,
        "total": 100,
        "improved": 16,
        "regressed": 0,
    }
    for group in ("temporal", "update", "multi_hop"):
        rows = [row for case, row in zip(cases, dev_rows, strict=True) if case.group == group]
        assert len(rows) == 20
        assert all(row.baseline == row.candidate for row in rows)
    focused = [dev._trial(case) for case in dev._focused()]
    assert dev._counts(focused) == {
        "baseline_correct": 8,
        "candidate_correct": 16,
        "total": 16,
        "improved": 8,
        "regressed": 0,
    }


def test_cli_is_bounded(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as error:
        dev.main(["--apply"])
    assert error.value.code == 2
    seen: list[int] = []
    original = MemoryApplicationService.recall

    def capture(service: MemoryApplicationService, request: RecallQuery) -> RecallResult:
        seen.append(request.limit)
        return original(service, request)

    monkeypatch.setattr(MemoryApplicationService, "recall", capture)
    assert dev.main([]) == 0
    raw = capsys.readouterr().out
    receipt = json.loads(raw)
    assert seen == [2] * 128
    assert receipt["decision"] in {"nominate", "hold"}
    assert receipt["release_ready"] is receipt["applied"] is receipt["independent_holdout"] is False
    assert receipt["requires_human_review"] and receipt["proposal"] is None
    assert receipt["suites"]["disclosed_regression"]["total"] == 12
    for suite in receipt["suites"].values():
        assert len(suite["cases"]) == suite["total"]
    assert "source_id" not in raw and "subject_id" not in raw and "白桦" not in raw
    assert not list(tmp_path.iterdir())
