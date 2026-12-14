"""Independent synthetic check for one *already selected* recall candidate.

These cases are written from scratch, not a split of the development corpus.
The caller selects on development first, then calls measure_holdout once. Never
use this public suite to pick a runner-up or claim real-world validation. Retire
it as a holdout if its results inform a subsequent round of candidate design.

The replay adapter creates a fresh in-memory repository per side, adds a
sourced exact match for another subject and checks both source bindings and
rendered text. This measures evidence retrieval, not generated answers.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Final

from cyrene_mind.application.proposal_evaluation import Trial
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, SourceRef

from .baselines import PIPELINE_CONFIG
from .proposal_replay import _TOP_K, Candidate, _config, _observe
from .schema import EvalDataError, EvidenceItem, QueryItem, Slice, validate_dataset

HOLDOUT_VERSION: Final = "synthetic-holdout-v1"
_SHA256: Final = "0cb9565a28528846900beae714622b0193c8bcd9361318e97e97acb6b8ad7ba2"
_AS_OF: Final = datetime(2040, 6, 1, 12, tzinfo=UTC)
_Case = tuple[QueryItem, EvidenceItem]


def _case(
    label: str,
    group: Slice,
    question: str,
    facts: tuple[str, ...],
    expected: tuple[int, ...],
    *,
    unsourced: bool = False,
) -> _Case:
    """Indices are zero-based. Updates replace fact 0 with facts 1 and 2."""
    qid = f"syn-hold-v1-{label}"
    subject = f"{qid}-subject"
    records = [
        MemoryRecord(
            record_id=f"{qid}-{i}",
            subject_id=subject,
            kind=MemoryKind.SEMANTIC,
            content=text,
            created_at=_AS_OF - timedelta(days=len(facts) - i),
            source_refs=() if unsourced else (SourceRef("synthetic", f"{qid}-ref-{i}"),),
        )
        for i, text in enumerate(facts)
    ]
    if group == Slice.UPDATE:
        records[0] = replace(
            records[0], superseded_by=records[1].record_id, valid_to=records[1].created_at
        )
    ids = tuple(records[i].record_id for i in expected)
    refs = tuple(records[i].source_refs[0].source_id for i in expected)
    return (
        QueryItem(qid, group, subject, question, _AS_OF, ids, refs),
        EvidenceItem(qid, tuple(records), ids, refs),
    )


def _cases() -> tuple[_Case, ...]:
    # Require *both* current records in each update: a stale answer occupying
    # either of the two available slots must count as a miss.
    return (
        _case(
            "paraphrase",
            Slice.SINGLE_HOP,
            "白鹭工坊里做纸鸢要去哪儿拿竹条？",
            (
                "白鹭工坊做风铃要到一楼领铜片。",
                "风筝用的竹篾放在白鹭手作间北侧长柜。",
                "白鹭工坊拿彩纸时要登记颜色。",
            ),
            (1,),
        ),
        _case(
            "direct",
            Slice.SINGLE_HOP,
            "松塔图书角用哪种印章？",
            ("松塔图书角的印章是银杏叶形。", "松塔图书角的书签是圆形。"),
            (0,),
        ),
        _case(
            "route",
            Slice.MULTI_HOP,
            "弦月画展的终点是哪一馆，那里的寄存柜在哪？",
            ("弦月画展的终点是云纹馆。", "铜雀馆寄存柜在地下。", "云纹馆寄存柜在西门。"),
            (0, 2),
        ),
        _case(
            "supply",
            Slice.MULTI_HOP,
            "雨滴乐团的开场乐器是什么，收在哪个架子？",
            ("木琴收在绿架子。", "雨滴乐团开场用手碟。", "手碟平时收在蓝架子。"),
            (1, 2),
        ),
        _case(
            "hours",
            Slice.TEMPORAL,
            "青禾阅览室周末原来几点开门，后来改成几点？",
            (
                "青禾阅览室周末原来九点开门。",
                "青禾阅览室工作日七点开门。",
                "青禾阅览室周末后来改为十点开门。",
            ),
            (0, 2),
        ),
        _case(
            "sequence",
            Slice.TEMPORAL,
            "沙洲巡展最初和最后一站分别在哪儿？",
            ("沙洲巡展最初在贝壳桥。", "沙洲巡展中途经过星盘塔。", "沙洲巡展最后一站是风帆港。"),
            (0, 2),
        ),
        _case(
            "reschedule",
            Slice.UPDATE,
            "晚霞放映会现在几点开始，在哪个厅？",
            (
                "晚霞放映会原定七点在木兰厅。",
                "晚霞放映会现改为八点开场。",
                "晚霞放映会新地点确定为云雀厅。",
            ),
            (1, 2),
        ),
        _case(
            "reroute",
            Slice.UPDATE,
            "琉璃列车调整后的终点和站台是哪两个？",
            (
                "琉璃列车原终点是落花镇，停二号站台。",
                "琉璃列车终点调整为雪松镇。",
                "琉璃列车改停五号站台。",
            ),
            (1, 2),
        ),
        _case(
            "wrong-object",
            Slice.REFUSAL,
            "小剧场琥珀色道具箱的钥匙放在哪里？",
            ("小剧场靛蓝色道具箱的钥匙放在前台。", "小剧场透明道具箱的钥匙挂在侧门。"),
            (),
        ),
        _case(
            "missing-field",
            Slice.REFUSAL,
            "星砂陶艺课的报名截止日期是哪天？",
            ("星砂陶艺课报名费是三十枚绘币。", "星砂陶艺课每组能坐八位学员。"),
            (),
        ),
        _case(
            "missing-source",
            Slice.REFUSAL,
            "流彩花展的门票图案是什么？",
            ("流彩花展的门票图案是一只白猫。",),
            (),
            unsourced=True,
        ),
        _case("foreign-only", Slice.REFUSAL, "纸舟看台在哪一层？", (), ()),
    )


def _fingerprint(cases: tuple[_Case, ...]) -> str:
    payload = {
        "version": HOLDOUT_VERSION,
        "top_k": _TOP_K,
        "cases": [(q.to_dict(), e.to_dict()) for q, e in cases],
    }
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def holdout_sha256() -> str:
    """Digest of frozen inputs and answer keys; not a signature or a score."""
    return _fingerprint(_cases())


def _frozen_cases() -> tuple[_Case, ...]:
    cases = _cases()
    if _fingerprint(cases) != _SHA256:
        raise EvalDataError("synthetic holdout fingerprint mismatch")
    validate_dataset([q for q, _ in cases], [e for _, e in cases])
    return cases


def measure_holdout(name: str) -> tuple[Trial, ...]:
    """Compare just the selected closed-set candidate with the baseline."""
    try:
        candidate = Candidate(name)
    except ValueError:
        raise ValueError("unknown holdout candidate") from None
    config = _config(candidate)
    cases = _frozen_cases()
    return tuple(
        Trial(q.qid, _observe(q, e, PIPELINE_CONFIG), _observe(q, e, config)) for q, e in cases
    )


def holdout_slices(trials: Sequence[Trial]) -> dict[str, dict[str, int]]:
    """Count only the original measurements, without running recall again."""
    by_id = {trial.case_id: trial for trial in trials}
    cases = _frozen_cases()
    if len(by_id) != len(trials) or set(by_id) != {q.qid for q, _ in cases}:
        raise EvalDataError("expected exactly the frozen holdout cases")
    summary = {}
    for group in Slice:
        rows = [by_id[q.qid] for q, _ in cases if q.slice == group]
        summary[group.name.lower()] = {
            "total": len(rows),
            "baseline_correct": sum(row.baseline.correct for row in rows),
            "candidate_correct": sum(row.candidate.correct for row in rows),
        }
    return summary
