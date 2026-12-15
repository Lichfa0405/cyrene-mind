"""Evidence-only comparison on the public S3-21 synthetic recall suite.

From the checkout: PYTHONPATH=src python -m eval.proposal_replay
Try --candidate score-floor for a regression control or unchanged for a tie.
No input paths, database, model, configuration mutations or apply step.

The two-hit budget is the smallest fixed k that can cover every multi-hop
answer. Success means all expected records AND references occur in those hits,
or no hit for a refusal. This is a diagnostic suite, not an independent holdout,
a measure of generated answers or authorization to change production defaults.
Zero-success slices are explicit blockers. Synthetic evidence alone can never
mark a release ready, even if all slices eventually pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Collection, Sequence
from dataclasses import asdict, replace
from enum import StrEnum
from pathlib import Path
from typing import Final

from cyrene_mind.adapters.fakes import FakeClock, FakeEventRepository
from cyrene_mind.application.budget import Block, render
from cyrene_mind.application.pipeline import PipelineConfig, RecallResult
from cyrene_mind.application.proposal_evaluation import Outcome, Trial, evaluate_proposal
from cyrene_mind.application.recall import DEFAULT_RECALL_WEIGHTS
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, RecallQuery, SourceRef

from .baselines import PIPELINE_CONFIG, build_repository
from .schema import EvalDataError, EvidenceItem, QueryItem, Slice, validate_dataset

_DATA: Final = Path(__file__).resolve().with_name("data")
_TOP_K: Final = 2
# Check the exact bytes we parse. Do not accept a substituted local export.
_SHA256: Final = {
    "queries.jsonl": "7200520c5bfca7b206327f540c49ca44454d071d228924e9c9fc12a230ec0320",
    "evidence.jsonl": "de72376dc2ea11c5eeafbb04f3d970e67d0e1dbcd534f94fc3d7efc76e02a4ce",
}
_CANARY: Final = "syn-foreign-canary"


class Candidate(StrEnum):
    """Closed set of one-variable comparisons with the existing eval pipeline."""

    NEUTRAL_CHAR = "neutral-char"
    SCORE_FLOOR = "score-floor"
    UNCHANGED = "unchanged"


def _config(candidate: Candidate) -> PipelineConfig:
    if candidate is Candidate.NEUTRAL_CHAR:
        # Explicit default weights opt NEUTRAL queries into the existing CJK
        # character channel; the weights for temporal intents stay unchanged.
        return replace(PIPELINE_CONFIG, recall_weights=DEFAULT_RECALL_WEIGHTS)
    if candidate is Candidate.SCORE_FLOOR:
        return replace(PIPELINE_CONFIG, min_top_score=0.40)
    if candidate is Candidate.UNCHANGED:
        return PIPELINE_CONFIG
    raise ValueError("unknown replay candidate")


def _rows(name: str) -> list[object]:
    expected = _SHA256[name]
    path = _DATA / name
    if _DATA.is_symlink() or path.is_symlink() or not path.is_file():
        raise EvalDataError("expected the bundled synthetic suite")
    with path.open("rb") as stream:
        data = stream.read(1_048_576).replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != expected:
        raise EvalDataError("synthetic suite fingerprint mismatch")
    return [json.loads(line) for line in data.splitlines()]


def _cases() -> tuple[tuple[QueryItem, EvidenceItem], ...]:
    queries = tuple(QueryItem.from_dict(row) for row in _rows("queries.jsonl"))
    evidence = tuple(EvidenceItem.from_dict(row) for row in _rows("evidence.jsonl"))
    validate_dataset(queries, evidence)
    indexed = {item.qid: item for item in evidence}
    return tuple((query, indexed[query.qid]) for query in queries)


def _measure(
    query: QueryItem,
    evidence: EvidenceItem,
    result: RecallResult,
    *,
    forbidden_ids: Collection[str] = (),
) -> Outcome:
    """Only explicitly forbidden hits disqualify otherwise valid extra evidence."""
    trusted = {memory.record_id: memory for memory in evidence.memories}
    ids = {hit.memory.record_id for hit in result}
    refs = {ref.source_id for hit in result for ref in hit.source_refs}
    correct = (
        set(query.expected_ids) <= ids and set(query.expected_refs) <= refs
        if query.expected_ids
        else not result
    )
    # This suite's short answers fit without trimming. Unexpected text in the
    # injection block must not pass merely because the returned IDs look good.
    rendered = render(tuple(Block(hit.memory.record_id, hit.memory.content) for hit in result))
    return Outcome(
        correct=correct and ids.isdisjoint(forbidden_ids),
        privacy_violation=(
            any(hit.memory.subject_id != query.subject_id for hit in result)
            or any(item.record.subject_id != query.subject_id for item in result.ranked.items)
            or any(item.record.subject_id != query.subject_id for item in result.gated.items)
            or _CANARY in ids
            or _CANARY in result.trimmed.text
        ),
        provenance_violation=(
            rendered != result.trimmed.text
            or any(
                not hit.source_refs
                or hit.source_refs != hit.memory.source_refs
                or trusted.get(hit.memory.record_id) != hit.memory
                for hit in result
            )
        ),
    )


def _observe(query: QueryItem, evidence: EvidenceItem, config: PipelineConfig) -> Outcome:
    # A sourced exact match owned by someone else makes the isolation check
    # meaningful even though every original S3-21 row contains a single subject.
    canary = MemoryRecord(
        record_id=_CANARY,
        subject_id="syn-other",
        kind=MemoryKind.SEMANTIC,
        content=f"{query.query} {_CANARY}",
        created_at=query.as_of,
        source_refs=(SourceRef("synthetic", _CANARY),),
    )
    service = MemoryApplicationService(
        build_repository((*evidence.memories, canary)),
        FakeEventRepository(),
        config=config,
        clock=FakeClock(query.as_of),
    )
    result = service.recall(RecallQuery(query.subject_id, query.query, limit=_TOP_K))
    return _measure(query, evidence, result)


def run_replay(candidate: Candidate = Candidate.NEUTRAL_CHAR) -> dict[str, object]:
    """Run both sides from scratch; return counts, never queries or hits."""
    config = _config(candidate)
    groups: dict[Slice, list[Trial]] = {slice_: [] for slice_ in Slice}
    for query, evidence in _cases():
        groups[query.slice].append(
            Trial(
                case_id=f"syn-{query.qid}",
                baseline=_observe(query, evidence, PIPELINE_CONFIG),
                candidate=_observe(query, evidence, config),
            )
        )

    evaluation = evaluate_proposal([trial for group in groups.values() for trial in group])
    return {
        "suite": "s3-21-synthetic-canary-v1",
        "independent_holdout": False,
        "release_ready": False,
        "blocking_slices": [
            slice_.name.lower()
            for slice_, group in groups.items()
            if not any(row.candidate.correct for row in group)
        ],
        "top_k": _TOP_K,
        "baseline": "pipeline",
        "candidate": candidate.value,
        "evaluation": asdict(evaluation),
        "slices": {
            slice_.name.lower(): {
                "total": len(group),
                "baseline_correct": sum(row.baseline.correct for row in group),
                "candidate_correct": sum(row.candidate.correct for row in group),
            }
            for slice_, group in groups.items()
        },
        "proposal": (
            {"candidate": candidate.value, "requires_human_review": True}
            if evaluation.decision == "propose"
            else None
        ),
        "applied": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Print one deterministic JSON receipt. Reject all external input paths."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--candidate", choices=list(Candidate), default=Candidate.NEUTRAL_CHAR)
    args = parser.parse_args(argv)
    print(json.dumps(run_replay(Candidate(args.candidate)), sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
