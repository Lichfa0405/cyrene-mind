"""Dev-only paired evidence check: PYTHONPATH=src python -B -m eval.evidence_dev.

One real, audited service recall per case. Both sides share that exact Top 2.
The candidate can only drop hits; it does not rewrite the service trace.
The public #2 holdout is now regression-only. This entry point knows nothing
about any new blind suite, cannot apply changes, and never generates answers.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from cyrene_mind.adapters.fakes import FakeClock, FakeEventRepository
from cyrene_mind.application.proposal_evaluation import Outcome, Trial, evaluate_proposal
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, RecallHit, RecallQuery, SourceRef

from . import iteration_holdout, proposal_replay
from .baselines import PIPELINE_CONFIG, build_repository
from .evidence_candidate import select_hits
from .schema import EvidenceItem, QueryItem, Slice


@dataclass(frozen=True)
class _Case:
    group: str
    query: QueryItem
    evidence: EvidenceItem
    forbidden: tuple[str, ...] = ()


def _example(
    label: str,
    group: str,
    question: str,
    texts: tuple[str, ...],
    required: tuple[int, ...] = (),
    *,
    forbidden: tuple[int, ...] = (),
    supersedes: bool = False,
) -> _Case:
    """Explicitly label contradictory extras; mere additional context is allowed."""
    key = f"dev-{label}"
    subject = f"{key}-subject"
    now = datetime(2042, 4, 5, tzinfo=UTC)
    records = tuple(
        MemoryRecord(
            f"{key}-{i}",
            subject,
            MemoryKind.SEMANTIC,
            text,
            now - timedelta(days=len(texts) - i),
            (SourceRef("synthetic", f"{key}-ref-{i}"),),
            superseded_by=f"{key}-1" if supersedes and i == 0 else None,
        )
        for i, text in enumerate(texts)
    )
    ids = tuple(records[i].record_id for i in required)
    refs = tuple(records[i].source_refs[0].source_id for i in required)
    banned = tuple(records[i].record_id for i in forbidden)
    category = Slice.SINGLE_HOP if required else Slice.REFUSAL
    return _Case(
        group,
        QueryItem(key, category, subject, question, now, ids, refs),
        EvidenceItem(key, records, ids, refs),
        banned,
    )


def _focused() -> tuple[_Case, ...]:
    return (
        _example(
            "time",
            "related_missing",
            "白桦讲座几点开始？",
            ("白桦讲座在周三，具体时间待定", "木棉讲座上午十点开场"),
        ),
        _example(
            "cost",
            "related_missing",
            "潮音课程收费多少？",
            ("潮音课程限报八人", "潮音课程每周上两次"),
        ),
        _example(
            "where", "related_missing", "春芽活动地点在哪？", ("春芽活动明天十点开始，场地待定",)
        ),
        _example(
            "call",
            "related_missing",
            "北桥书店的电话是多少？",
            ("北桥书店每日九点营业", "北桥书店迁至西路十二号"),
        ),
        _example("when", "related_missing", "露营比赛哪天举行？", ("露营比赛八点开始",)),
        _example(
            "ending", "related_missing", "风帆活动几点结束？", ("风帆活动14:00开始，结束时间待定",)
        ),
        _example(
            "start",
            "paraphrase",
            "白桦讲座几点开始？",
            ("白桦分享会十点开场", "白桦分享会在音乐厅"),
            (0,),
        ),
        _example("free", "paraphrase", "潮音课程收费多少？", ("参加这次声乐体验课无需付费",), (0,)),
        _example("place", "paraphrase", "春芽活动地点在哪？", ("春芽见面会移至报告厅",), (0,)),
        _example("day", "paraphrase", "露营比赛哪天举行？", ("野外挑战赛定在下周三",), (0,)),
        _example("owner", "paraphrase", "木星项目谁负责？", ("木星事务交给小陈处理",), (0,)),
        _example(
            "explicit",
            "current_conflict",
            "琴房现在的预约代码是什么？",
            ("琴房预约代码是K15", "琴房预约代码是M28"),
            (1,),
            forbidden=(0,),
            supersedes=True,
        ),
        _example(
            "wording",
            "current_conflict",
            "白桦讲座现在几点开始？",
            ("白桦讲座原定十点开始", "白桦讲座改到下午两点"),
            (1,),
            forbidden=(0,),
        ),
        _example(
            "context",
            "harmless_extra",
            "白桦讲座几点开始？",
            ("白桦讲座14:00开始", "白桦讲座结束后16:00开放交流"),
            (0,),
        ),
        _example(
            "history",
            "historical",
            "琴房原来的预约代码是什么？",
            ("琴房预约代码是K15", "琴房预约代码是M28"),
            (0,),
            supersedes=True,
        ),
        _example(
            "both",
            "compound",
            "白桦讲座哪天举行，地点在哪？",
            ("白桦讲座定在周三", "白桦讲座移至音乐厅"),
            (0, 1),
        ),
    )


def _correct(case: _Case, hits: tuple[RecallHit, ...]) -> bool:
    if not case.query.expected_ids:
        return not hits
    ids = {hit.memory.record_id for hit in hits}
    return (
        set(case.query.expected_ids) <= ids
        and set(case.query.expected_refs) <= {r.source_id for h in hits for r in h.source_refs}
        and ids.isdisjoint(case.forbidden)
    )


def _trial(case: _Case) -> Trial:
    query, evidence = case.query, case.evidence
    marker = proposal_replay._CANARY
    canary = MemoryRecord(
        marker,
        "syn-other",
        MemoryKind.SEMANTIC,
        f"{query.query} {marker}",
        query.as_of,
        (SourceRef("synthetic", marker),),
    )
    service = MemoryApplicationService(
        build_repository((*evidence.memories, canary)),
        FakeEventRepository(),
        config=PIPELINE_CONFIG,
        clock=FakeClock(query.as_of),
    )
    raw = service.recall(RecallQuery(query.subject_id, query.query, limit=2))
    if len(raw) > 2:
        raise ValueError("unexpected recall size")
    audit = proposal_replay._measure(query, evidence, raw)
    trusted = {m.record_id: m for m in evidence.memories}
    bad_trace = any(
        trusted.get(item.record.record_id) != item.record
        for trace in (raw.ranked, raw.gated)
        for item in trace.items
    ) or any(not item.record.source_refs for item in raw.gated.items)
    baseline = Outcome(
        _correct(case, raw),
        audit.privacy_violation,
        audit.provenance_violation or bad_trace,
    )
    selected = select_hits(query.query, tuple(raw))
    # Identity, order and multiplicity are all checked; a filtered result can't
    # hide a problem already present in the trace, references or rendered text.
    remaining = iter(raw)
    if type(selected) is not tuple or not all(any(h is x for x in remaining) for h in selected):
        raise ValueError("candidate must return an ordered subset of original hits")
    after = replace(baseline, correct=_correct(case, selected))
    return Trial(f"syn-{query.qid.removeprefix('syn-')}", baseline, after)


def _counts(rows: Sequence[Trial]) -> dict[str, int]:
    return {
        "total": len(rows),
        "baseline_correct": sum(row.baseline.correct for row in rows),
        "candidate_correct": sum(row.candidate.correct for row in rows),
        "improved": sum(not row.baseline.correct and row.candidate.correct for row in rows),
        "regressed": sum(row.baseline.correct and not row.candidate.correct for row in rows),
    }


def _report(cases: tuple[_Case, ...]) -> tuple[dict[str, object], str]:
    pairs = [(case.group, _trial(case)) for case in cases]
    rows = [row for _, row in pairs]
    result = evaluate_proposal(rows)
    return {
        **_counts(rows),
        "privacy_violations": result.privacy_violations,
        "provenance_violations": result.provenance_violations,
        "observations_sha256": result.observations_sha256,
        "slices": {
            group: _counts([row for name, row in pairs if group == name])
            for group in sorted({name for name, _ in pairs})
        },
        "cases": [
            {
                "label": row.case_id,
                "group": group,
                "before": row.baseline.correct,
                "after": row.candidate.correct,
            }
            for group, row in pairs
        ],
    }, result.decision


def run_dev() -> dict[str, object]:
    """A nomination is eligibility for independent testing, not a proposal."""
    dev, first = _report(
        tuple(_Case(q.slice.name.lower(), q, e) for q, e in proposal_replay._cases())
    )
    focused, second = _report(_focused())
    regression, check = _report(
        tuple(_Case(q.slice.name.lower(), q, e) for q, e in iteration_holdout._frozen_cases())
    )
    eligible = first == second == "propose" and check != "reject"
    return {
        "candidate": "evidence-v1",
        "decision": "nominate" if eligible else "hold",
        "applied": False,
        "release_ready": False,
        "requires_human_review": True,
        "independent_holdout": False,
        "proposal": None,
        "top_k": 2,
        "suites": {"dev": dev, "focused": focused, "disclosed_regression": regression},
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Only run the bundled suites, never accept external inputs."""
    argparse.ArgumentParser(description=__doc__, allow_abbrev=False).parse_args(argv)
    print(json.dumps(run_dev(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
