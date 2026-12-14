"""Deterministic fingerprints for review, never a signature or permission to act.

The offline harness supplies hashes of the locked configuration and fixtures.
This module checks the structure of a policy result, not the authenticity of its
inputs. A reviewer must rerun the pinned harness to verify the measurements.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, replace
from typing import Final

from .iteration_policy import CANDIDATES, POLICY, IterationReceipt, select_candidate
from .proposal_evaluation import Evaluation

__all__ = ["build_manifest"]

_SCHEMA: Final = "synthetic-iteration-manifest-v1"
_EVALUATION_POLICY: Final = "synthetic-paired-v1"
_SHA256: Final = re.compile("[0-9a-f]{64}")


def _fingerprint(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _require(valid: bool) -> None:
    if not valid:
        # Never include unvalidated strings in exceptions or the manifest.
        raise ValueError("invalid synthetic iteration receipt")


def _check_digest(value: str) -> None:
    _require(type(value) is str and _SHA256.fullmatch(value) is not None)


def _check_status(value: Evaluation | IterationReceipt) -> None:
    _require(type(value.decision) is str and value.decision in ("reject", "hold", "propose"))
    _require(
        type(value.reasons) is tuple
        and 1 <= len(value.reasons) <= 3
        and all(type(reason) is str for reason in value.reasons)
    )


def _check_evaluation(item: Evaluation) -> None:
    """Reject inconsistent hand-built aggregates, including bool-as-int counts."""
    _require(type(item) is Evaluation)
    _require(type(item.policy) is str and item.policy == _EVALUATION_POLICY)
    _check_digest(item.observations_sha256)
    _check_status(item)
    _require(type(item.total) is int and 0 <= item.total <= 4096)
    counts = (
        item.baseline_correct,
        item.candidate_correct,
        item.improved,
        item.regressed,
        item.privacy_violations,
        item.provenance_violations,
    )
    _require(all(type(n) is int and 0 <= n <= item.total for n in counts))
    _require(item.regressed <= item.baseline_correct <= item.total - item.improved)
    _require(item.candidate_correct == item.baseline_correct + item.improved - item.regressed)

    # Pin the v1 decision vocabulary and precedence. A new rule needs review.
    vetoes = tuple(
        reason
        for count, reason in (
            (item.privacy_violations, "privacy_violation"),
            (item.provenance_violations, "provenance_violation"),
            (item.regressed, "case_regression"),
        )
        if count
    )
    if vetoes:
        _require(item.decision == "reject" and item.reasons == vetoes)
    elif item.total < 2:
        _require(item.decision == "hold" and item.reasons == ("insufficient_cases",))
    elif not item.improved:
        _require(item.decision == "hold" and item.reasons == ("no_improvement",))
    else:
        _require(item.decision == "propose" and item.reasons == ("strict_improvement",))


def _checked_snapshot(receipt: IterationReceipt) -> IterationReceipt:
    _require(type(receipt) is IterationReceipt)
    _require(type(receipt.policy) is str and receipt.policy == POLICY)
    _require(receipt.applied is False and receipt.release_ready is False)
    _require(receipt.requires_human_review is True)
    _check_status(receipt)
    _require(receipt.selected is None or type(receipt.selected) is str)
    _require(type(receipt.dev) is dict and 1 <= len(receipt.dev) <= len(CANDIDATES))
    # The only mutable part of a frozen receipt: validate and hash the same copy.
    dev = receipt.dev.copy()
    receipt = replace(receipt, dev=dev)
    for name, item in dev.items():
        _require(type(name) is str and name in CANDIDATES)
        _check_evaluation(item)
        if name == "unchanged":
            _require(item.improved == item.regressed == 0)
    _require(len({(item.total, item.baseline_correct) for item in dev.values()}) == 1)
    control = dev.get("unchanged")
    if control is not None:
        # The control measures the shared baseline alone. A pair cannot erase
        # a violation recorded on its baseline side.
        for item in dev.values():
            _require(item.privacy_violations >= control.privacy_violations)
            _require(item.provenance_violations >= control.provenance_violations)
    _require(receipt.selected == select_candidate(dev))
    if receipt.selected is None:
        _require(receipt.holdout is None)
        if any(item.decision == "reject" for item in dev.values()):
            _require(receipt.decision == "reject" and receipt.reasons == ("no_eligible_candidate",))
        else:
            _require(receipt.decision == "hold" and receipt.reasons == ("no_dev_improvement",))
    elif receipt.holdout is None:
        _require(receipt.decision == "reject")
        _require(receipt.reasons in (("holdout_failed",), ("holdout_overlap",)))
    else:
        _check_evaluation(receipt.holdout)
        _require(
            receipt.holdout.observations_sha256 not in {e.observations_sha256 for e in dev.values()}
        )
        _require(receipt.decision == receipt.holdout.decision)
        _require(receipt.reasons == receipt.holdout.reasons)
    return receipt


def build_manifest(
    receipt: IterationReceipt,
    *,
    config_sha256: str,
    dev_sha256: str,
    holdout_sha256: str | None = None,
) -> dict[str, object]:
    """Bind the complete policy result and inputs, without retaining raw cases.

    Pass a distinct holdout digest iff there is a completed holdout evaluation.
    To reproduce either hash, use ASCII JSON with sorted keys and no whitespace.
    Hash the dataclass as a dict for result_sha256, then the manifest excluding
    manifest_sha256 itself. No timestamp, filesystem path or run ID participates.
    """
    receipt = _checked_snapshot(receipt)
    _check_digest(config_sha256)
    _check_digest(dev_sha256)
    _require((receipt.holdout is None) == (holdout_sha256 is None))
    if holdout_sha256 is not None:
        _check_digest(holdout_sha256)
        _require(holdout_sha256 != dev_sha256)
    manifest: dict[str, object] = {
        "schema": _SCHEMA,
        "policy": POLICY,
        "evaluation_policy": _EVALUATION_POLICY,
        "config_sha256": config_sha256,
        "dev_sha256": dev_sha256,
        "holdout_sha256": holdout_sha256,
        "selected": receipt.selected,
        "decision": receipt.decision,
        "result_sha256": _fingerprint(asdict(receipt)),
    }
    manifest["manifest_sha256"] = _fingerprint(manifest)
    return manifest
