"""Synthetic, deterministic checks for one dev -> holdout -> human review round."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import asdict, replace
from typing import Any

import pytest

from cyrene_mind.application.iteration_policy import CANDIDATES, POLICY, select_iteration
from cyrene_mind.application.proposal_evaluation import Outcome, Trial, evaluate_proposal

_OK = Outcome(True, False, False)
_MISS = Outcome(False, False, False)
_GAIN = Trial("syn-dev-a", _MISS, _OK)
_GAIN_2 = Trial("syn-dev-b", _MISS, _OK)
_STABLE = Trial("syn-dev-c", _OK, _OK)
_WEAK = (_GAIN, replace(_GAIN_2, candidate=_MISS), _STABLE)
_STRONG = (_GAIN, _GAIN_2, _STABLE)
_CONTROL = tuple(replace(t, candidate=t.baseline) for t in _STRONG)
_WIN = (Trial("syn-test-a", _MISS, _OK), Trial("syn-test-b", _OK, _OK))
_DEV = {"score-floor": _STRONG, "neutral-char": _WEAK, "unchanged": _CONTROL}


def _never(_: str) -> tuple[Trial, ...]:
    pytest.fail("holdout must stay untouched")


def test_rank_dev_only_and_emit_redacted_review_evidence() -> None:
    calls = []

    def measure(name: str) -> tuple[Trial, ...]:
        calls.append(name)
        return _WIN

    report = select_iteration(_DEV, measure)
    assert calls == ["score-floor"]
    assert report.selected == "score-floor"
    assert report.policy == POLICY == "synthetic-iteration-v1"
    assert tuple(report.dev) == CANDIDATES == ("neutral-char", "score-floor", "unchanged")
    assert report.dev == {name: evaluate_proposal(rows) for name, rows in _DEV.items()}
    assert report.holdout == evaluate_proposal(_WIN)
    assert (report.decision, report.reasons) == ("propose", ("strict_improvement",))
    assert not report.release_ready and not report.applied and report.requires_human_review
    assert "syn-" not in json.dumps(asdict(report))


def test_equal_gain_has_stable_winner_across_reordered_candidates_and_trials() -> None:
    dev = {"score-floor": _STRONG, "neutral-char": tuple(reversed(_STRONG))}
    first = select_iteration(dev, lambda _: _WIN)
    second = select_iteration(dict(reversed(dev.items())), lambda _: tuple(reversed(_WIN)))
    assert first == second
    assert first.selected == "neutral-char"


@pytest.mark.parametrize("rows", [(), (_GAIN,), _CONTROL])
def test_insufficient_evidence_or_tie_never_opens_holdout(rows: tuple[Trial, ...]) -> None:
    report = select_iteration({"neutral-char": rows}, _never)
    assert report.selected is None and report.holdout is None
    assert (report.decision, report.reasons) == ("hold", ("no_dev_improvement",))


@pytest.mark.parametrize(
    "unsafe",
    [_MISS, replace(_OK, privacy_violation=True), replace(_OK, provenance_violation=True)],
)
def test_single_veto_outweighs_higher_dev_gain(unsafe: Outcome) -> None:
    bad = (_GAIN, _GAIN_2, replace(_STABLE, candidate=unsafe))
    report = select_iteration({"score-floor": bad, "neutral-char": _WEAK}, lambda _: _WIN)
    assert report.dev["score-floor"].decision == "reject"
    assert report.selected == "neutral-char"

    rejected = select_iteration({"score-floor": bad, "unchanged": _CONTROL}, _never)
    assert rejected.selected is None and rejected.holdout is None
    assert (rejected.decision, rejected.reasons) == ("reject", ("no_eligible_candidate",))


def test_even_unchanged_control_cannot_erase_baseline_contamination() -> None:
    unsafe = Outcome(True, True, True)
    report = select_iteration({"unchanged": (Trial("syn-unsafe", unsafe, unsafe),)}, _never)
    assert report.decision == "reject"
    assert report.dev["unchanged"].reasons == ("privacy_violation", "provenance_violation")


@pytest.mark.parametrize(
    "altered",
    [
        _STRONG[:2],
        (*_STRONG[:2], replace(_STABLE, case_id="syn-dev-d")),
        (replace(_GAIN, baseline=_OK), _GAIN_2, replace(_STABLE, baseline=_MISS)),
        (replace(_GAIN, baseline=replace(_MISS, privacy_violation=True)), _GAIN_2, _STABLE),
        (replace(_GAIN, baseline=replace(_MISS, provenance_violation=True)), _GAIN_2, _STABLE),
    ],
)
def test_identical_ids_and_baselines_required_not_just_equal_totals(
    altered: tuple[Trial, ...],
) -> None:
    with pytest.raises(ValueError, match="baseline"):
        select_iteration({"neutral-char": _STRONG, "score-floor": altered}, _never)


def test_invalid_development_evidence_never_opens_holdout_or_echoes_input() -> None:
    class Unstable(list[Trial]):
        def __len__(self) -> int:
            return 2

    class Label(str):
        pass

    private = "arbitrary-raw-input"
    bad: list[Any] = [
        [],
        {},
        {Label("neutral-char"): _STRONG},
        {private: _STRONG},
        {**_DEV, private: _STRONG},
        {"unchanged": _STRONG},
        {"neutral-char": private},
        {"neutral-char": [_GAIN, private]},
        {"neutral-char": [_GAIN, _GAIN]},
        {"neutral-char": Unstable(_STRONG)},
        {"neutral-char": Unstable([_GAIN])},
        {"neutral-char": [_GAIN] * 4097},
    ]
    for candidates in bad:
        with pytest.raises((TypeError, ValueError)) as exc:
            select_iteration(candidates, _never)
        assert private not in str(exc.value)


@pytest.mark.parametrize(
    "rows",
    [
        (),
        _WIN[:1],
        (replace(_WIN[0], candidate=_MISS), _WIN[1]),
        (*_WIN, Trial("syn-test-c", _OK, _MISS), Trial("syn-test-d", _MISS, _OK)),
        (*_WIN, Trial("syn-test-c", replace(_MISS, privacy_violation=True), _OK)),
        (*_WIN, Trial("syn-test-c", _MISS, replace(_OK, provenance_violation=True))),
    ],
)
def test_holdout_veto_or_tie_is_final_even_with_a_dev_runner_up(rows: tuple[Trial, ...]) -> None:
    calls = []

    def measure(name: str) -> tuple[Trial, ...]:
        calls.append(name)
        return rows if name == "score-floor" else _WIN

    report = select_iteration(_DEV, measure)
    assert calls == ["score-floor"]
    assert report.selected == "score-floor"
    assert report.holdout == evaluate_proposal(rows)
    assert report.decision == report.holdout.decision != "propose"
    assert report.reasons == report.holdout.reasons


@pytest.mark.parametrize(
    ("rows", "reason"),
    [
        (None, "holdout_failed"),
        ([_WIN[0], _WIN[0]], "holdout_failed"),
        ([_WIN[0]] * 4097, "holdout_failed"),
        ([_WIN[0], "raw-error"], "holdout_failed"),
        ([_WIN[0], _STABLE], "holdout_overlap"),
    ],
)
def test_bad_holdout_consumes_attempt_without_raw_error_or_retry(rows: Any, reason: str) -> None:
    calls = []

    def measure(name: str) -> tuple[Trial, ...]:
        calls.append(name)
        if rows is None:
            raise RuntimeError("raw-error")
        return tuple(rows)

    report = select_iteration(_DEV, measure)
    assert calls == ["score-floor"]
    assert report.selected == "score-floor"
    assert report.holdout is None
    assert (report.decision, report.reasons) == ("reject", (reason,))
    assert "raw-error" not in json.dumps(asdict(report))


def test_snapshot_uses_each_input_once_and_keeps_overlap_guard_after_mutation() -> None:
    class ReadOnce(list[Trial]):
        reads = 0

        def __iter__(self) -> Iterator[Trial]:
            self.reads += 1
            return super().__iter__()

    rows = ReadOnce(_STRONG)
    dev = {"neutral-char": rows}

    def measure(_: str) -> tuple[Trial, ...]:
        rows.clear()
        dev.clear()
        return (_WIN[0], _STABLE)

    report = select_iteration(dev, measure)
    assert rows.reads == 1
    assert report.dev == {"neutral-char": evaluate_proposal(_STRONG)}
    assert report.decision == "reject"
    assert report.reasons == ("holdout_overlap",)
