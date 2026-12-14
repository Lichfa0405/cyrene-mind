"""One bounded, offline iteration over paired synthetic observations.

The harness owns the frozen configs, disjoint fixtures and trusted measurement
callback. This module compares only synthetic Trial data. It can detect reused
case labels, not renamed copies, biased answer keys or previous uses of a public
suite. Its one-holdout budget is per call, not a persistent anti-replay lock.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import islice
from typing import Final, Literal

from .proposal_evaluation import Evaluation, Outcome, Trial, evaluate_proposal

__all__ = ["CANDIDATES", "POLICY", "IterationReceipt", "select_candidate", "select_iteration"]

POLICY: Final = "synthetic-iteration-v1"
CANDIDATES: Final = ("neutral-char", "score-floor", "unchanged")
_MAX_CASES: Final = 4096  # Bound materialization before evaluate_proposal's own checks.


@dataclass(frozen=True, slots=True)
class IterationReceipt:
    """Aggregate evidence for review. Selected means *tested*, never authorized."""

    policy: str
    decision: Literal["reject", "hold", "propose"]
    reasons: tuple[str, ...]
    dev: dict[str, Evaluation]
    selected: str | None
    holdout: Evaluation | None
    release_ready: Literal[False] = False
    applied: Literal[False] = False
    requires_human_review: Literal[True] = True


def _names(candidates: Mapping[str, object]) -> tuple[str, ...]:
    if not isinstance(candidates, Mapping):
        raise TypeError("expected a mapping of synthetic candidates")
    size = len(candidates)
    if not 1 <= size <= len(CANDIDATES):
        raise ValueError("expected a nonempty subset of the fixed candidate set")
    names = tuple(islice(candidates, size + 1))
    if any(type(name) is not str or name not in CANDIDATES for name in names):
        raise ValueError("unknown synthetic candidate")
    if len(names) != size or len(set(names)) != size:
        raise ValueError("unstable candidate set")
    return tuple(sorted(names))


def _snapshot(trials: Sequence[Trial]) -> tuple[Trial, ...]:
    # Pair checks must use the very same rows as the aggregate, even if the
    # caller supplied a mutable list or a sequence that changes on re-reading.
    if not isinstance(trials, Sequence) or isinstance(trials, (str, bytes, bytearray)):
        raise TypeError("expected a sequence of paired trials")
    size = len(trials)
    if size > _MAX_CASES:
        raise ValueError("too many trials")
    rows = tuple(islice(trials, size + 1))
    if len(rows) != size:
        raise ValueError("unstable trial count")
    return rows


def select_candidate(dev: Mapping[str, Evaluation]) -> str | None:
    """Rank evaluated dev proposals only, descending by gain then by name (A–Z)."""
    eligible = (
        name for name in _names(dev) if name != "unchanged" and dev[name].decision == "propose"
    )
    return min(eligible, key=lambda name: (-dev[name].improved, name), default=None)


def select_iteration(
    candidates: Mapping[str, Sequence[Trial]],
    measure_holdout: Callable[[str], Sequence[Trial]],
) -> IterationReceipt:
    """Select on dev, then spend at most one holdout evaluation on that winner.

    Malformed development comparisons are input errors, never partial receipts.
    No-ops and per-candidate vetoes cannot win. A holdout failure, overlap,
    regression or tie never triggers a retry, a runner-up or a deployment.
    """
    dev: dict[str, Evaluation] = {}
    baseline: dict[str, Outcome] | None = None
    for name in _names(candidates):
        rows = _snapshot(candidates[name])
        dev[name] = evaluate_proposal(rows)
        paired = {row.case_id: row.baseline for row in rows}
        if baseline is None:
            baseline = paired
        elif paired != baseline:
            raise ValueError("development cases and baseline outcomes must match")
        if name == "unchanged" and any(row.baseline != row.candidate for row in rows):
            raise ValueError("unchanged control must match the baseline")

    selected = select_candidate(dev)
    if selected is None:
        if any(result.decision == "reject" for result in dev.values()):
            return IterationReceipt(POLICY, "reject", ("no_eligible_candidate",), dev, None, None)
        return IterationReceipt(POLICY, "hold", ("no_dev_improvement",), dev, None, None)

    # Do not expose arbitrary callback or validation error text in the receipt.
    # An invalid measurement still spends this run's only holdout attempt.
    try:
        rows = _snapshot(measure_holdout(selected))
        holdout = evaluate_proposal(rows)
    except Exception:
        return IterationReceipt(POLICY, "reject", ("holdout_failed",), dev, selected, None)

    assert baseline is not None  # _names forbids an empty search.
    if not baseline.keys().isdisjoint(row.case_id for row in rows):
        return IterationReceipt(POLICY, "reject", ("holdout_overlap",), dev, selected, None)
    return IterationReceipt(POLICY, holdout.decision, holdout.reasons, dev, selected, holdout)
