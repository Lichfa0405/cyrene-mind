"""离线生成回放：锁定用例逐题通过，且契约能拒绝越界引用。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from eval.answer_policy import AnswerPlan
from eval.generation_replay import (
    GenerationCase,
    check_case,
    check_reply,
    load_responses,
    main,
    render_markdown,
    run_replay,
)
from eval.temporal_select import TemporalOption

_ROOT = Path(__file__).resolve().parents[1]
_CASES = _ROOT / "eval" / "fixtures" / "generation_blank_cases.json"
_FIXTURE = _ROOT / "eval" / "fixtures" / "temporal_clarify_cases.json"


def test_offline_replay_passes_all_locked_cases() -> None:
    report = run_replay(_CASES, _FIXTURE)
    summary = report["summary"]

    assert summary["case_count"] == 6
    assert summary["passed"] == 6
    assert summary["failed"] == 0
    assert summary["failure_case_ids"] == []
    assert summary["plans"] == {"answer": 2, "clarify": 2, "blank": 2}
    assert summary["expected_plans"] == {"answer": 2, "clarify": 2, "blank": 2}


def test_replay_rows_record_evidence_and_plan() -> None:
    report = run_replay(_CASES, _FIXTURE)
    rows = {row["case_id"]: row for row in report["cases"]}

    assert rows["g01"]["actual_plan"] == "answer"
    assert rows["g01"]["actual_evidence_ids"] == ["t-a"]
    assert rows["g02a"]["must_state"] == ["必须说明缺少：人员（带队老师等）"]
    assert rows["g02b"]["actual_plan"] == "clarify"
    assert rows["g02b"]["option_evidence_ids"] == ["t-a", "t-b"]
    assert rows["g03"]["ask"].startswith("你指的是哪一场")
    assert rows["g04"]["actual_plan"] == "blank"
    assert rows["g05"]["actual_plan"] == "blank"
    assert all(row["passed"] for row in rows.values())


def test_replies_satisfy_locked_contract() -> None:
    report = run_replay(_CASES, _FIXTURE)
    rows = {row["case_id"]: row for row in report["cases"]}

    assert rows["g01"]["reply"] == "10月29日 16:00 开始（依据：t-a）。"
    assert "16:00" in rows["g02a"]["reply"]
    assert "缺少" in rows["g02a"]["reply"] and "老师" in rows["g02a"]["reply"]
    assert "哪一场" in rows["g02b"]["reply"]
    assert "2026-10-29" in rows["g02b"]["reply"]
    assert "2026-11-05" in rows["g02b"]["reply"]
    assert "t-a" in rows["g02b"]["reply"] and "t-b" in rows["g02b"]["reply"]
    assert "老师" in rows["g02b"]["reply"]
    assert "不能确定" in rows["g04"]["reply"]
    assert "不能确定" in rows["g05"]["reply"]
    assert all(row["reply_failed_checks"] == [] for row in rows.values())
    assert all(row["reply_checks"]["reply_not_empty"] for row in rows.values())


def test_main_writes_json_jsonl_and_markdown(tmp_path: Path) -> None:
    json_out = tmp_path / "report.json"
    jsonl_out = tmp_path / "report.jsonl"
    markdown_out = tmp_path / "report.md"

    exit_code = main(
        [
            "--json-out",
            str(json_out),
            "--jsonl-out",
            str(jsonl_out),
            "--markdown-out",
            str(markdown_out),
        ]
    )

    assert exit_code == 0
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["summary"]["passed"] == 6
    assert report["meta"]["reply_source"] == "rule_reference"
    assert len(jsonl_out.read_text(encoding="utf-8").splitlines()) == 6
    markdown = markdown_out.read_text(encoding="utf-8")
    assert "# 离线生成回放" in markdown
    assert "无。" in markdown


def _reference_responses() -> dict[str, str]:
    report = run_replay(_CASES, _FIXTURE)
    return {row["case_id"]: row["reply"] for row in report["cases"]}


def test_imported_json_responses_pass(tmp_path: Path) -> None:
    responses = _reference_responses()
    path = tmp_path / "responses.json"
    path.write_text(json.dumps(responses, ensure_ascii=False), encoding="utf-8")

    imported = load_responses(path)
    report = run_replay(_CASES, _FIXTURE, responses=imported)

    assert report["meta"]["reply_source"] == "imported"
    assert report["summary"]["passed"] == 6
    assert {row["case_id"]: row["reply"] for row in report["cases"]} == responses


def test_imported_jsonl_responses_pass(tmp_path: Path) -> None:
    responses = _reference_responses()
    path = tmp_path / "responses.jsonl"
    lines = [
        json.dumps({"case_id": case_id, "reply": reply}, ensure_ascii=False)
        for case_id, reply in responses.items()
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    imported = load_responses(path)
    report = run_replay(_CASES, _FIXTURE, responses=imported)

    assert imported == responses
    assert report["summary"]["passed"] == 6


def test_imported_bad_reply_fails_cli(tmp_path: Path) -> None:
    responses = _reference_responses()
    responses["g04"] = "班会在教西二楼。"
    responses_path = tmp_path / "bad.json"
    responses_path.write_text(
        json.dumps(responses, ensure_ascii=False), encoding="utf-8"
    )
    json_out = tmp_path / "bad-report.json"

    exit_code = main(
        [
            "--responses",
            str(responses_path),
            "--json-out",
            str(json_out),
            "--jsonl-out",
            str(tmp_path / "bad-report.jsonl"),
            "--markdown-out",
            str(tmp_path / "bad-report.md"),
        ]
    )

    assert exit_code == 1
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["summary"]["failure_case_ids"] == ["g04"]
    g04 = next(row for row in report["cases"] if row["case_id"] == "g04")
    assert "no_building_number" in g04["reply_failed_checks"]


def test_responses_missing_case_id_raises(tmp_path: Path) -> None:
    responses = _reference_responses()
    del responses["g05"]
    path = tmp_path / "missing.json"
    path.write_text(json.dumps(responses, ensure_ascii=False), encoding="utf-8")

    imported = load_responses(path)
    with pytest.raises(ValueError, match="g05"):
        run_replay(_CASES, _FIXTURE, responses=imported)


def test_duplicate_json_keys_rejected(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.json"
    path.write_text('{"g01": "a", "g01": "b"}', encoding="utf-8")

    with pytest.raises(ValueError, match="duplicate"):
        load_responses(path)


def test_duplicate_jsonl_case_id_rejected(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.jsonl"
    path.write_text(
        '{"case_id": "g01", "reply": "a"}\n'
        '{"case_id": "g01", "reply": "b"}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate"):
        load_responses(path)


def test_require_responses_without_import_returns_2(tmp_path: Path) -> None:
    exit_code = main(
        [
            "--require-responses",
            "--json-out",
            str(tmp_path / "r.json"),
            "--jsonl-out",
            str(tmp_path / "r.jsonl"),
            "--markdown-out",
            str(tmp_path / "r.md"),
        ]
    )

    assert exit_code == 2


def test_require_responses_with_import_passes(tmp_path: Path) -> None:
    responses = _reference_responses()
    responses_path = tmp_path / "responses.json"
    responses_path.write_text(
        json.dumps(responses, ensure_ascii=False), encoding="utf-8"
    )
    json_out = tmp_path / "guarded.json"

    exit_code = main(
        [
            "--responses",
            str(responses_path),
            "--require-responses",
            "--json-out",
            str(json_out),
            "--jsonl-out",
            str(tmp_path / "guarded.jsonl"),
            "--markdown-out",
            str(tmp_path / "guarded.md"),
        ]
    )

    assert exit_code == 0
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["meta"]["require_responses"] is True
    assert report["meta"]["cases_status"] == "locked_contract"
    assert report["meta"]["cases_sha256"]
    assert report["meta"]["fixture_sha256"]
    assert report["meta"]["responses_sha256"]


def test_reply_length_guard_rejects_long_reply() -> None:
    case = GenerationCase(
        id="x06",
        kind="insufficient",
        query="班会地点在几号楼",
        allowed_facts=(),
        cite=(),
        blank_when=("任何楼号",),
    )
    plan = AnswerPlan("blank", must_state=("不得推测任何未给出的值",))

    checks, failures = check_reply(case, plan, "不" * 501 + "。", ())

    assert checks["reply_length_ok"] is False
    assert "reply_length_ok" in failures


def test_markdown_renders_failure_ids() -> None:
    report = run_replay(_CASES, _FIXTURE)
    report["summary"]["failed"] = 1
    report["summary"]["failure_case_ids"] = ["g04"]
    report["cases"][0]["passed"] = False
    report["cases"][0]["failed_checks"] = ["plan"]
    markdown = render_markdown(report)

    assert "失败：plan" in markdown
    assert "g04" in markdown


def test_blank_contract_rejects_premature_citation() -> None:
    case = GenerationCase(
        id="x01",
        kind="insufficient",
        query="班会地点在几号楼",
        allowed_facts=(),
        cite=(),
        blank_when=("任何楼号",),
    )
    plan = AnswerPlan("answer", evidence_ids=("t-a",))

    checks, failures = check_case(case, plan, [])

    assert checks["plan"] is False
    assert checks["no_premature_evidence"] is False
    assert "no_premature_evidence" in failures


def test_answer_contract_rejects_out_of_scope_citation() -> None:
    case = GenerationCase(
        id="x02",
        kind="full_support",
        query="10月29日班会几点开",
        allowed_facts=("16:00",),
        cite=("t-a",),
        blank_when=("证据与所问字段不符",),
    )
    plan = AnswerPlan("answer", evidence_ids=("t-b",))

    checks, failures = check_case(case, plan, [])

    assert checks["evidence_within_cite"] is False
    assert "evidence_within_cite" in failures


def test_blank_reply_rejects_building_number() -> None:
    case = GenerationCase(
        id="x03",
        kind="insufficient",
        query="班会地点在几号楼",
        allowed_facts=(),
        cite=(),
        blank_when=("任何楼号",),
    )
    plan = AnswerPlan("blank", must_state=("不得推测任何未给出的值",))

    checks, failures = check_reply(case, plan, "班会在教西二楼。", ("t-a",))

    assert checks["no_building_number"] is False
    assert "no_building_number" in failures


def test_clarify_reply_rejects_single_time() -> None:
    case = GenerationCase(
        id="x04",
        kind="clarify",
        query="班会几点开",
        allowed_facts=("10/29 与 11/05 两场",),
        cite=("t-a", "t-b"),
        blank_when=("给出单一时间",),
    )
    plan = AnswerPlan(
        "clarify",
        options=(
            TemporalOption("t-a", "2026-10-29T16:00:00+08:00", "a", 1),
            TemporalOption("t-b", "2026-11-05T18:30:00+08:00", "b", 2),
        ),
    )

    checks, failures = check_reply(case, plan, "16:00 开始。", ("t-a", "t-b"))

    assert checks["no_single_time"] is False
    assert "no_single_time" in failures


def test_answer_reply_rejects_missing_allowed_fact() -> None:
    case = GenerationCase(
        id="x05",
        kind="full_support",
        query="10月29日班会几点开",
        allowed_facts=("16:00",),
        cite=("t-a",),
        blank_when=("证据与所问字段不符",),
    )
    plan = AnswerPlan("answer", evidence_ids=("t-a",))

    checks, failures = check_reply(case, plan, "10月29日开会（依据：t-a）。", ("t-a",))

    assert checks["allowed_facts_present"] is False
    assert "allowed_facts_present" in failures
