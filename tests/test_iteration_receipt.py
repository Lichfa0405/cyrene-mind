"""Replayable, redacted, non-authorizing evidence for offline iteration."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from typing import Any

import pytest

from cyrene_mind.application.iteration_policy import IterationReceipt, select_iteration
from cyrene_mind.application.iteration_receipt import build_manifest
from cyrene_mind.application.proposal_evaluation import Outcome, Trial, evaluate_proposal

_HIT = Outcome(True, False, False)
_MISS = Outcome(False, False, False)
_DEV = (Trial("syn-dev-a", _MISS, _HIT), Trial("syn-dev-b", _HIT, _HIT))
_CONTROL = (replace(_DEV[0], candidate=_MISS), _DEV[1])
_LOSS = (_CONTROL[0], replace(_CONTROL[1], candidate=_MISS))
_HELD = (Trial("syn-test-a", _MISS, _HIT), Trial("syn-test-b", _HIT, _HIT))
_INPUTS = {"config_sha256": "a" * 64, "dev_sha256": "b" * 64, "holdout_sha256": "c" * 64}


def _receipt() -> IterationReceipt:
    return select_iteration(
        {"neutral-char": _DEV, "score-floor": _LOSS, "unchanged": _CONTROL},
        lambda _: _HELD,
    )


def _hash(data: object) -> str:
    return hashlib.sha256(
        json.dumps(data, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def test_exact_manifest_can_be_recomputed_independently_without_case_data() -> None:
    receipt = _receipt()
    manifest = build_manifest(receipt, **_INPUTS)
    digest = manifest.pop("manifest_sha256")
    assert digest == _hash(manifest)
    assert manifest == {
        **_INPUTS,
        "schema": "synthetic-iteration-manifest-v1",
        "evaluation_policy": "synthetic-paired-v1",
        "policy": "synthetic-iteration-v1",
        "decision": "propose",
        "selected": "neutral-char",
        "result_sha256": _hash(asdict(receipt)),
    }
    assert "syn-" not in json.dumps(manifest)


def test_case_and_candidate_order_do_not_change_fingerprints() -> None:
    receipt = _receipt()
    other = select_iteration(
        {"unchanged": _CONTROL[::-1], "score-floor": _LOSS[::-1], "neutral-char": _DEV[::-1]},
        lambda _: _HELD[::-1],
    )
    other = replace(other, dev=dict(reversed(other.dev.items())))
    assert build_manifest(receipt, **_INPUTS) == build_manifest(other, **_INPUTS)


def test_every_input_and_all_results_including_losers_are_bound() -> None:
    original = build_manifest(_receipt(), **_INPUTS)
    for key in _INPUTS:
        changed = build_manifest(_receipt(), **{**_INPUTS, key: "d" * 64})
        assert changed["result_sha256"] == original["result_sha256"]
        assert changed["manifest_sha256"] != original["manifest_sha256"]

    changed_loser = select_iteration(
        {"neutral-char": _DEV, "score-floor": _CONTROL, "unchanged": _CONTROL},
        lambda _: _HELD,
    )
    changed_held = select_iteration(
        {"neutral-char": _DEV, "score-floor": _LOSS, "unchanged": _CONTROL},
        lambda _: (replace(_HELD[0], case_id="syn-test-c"), _HELD[1]),
    )
    for receipt in (changed_loser, changed_held):
        updated = build_manifest(receipt, **_INPUTS)
        assert updated["selected"] == original["selected"]
        assert updated["decision"] == original["decision"]
        assert updated["result_sha256"] != original["result_sha256"]
        assert updated["manifest_sha256"] != original["manifest_sha256"]


def test_absent_or_failed_holdout_does_not_claim_a_fixture_measurement() -> None:
    def fail(_: str) -> tuple[Trial, ...]:
        raise RuntimeError("untrusted")

    for receipt in (
        select_iteration({"unchanged": _CONTROL}, fail),
        select_iteration({"score-floor": _LOSS}, fail),
        select_iteration({"neutral-char": _DEV}, fail),
        select_iteration({"neutral-char": _DEV}, lambda _: _DEV),
    ):
        manifest = build_manifest(receipt, config_sha256="a" * 64, dev_sha256="b" * 64)
        assert manifest["holdout_sha256"] is None
        assert manifest["decision"] in ("hold", "reject")
        assert "untrusted" not in json.dumps(manifest)
        with pytest.raises(ValueError):
            build_manifest(receipt, **_INPUTS)
    with pytest.raises(ValueError):
        build_manifest(_receipt(), config_sha256="a" * 64, dev_sha256="b" * 64)
    with pytest.raises(ValueError):
        build_manifest(_receipt(), **{**_INPUTS, "holdout_sha256": _INPUTS["dev_sha256"]})


@pytest.mark.parametrize(
    ("cases", "expected"),
    (
        ((_HELD[0], replace(_HELD[1], candidate=Outcome(False, True, True))), "reject"),
        ((replace(_HELD[0], candidate=_MISS), _HELD[1]), "hold"),
        ((), "hold"),
    ),
)
def test_holdout_vetoes_and_ties_remain_final(cases: tuple[Trial, ...], expected: str) -> None:
    receipt = select_iteration({"neutral-char": _DEV}, lambda _: cases)
    assert build_manifest(receipt, **_INPUTS)["decision"] == expected
    with pytest.raises(ValueError):
        build_manifest(
            replace(receipt, decision="propose", reasons=("strict_improvement",)), **_INPUTS
        )


def test_only_plain_lowercase_sha256_values_are_accepted() -> None:
    class Untrusted(str):
        pass

    invalid: list[Any] = [
        "untrusted",
        "a" * 63,
        "A" * 64,
        "a" * 65,
        "a" * 64 + "\n",
        Untrusted("a" * 64),
        0,
        None,
    ]
    for bad in invalid:
        for key in _INPUTS:
            with pytest.raises(ValueError) as error:
                build_manifest(_receipt(), **{**_INPUTS, key: bad})
            assert "untrusted" not in str(error.value)


def test_receipt_cannot_claim_authority_or_fabricate_a_winner() -> None:
    receipt = _receipt()
    for key, bad in (
        ("applied", True),
        ("applied", 0),
        ("release_ready", True),
        ("requires_human_review", False),
        ("requires_human_review", 1),
        ("policy", "untrusted"),
        ("selected", "score-floor"),
        ("selected", None),
        ("decision", "untrusted"),
        ("reasons", ("untrusted",)),
        ("dev", {"untrusted": receipt.dev["neutral-char"]}),
        ("dev", {}),
        ("holdout", receipt.dev["neutral-char"]),
    ):
        fields: dict[str, Any] = {key: bad}
        with pytest.raises(ValueError) as error:
            build_manifest(replace(receipt, **fields), **_INPUTS)
        assert "untrusted" not in str(error.value)


def test_all_aggregates_are_checked_before_hashing() -> None:
    receipt = _receipt()
    winner = receipt.dev["neutral-char"]
    for bogus in (
        replace(winner, policy="untrusted"),
        replace(winner, reasons=("untrusted",)),
        replace(winner, observations_sha256="untrusted"),
        replace(winner, total=4097),
        replace(winner, candidate_correct=1),
        replace(winner, improved=True),
        replace(winner, regressed=-1),
        replace(winner, privacy_violations=1),
        replace(winner, provenance_violations=3),
        evaluate_proposal(_DEV[:1]),
    ):
        with pytest.raises(ValueError) as error:
            build_manifest(replace(receipt, dev={**receipt.dev, "score-floor": bogus}), **_INPUTS)
        assert "untrusted" not in str(error.value)
    with pytest.raises(ValueError):
        build_manifest(replace(receipt, dev={**receipt.dev, "unchanged": winner}), **_INPUTS)


def test_a_winner_cannot_hide_violations_on_a_shared_baseline() -> None:
    receipt = _receipt()
    for unsafe in (Outcome(False, True, False), Outcome(False, False, True)):
        flagged = replace(_CONTROL[0], baseline=unsafe, candidate=unsafe)
        control = evaluate_proposal((flagged, _CONTROL[1]))
        inconsistent = replace(receipt, dev={**receipt.dev, "unchanged": control})
        with pytest.raises(ValueError):
            build_manifest(inconsistent, **_INPUTS)
