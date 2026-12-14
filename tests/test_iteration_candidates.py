"""The generator must explain actual failures, never optimize on a holdout."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.proposal_evaluation import Outcome, Trial, evaluate_proposal

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval import iteration_candidates as generator  # noqa: E402
from eval import proposal_replay as replay  # noqa: E402
from eval.baselines import PIPELINE_CONFIG  # noqa: E402
from eval.schema import EvalDataError, EvidenceItem, QueryItem  # noqa: E402


@pytest.fixture(scope="module")
def dev() -> dict[str, tuple[Trial, ...]]:
    return generator.build_candidates()


def test_generated_pairs_match_independent_public_replays(
    dev: dict[str, tuple[Trial, ...]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    assert dev == generator.build_candidates()
    assert all(type(name) is str for name in dev)
    assert set(dev) == {"neutral-char", "score-floor", "unchanged"}
    for name, rows in dev.items():
        reference = replay.run_replay(replay.Candidate(name))
        assert asdict(evaluate_proposal(rows)) == reference["evaluation"]
    assert not list(tmp_path.iterdir())


def test_reasons_and_blockers_are_aggregate_and_order_invariant(
    dev: dict[str, tuple[Trial, ...]],
) -> None:
    shuffled = {name: rows[::-1] if i % 2 else rows for i, (name, rows) in enumerate(dev.items())}
    reasons = generator.candidate_reasons(shuffled)
    blockers = generator.candidate_blockers(shuffled)
    assert reasons == {
        "unchanged": "repeat_baseline_control",
        "neutral-char": "missed_expected:4",
        "score-floor": "false_recall:20",
    }
    assert blockers == {
        "unchanged": ["refusal"],
        "neutral-char": ["refusal"],
        "score-floor": ["temporal"],
    }
    assert "syn-" not in json.dumps([reasons, blockers])
    assert generator.candidate_reasons(
        {"score-floor": dev["score-floor"]}, require_complete=False
    ) == {"score-floor": "false_recall:20"}


@pytest.mark.parametrize(
    ("missed", "false_recall", "expected"),
    [
        (False, False, {"unchanged"}),
        (True, False, {"unchanged", "neutral-char"}),
        (False, True, {"unchanged", "score-floor"}),
        (True, True, {"unchanged", "neutral-char", "score-floor"}),
    ],
)
def test_only_triggered_candidates_run_and_each_gets_the_whole_suite(
    monkeypatch: pytest.MonkeyPatch, missed: bool, false_recall: bool, expected: set[str]
) -> None:
    size = len(replay._cases())
    calls: list[PipelineConfig] = []

    def observe(q: QueryItem, e: EvidenceItem, config: PipelineConfig) -> Outcome:
        assert q.qid == e.qid
        calls.append(config)
        failed = missed if q.expected_ids else false_recall
        return Outcome(not failed, False, False)

    monkeypatch.setattr(replay, "_observe", observe)
    batches = generator.build_candidates()
    assert set(batches) == expected
    assert set(generator.candidate_reasons(batches)) == expected
    assert all(len(rows) == size for rows in batches.values())
    # Exactly one shared baseline; even the no-change control is measured afresh.
    assert calls[:size] == [PIPELINE_CONFIG] * size
    assert len(calls) == size * (1 + len(expected))
    assert calls.count(PIPELINE_CONFIG) == 2 * size


@pytest.mark.parametrize(("privacy", "source"), [(True, False), (False, True)])
def test_unsafe_baseline_retains_the_veto_but_cannot_drive_tuning(
    monkeypatch: pytest.MonkeyPatch, privacy: bool, source: bool
) -> None:
    def unsafe(q: QueryItem, e: EvidenceItem, config: PipelineConfig) -> Outcome:
        return Outcome(False, privacy, source)

    monkeypatch.setattr(replay, "_observe", unsafe)
    batches = generator.build_candidates()
    assert generator.candidate_reasons(batches) == {"unchanged": "unsafe_baseline_control"}
    assert evaluate_proposal(batches["unchanged"]).decision == "reject"


@pytest.mark.parametrize("missing", ["unchanged", "neutral-char", "score-floor"])
def test_missing_control_or_triggered_candidate_invalidates_plan(
    dev: dict[str, tuple[Trial, ...]], missing: str
) -> None:
    incomplete = {name: rows for name, rows in dev.items() if name != missing}
    with pytest.raises(ValueError, match="incomplete dev candidate plan"):
        generator.candidate_reasons(incomplete)


def test_bad_joins_and_inconsistent_evidence_fail_closed(
    dev: dict[str, tuple[Trial, ...]],
) -> None:
    rows = dev["unchanged"]
    other = replace(
        rows[0], baseline=replace(rows[0].baseline, correct=not rows[0].baseline.correct)
    )
    with pytest.raises(ValueError, match="missing dev"):
        generator.candidate_reasons({})
    with pytest.raises(ValueError, match="unknown dev candidate"):
        generator.candidate_blockers({"outside": rows})
    with pytest.raises(ValueError, match="complete synthetic dev"):
        generator.candidate_blockers({"unchanged": rows[1:] + (rows[-1],)})
    with pytest.raises(ValueError, match="inconsistent dev"):
        generator.candidate_reasons({**dev, "unchanged": (other, *rows[1:])})
    clean = tuple(replace(r, baseline=Outcome(True, False, False)) for r in rows)
    with pytest.raises(ValueError, match="not triggered"):
        generator.candidate_reasons({"neutral-char": clean})


def test_no_fallback_when_the_bundled_suite_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(replay, "_DATA", tmp_path)
    (tmp_path / "queries.jsonl").write_text("{}", encoding="utf-8")
    with pytest.raises(EvalDataError, match="fingerprint mismatch"):
        generator.build_candidates()
