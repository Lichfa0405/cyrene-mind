"""End-to-end checks for a single offline iteration, not live rollout tests."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from cyrene_mind.application import iteration_policy as policy
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.proposal_evaluation import Evaluation, Outcome, Trial

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval import iteration_candidates as candidates  # noqa: E402
from eval import iteration_cycle as cycle  # noqa: E402
from eval import proposal_replay as replay  # noqa: E402


def test_module_cli_reproduces_real_evidence_across_hash_seeds(tmp_path: Path) -> None:
    def invoke(seed: str) -> str:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "eval.iteration_cycle"],
            env={
                "PYTHONHASHSEED": seed,
                "PYTHONPATH": os.pathsep.join((str(_ROOT / "src"), str(_ROOT))),
            },
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        assert result.stderr == ""
        return result.stdout

    raw = invoke("7")
    assert invoke("17") == raw
    assert not list(tmp_path.iterdir())
    assert all(key not in raw for key in ("syn-", "subject_id", "source_id", str(_ROOT)))
    report = json.loads(raw)
    assert report["top_k"] == 2 and report["generator_version"] == candidates.GENERATOR_VERSION
    assert report["dev_version"] == "s3-21-synthetic-canary-v1"
    assert report["holdout_version"] == "synthetic-holdout-v1"
    assert report["selected"] == "neutral-char"
    dev = report["dev"]
    assert dev["score-floor"]["decision"] == "reject"
    assert dev["unchanged"]["decision"] == "hold"
    winner = dev["neutral-char"]
    assert winner["decision"] == "propose"
    assert (winner["total"], winner["baseline_correct"], winner["candidate_correct"]) == (
        100,
        76,
        79,
    )
    assert report["blocking_slices"]["neutral-char"] == ["refusal"]
    assert report["candidate_reasons"]["neutral-char"] == "missed_expected:4"
    test = report["holdout"]
    assert (test["total"], test["baseline_correct"], test["candidate_correct"]) == (12, 8, 8)
    assert sum(s["total"] for s in report["holdout_slices"].values()) == test["total"]
    assert report["decision"] == test["decision"] == "hold" and report["proposal"] is None
    assert report["applied"] is report["release_ready"] is False
    assert report["requires_human_review"] is True

    manifest = report["manifest"]
    assert manifest["selected"] == report["selected"] and manifest["decision"] == report["decision"]
    assert manifest["config_sha256"] == cycle._config_sha256(dev)
    assert manifest["dev_sha256"] == cycle._sha256(replay._SHA256)
    assert manifest["holdout_sha256"] != manifest["dev_sha256"]
    digest = manifest.pop("manifest_sha256")
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("ascii")
    assert hashlib.sha256(canonical).hexdigest() == digest


def test_no_dev_winner_does_not_import_holdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delitem(sys.modules, "eval.iteration_holdout", raising=False)
    monkeypatch.delattr(sys.modules["eval"], "iteration_holdout", raising=False)
    dev = candidates.build_candidates()
    # Keep the real baseline, but neutralise its only improving candidate.
    dev["neutral-char"] = dev["unchanged"]
    monkeypatch.setattr(cycle, "build_candidates", lambda: dev)
    assert cycle.main([]) == 0
    rejected = json.loads(capsys.readouterr().out)
    assert rejected["decision"] == "reject" and rejected["selected"] is None
    # A perfect development baseline triggers only the no-change control.
    good = Outcome(True, False, False)
    control = tuple(Trial(t.case_id, good, good) for t in dev["unchanged"])
    monkeypatch.setattr(cycle, "build_candidates", lambda: {"unchanged": control})
    assert cycle.main([]) == 0
    tied = json.loads(capsys.readouterr().out)
    assert tied["decision"] == "hold" and tied["selected"] is None
    for report in (rejected, tied):
        assert report["proposal"] is report["holdout"] is report["holdout_version"] is None
        assert report["holdout_slices"] is report["manifest"]["holdout_sha256"] is None
    assert "eval.iteration_holdout" not in sys.modules


@pytest.mark.parametrize("decision", ["propose", "reject", "error"])
def test_one_winner_then_one_holdout_no_retry_or_promotion(
    decision: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from eval import iteration_holdout as holdout

    events: list[str] = []
    select, digest, measure = (
        policy.select_candidate,
        holdout.holdout_sha256,
        holdout.measure_holdout,
    )

    def observe_selection(dev: Mapping[str, Evaluation]) -> str | None:
        winner = select(dev)
        events.append(f"selected:{winner}")
        return winner

    def observe_digest() -> str:
        events.append("digest")
        return digest()

    def controlled_measure(name: str) -> tuple[Trial, ...]:
        events.append(f"measure:{name}")
        if decision == "error":
            raise OSError("do-not-echo-this-path")
        # Test controls, not benchmark scores: keep the bundled IDs and baseline.
        after = Outcome(decision == "propose", False, False)
        return tuple(replace(row, candidate=after) for row in measure(name))

    monkeypatch.setattr(policy, "select_candidate", observe_selection)
    monkeypatch.setattr(holdout, "holdout_sha256", observe_digest)
    monkeypatch.setattr(holdout, "measure_holdout", controlled_measure)
    assert cycle.main([]) == 0
    output = capsys.readouterr()
    assert not output.err and "do-not-echo" not in output.out
    assert events == ["selected:neutral-char", "digest", "measure:neutral-char"]
    report = json.loads(output.out)
    assert report["applied"] is report["release_ready"] is False
    assert report["decision"] == ("reject" if decision == "error" else decision)
    if decision == "error":
        assert report["reasons"] == ["holdout_failed"]
        assert report["manifest"]["holdout_sha256"] is report["holdout_version"] is None
    if decision == "propose":
        assert report["proposal"] == {"candidate": "neutral-char", "requires_human_review": True}
    else:
        assert report["proposal"] is None


def test_config_hash_covers_effective_values_not_just_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = [item.value for item in replay.Candidate]
    before = cycle._config_sha256(names)
    assert cycle._config_sha256(reversed(names)) == before
    original = replay._config

    def changed(name: replay.Candidate) -> PipelineConfig:
        cfg = original(name)
        return replace(cfg, min_top_score=0.41) if name is replay.Candidate.SCORE_FLOOR else cfg

    monkeypatch.setattr(replay, "_config", changed)
    assert cycle._config_sha256(names) != before


def test_partial_dev_or_replaced_data_never_prints_a_receipt(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    dev = candidates.build_candidates()
    del dev["score-floor"]
    with monkeypatch.context() as patch:
        patch.setattr(cycle, "build_candidates", lambda: dev)
        assert cycle.main([]) == 1
    monkeypatch.setattr(replay, "_DATA", tmp_path)
    (tmp_path / "queries.jsonl").write_text("do-not-echo", encoding="utf-8")
    assert cycle.main([]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "Could not validate offline iteration evidence.\n" * 2


@pytest.mark.parametrize("arg", ["--apply", "--candidate", "--db", "--retry", "--output"])
def test_cli_rejects_external_inputs_and_actions(
    arg: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        cycle.main([arg, "do-not-echo"])
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert not output.out and "do-not-echo" not in output.err
