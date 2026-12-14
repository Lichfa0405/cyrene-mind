"""Compare paired synthetic replay measurements, never apply a change.

The replay harness owns the fixed case set, answer keys, configuration and
measurement of subject isolation and source trust. It passes *only* synthetic
labels and booleans here, not queries, model assertions, user IDs or records.
The result is suitable for human review, not permission to write or deploy.
This module is not wired into the live service.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

__all__ = ["Evaluation", "Outcome", "Trial", "evaluate_proposal"]

_POLICY: Final = "synthetic-paired-v1"
_CASE_ID: Final = re.compile(r"syn-[a-z0-9][a-z0-9-]{0,59}")
_MAX_CASES: Final = 4096


@dataclass(frozen=True, slots=True)
class Outcome:
    """Measurements for one run. All three checks must be explicit booleans."""

    correct: bool
    privacy_violation: bool
    provenance_violation: bool

    def __post_init__(self) -> None:
        flags = (self.correct, self.privacy_violation, self.provenance_violation)
        if not all(isinstance(flag, bool) for flag in flags):
            raise TypeError("outcome checks must be booleans")


@dataclass(frozen=True, slots=True)
class Trial:
    """Results for the same synthetic fixture and answer key on both sides."""

    case_id: str
    baseline: Outcome
    candidate: Outcome

    def __post_init__(self) -> None:
        if type(self.case_id) is not str or not _CASE_ID.fullmatch(self.case_id):
            raise ValueError("expected a short synthetic case label starting with syn-")
        if type(self.baseline) is not Outcome or type(self.candidate) is not Outcome:
            raise TypeError("both sides must be measured outcomes")


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Aggregate, JSON-safe review receipt; no raw case labels or executable data.

    Violation counts are numbers of affected *pairs*, not individual sides.
    The digest binds the policy, case labels and measurements, independent of
    input order. It is not a signature or a hash of the harness/configuration.
    """

    policy: str
    observations_sha256: str
    decision: Literal["reject", "hold", "propose"]
    reasons: tuple[str, ...]
    total: int
    baseline_correct: int
    candidate_correct: int
    improved: int
    regressed: int
    privacy_violations: int
    provenance_violations: int


def evaluate_proposal(trials: Sequence[Trial]) -> Evaluation:
    """Veto any contaminated pair or individual regression, even with a net gain.

    Empty or single-case evidence and ties cannot generate proposals. A positive
    decision says only that the candidate merits review on this synthetic suite;
    it says nothing about real-world quality or approval.
    """
    if not isinstance(trials, Sequence) or isinstance(trials, (str, bytes, bytearray)):
        raise TypeError("expected a sequence of paired trials")
    expected = len(trials)
    if expected > _MAX_CASES:
        raise ValueError("too many trials")
    rows: dict[str, bytes] = {}
    baseline_correct = candidate_correct = improved = regressed = 0
    privacy = provenance = 0
    for trial in trials:
        if len(rows) >= expected:
            raise ValueError("unstable trial count")
        if type(trial) is not Trial:
            raise TypeError("expected a paired trial")
        if trial.case_id in rows:
            raise ValueError("duplicate synthetic case label")
        before, after = trial.baseline, trial.candidate
        baseline_correct += before.correct
        candidate_correct += after.correct
        improved += not before.correct and after.correct
        regressed += before.correct and not after.correct
        privacy += before.privacy_violation or after.privacy_violation
        provenance += before.provenance_violation or after.provenance_violation
        rows[trial.case_id] = bytes(
            (
                before.correct,
                before.privacy_violation,
                before.provenance_violation,
                after.correct,
                after.privacy_violation,
                after.provenance_violation,
            )
        )

    if len(rows) != expected:
        raise ValueError("unstable trial count")
    digest = hashlib.sha256(_POLICY.encode("ascii"))
    for label in sorted(rows):
        # Labels contain no NULs and outcome encodings are fixed-width.
        digest.update(label.encode("ascii") + b"\0" + rows[label])

    reasons: list[str] = []
    if privacy:
        reasons.append("privacy_violation")
    if provenance:
        reasons.append("provenance_violation")
    if regressed:
        reasons.append("case_regression")

    decision: Literal["reject", "hold", "propose"]
    if reasons:
        decision = "reject"
    elif len(rows) < 2:
        decision = "hold"
        reasons.append("insufficient_cases")
    elif not improved:
        decision = "hold"
        reasons.append("no_improvement")
    else:
        decision = "propose"
        reasons.append("strict_improvement")

    return Evaluation(
        policy=_POLICY,
        observations_sha256=digest.hexdigest(),
        decision=decision,
        reasons=tuple(reasons),
        total=len(rows),
        baseline_correct=baseline_correct,
        candidate_correct=candidate_correct,
        improved=improved,
        regressed=regressed,
        privacy_violations=privacy,
        provenance_violations=provenance,
    )
