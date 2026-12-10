"""Tests for the SER-1 structural-evidence comparison.

The unit tests pin the four fixture behaviours the dispatch asks for: one
sufficient record passes, duplicate content does not inflate the count, several
records with partial lexical overlap do not pass, and a Chinese synonym
paraphrase is recorded as a semantic gap rather than silently treated as
evidence. The integration tests run the real Core over the committed synthetic
corpus and assert the acceptance comparison.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from support_repos import DedupOnlyEventRepository, DedupOnlyMemoryRepository

from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import (
    MemoryKind,
    MemoryRecord,
    RecallQuery,
    SourceRef,
)
from eval.evidence import (
    GROUP_STRUCTURAL,
    GROUP_ZERO_KEYWORD,
    RuleParams,
    analyse_evidence,
    diagnose_position,
    should_return,
)
from eval.evidence_compare import main, run

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURES = _ROOT / "eval" / "fixtures"
_MEMORIES = _FIXTURES / "independent_memories.jsonl"
_CASES = _FIXTURES / "independent_cases.json"
_CAL_MEMORIES = _FIXTURES / "calibration_memories.jsonl"
_CAL_CASES = _FIXTURES / "calibration_cases.json"


def _record(record_id: str, content: str) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id="fixture-subject",
        kind=MemoryKind.SEMANTIC,
        content=content,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        source_refs=(),
    )


def _report() -> object:
    return run(
        _MEMORIES,
        _CASES,
        suite="independent",
        subject_id="fixture-subject",
        params=RuleParams(),
        k=10,
        command="pytest",
    )


def _calibration_report() -> object:
    return run(
        _CAL_MEMORIES,
        _CAL_CASES,
        suite="calibration",
        subject_id="fixture-subject",
        params=RuleParams(),
        k=10,
        command="pytest",
    )


def _summary(report: object, group: str) -> dict[str, object]:
    summary = report.summary[group]
    assert isinstance(summary, dict)
    return summary


def _case(report: object, qid: str) -> dict[str, object]:
    for row in report.cases:
        assert isinstance(row, dict)
        if row["qid"] == qid:
            return row
    raise AssertionError(f"case {qid} not found")


def test_duplicate_content_is_counted_once_but_raw_hits_are_visible() -> None:
    content = "本地仓库使用 Gitea，地址是 172.17.0.1:3000。"
    records = [_record(f"m{i}", content) for i in range(3)]
    view = analyse_evidence("本地仓库 Gitea 地址", records)
    assert view.raw_keyword_hit_count == 3
    assert view.keyword_hit_count == 1
    assert view.records[0].duplicate_count == 3
    assert view.sufficient is True


def test_single_sufficient_record_passes() -> None:
    view = analyse_evidence(
        "mihomo-gw 混合端口",
        [_record("m01", "混合端口是 7890，容器名 mihomo-gw。")],
    )
    assert view.max_coverage == 1.0
    assert view.sufficient is True
    assert view.decision_reason == "single_record_coverage"


def test_partial_lexical_overlap_does_not_pass() -> None:
    view = analyse_evidence(
        "项目文档时间安排",
        [
            _record("m1", "项目进度每周同步。"),
            _record("m2", "文档里写了说明。"),
            _record("m3", "时间安排还没定。"),
        ],
    )
    assert view.keyword_hit_count == 3
    assert view.max_coverage < 0.5
    assert view.sufficient is False
    assert view.decision_reason == "insufficient_evidence"


def test_ascii_specific_term_passes_partial_coverage() -> None:
    view = analyse_evidence(
        "mihomo-gw 的混合端口到底是多少来着",
        [_record("m01", "混合端口是 7890，容器名 mihomo-gw。")],
    )
    assert view.max_coverage < 0.5
    assert view.sufficient is True
    assert view.decision_reason == "specific_term"


def test_chinese_common_words_alone_do_not_pass() -> None:
    view = analyse_evidence(
        "这个项目的常见问题在哪里看",
        [_record("m17", "有时候会讨论项目里的常见问题。")],
    )
    assert view.max_coverage < 0.5
    assert view.sufficient is False


def test_empty_query_terms_are_recorded_separately() -> None:
    view = analyse_evidence("？？？", [_record("m01", "任意内容")])
    assert view.empty_query_terms is True
    assert view.terms == ()
    assert view.decision_reason == "empty_query_terms"
    assert view.sufficient is False
    assert view.candidate_count == 1


def test_synonym_paraphrase_has_no_lexical_evidence() -> None:
    view = analyse_evidence(
        "路由器后台的监听数字是几",
        [_record("m30", "网关设备使用 9090 作为管理入口。")],
    )
    assert view.keyword_hit_count == 0
    assert view.decision_reason == "no_keyword_hits"
    assert view.sufficient is False


def test_group_decisions_use_the_same_view() -> None:
    view = analyse_evidence("9090", [_record("m02", "控制端口是 9090。")])
    assert should_return(GROUP_ZERO_KEYWORD, view) is True
    assert should_return(GROUP_STRUCTURAL, view) is True
    empty = analyse_evidence("？？？", [_record("m02", "控制端口是 9090。")])
    assert should_return(GROUP_ZERO_KEYWORD, empty) is False
    assert should_return(GROUP_STRUCTURAL, empty) is False


def test_rule_parameters_are_validated() -> None:
    with pytest.raises(ValueError):
        RuleParams(coverage_floor=0.8, coverage_threshold=0.5)
    with pytest.raises(ValueError):
        RuleParams(k=10, candidate_pool=5)


def test_independent_fixture_passes_acceptance_comparison() -> None:
    report = _report()
    comparison = report.comparison
    assert isinstance(comparison, dict)
    assert comparison["passed"] is True
    assert comparison["reduces_negative_false_recall_vs_zero_keyword"] is True
    assert comparison["preserves_baseline_positive_hits"] is True

    zero = _summary(report, GROUP_ZERO_KEYWORD)
    structural = _summary(report, GROUP_STRUCTURAL)
    assert zero["negative_false_recall_rate"] > 0.0
    assert structural["negative_false_recall_rate"] == 0.0
    assert structural["lost_positive_hit_ids"] == []


def test_fixture_rows_expose_the_required_counts() -> None:
    report = _report()
    duplicate = _case(report, "i03")
    assert duplicate["keyword_hit_count"] == 1
    assert duplicate["raw_keyword_hit_count"] == 4

    overlap = _case(report, "n02")
    groups = overlap["groups"]
    assert isinstance(groups, dict)
    assert groups[GROUP_ZERO_KEYWORD]["false_recall"] is True
    assert groups[GROUP_STRUCTURAL]["false_recall"] is False
    assert groups[GROUP_STRUCTURAL]["refused"] is True

    empty = _case(report, "n05")
    assert empty["empty_query_terms"] is True

    synonym = _case(report, "i09")
    synonym_groups = synonym["groups"]
    assert isinstance(synonym_groups, dict)
    assert synonym_groups["baseline"]["hit"] is False
    assert synonym_groups[GROUP_STRUCTURAL]["refused"] is True


def test_position_keeps_sufficient_evidence_in_the_final_return() -> None:
    view = analyse_evidence("9090", [_record("m02", "控制端口是 9090。")])
    position = diagnose_position(
        view,
        candidate_ids=("m02",),
        gated_ids=("m02",),
        final_ids=("m02",),
        expected_ids=("m02",),
    )
    assert position.status == "preserved"
    assert position.pre_gate_sufficient_ids == ("m02",)
    assert position.final_sufficient_ids == ("m02",)
    assert position.preserved_sufficient_ids == ("m02",)
    assert position.expected[0].outcome == "retained_sufficient"
    assert position.expected[0].miss_reason is None


def test_position_reports_sufficient_evidence_missing_from_final_return() -> None:
    view = analyse_evidence("9090", [_record("m02", "控制端口是 9090。")])
    position = diagnose_position(
        view,
        candidate_ids=("m02",),
        gated_ids=(),
        final_ids=(),
        expected_ids=("m02",),
    )
    assert position.pre_gate_sufficient_ids == ("m02",)
    assert position.gated_sufficient_ids == ()
    assert position.final_sufficient_ids == ()
    assert position.preserved_sufficient_ids == ()
    assert position.status == "dropped_by_gate"
    assert position.expected[0].outcome == "gate_dropped"
    assert position.expected[0].miss_reason == "dropped_by_gate"


def test_provenance_gate_drops_sufficient_evidence_end_to_end() -> None:
    memories = DedupOnlyMemoryRepository()
    memories.save_memory(
        _record("m-no-source", "控制端口是 9090。"), idempotency_key="k1"
    )
    memories.save_memory(
        MemoryRecord(
            record_id="m-sourced",
            subject_id="fixture-subject",
            kind=MemoryKind.SEMANTIC,
            content="日志写在 data/logs 下。",
            created_at=datetime(2026, 1, 2, tzinfo=UTC),
            source_refs=(SourceRef("chat_jsonl", "msg-2"),),
        ),
        idempotency_key="k2",
    )
    service = MemoryApplicationService(
        memories,
        DedupOnlyEventRepository(),
        config=PipelineConfig(
            enable_ranking=True,
            enable_gate=True,
            enable_budget=True,
            max_chars=3500,
        ),
    )
    result = service.recall(RecallQuery(subject_id="fixture-subject", query="控制端口 9090"))
    ranked = tuple(item.record for item in result.ranked.items)
    view = analyse_evidence("控制端口 9090", ranked)
    position = diagnose_position(
        view,
        candidate_ids=tuple(item.record.record_id for item in result.ranked.items),
        gated_ids=tuple(item.record.record_id for item in result.gated.items),
        final_ids=tuple(hit.memory.record_id for hit in result),
        expected_ids=("m-no-source",),
    )
    assert view.sufficient_record_ids == ("m-no-source",)
    assert result.stats.dropped_record_ids == ("m-no-source",)
    assert "m-no-source" not in {hit.memory.record_id for hit in result}
    assert position.status == "dropped_by_gate"
    assert position.expected[0].outcome == "gate_dropped"


def test_duplicate_group_keeps_evidence_when_surviving_duplicate_differs() -> None:
    memories = DedupOnlyMemoryRepository()
    memories.save_memory(
        _record("dup-a", "控制端口是 9090。"), idempotency_key="dup-a"
    )
    memories.save_memory(
        MemoryRecord(
            record_id="dup-b",
            subject_id="fixture-subject",
            kind=MemoryKind.SEMANTIC,
            content="控制端口是 9090。",
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            source_refs=(SourceRef("chat_jsonl", "msg-dup-b"),),
        ),
        idempotency_key="dup-b",
    )
    service = MemoryApplicationService(
        memories,
        DedupOnlyEventRepository(),
        config=PipelineConfig(
            enable_ranking=True,
            enable_gate=True,
            enable_budget=True,
            max_chars=3500,
        ),
    )
    result = service.recall(RecallQuery(subject_id="fixture-subject", query="控制端口 9090"))
    ranked = tuple(item.record for item in result.ranked.items)
    view = analyse_evidence("控制端口 9090", ranked)
    assert view.keyword_hit_count == 1
    assert view.raw_keyword_hit_count == 2
    assert view.records[0].member_ids == ("dup-a", "dup-b")
    assert view.records[0].sufficient is True
    assert result.stats.dropped_record_ids == ("dup-a",)

    position = diagnose_position(
        view,
        candidate_ids=tuple(item.record.record_id for item in result.ranked.items),
        gated_ids=tuple(item.record.record_id for item in result.gated.items),
        final_ids=tuple(hit.memory.record_id for hit in result),
        expected_ids=("dup-b",),
    )
    assert position.pre_gate_sufficient_ids == ("dup-a", "dup-b")
    assert position.gated_sufficient_ids == ("dup-b",)
    assert position.final_sufficient_ids == ("dup-b",)
    assert position.preserved_sufficient_ids == ("dup-b",)
    assert position.status == "preserved"
    probe = position.expected[0]
    assert probe.record_id == "dup-b"
    assert probe.coverage == 1.0
    assert probe.matched_term_count == 4
    assert probe.sufficient is True
    assert probe.outcome == "retained_sufficient"
    assert probe.miss_reason is None


def test_calibration_chinese_positives_sit_in_the_target_coverage_band() -> None:
    report = _calibration_report()
    for qid in ("c01", "c02", "c03", "c04", "c05", "c06", "c07", "c08"):
        row = _case(report, qid)
        position = row["evidence_position"]
        assert isinstance(position, dict)
        probes = position["expected"]
        assert isinstance(probes, list) and probes
        coverage = probes[0]["coverage"]
        assert coverage is not None and 0.30 <= coverage <= 0.45
        groups = row["groups"]
        assert isinstance(groups, dict)
        assert groups["baseline"]["hit"] is True
        assert groups[GROUP_STRUCTURAL]["hit"] is False
        assert probes[0]["outcome"] == "retained_insufficient"
        assert probes[0]["miss_reason"] == "coverage_below_threshold"


def test_calibration_negatives_share_the_same_coverage_band() -> None:
    report = _calibration_report()
    for qid in ("n01", "n02", "n03", "n04", "n05"):
        row = _case(report, qid)
        coverage = row["max_coverage"]
        assert isinstance(coverage, float)
        assert 0.30 <= coverage <= 0.45
        groups = row["groups"]
        assert isinstance(groups, dict)
        assert groups["baseline"]["false_recall"] is True
        assert groups[GROUP_ZERO_KEYWORD]["false_recall"] is True
        assert groups[GROUP_STRUCTURAL]["false_recall"] is False


def test_calibration_single_sufficient_and_synonym_gap() -> None:
    report = _calibration_report()
    single = _case(report, "c09")
    groups = single["groups"]
    assert isinstance(groups, dict)
    assert groups[GROUP_STRUCTURAL]["hit"] is True
    position = single["evidence_position"]
    assert isinstance(position, dict)
    assert position["status"] == "preserved"
    assert position["expected"][0]["outcome"] == "retained_sufficient"

    synonym = _case(report, "c10")
    assert synonym["max_coverage"] < 0.30
    synonym_groups = synonym["groups"]
    assert isinstance(synonym_groups, dict)
    assert synonym_groups["baseline"]["hit"] is True
    assert synonym_groups[GROUP_STRUCTURAL]["refused"] is True


def test_calibration_cli_emits_evidence_position(tmp_path: Path) -> None:
    json_out = tmp_path / "calibration.json"
    jsonl_out = tmp_path / "calibration.jsonl"
    markdown_out = tmp_path / "calibration.md"
    exit_code = main(
        [
            "--memories",
            str(_CAL_MEMORIES),
            "--cases",
            str(_CAL_CASES),
            "--suite",
            "calibration",
            "--subject",
            "fixture-subject",
            "--k",
            "10",
            "--json-out",
            str(json_out),
            "--jsonl-out",
            str(jsonl_out),
            "--markdown-out",
            str(markdown_out),
        ]
    )
    assert exit_code == 0
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    for row in payload["cases"]:
        assert "evidence_position" in row
        assert "status" in row["evidence_position"]
    markdown = markdown_out.read_text(encoding="utf-8")
    assert "证据位置诊断" in markdown
    assert "coverage_below_threshold" in markdown


def test_report_is_deterministic() -> None:
    first = _report().to_dict()
    second = _report().to_dict()
    assert first == second


def test_cli_writes_json_jsonl_and_markdown(tmp_path: Path) -> None:
    json_out = tmp_path / "report.json"
    jsonl_out = tmp_path / "report.jsonl"
    markdown_out = tmp_path / "report.md"
    exit_code = main(
        [
            "--memories",
            str(_MEMORIES),
            "--cases",
            str(_CASES),
            "--suite",
            "independent",
            "--subject",
            "fixture-subject",
            "--k",
            "10",
            "--json-out",
            str(json_out),
            "--jsonl-out",
            str(jsonl_out),
            "--markdown-out",
            str(markdown_out),
        ]
    )
    assert exit_code == 0
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["meta"]["exit_code"] == 0
    assert payload["comparison"]["passed"] is True
    lines = jsonl_out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 15
    for line in lines:
        row = json.loads(line)
        assert "qid" in row
        assert "expected_evidence_ids" in row
        assert "keyword_hit_count" in row
        assert "groups" in row
        assert "content" not in row
    assert markdown_out.read_text(encoding="utf-8").startswith(
        "# 结构性证据离线对照"
    )
