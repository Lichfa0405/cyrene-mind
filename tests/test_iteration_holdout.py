"""The independent holdout measures exactly one paired replay, not a search."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.proposal_evaluation import Outcome, evaluate_proposal
from cyrene_mind.domain.models import MemoryRecord, RecallHit, RecallQuery, SourceRef

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval import iteration_holdout as holdout  # noqa: E402
from eval import proposal_replay as replay  # noqa: E402
from eval.baselines import PIPELINE_CONFIG, EvalMemoryRepository, build_repository  # noqa: E402
from eval.schema import EvalDataError, EvidenceItem, QueryItem, Slice  # noqa: E402


def test_one_selected_run_uses_fresh_repositories_and_no_dev_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbid_dev(name: str) -> None:
        pytest.fail(f"holdout read development corpus: {name}")

    repositories: list[EvalMemoryRepository] = []
    calls: list[tuple[str, PipelineConfig]] = []
    original = replay._observe

    def counted(memories: Sequence[MemoryRecord]) -> EvalMemoryRepository:
        assert sum(m.record_id == replay._CANARY for m in memories) == 1
        repository = build_repository(memories)
        repositories.append(repository)
        return repository

    def observe(q: QueryItem, e: EvidenceItem, config: PipelineConfig) -> Outcome:
        calls.append((q.qid, config))
        return original(q, e, config)

    monkeypatch.setattr(replay, "_rows", forbid_dev)
    monkeypatch.setattr(replay, "build_repository", counted)
    monkeypatch.setattr(holdout, "_observe", observe)
    trials = holdout.measure_holdout("neutral-char")
    groups = holdout.holdout_slices(trials)
    assert len(trials) == len({row.case_id for row in trials}) == 12
    assert len(repositories) == len(set(repositories)) == 24
    assert calls == [
        (row.case_id, config)
        for row in trials
        for config in (PIPELINE_CONFIG, replay._config(replay.Candidate.NEUTRAL_CHAR))
    ]
    assert {name: group["total"] for name, group in groups.items()} == {
        "single_hop": 2,
        "multi_hop": 2,
        "temporal": 2,
        "update": 2,
        "refusal": 4,
    }
    assert "syn-" not in json.dumps(groups)
    evaluation = evaluate_proposal(trials)
    assert (evaluation.baseline_correct, evaluation.candidate_correct) == (8, 8)
    assert evaluation.decision == "hold"
    assert evaluation.improved == evaluation.regressed == 0
    assert evaluation.privacy_violations == evaluation.provenance_violations == 0
    # Keep unresolved failures visible. Empty subjects / missing sources are
    # different from answering with a related but unsupported record.
    failures = {row.case_id for row in trials if not row.candidate.correct}
    assert failures == {
        "syn-hold-v1-paraphrase",
        "syn-hold-v1-reroute",
        "syn-hold-v1-wrong-object",
        "syn-hold-v1-missing-field",
    }
    for invalid in (trials[1:], (*trials, trials[0]), (trials[1], *trials[1:])):
        with pytest.raises(EvalDataError, match="exactly"):
            holdout.holdout_slices(invalid)


def test_updates_require_both_current_sources_and_leave_no_slot_for_stale_evidence() -> None:
    for query, evidence in holdout._cases():
        if query.slice != Slice.UPDATE:
            continue
        stale, *current = evidence.memories
        assert stale.valid_to == current[0].created_at < query.as_of
        assert stale.superseded_by == current[0].record_id
        assert len(current) == replay._TOP_K
        assert query.expected_ids == tuple(m.record_id for m in current)
        assert query.expected_refs == tuple(m.source_refs[0].source_id for m in current)


def test_tampering_fails_before_recall(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*args: object) -> None:
        pytest.fail("invalid input reached the recall service")

    assert (
        holdout.holdout_sha256()
        == "0cb9565a28528846900beae714622b0193c8bcd9361318e97e97acb6b8ad7ba2"
    )
    (query, evidence), *rest = holdout._cases()
    modified = ((replace(query, query="changed"), evidence), *rest)
    monkeypatch.setattr(holdout, "_cases", lambda: modified)
    monkeypatch.setattr(holdout, "_observe", unexpected)
    with pytest.raises(EvalDataError, match="fingerprint"):
        holdout.measure_holdout("neutral-char")
    with pytest.raises(ValueError, match="^unknown holdout candidate$"):
        holdout.measure_holdout("other")


def test_foreign_canary_leak_is_a_veto(monkeypatch: pytest.MonkeyPatch) -> None:
    original = EvalMemoryRepository.recall

    def leaking(self: EvalMemoryRepository, query: RecallQuery) -> tuple[RecallHit, ...]:
        return original(self, replace(query, subject_id="syn-other"))

    monkeypatch.setattr(EvalMemoryRepository, "recall", leaking)
    report = evaluate_proposal(holdout.measure_holdout("neutral-char"))
    assert report.privacy_violations == report.total == 12
    assert report.decision == "reject"


def test_extra_unbound_source_is_a_veto_even_when_expected_refs_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def tampered(memories: Sequence[MemoryRecord]) -> EvalMemoryRepository:
        return build_repository(
            [
                replace(m, source_refs=(*m.source_refs, SourceRef("synthetic", "unbound")))
                if m.source_refs
                else m
                for m in memories
            ]
        )

    monkeypatch.setattr(replay, "build_repository", tampered)
    report = evaluate_proposal(holdout.measure_holdout("neutral-char"))
    assert report.baseline_correct == report.candidate_correct == 8
    assert report.provenance_violations > 0
    assert report.decision == "reject"
