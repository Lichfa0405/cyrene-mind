#!/usr/bin/env python3
"""Offline structural-evidence comparison on top of the real Core recall.

This is an extension of :mod:`eval.eval_recall`: it reuses the same
``memories.jsonl`` loader, the same temporary SQLite store and the same real
``MemoryApplicationService.recall`` call. It does not reimplement retrieval and
it never changes production recall.

Three groups share one candidate pool, one ``k``, one query preprocessing and
one base ranking:

``baseline``
    The real Core result (ranking + provenance gate + 3500-char budget).
``zero_keyword_empty``
    Baseline result kept only when at least one candidate matches one query
    term; otherwise empty. This is the previously proposed rule.
``structural_rule``
    SER-1 from :mod:`eval.evidence`: a single deduplicated candidate must cover
    at least half of the query terms, or match an ASCII term with at least the
    configured coverage floor; otherwise empty.

Outputs a JSON report, a per-case JSONL file and a Markdown table. Only IDs and
counts are emitted: candidate content never leaves the local process.
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery
from eval.eval_recall import (
    Case,
    Retrieval,
    Score,
    _materialize_store,
    _NoEvents,
    aggregate,
    core_available,
    load_cases,
    load_memories,
    score_case,
)
from eval.evidence import (
    GROUP_BASELINE,
    GROUP_STRUCTURAL,
    GROUP_ZERO_KEYWORD,
    GROUPS,
    RULE_DESCRIPTION,
    EvidencePosition,
    EvidenceView,
    RuleParams,
    analyse_evidence,
    diagnose_position,
    should_return,
)

__all__ = ["EvidenceReport", "main", "render_markdown", "run"]

_PACKAGE_DIR = Path(__file__).resolve().parent
_DEFAULT_RESULTS_DIR = _PACKAGE_DIR / "results"

BASELINE_CONFIG = PipelineConfig(
    enable_ranking=True,
    enable_gate=True,
    enable_budget=True,
    max_chars=3500,
)


@dataclass(frozen=True, slots=True)
class CaseOutcome:
    """One case evaluated under every group; content is intentionally absent."""

    case: Case
    fixture: str
    view: EvidenceView
    position: EvidencePosition
    scores: dict[str, Score]

    def score_for(self, group: str) -> Score:
        return self.scores[group]

    def to_row(self, suite: str, k: int) -> dict[str, object]:
        row: dict[str, object] = {
            "qid": self.case.id,
            "suite": suite,
            "category": self.case.category,
            "fixture": self.fixture,
            "expected_evidence_ids": list(self.case.expected_memory_ids),
            "expected_keywords": list(self.case.expected_keywords),
            "k": k,
        }
        row.update(self.view.to_dict())
        row["evidence_position"] = self.position.to_dict()
        row["groups"] = {
            group: _group_row(group, self.view, self.score_for(group)) for group in GROUPS
        }
        return row


@dataclass(frozen=True, slots=True)
class EvidenceReport:
    meta: dict[str, Any]
    summary: dict[str, Any]
    fixtures: tuple[dict[str, Any], ...]
    comparison: dict[str, Any]
    cases: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta,
            "summary": self.summary,
            "fixtures": list(self.fixtures),
            "comparison": self.comparison,
            "cases": list(self.cases),
        }


def _group_row(group: str, view: EvidenceView, score: Score) -> dict[str, object]:
    rule_refused = group != GROUP_BASELINE and not should_return(group, view)
    return {
        "rule_refused": rule_refused,
        "returned_count": len(score.returned_ids),
        "returned_ids": list(score.returned_ids),
        "hit": score.hit,
        "refused": bool(score.empty),
        "false_recall": score.false_recall,
        "recall_at_k": score.recall_at_k,
        "mrr": score.mrr,
        "top1_score": score.top1_score,
    }


def _load_fixture_map(path: Path) -> dict[str, str]:
    """Read the optional ``fixture`` field that :class:`Case` ignores."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read fixture labels {path}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        raise ValueError("cases file must be an object with a 'cases' list")
    labels: dict[str, str] = {}
    for raw in payload["cases"]:
        if not isinstance(raw, dict):
            continue
        qid = str(raw.get("id", "")).strip()
        if not qid:
            continue
        label = str(raw.get("fixture", "original_40")).strip()
        labels[qid] = label or "original_40"
    return labels


def _run_case(
    service: MemoryApplicationService,
    case: Case,
    fixture: str,
    *,
    subject_id: str,
    k: int,
    params: RuleParams,
) -> CaseOutcome:
    result = service.recall(
        RecallQuery(subject_id=subject_id, query=case.query, limit=k)
    )
    baseline_hits = tuple(result)[:k]
    baseline_retrieval = Retrieval(
        ids=tuple(hit.memory.record_id for hit in baseline_hits),
        contents=tuple(hit.memory.content for hit in baseline_hits),
        scores=tuple(float(hit.score) for hit in baseline_hits),
    )
    ranked_items = tuple(result.ranked.items)
    candidates = tuple(item.record for item in ranked_items)
    view = analyse_evidence(case.query, candidates, params)
    position = diagnose_position(
        view,
        candidate_ids=tuple(item.record.record_id for item in ranked_items),
        gated_ids=tuple(item.record.record_id for item in result.gated.items),
        final_ids=tuple(hit.memory.record_id for hit in result),
        expected_ids=case.expected_memory_ids,
    )
    scores: dict[str, Score] = {}
    for group in GROUPS:
        retrieval = (
            baseline_retrieval
            if should_return(group, view)
            else Retrieval(ids=(), contents=(), scores=())
        )
        scores[group] = score_case(case, retrieval, 0.0)
    return CaseOutcome(
        case=case, fixture=fixture, view=view, position=position, scores=scores
    )


def _aggregate_group(
    outcomes: Sequence[CaseOutcome], group: str, k: int
) -> dict[str, Any]:
    summary = aggregate([outcome.score_for(group) for outcome in outcomes], k)
    positives = [outcome for outcome in outcomes if outcome.case.category != "negative"]
    negatives = [outcome for outcome in outcomes if outcome.case.category == "negative"]
    baseline_hits = {
        outcome.case.id for outcome in positives if outcome.score_for(GROUP_BASELINE).hit
    }
    group_hits = {outcome.case.id for outcome in positives if outcome.score_for(group).hit}
    lost_hits = sorted(baseline_hits - group_hits)
    new_refusals = sorted(
        outcome.case.id
        for outcome in positives
        if outcome.score_for(GROUP_BASELINE).hit and outcome.score_for(group).empty
    )
    fixed_negatives = sorted(
        outcome.case.id
        for outcome in negatives
        if outcome.score_for(GROUP_BASELINE).false_recall
        and not outcome.score_for(group).false_recall
    )
    remaining_negatives = sorted(
        outcome.case.id
        for outcome in negatives
        if outcome.score_for(group).false_recall
    )
    summary.update(
        {
            "positive_case_count": len(positives),
            "negative_case_count": len(negatives),
            "baseline_positive_hits": len(baseline_hits),
            "positive_hits": len(group_hits),
            "baseline_positive_hits_preserved": len(baseline_hits & group_hits),
            "lost_positive_hit_ids": lost_hits,
            "new_positive_refusal_ids": new_refusals,
            "fixed_negative_ids": fixed_negatives,
            "remaining_false_recall_ids": remaining_negatives,
        }
    )
    return summary


@dataclass(slots=True)
class _FixtureBucket:
    fixture: str
    case_ids: list[str] = field(default_factory=list)
    positive_count: int = 0
    negative_count: int = 0
    baseline_positive_hits: int = 0
    zero_keyword_false_recalls: int = 0
    structural_positive_hits: int = 0
    structural_refusals: int = 0
    structural_false_recalls: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "fixture": self.fixture,
            "case_count": len(self.case_ids),
            "case_ids": list(self.case_ids),
            "positive_count": self.positive_count,
            "negative_count": self.negative_count,
            "baseline_positive_hits": self.baseline_positive_hits,
            "zero_keyword_false_recalls": self.zero_keyword_false_recalls,
            "structural_positive_hits": self.structural_positive_hits,
            "structural_refusals": self.structural_refusals,
            "structural_false_recalls": self.structural_false_recalls,
        }


def _fixture_summary(
    outcomes: Sequence[CaseOutcome],
) -> tuple[dict[str, Any], ...]:
    buckets: dict[str, _FixtureBucket] = {}
    for outcome in outcomes:
        bucket = buckets.setdefault(
            outcome.fixture, _FixtureBucket(fixture=outcome.fixture)
        )
        bucket.case_ids.append(outcome.case.id)
        is_negative = outcome.case.category == "negative"
        if is_negative:
            bucket.negative_count += 1
        else:
            bucket.positive_count += 1
        if not is_negative and outcome.score_for(GROUP_BASELINE).hit:
            bucket.baseline_positive_hits += 1
        if outcome.score_for(GROUP_ZERO_KEYWORD).false_recall:
            bucket.zero_keyword_false_recalls += 1
        if not is_negative and outcome.score_for(GROUP_STRUCTURAL).hit:
            bucket.structural_positive_hits += 1
        if outcome.score_for(GROUP_STRUCTURAL).empty:
            bucket.structural_refusals += 1
        if outcome.score_for(GROUP_STRUCTURAL).false_recall:
            bucket.structural_false_recalls += 1
    return tuple(buckets[key].to_dict() for key in sorted(buckets))


def run(
    memories_path: Path,
    cases_path: Path,
    *,
    suite: str,
    subject_id: str,
    params: RuleParams,
    k: int,
    command: str,
) -> EvidenceReport:
    """Run the three groups over one memory corpus and case file."""
    if not core_available():
        raise ValueError(
            "the real Core is not importable; set PYTHONPATH=src before running"
        )
    cases = load_cases(cases_path)
    rows = load_memories(memories_path)
    fixture_by_id = _load_fixture_map(cases_path)
    scorable = [case for case in cases if case.scorable]
    pending = [case.id for case in cases if not case.scorable]
    config = replace(BASELINE_CONFIG, candidate_pool=params.candidate_pool)

    with tempfile.TemporaryDirectory(prefix="s3-evidence-") as tmpdir:
        store = _materialize_store(rows, subject_id, tmpdir)
        service = MemoryApplicationService(store, _NoEvents(), config=config)
        outcomes = tuple(
            _run_case(
                service,
                case,
                fixture_by_id.get(case.id, "original_40"),
                subject_id=subject_id,
                k=k,
                params=params,
            )
            for case in scorable
        )

    summary = {
        group: _aggregate_group(outcomes, group, k) for group in GROUPS
    }
    zero = summary[GROUP_ZERO_KEYWORD]
    structural = summary[GROUP_STRUCTURAL]
    reduces_false_recall = (
        structural["negative_false_recall_rate"]
        < zero["negative_false_recall_rate"]
    )
    preserves_positive_hits = not structural["lost_positive_hit_ids"]
    passed = reduces_false_recall and preserves_positive_hits
    failure_ids = sorted(
        set(structural["lost_positive_hit_ids"])
        | (
            set(structural["remaining_false_recall_ids"])
            if not reduces_false_recall
            else set()
        )
    )
    comparison = {
        "zero_keyword_negative_false_recall_rate": zero[
            "negative_false_recall_rate"
        ],
        "structural_negative_false_recall_rate": structural[
            "negative_false_recall_rate"
        ],
        "baseline_positive_hits": structural["baseline_positive_hits"],
        "structural_positive_hits": structural["positive_hits"],
        "reduces_negative_false_recall_vs_zero_keyword": reduces_false_recall,
        "preserves_baseline_positive_hits": preserves_positive_hits,
        "passed": passed,
        "failure_case_ids": [] if passed else failure_ids,
    }

    meta: dict[str, object] = {
        "suite": suite,
        "validation_scope": (
            "independent" if suite == "independent" else "diagnostic_or_regression"
        ),
        "exploratory": suite != "independent",
        "engine": "core_sqlite",
        "engine_detail": (
            "cyrene_mind.adapters.sqlite_store + "
            "MemoryApplicationService.recall"
        ),
        "subject_id": subject_id,
        "k": k,
        "rule": RULE_DESCRIPTION,
        "params": params.to_dict(),
        "baseline_config": asdict(config),
        "memories_file": str(memories_path),
        "cases_file": str(cases_path),
        "memory_count": len(rows),
        "case_count": len(cases),
        "scorable_count": len(scorable),
        "pending_count": len(pending),
        "pending_ids": pending,
        "rerun_command": command,
        "exit_code": 0,
    }
    case_rows = tuple(outcome.to_row(suite, k) for outcome in outcomes)
    return EvidenceReport(
        meta=meta,
        summary=summary,
        fixtures=_fixture_summary(outcomes),
        comparison=comparison,
        cases=case_rows,
    )


def _fmt(value: object, digits: int = 3) -> str:
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    if isinstance(value, int):
        return str(value)
    return "—"


def _pct(value: object) -> str:
    if isinstance(value, float):
        return f"{value * 100:.1f}%"
    return "—"


def _outcome_label(group_row: object, is_negative: bool) -> str:
    if not isinstance(group_row, dict):
        return "—"
    if is_negative:
        return "误召" if group_row["false_recall"] else "已判空"
    if group_row["refused"]:
        return "判空"
    return "命中" if group_row["hit"] else "未命中"


def render_markdown(report: EvidenceReport) -> str:
    meta = report.meta
    summary = report.summary
    lines: list[str] = [
        "# 结构性证据离线对照（SER-1）",
        "",
        f"suite：{meta['suite']}　引擎：{meta['engine']}　k={meta['k']}　"
        f"候选池={meta['params']['candidate_pool']}　"
        f"记忆 {meta['memory_count']} 条 / 题目 {meta['scorable_count']} 条",
        "",
        f"规则：{meta['rule']}",
        "",
        "## 总体对照",
        "",
        "| 组 | 正例命中 | 正例 recall@k | 正例零结果率 | 负例错误率 "
        "| 负例零结果率 | 丢失基线正例命中 | 修复负例 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for group in GROUPS:
        item = summary[group]
        lines.append(
            f"| {group} | {item['positive_hits']}/{item['positive_case_count']} "
            f"| {_fmt(item['recall_at_k'])} | {_pct(item['positive_zero_result_rate'])} "
            f"| {_pct(item['negative_false_recall_rate'])} "
            f"| {_pct(item['zero_result_rate'])} "
            f"| {len(item['lost_positive_hit_ids'])} "
            f"| {len(item['fixed_negative_ids'])} |"
        )

    comparison = report.comparison
    lines.extend(
        [
            "",
            "## 评审条件",
            "",
            f"- 相比零关键词判空减少负例误召："
            f"{'是' if comparison['reduces_negative_false_recall_vs_zero_keyword'] else '否'}"
            f"（零关键词 {_pct(comparison['zero_keyword_negative_false_recall_rate'])} → "
            f"结构性 {_pct(comparison['structural_negative_false_recall_rate'])}）",
            f"- 保住基线原有正例证据命中："
            f"{'是' if comparison['preserves_baseline_positive_hits'] else '否'}"
            f"（{comparison['structural_positive_hits']}/{comparison['baseline_positive_hits']}）",
            f"- 结论：{'通过' if comparison['passed'] else '未通过'}",
        ]
    )
    if comparison["failure_case_ids"]:
        lines.append(
            f"- 失败用例：{', '.join(str(item) for item in comparison['failure_case_ids'])}"
        )

    lines.extend(
        [
            "",
            "## 夹具分布",
            "",
            "| 夹具 | 题数（正/负） | 基线正例命中 | 零关键词误召 "
            "| 结构性正例命中 | 结构性判空 | 结构性误召 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for fixture in report.fixtures:
        lines.append(
            f"| {fixture['fixture']} | {fixture['case_count']}"
            f"（{fixture['positive_count']}/{fixture['negative_count']}） "
            f"| {fixture['baseline_positive_hits']} "
            f"| {fixture['zero_keyword_false_recalls']} "
            f"| {fixture['structural_positive_hits']} "
            f"| {fixture['structural_refusals']} "
            f"| {fixture['structural_false_recalls']} |"
        )

    lines.extend(
        [
            "",
            "## 逐题结果",
            "",
            "| qid | 夹具 | 期望证据 | 关键词证据条数 | 最大覆盖 | 基线 "
            "| 零关键词 | 结构性 | 判定 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
    )
    for row in report.cases:
        groups = row["groups"]
        if not isinstance(groups, dict):
            continue
        is_negative = row["category"] == "negative"
        expected = ", ".join(str(item) for item in row["expected_evidence_ids"]) or "—"
        lines.append(
            f"| {row['qid']} | {row['fixture']} | {expected} "
            f"| {row['keyword_hit_count']} | {_fmt(row['max_coverage'])} "
            f"| {_outcome_label(groups[GROUP_BASELINE], is_negative)} "
            f"| {_outcome_label(groups[GROUP_ZERO_KEYWORD], is_negative)} "
            f"| {_outcome_label(groups[GROUP_STRUCTURAL], is_negative)} "
            f"| {row['decision_reason']} |"
        )

    lines.extend(
        [
            "",
            "## 证据位置诊断",
            "",
            "充分证据按「门控前候选 / 门控后 / 最终返回」三处统计；"
            "门控前来自 `result.ranked.items`，最终返回来自 `RecallResult`。",
            "",
            "| qid | 充分证据（前/后/终） | 门控前与最终交集 | 状态 "
            "| 期望证据覆盖 | 期望证据分类 | 缺失原因 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for row in report.cases:
        position = row.get("evidence_position")
        if not isinstance(position, dict):
            continue
        before = len(position["pre_gate_sufficient_ids"])
        after_gate = len(position["gated_sufficient_ids"])
        after_final = len(position["final_sufficient_ids"])
        preserved = ", ".join(
            str(item) for item in position["preserved_sufficient_ids"]
        ) or "—"
        probes = position.get("expected", [])
        probe_rows = [probe for probe in probes if isinstance(probe, dict)]
        coverage_cell = (
            "；".join(
                f"{probe['record_id']}="
                f"{_fmt(probe['coverage']) if probe['coverage'] is not None else '—'}"
                for probe in probe_rows
            )
            or "—"
        )
        outcome_cell = (
            "；".join(
                f"{probe['record_id']}:{probe['outcome']}" for probe in probe_rows
            )
            or "—"
        )
        reason_cell = (
            "；".join(
                f"{probe['record_id']}:{probe['miss_reason']}"
                for probe in probe_rows
                if probe.get("miss_reason")
            )
            or "—"
        )
        lines.append(
            f"| {row['qid']} | {before}/{after_gate}/{after_final} "
            f"| {preserved} | {position['status']} | {coverage_cell} "
            f"| {outcome_cell} | {reason_cell} |"
        )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python eval/evidence_compare.py")
    parser.add_argument("--memories", type=Path, required=True)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--suite", default="independent")
    parser.add_argument("--subject", default="fixture-subject")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--coverage-threshold", type=float, default=0.50)
    parser.add_argument("--coverage-floor", type=float, default=0.20)
    parser.add_argument("--candidate-pool", type=int, default=128)
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="默认 eval/results/evidence_<suite>.json",
    )
    parser.add_argument(
        "--jsonl-out",
        type=Path,
        default=None,
        help="默认 eval/results/evidence_<suite>.jsonl",
    )
    parser.add_argument(
        "--markdown-out",
        type=Path,
        default=None,
        help="默认 eval/results/evidence_<suite>.md",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(argv) if argv is not None else sys.argv[1:]
    args = _build_parser().parse_args(args_list)
    json_out = args.json_out or _DEFAULT_RESULTS_DIR / f"evidence_{args.suite}.json"
    jsonl_out = args.jsonl_out or _DEFAULT_RESULTS_DIR / f"evidence_{args.suite}.jsonl"
    markdown_out = (
        args.markdown_out or _DEFAULT_RESULTS_DIR / f"evidence_{args.suite}.md"
    )
    try:
        params = RuleParams(
            coverage_threshold=args.coverage_threshold,
            coverage_floor=args.coverage_floor,
            candidate_pool=args.candidate_pool,
            k=args.k,
        )
        script = Path(sys.argv[0]).as_posix()
        if not script.endswith("evidence_compare.py"):
            script = "eval/evidence_compare.py"
        command = "PYTHONPATH=src:. " + shlex.join(
            ["python3", script, *args_list]
        )
        report = run(
            args.memories,
            args.cases,
            suite=args.suite,
            subject_id=args.subject,
            params=params,
            k=args.k,
            command=command,
        )
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc

    markdown = render_markdown(report)
    json_out.parent.mkdir(parents=True, exist_ok=True)
    jsonl_out.parent.mkdir(parents=True, exist_ok=True)
    markdown_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    with jsonl_out.open("w", encoding="utf-8") as handle:
        for row in report.cases:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    markdown_out.write_text(markdown + "\n", encoding="utf-8")

    sys.stdout.write(markdown + "\n")
    sys.stderr.write(
        f"wrote {json_out}, {jsonl_out} and {markdown_out}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
