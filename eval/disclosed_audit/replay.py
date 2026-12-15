"""Re-run the public regression ONLY in a trusted #4 checkout. No blind inputs."""

from __future__ import annotations

import importlib
import json
import sys
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

from cyrene_mind.adapters.fakes import FakeClock, FakeEventRepository
from cyrene_mind.application.budget import Block, render
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, RecallHit, RecallQuery, SourceRef

from .. import iteration_holdout, proposal_replay
from ..baselines import PIPELINE_CONFIG, build_repository
from ..schema import EvidenceItem, QueryItem
from .report import Row, digest, report

type Hits = tuple[RecallHit, ...]
type Selector = Callable[[str, Hits], Hits]

_PINS = {
    "evidence_candidate.py": "792bc14eb6ecc86c2f35361a671a6cc1b149d1f257e89d96a13e8feb1407f6f4",
    "evidence_dev.py": "463e96be0f2dc09c14f5e323b3103356ad5a7992234aa4e769bc199f33a0fe1d",
}


def _case(
    q: QueryItem,
    corpus: EvidenceItem,
    select: Selector,
    *,
    group: str | None = None,
    forbidden: tuple[str, ...] = (),
) -> Row:
    """Observe one real, unchanged Top 2. Ignore #4's scorer and trial implementation."""
    marker = "public-audit-cross-subject"
    canary = MemoryRecord(
        marker,
        "public-audit-foreign",
        MemoryKind.SEMANTIC,
        f"{q.query} {marker}",
        q.as_of,
        (SourceRef("synthetic", marker),),
    )
    trusted = {m.record_id: deepcopy(m) for m in corpus.memories}
    positions = {m.record_id: i for i, m in enumerate(corpus.memories)}
    expected_refs = {ref.source_id for k in q.expected_ids for ref in trusted[k].source_refs}
    if expected_refs != set(q.expected_refs) or any(
        not trusted[k].source_refs for k in q.expected_ids
    ):
        raise ValueError("unbound public answer key")
    service = MemoryApplicationService(
        build_repository((*corpus.memories, canary)),
        FakeEventRepository(),
        config=PIPELINE_CONFIG,
        clock=FakeClock(q.as_of),
    )
    raw = service.recall(RecallQuery(q.subject_id, q.query, limit=2))
    hits = tuple(raw)
    ranked = tuple(i.record for i in raw.ranked.items)
    gated = tuple(i.record for i in raw.gated.items)
    if (
        len(ranked) != len(trusted)
        or {m.record_id for m in ranked} != trusted.keys()
        or any(
            m.subject_id != q.subject_id or trusted.get(m.record_id) != m for m in (*ranked, *gated)
        )
        or gated != tuple(m for m in ranked if m.source_refs)
        or tuple(h.memory for h in hits) != gated[:2]
        or any(not h.source_refs or h.memory.source_refs != h.source_refs for h in hits)
        or raw.trimmed.text
        != render(tuple(Block(h.memory.record_id, h.memory.content) for h in hits))
        or marker in raw.trimmed.text
    ):
        raise ValueError("isolation, provenance, rendering or budget failure")
    snapshot = deepcopy(hits)
    kept = select(q.query, hits)
    original = iter(hits)
    if (
        type(kept) is not tuple
        or hits != snapshot
        or not all(any(h is old for old in original) for h in kept)
    ):
        raise ValueError("rewritten or reordered hit")

    def correct(seq: Hits) -> bool:
        ids = {h.memory.record_id for h in seq}
        refs = {r.source_id for h in seq for r in h.source_refs}
        if not q.expected_ids:
            return not seq
        return (
            set(q.expected_ids) <= ids
            and set(q.expected_refs) <= refs
            and ids.isdisjoint(forbidden)
        )

    before = [positions[h.memory.record_id] for h in hits]
    after = [positions[h.memory.record_id] for h in kept]
    need = sorted(positions[k] for k in q.expected_ids)
    return {
        "label": "syn-" + q.qid.removeprefix("syn-"),
        "group": group if group else q.slice.name.lower(),
        "required": need,
        "forbidden": sorted(positions[k] for k in forbidden),
        "original": before,
        "selected": after,
        "lost_required": sorted(set(need).intersection(before).difference(after)),
        "before": correct(hits),
        "after": correct(kept),
    }


def replay() -> Row:
    """Only import the two pinned public development files, not new fixture files."""
    folder = Path(__file__).resolve().parents[1]
    for name, expected in _PINS.items():
        path = folder / name
        if not path.is_file() or path.is_symlink() or digest(path.read_bytes()) != expected:
            raise ValueError("requires the pinned public #4 files; see README")
    select = importlib.import_module("eval.evidence_candidate").select_hits
    focused = importlib.import_module("eval.evidence_dev")._focused()
    return report(
        {
            "dev": [_case(q, e, select) for q, e in proposal_replay._cases()],
            "focused": [
                _case(c.query, c.evidence, select, group=c.group, forbidden=c.forbidden)
                for c in focused
            ],
            "disclosed_regression": [
                _case(q, e, select) for q, e in iteration_holdout._frozen_cases()
            ],
        }
    )


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("public regression only: no arguments")
    print(json.dumps(replay(), sort_keys=True, separators=(",", ":"), allow_nan=False))
