"""Run the four baselines over the frozen dataset and emit both report formats.

Usage::

    python -m eval.runner --baselines all

The runner is a pure orchestration layer: it seeds an in-memory repository from
the evidence file, calls ``MemoryApplicationService.recall`` exactly as a host
would, and reduces the returned hits with :mod:`eval.metrics`. It never reaches
into Core internals beyond the public ``RecallResult`` trace.

Determinism: the only non-deterministic value in the report is wall-clock
latency. Everything else — candidate order, trimming, metrics — is a pure
function of the dataset and the baseline config.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cyrene_mind.adapters.fakes import FakeClock, FakeEventRepository
from cyrene_mind.application.budget import Block, render
from cyrene_mind.application.pipeline import PipelineConfig, RecallResult
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import MemoryRecord, RecallHit, RecallQuery
from eval.baselines import Baseline, build_repository, select_baselines
from eval.metrics import (
    budget_hit,
    evidence_coverage,
    false_memory_rate,
    injected_chars,
    latency_ms,
    mrr,
    percentile,
    recall_at_k,
)
from eval.schema import (
    EvidenceItem,
    QueryItem,
    Slice,
    corpus_sources,
    load_evidence,
    load_queries,
    validate_dataset,
)

__all__ = [
    "BaselineResult",
    "MetricSummary",
    "QuestionResult",
    "RunResult",
    "SliceResult",
    "main",
    "render_markdown",
    "run",
]

_PACKAGE_DIR = Path(__file__).resolve().parent
_DEFAULT_QUERIES = _PACKAGE_DIR / "data" / "queries.jsonl"
_DEFAULT_EVIDENCE = _PACKAGE_DIR / "data" / "evidence.jsonl"
_DEFAULT_OUT_DIR = _PACKAGE_DIR / "results"


@dataclass(frozen=True, slots=True)
class QuestionResult:
    """One question scored under one baseline."""

    qid: str
    slice: Slice
    expected_ids: tuple[str, ...]
    expected_refs: tuple[str, ...]
    returned_ids: tuple[str, ...]
    recall_at_k: float
    mrr: float
    evidence_coverage: float
    false_memory_rate: float
    injected_chars: int
    budget_hit: bool
    latency_ms: float
    abstained: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "qid": self.qid,
            "slice": self.slice.value,
            "expected_ids": list(self.expected_ids),
            "expected_refs": list(self.expected_refs),
            "returned_ids": list(self.returned_ids),
            "recall_at_k": self.recall_at_k,
            "mrr": self.mrr,
            "evidence_coverage": self.evidence_coverage,
            "false_memory_rate": self.false_memory_rate,
            "injected_chars": self.injected_chars,
            "budget_hit": self.budget_hit,
            "latency_ms": self.latency_ms,
            "abstained": self.abstained,
        }


@dataclass(frozen=True, slots=True)
class MetricSummary:
    """Aggregates for one baseline (overall) or one slice."""

    question_count: int
    answerable_count: int
    recall_at_k: float | None
    mrr: float | None
    evidence_coverage: float | None
    false_memory_rate: float
    mean_injected_chars: float
    budget_hit_rate: float
    latency_p50_ms: float
    latency_p95_ms: float
    abstain_rate: float | None

    def to_dict(self) -> dict[str, object]:
        return {
            "question_count": self.question_count,
            "answerable_count": self.answerable_count,
            "recall_at_k": self.recall_at_k,
            "mrr": self.mrr,
            "evidence_coverage": self.evidence_coverage,
            "false_memory_rate": self.false_memory_rate,
            "mean_injected_chars": self.mean_injected_chars,
            "budget_hit_rate": self.budget_hit_rate,
            "latency_p50_ms": self.latency_p50_ms,
            "latency_p95_ms": self.latency_p95_ms,
            "abstain_rate": self.abstain_rate,
        }


@dataclass(frozen=True, slots=True)
class SliceResult:
    slice: Slice
    summary: MetricSummary

    def to_dict(self) -> dict[str, object]:
        return {"slice": self.slice.value, "summary": self.summary.to_dict()}


@dataclass(frozen=True, slots=True)
class BaselineResult:
    name: str
    description: str
    summary: MetricSummary
    slices: tuple[SliceResult, ...]
    questions: tuple[QuestionResult, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "description": self.description,
            "summary": self.summary.to_dict(),
            "slices": [item.to_dict() for item in self.slices],
            "questions": [item.to_dict() for item in self.questions],
        }


@dataclass(frozen=True, slots=True)
class RunResult:
    k: int
    limit: int
    question_count: int
    baselines: tuple[BaselineResult, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "k": self.k,
            "limit": self.limit,
            "question_count": self.question_count,
            "baselines": [baseline.to_dict() for baseline in self.baselines],
        }


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _summary(questions: Sequence[QuestionResult]) -> MetricSummary:
    answerable = [item for item in questions if item.expected_ids]
    refusals = [item for item in questions if item.slice is Slice.REFUSAL]
    latencies = [item.latency_ms for item in questions]
    return MetricSummary(
        question_count=len(questions),
        answerable_count=len(answerable),
        recall_at_k=(
            _mean([item.recall_at_k for item in answerable]) if answerable else None
        ),
        mrr=_mean([item.mrr for item in answerable]) if answerable else None,
        evidence_coverage=(
            _mean([item.evidence_coverage for item in answerable]) if answerable else None
        ),
        false_memory_rate=_mean([item.false_memory_rate for item in questions]),
        mean_injected_chars=_mean([float(item.injected_chars) for item in questions]),
        budget_hit_rate=_mean([1.0 if item.budget_hit else 0.0 for item in questions]),
        latency_p50_ms=percentile(latencies, 50),
        latency_p95_ms=percentile(latencies, 95),
        abstain_rate=(
            _mean([1.0 if item.abstained else 0.0 for item in refusals])
            if refusals
            else None
        ),
    )


def _prepare_corpora(
    queries: Sequence[QueryItem], evidence: Sequence[EvidenceItem]
) -> dict[str, tuple[MemoryRecord, ...]]:
    """Union every evidence row into one corpus per subject.

    Questions are grouped by subject, so the union is exactly what a real store
    would hold after all those conversations. Duplicates across questions are
    collapsed by ``record_id`` and sorted, so the candidate order is stable.
    """
    evidence_by_qid = {item.qid: item for item in evidence}
    per_subject: dict[str, dict[str, MemoryRecord]] = {}
    for query in queries:
        bucket = per_subject.setdefault(query.subject_id, {})
        for memory in evidence_by_qid[query.qid].memories:
            bucket[memory.record_id] = memory
    return {
        subject: tuple(records[key] for key in sorted(records))
        for subject, records in per_subject.items()
    }


def _injection_text(config: PipelineConfig, result: RecallResult) -> str:
    """Render what would be injected for this result under this config."""
    if config.enable_budget:
        return result.trimmed.text
    hits = tuple(result)
    blocks = tuple(
        Block(
            section=hit.memory.record_id,
            text=hit.memory.content,
            priority=max(0, 100 - index),
        )
        for index, hit in enumerate(hits)
    )
    return render(blocks)


def _source_ids(hits: Sequence[RecallHit]) -> tuple[str, ...]:
    ids: list[str] = []
    for hit in hits:
        for ref in hit.source_refs:
            ids.append(ref.source_id)
    return tuple(ids)


def _run_question(
    baseline: Baseline,
    query: QueryItem,
    corpus: tuple[MemoryRecord, ...],
    trusted_sources: frozenset[str],
    *,
    k: int,
    limit: int,
) -> QuestionResult:
    repository = build_repository(corpus)
    service = MemoryApplicationService(
        repository,
        FakeEventRepository(),
        config=baseline.config,
        clock=FakeClock(query.as_of),
    )
    recall_query = RecallQuery(
        subject_id=query.subject_id,
        query=query.query,
        limit=limit,
    )
    started = time.perf_counter()
    result = service.recall(recall_query)
    finished = time.perf_counter()

    hits = tuple(result)
    returned_ids = tuple(hit.memory.record_id for hit in hits)
    hit_refs = _source_ids(hits)
    injection = _injection_text(baseline.config, result)
    return QuestionResult(
        qid=query.qid,
        slice=query.slice,
        expected_ids=query.expected_ids,
        expected_refs=query.expected_refs,
        returned_ids=returned_ids,
        recall_at_k=recall_at_k(query.expected_ids, returned_ids, k),
        mrr=mrr(query.expected_ids, returned_ids),
        evidence_coverage=evidence_coverage(query.expected_refs, hit_refs),
        false_memory_rate=false_memory_rate(hits, trusted_sources),
        injected_chars=injected_chars(injection),
        budget_hit=(
            baseline.config.enable_budget
            and budget_hit(result.trimmed, baseline.config.max_chars)
        ),
        latency_ms=latency_ms(started, finished),
        abstained=not returned_ids,
    )


def _run_baseline(
    baseline: Baseline,
    queries: Sequence[QueryItem],
    corpora: dict[str, tuple[MemoryRecord, ...]],
    *,
    k: int,
    limit: int,
) -> BaselineResult:
    results: list[QuestionResult] = []
    trusted_by_subject = {
        subject: corpus_sources(corpus) for subject, corpus in corpora.items()
    }
    for query in queries:
        corpus = corpora[query.subject_id]
        results.append(
            _run_question(
                baseline,
                query,
                corpus,
                trusted_by_subject[query.subject_id],
                k=k,
                limit=limit,
            )
        )

    by_slice: dict[Slice, list[QuestionResult]] = {}
    for item in results:
        by_slice.setdefault(item.slice, []).append(item)
    slice_results = tuple(
        SliceResult(slice=slice_value, summary=_summary(by_slice[slice_value]))
        for slice_value in Slice
        if slice_value in by_slice
    )
    return BaselineResult(
        name=baseline.name,
        description=baseline.description,
        summary=_summary(results),
        slices=slice_results,
        questions=tuple(results),
    )


def run(
    queries: Sequence[QueryItem],
    evidence: Sequence[EvidenceItem],
    baselines: Sequence[Baseline],
    *,
    k: int = 5,
    limit: int = 20,
) -> RunResult:
    """Score every baseline over the dataset and return the full report."""
    if k < 1:
        raise ValueError("k must be >= 1")
    if limit < k:
        raise ValueError("limit must be >= k")
    validate_dataset(queries, evidence)
    corpora = _prepare_corpora(queries, evidence)
    results = tuple(
        _run_baseline(baseline, queries, corpora, k=k, limit=limit)
        for baseline in baselines
    )
    return RunResult(
        k=k,
        limit=limit,
        question_count=len(queries),
        baselines=results,
    )


def _fmt(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def render_markdown(result: RunResult) -> str:
    """Render the comparison table and the per-slice breakdown."""
    lines: list[str] = [
        "# S3-21 记忆评测报告",
        "",
        f"题目总数：{result.question_count}　"
        f"recall@{result.k}　候选上限：{result.limit}",
        "",
        "## 总览",
        "",
        "| baseline | recall@k | MRR | evidence_coverage | false_memory_rate "
        "| 平均注入字符 | 预算触顶率 | p50 ms | p95 ms |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for baseline in result.baselines:
        summary = baseline.summary
        lines.append(
            f"| {baseline.name} | {_fmt(summary.recall_at_k)} | {_fmt(summary.mrr)} | {_fmt(summary.evidence_coverage)} | {_fmt(summary.false_memory_rate)} | {_fmt(summary.mean_injected_chars, 1)} "
            f"| {_pct(summary.budget_hit_rate)} | {_fmt(summary.latency_p50_ms, 3)} | {_fmt(summary.latency_p95_ms, 3)} |"
        )

    lines.extend(
        [
            "",
            "> recall / MRR / coverage 只在有期望命中的题目上求平均；拒答题不计入，"
            "单独看 `abstain_rate`（Core 目前没有相关性下限，拒答题仍会返回候选）。",
            "",
            "## 每切片明细",
            "",
            "| slice | baseline | 题数 | recall@k | MRR | evidence_coverage "
            "| false_memory_rate | 平均注入字符 | 预算触顶率 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
    )
    for baseline in result.baselines:
        for slice_item in baseline.slices:
            summary = slice_item.summary
            lines.append(
                f"| {slice_item.slice.value} | {baseline.name} | {summary.question_count} | {_fmt(summary.recall_at_k)} | {_fmt(summary.mrr)} | {_fmt(summary.evidence_coverage)} "
                f"| {_fmt(summary.false_memory_rate)} | {_fmt(summary.mean_injected_chars, 1)} | {_pct(summary.budget_hit_rate)} |"
            )
    lines.extend(["", "## baseline 说明", ""])
    for baseline in result.baselines:
        lines.append(f"- `{baseline.name}`：{baseline.description}")
    lines.append("")
    return "\n".join(lines)


def _parse_baselines(value: str) -> tuple[str, ...]:
    names = tuple(part.strip() for part in value.split(",") if part.strip())
    if not names:
        raise argparse.ArgumentTypeError("--baselines must not be empty")
    return names


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m eval.runner")
    parser.add_argument(
        "--baselines",
        default="all",
        type=_parse_baselines,
        help="逗号分隔的 baseline 名称，或 all（默认）",
    )
    parser.add_argument("--queries", type=Path, default=_DEFAULT_QUERIES)
    parser.add_argument("--evidence", type=Path, default=_DEFAULT_EVIDENCE)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--out-dir", type=Path, default=_DEFAULT_OUT_DIR)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    queries = load_queries(args.queries)
    evidence = load_evidence(args.evidence)
    baselines = select_baselines(args.baselines)
    result = run(queries, evidence, baselines, k=args.k, limit=args.limit)

    markdown = render_markdown(result)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.out_dir / "results.json"
    md_path = args.out_dir / "results.md"
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(markdown + "\n", encoding="utf-8")

    sys.stdout.write(markdown + "\n")
    sys.stderr.write(f"wrote {json_path} and {md_path}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
