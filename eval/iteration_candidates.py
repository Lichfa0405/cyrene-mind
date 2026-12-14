"""Generate bounded replay experiments from failures on the public dev set.

Only fixed, named configurations from proposal_replay are eligible. No holdout
access, user inputs, persistence or change to live defaults. A trigger is a
hypothesis, not evidence of a fix: every candidate is run on the *whole* suite.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from cyrene_mind.application.proposal_evaluation import Outcome, Trial

from . import proposal_replay as replay
from .proposal_replay import Candidate
from .schema import QueryItem, Slice

GENERATOR_VERSION: Final = "s3-21-failure-map-v1"


def _plan(dev: Iterable[tuple[QueryItem, Outcome]]) -> dict[Candidate, str]:
    """Select experiments from baseline errors alone, before any comparisons."""
    missed = false_recall = 0
    for query, outcome in dev:
        if outcome.privacy_violation or outcome.provenance_violation:
            # Preserve the unsafe observation for the veto, but do not tune on it.
            return {Candidate.UNCHANGED: "unsafe_baseline_control"}
        if not outcome.correct:
            if query.expected_ids:
                missed += 1
            else:
                false_recall += 1

    plan = {Candidate.UNCHANGED: "repeat_baseline_control"}
    if missed:
        plan[Candidate.NEUTRAL_CHAR] = f"missed_expected:{missed}"
    if false_recall:
        plan[Candidate.SCORE_FLOOR] = f"false_recall:{false_recall}"
    return plan


def build_candidates() -> dict[str, tuple[Trial, ...]]:
    """Measure one common baseline, then independently replay every experiment."""
    base = replay._config(Candidate.UNCHANGED)
    dev = tuple((q, e, replay._observe(q, e, base)) for q, e in replay._cases())
    plan = _plan((query, before) for query, _, before in dev)
    result: dict[str, tuple[Trial, ...]] = {}
    for name in plan:
        config = replay._config(name)
        result[name.value] = tuple(
            Trial(f"syn-{q.qid}", before, replay._observe(q, e, config)) for q, e, before in dev
        )
    return result


def _dev_index(
    candidates: Mapping[str, Sequence[Trial]],
) -> tuple[dict[str, QueryItem], dict[str, Outcome]]:
    """Join by case label, never by incidental iteration order or ID prefixes."""
    if not candidates:
        raise ValueError("missing dev measurements")
    queries = {f"syn-{q.qid}": q for q, _ in replay._cases()}
    baseline: dict[str, Outcome] = {}
    for name, rows in candidates.items():
        if type(name) is not str or name not in Candidate:
            raise ValueError("unknown dev candidate")
        current = {row.case_id: row.baseline for row in rows}
        if len(rows) != len(queries) or current.keys() != queries.keys():
            raise ValueError("expected the complete synthetic dev suite")
        if baseline and current != baseline:
            raise ValueError("inconsistent dev baselines")
        baseline = current
    return queries, baseline


def candidate_reasons(
    candidates: Mapping[str, Sequence[Trial]], *, require_complete: bool = True
) -> dict[str, str]:
    """Explain aggregate triggers. Only diagnostics may inspect a partial plan."""
    queries, baseline = _dev_index(candidates)
    plan = _plan((q, baseline[label]) for label, q in queries.items())
    if not candidates.keys() <= plan.keys():
        raise ValueError("candidate not triggered by the measured baseline")
    if require_complete and candidates.keys() != plan.keys():
        raise ValueError("incomplete dev candidate plan")
    return {name.value: reason for name, reason in plan.items() if name.value in candidates}


def candidate_blockers(candidates: Mapping[str, Sequence[Trial]]) -> dict[str, list[str]]:
    """Report slices with no successful candidate observations, as in replay."""
    queries, _ = _dev_index(candidates)
    blockers = {}
    for name, rows in candidates.items():
        passed = {queries[row.case_id].slice for row in rows if row.candidate.correct}
        blockers[name] = [group.name.lower() for group in Slice if group not in passed]
    return blockers
