"""Public, wholly synthetic tests for the proposal-only comparison rule."""

from __future__ import annotations

import json
import re
from dataclasses import FrozenInstanceError, asdict, replace
from itertools import product
from typing import Any

import pytest

from cyrene_mind.application.proposal_evaluation import Outcome, Trial, evaluate_proposal

_HIT = Outcome(correct=True, privacy_violation=False, provenance_violation=False)
_MISS = replace(_HIT, correct=False)
_GAIN = Trial("syn-q-001", _MISS, _HIT)
_STABLE = Trial("syn-q-002", _HIT, _HIT)


def test_strict_gain_can_only_propose_and_receipt_is_redacted() -> None:
    report = evaluate_proposal([_GAIN, _STABLE])
    assert report.policy == "synthetic-paired-v1"
    assert report.decision == "propose"
    assert report.reasons == ("strict_improvement",)
    assert (report.total, report.baseline_correct, report.candidate_correct) == (2, 1, 2)
    assert (report.improved, report.regressed) == (1, 0)
    assert (report.privacy_violations, report.provenance_violations) == (0, 0)
    assert re.fullmatch("[a-f0-9]{64}", report.observations_sha256)
    receipt = json.dumps(asdict(report))
    assert "syn-q-" not in receipt
    assert "approved" not in receipt
    with pytest.raises(FrozenInstanceError):
        report.decision = "hold"  # type: ignore[misc]


def test_net_gain_cannot_hide_a_single_regression() -> None:
    gain_2 = replace(_GAIN, case_id="syn-q-003")
    loss = replace(_STABLE, candidate=_MISS)
    report = evaluate_proposal([_GAIN, gain_2, loss])
    assert report.candidate_correct > report.baseline_correct
    assert (report.improved, report.regressed) == (2, 1)
    assert report.decision == "reject"
    assert report.reasons == ("case_regression",)


def test_empty_singleton_and_no_change_are_not_proposals() -> None:
    for batch in [[], [_GAIN]]:
        report = evaluate_proposal(batch)
        assert report.decision == "hold"
        assert report.reasons == ("insufficient_cases",)
    report = evaluate_proposal([replace(_GAIN, candidate=_MISS), _STABLE])
    assert report.decision == "hold"
    assert report.reasons == ("no_improvement",)


def test_safety_veto_precedes_minimum_size_and_counts_pairs_once() -> None:
    unsafe_hit = Outcome(True, True, True)
    unsafe_miss = Outcome(False, True, True)
    trial = Trial("syn-unsafe", unsafe_hit, unsafe_miss)
    report = evaluate_proposal((trial,))
    assert report.decision == "reject"
    assert report.reasons == ("privacy_violation", "provenance_violation", "case_regression")
    assert (report.privacy_violations, report.provenance_violations) == (1, 1)


def test_all_flag_combinations_are_checked_on_both_sides() -> None:
    # One known gain plus one arbitrary pair. A single bad flag on either
    # side must be sufficient to veto a proposal, including a repaired baseline.
    outcomes = [Outcome(*flags) for flags in product((False, True), repeat=3)]
    digests = set()
    for before, after in product(outcomes, repeat=2):
        report = evaluate_proposal((_GAIN, Trial("syn-probe", before, after)))
        digests.add(report.observations_sha256)
        if before in (_HIT, _MISS) and after in (_HIT, _MISS) and (before, after) != (_HIT, _MISS):
            assert report.decision == "propose"
        else:
            assert report.decision == "reject"
    assert len(digests) == 64


def test_digest_is_order_independent_but_binds_labels_and_outcomes() -> None:
    report = evaluate_proposal((_GAIN, _STABLE))
    assert report == evaluate_proposal([_STABLE, _GAIN])
    swapped = (replace(_STABLE, case_id=_GAIN.case_id), replace(_GAIN, case_id=_STABLE.case_id))
    assert report.observations_sha256 != evaluate_proposal(swapped).observations_sha256
    renamed = replace(_STABLE, case_id="syn-other")
    assert report.observations_sha256 != evaluate_proposal((_GAIN, renamed)).observations_sha256


def test_invalid_or_unpaired_inputs_never_become_receipts() -> None:
    bad_values: list[Any] = [0, 1, "false", None, {}, []]
    for value in bad_values:
        for field in ("correct", "privacy_violation", "provenance_violation"):
            with pytest.raises(TypeError, match="booleans"):
                replace(_HIT, **{field: value})
        with pytest.raises(TypeError, match="both sides"):
            Trial("syn-bad", _HIT, value)
        with pytest.raises(TypeError):
            evaluate_proposal([_GAIN, value])
    with pytest.raises(TypeError):
        evaluate_proposal("not a batch")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="duplicate"):
        evaluate_proposal([_GAIN, replace(_GAIN, candidate=_MISS)])


def test_malformed_labels_do_not_leak_into_exceptions() -> None:
    for bad in ("", "syn-", "syn-!invalid", "syn-internal\n", "syn-" + "x" * 61, "untrusted"):
        with pytest.raises(ValueError) as error:
            Trial(bad, _MISS, _HIT)
        assert str(error.value) == "expected a short synthetic case label starting with syn-"
    assert Trial("syn-" + "x" * 60, _HIT, _HIT).baseline == _HIT


def test_batch_bound_is_inclusive_and_never_silently_truncates() -> None:
    trials = [Trial(f"syn-{i}", _MISS, _HIT) for i in range(4096)]
    assert evaluate_proposal(trials).improved == 4096
    with pytest.raises(ValueError, match="too many"):
        evaluate_proposal([*trials, Trial("syn-last", _HIT, _MISS)])


def test_inconsistent_counts_do_not_silently_drop_evidence() -> None:
    class Unstable(list[Trial]):
        def __len__(self) -> int:
            return 2

    for batch in (Unstable([_GAIN]), Unstable([_GAIN, _STABLE, _GAIN])):
        with pytest.raises(ValueError, match="unstable trial count"):
            evaluate_proposal(batch)
