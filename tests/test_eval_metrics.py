"""Hand-computed checks for every metric in :mod:`eval.metrics`.

Each expected value below is written out arithmetically (for example ``1 / 3``)
so a change in the metric definition cannot silently change the test's meaning.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from cyrene_mind.application.budget import Trimmed  # noqa: E402
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, RecallHit, SourceRef  # noqa: E402
from eval.metrics import (  # noqa: E402
    budget_hit,
    evidence_coverage,
    false_memory_rate,
    injected_chars,
    latency_ms,
    mrr,
    percentile,
    recall_at_k,
)


def _hit(record_id: str, source_ids: tuple[str, ...]) -> RecallHit:
    record = MemoryRecord(
        record_id=record_id,
        subject_id="subj-a",
        kind=MemoryKind.SEMANTIC,
        content=f"content {record_id}",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        source_refs=tuple(SourceRef("test", source_id) for source_id in source_ids),
    )
    return RecallHit(
        memory=record,
        score=1.0,
        explanation="test",
        source_refs=record.source_refs,
    )


def test_recall_at_k_hand_computed() -> None:
    # expected 3, only "a" is in the first 3 returned -> 1/3
    assert recall_at_k(["a", "b", "c"], ["x", "a", "y", "b"], 3) == 1 / 3
    # k=1 sees only "x" -> 0
    assert recall_at_k(["a", "b", "c"], ["x", "a", "y", "b"], 1) == 0.0
    # duplicate expected ids do not inflate the denominator
    assert recall_at_k(["a", "a"], ["a"], 5) == 1.0
    # refusal answer key has nothing to hit
    assert recall_at_k([], ["a"], 5) == 0.0


def test_mrr_hand_computed() -> None:
    # first hit "b" is at rank 2 -> 1/2
    assert mrr(["a", "b"], ["x", "b", "a"]) == 1 / 2
    # first hit "a" is at rank 3 -> 1/3
    assert mrr(["a"], ["x", "y", "a"]) == 1 / 3
    assert mrr(["a"], ["x", "y"]) == 0.0
    assert mrr([], ["a"]) == 0.0


def test_evidence_coverage_hand_computed() -> None:
    # one of two expected sources is present -> 1/2
    assert evidence_coverage(["r1", "r2"], ["r2", "r3"]) == 1 / 2
    assert evidence_coverage(["r1", "r2"], ["r1", "r2"]) == 1.0
    assert evidence_coverage([], ["r1"]) == 0.0


def test_false_memory_rate_hand_computed() -> None:
    hits = [
        _hit("m1", ()),  # no source refs -> false
        _hit("m2", ("trusted",)),  # trusted -> not false
        _hit("m3", ("forged",)),  # source not in evidence -> false
    ]
    # 2 false out of 3 -> 2/3
    assert false_memory_rate(hits, {"trusted"}) == 2 / 3
    assert false_memory_rate([], {"trusted"}) == 0.0
    # one trusted ref is enough for a multi-ref hit
    assert false_memory_rate([_hit("m4", ("forged", "trusted"))], {"trusted"}) == 0.0


def test_injected_chars_hand_computed() -> None:
    assert injected_chars("") == 0
    assert injected_chars("abc") == 3
    assert injected_chars("注入块") == 3


def test_budget_hit_hand_computed() -> None:
    # 20 chars before trimming, budget 10 -> hit
    assert budget_hit(Trimmed(text="0123456789", used_chars=10, total_chars_before=20), 10)
    # full text fits under 10 -> no hit
    assert not budget_hit(Trimmed(text="abc", used_chars=3, total_chars_before=3), 10)
    # negative budget is clamped to zero; any content exceeds it
    assert budget_hit(Trimmed(text="", used_chars=0, total_chars_before=1), -5)


def test_latency_and_percentile_hand_computed() -> None:
    # 1.25s - 1.00s = 0.25s = 250ms
    assert latency_ms(1.0, 1.25) == 250.0
    # nearest-rank: p50 -> index ceil(2)-1 = 1 -> 20; p95 -> index ceil(3.8)-1 = 3 -> 40
    assert percentile([10.0, 20.0, 30.0, 40.0], 50) == 20.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 95) == 40.0
    assert percentile([], 50) == 0.0
