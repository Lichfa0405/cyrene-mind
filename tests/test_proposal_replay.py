"""End-to-end checks for the synthetic, proposal-only replay CLI."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from cyrene_mind.application.pipeline import RecallResult
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import MemoryRecord, RecallHit, RecallQuery, SourceRef

# The public eval package lives outside src; support the standalone pytest CLI.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval import proposal_replay as replay  # noqa: E402
from eval.baselines import EvalMemoryRepository, build_repository  # noqa: E402
from eval.schema import EvalDataError  # noqa: E402


def test_default_cli_is_deterministic_and_reports_limits(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    assert replay.main([]) == 0
    raw = capsys.readouterr().out
    assert replay.main(["--candidate", "neutral-char"]) == 0
    assert capsys.readouterr().out == raw
    assert list(tmp_path.iterdir()) == []
    receipt = json.loads(raw)
    result = receipt["evaluation"]
    assert result["decision"] == "propose"
    assert result["total"] == 100
    assert (result["baseline_correct"], result["candidate_correct"]) == (76, 79)
    assert (result["improved"], result["regressed"]) == (3, 0)
    assert result["privacy_violations"] == result["provenance_violations"] == 0
    assert receipt["proposal"] == {"candidate": "neutral-char", "requires_human_review": True}
    assert receipt["independent_holdout"] is receipt["applied"] is False
    assert receipt["release_ready"] is False
    assert receipt["blocking_slices"] == ["refusal"]
    assert receipt["top_k"] == 2
    assert receipt["slices"]["refusal"] == {
        "total": 20,
        "baseline_correct": 0,
        "candidate_correct": 0,
    }
    assert receipt["slices"]["multi_hop"]["candidate_correct"] == 19
    assert "syn-" not in raw and "source_id" not in raw and "subject_id" not in raw


@pytest.mark.parametrize(
    ("label", "decision", "correct", "gains", "losses"),
    [("unchanged", "hold", 76, 0, 0), ("score-floor", "reject", 69, 17, 24)],
)
def test_controls_never_propose(
    label: str,
    decision: str,
    correct: int,
    gains: int,
    losses: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert replay.main(["--candidate", label]) == 0
    receipt = json.loads(capsys.readouterr().out)
    result = receipt["evaluation"]
    assert result["decision"] == decision
    assert (result["candidate_correct"], result["improved"], result["regressed"]) == (
        correct,
        gains,
        losses,
    )
    assert receipt["proposal"] is None and not receipt["applied"]
    assert receipt["release_ready"] is False
    assert receipt["blocking_slices"] == (["temporal"] if label == "score-floor" else ["refusal"])


def test_foreign_subject_leak_vetoes_proposal(monkeypatch: pytest.MonkeyPatch) -> None:
    original = EvalMemoryRepository.recall

    def leaking(self: EvalMemoryRepository, query: RecallQuery) -> tuple[RecallHit, ...]:
        foreign = original(self, replace(query, subject_id="syn-other"))
        return original(self, query) + foreign

    monkeypatch.setattr(EvalMemoryRepository, "recall", leaking)
    receipt = replay.run_replay()
    evaluation = receipt["evaluation"]
    assert isinstance(evaluation, dict)
    assert evaluation["privacy_violations"] == 100
    assert evaluation["decision"] == "reject" and receipt["proposal"] is None


def test_foreign_subject_in_gated_trace_vetoes_without_final_hit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = MemoryApplicationService.recall

    def change_trace(self: MemoryApplicationService, query: RecallQuery) -> RecallResult:
        result = original(self, query)
        if result.gated.items:
            first = result.gated.items[0]
            fixture = replace(first, record=replace(first.record, subject_id="syn-other"))
            result.gated = replace(result.gated, items=(*result.gated.items, fixture))
        return result

    monkeypatch.setattr(MemoryApplicationService, "recall", change_trace)
    receipt = replay.run_replay()
    evaluation = receipt["evaluation"]
    assert isinstance(evaluation, dict)
    assert evaluation["privacy_violations"] > 0
    assert evaluation["decision"] == "reject"
    assert receipt["proposal"] is None


def test_swapped_sources_veto_an_otherwise_successful_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = build_repository

    def forged(memories: Sequence[MemoryRecord]) -> EvalMemoryRepository:
        # Add a plausible-looking, unbound reference but keep every expected
        # reference. A mere non-empty or subset check would still pass.
        extra = SourceRef("synthetic", "syn-swapped")
        return original(
            [
                replace(row, source_refs=(*row.source_refs, extra)) if row.source_refs else row
                for row in memories
            ]
        )

    monkeypatch.setattr(replay, "build_repository", forged)
    receipt = replay.run_replay()
    evaluation = receipt["evaluation"]
    assert isinstance(evaluation, dict)
    assert evaluation["improved"] == 3 and evaluation["regressed"] == 0
    assert evaluation["provenance_violations"] == 100
    assert evaluation["decision"] == "reject" and receipt["proposal"] is None
    assert "syn-swapped" not in json.dumps(receipt)


def test_replaced_suite_fails_before_parsing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(replay, "_DATA", tmp_path)
    (tmp_path / "queries.jsonl").write_text("not JSON", encoding="utf-8")
    with pytest.raises(EvalDataError, match="fingerprint mismatch"):
        replay.run_replay()


@pytest.mark.parametrize("args", [["--apply"], ["--db", "file"], ["--candidate", "custom"]])
def test_cli_refuses_external_sources_and_actions(args: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        replay.main(args)
    assert exc.value.code == 2
