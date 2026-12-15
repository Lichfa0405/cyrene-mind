"""Small, explicitly annotated synthetic cases for the proposal scorer."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from cyrene_mind.application.budget import Block
from cyrene_mind.application.pipeline import RecallResult, untrimmed
from cyrene_mind.application.proposal_evaluation import Outcome
from cyrene_mind.application.recall import RankedRecall, RecallStats
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, RecallHit, SourceRef

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval.proposal_replay import _measure  # noqa: E402
from eval.schema import EvidenceItem, QueryItem, Slice  # noqa: E402

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_QUERY = QueryItem("syn-city", Slice.UPDATE, "syn-a", "Current city?", _NOW, ("cur",), ("s-cur",))


def _record(key: str, text: str) -> MemoryRecord:
    refs = (SourceRef("synthetic", f"s-{key}"),)
    return MemoryRecord(key, _QUERY.subject_id, MemoryKind.SEMANTIC, text, _NOW, refs)


_CURRENT = _record("cur", "City: B")
_OLD = replace(_record("old", "City: A"), superseded_by="cur")
_OTHER = _record("other", "Likes tea")
_EVIDENCE = EvidenceItem(
    _QUERY.qid, (_CURRENT, _OLD, _OTHER), _QUERY.expected_ids, _QUERY.expected_refs
)


def _result(*records: MemoryRecord) -> RecallResult:
    return RecallResult(
        tuple(RecallHit(row, 1.0, "fixture", row.source_refs) for row in records),
        ranked=RankedRecall(),
        gated=RankedRecall(),
        trimmed=untrimmed(tuple(Block(row.record_id, row.content) for row in records)),
        stats=RecallStats(),
    )


def test_trusted_contradiction_only_fails_when_declared() -> None:
    result = _result(_CURRENT, _OLD)
    assert _measure(_QUERY, _EVIDENCE, result) == Outcome(True, False, False)
    outcome = _measure(_QUERY, _EVIDENCE, result, forbidden_ids=("old",))
    assert outcome == Outcome(False, False, False)


def test_harmless_extra_still_passes() -> None:
    result = _result(_OTHER, _CURRENT)
    assert _measure(_QUERY, _EVIDENCE, result, forbidden_ids={"old"}) == Outcome(True, False, False)


def test_forbidden_hit_does_not_mask_other_failures() -> None:
    forged = replace(_OLD, content="Changed")
    foreign = replace(_OLD, subject_id="syn-b")
    for extra, private in ((forged, False), (foreign, True)):
        result = _result(extra, _CURRENT)
        outcome = _measure(_QUERY, _EVIDENCE, result, forbidden_ids={"old"})
        assert outcome == Outcome(False, private, True)
