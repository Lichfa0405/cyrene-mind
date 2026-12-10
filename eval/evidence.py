"""Structural evidence analysis for the offline recall comparison.

This module is deliberately pure: it never reads a file, never opens a store and
never calls a repository. The runner feeds it the candidate pool that the real
Core ``MemoryApplicationService`` already fetched, so the only thing changing
between the three comparison groups is the decision rule.

The rule was fixed before looking at the independent fixture results:

**SER-1 · single-record structural evidence**

* Query preprocessing is the Core's own :func:`cyrene_mind.domain.text.query_terms`
  (ASCII words/numbers plus overlapping CJK bigrams, deduplicated, casefolded).
* Candidates are deduplicated by normalised exact content (NFKC + casefold +
  collapsed whitespace). A duplicate group counts once.
* For one candidate, ``coverage = matched distinct query terms / all distinct
  query terms``.
* The candidate is *sufficient evidence* when either
  ``coverage >= coverage_threshold`` (one record is enough),
  or it matches at least one ASCII term (proper noun, constant, port, path,
  identifier) and ``coverage >= coverage_floor``.
* The group returns the baseline top-k when at least one sufficient candidate
  exists; otherwise it refuses with an empty result. Hit count is reported for
  analysis but is never a requirement.

Chinese bigrams alone are treated as generic lexical overlap. That is what makes
"many records share a few common words" fail while a single record with a
specific ASCII term still passes.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from cyrene_mind.domain.models import MemoryRecord
from cyrene_mind.domain.text import keyword_score, query_terms

__all__ = [
    "GROUP_BASELINE",
    "GROUP_STRUCTURAL",
    "GROUP_ZERO_KEYWORD",
    "GROUPS",
    "RULE_DESCRIPTION",
    "CandidateEvidence",
    "EvidencePosition",
    "EvidenceView",
    "ExpectedEvidenceProbe",
    "RuleParams",
    "analyse_evidence",
    "diagnose_position",
    "normalise_content",
    "should_return",
]

GROUP_BASELINE: Final = "baseline"
GROUP_ZERO_KEYWORD: Final = "zero_keyword_empty"
GROUP_STRUCTURAL: Final = "structural_rule"
GROUPS: Final[tuple[str, ...]] = (
    GROUP_BASELINE,
    GROUP_ZERO_KEYWORD,
    GROUP_STRUCTURAL,
)

RULE_DESCRIPTION: Final = (
    "SER-1: dedupe candidates by normalised content; a candidate is sufficient "
    "evidence when coverage >= coverage_threshold, or when it matches an ASCII "
    "term and coverage >= coverage_floor; return baseline top-k if any single "
    "candidate is sufficient, otherwise return empty."
)


@dataclass(frozen=True, slots=True)
class RuleParams:
    """Pre-registered SER-1 parameters and the fixed comparison settings."""

    coverage_threshold: float = 0.50
    coverage_floor: float = 0.20
    candidate_pool: int = 128
    k: int = 10

    def __post_init__(self) -> None:
        if not 0.0 < self.coverage_floor <= 1.0:
            raise ValueError("coverage_floor must be in (0, 1]")
        if not 0.0 < self.coverage_threshold <= 1.0:
            raise ValueError("coverage_threshold must be in (0, 1]")
        if self.coverage_floor > self.coverage_threshold:
            raise ValueError("coverage_floor must not exceed coverage_threshold")
        if self.k < 1:
            raise ValueError("k must be >= 1")
        if self.candidate_pool < self.k:
            raise ValueError("candidate_pool must be >= k")

    def to_dict(self) -> dict[str, object]:
        return {
            "coverage_threshold": self.coverage_threshold,
            "coverage_floor": self.coverage_floor,
            "candidate_pool": self.candidate_pool,
            "k": self.k,
            "dedup": "nfkc_casefold_whitespace",
            "specific_term": "ascii_alphanumeric",
        }


@dataclass(frozen=True, slots=True)
class CandidateEvidence:
    """One deduplicated candidate and its structural evidence counts."""

    record_id: str
    matched_terms: tuple[str, ...]
    specific_terms: tuple[str, ...]
    query_term_count: int
    duplicate_count: int
    coverage: float
    sufficient: bool
    basis: str
    record_ids: tuple[str, ...] = ()

    @property
    def member_ids(self) -> tuple[str, ...]:
        """All record IDs folded into this deduplicated group."""
        return self.record_ids or (self.record_id,)

    @property
    def matched_term_count(self) -> int:
        return len(self.matched_terms)

    def to_dict(self) -> dict[str, object]:
        return {
            "record_id": self.record_id,
            "record_ids": list(self.member_ids),
            "matched_term_count": self.matched_term_count,
            "specific_term_count": len(self.specific_terms),
            "query_term_count": self.query_term_count,
            "coverage": round(self.coverage, 6),
            "duplicate_count": self.duplicate_count,
            "sufficient": self.sufficient,
            "basis": self.basis,
        }


@dataclass(frozen=True, slots=True)
class EvidenceView:
    """Structural view of one query's candidate pool under SER-1."""

    terms: tuple[str, ...]
    empty_query_terms: bool
    candidate_count: int
    raw_keyword_hit_count: int
    keyword_hit_count: int
    max_matched_terms: int
    max_coverage: float
    records: tuple[CandidateEvidence, ...]
    sufficient_record_ids: tuple[str, ...]
    decision: str
    decision_reason: str

    @property
    def sufficient(self) -> bool:
        return bool(self.sufficient_record_ids)

    def to_dict(self) -> dict[str, object]:
        return {
            "query_term_count": len(self.terms),
            "empty_query_terms": self.empty_query_terms,
            "candidate_count": self.candidate_count,
            "raw_keyword_hit_count": self.raw_keyword_hit_count,
            "keyword_hit_count": self.keyword_hit_count,
            "max_matched_terms": self.max_matched_terms,
            "max_coverage": round(self.max_coverage, 6),
            "sufficient_record_ids": list(self.sufficient_record_ids),
            "decision": self.decision,
            "decision_reason": self.decision_reason,
            "evidence_records": [record.to_dict() for record in self.records],
        }


def normalise_content(content: str) -> str:
    """Return the dedup key for one candidate's content."""
    folded = unicodedata.normalize("NFKC", content).casefold()
    return " ".join(folded.split())


@dataclass(frozen=True, slots=True)
class ExpectedEvidenceProbe:
    """Where one expected record ended up across the recall stages.

    ``outcome`` is the structural classification used by the report:

    * ``retained_sufficient``: the record survived to the final return and is
      sufficient evidence under SER-1;
    * ``retained_insufficient``: the final return kept it, but its coverage is
      below the threshold, so the structural rule would refuse the query;
    * ``gate_dropped``: the provenance gate removed it before the final return;
    * ``final_selection_dropped``: the gate kept it but the final top-k or the
      character budget removed it;
    * ``not_retrieved``: it was never in the pre-gate candidate pool.
    """

    record_id: str
    in_candidate_pool: bool
    coverage: float | None
    matched_term_count: int | None
    sufficient: bool | None
    in_gated: bool
    in_final: bool
    outcome: str
    miss_reason: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "record_id": self.record_id,
            "in_candidate_pool": self.in_candidate_pool,
            "coverage": (
                None if self.coverage is None else round(self.coverage, 6)
            ),
            "matched_term_count": self.matched_term_count,
            "sufficient": self.sufficient,
            "in_gated": self.in_gated,
            "in_final": self.in_final,
            "outcome": self.outcome,
            "miss_reason": self.miss_reason,
        }


@dataclass(frozen=True, slots=True)
class EvidencePosition:
    """Diagnostic for sufficient evidence across rank -> gate -> final return."""

    pre_gate_sufficient_ids: tuple[str, ...]
    gated_sufficient_ids: tuple[str, ...]
    final_sufficient_ids: tuple[str, ...]
    preserved_sufficient_ids: tuple[str, ...]
    gate_dropped_sufficient_ids: tuple[str, ...]
    final_dropped_sufficient_ids: tuple[str, ...]
    status: str
    expected: tuple[ExpectedEvidenceProbe, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "pre_gate_sufficient_ids": list(self.pre_gate_sufficient_ids),
            "gated_sufficient_ids": list(self.gated_sufficient_ids),
            "final_sufficient_ids": list(self.final_sufficient_ids),
            "preserved_sufficient_ids": list(self.preserved_sufficient_ids),
            "gate_dropped_sufficient_ids": list(self.gate_dropped_sufficient_ids),
            "final_dropped_sufficient_ids": list(self.final_dropped_sufficient_ids),
            "status": self.status,
            "expected": [probe.to_dict() for probe in self.expected],
        }


def diagnose_position(
    view: EvidenceView,
    *,
    candidate_ids: Sequence[str],
    gated_ids: Sequence[str],
    final_ids: Sequence[str],
    expected_ids: Sequence[str] = (),
) -> EvidencePosition:
    """Locate sufficient evidence before the gate and in the final return.

    The view is built from the pre-gate candidate pool. ``gated_ids`` are the
    records that survived the provenance gate and ``final_ids`` are what the
    caller actually received after the final top-k and budget. The function is
    pure and only records identifiers, so it can run in the offline report
    without touching the production recall path.
    """
    gated = set(gated_ids)
    final = set(final_ids)
    sufficient_groups = [record for record in view.records if record.sufficient]

    gated_sufficient: list[str] = []
    final_sufficient: list[str] = []
    preserved: list[str] = []
    gate_dropped: list[str] = []
    final_dropped: list[str] = []
    preserved_groups = 0
    gate_dropped_groups = 0
    final_dropped_groups = 0

    for record in sufficient_groups:
        members = record.member_ids
        gated_members = [record_id for record_id in members if record_id in gated]
        final_members = [record_id for record_id in members if record_id in final]
        gated_sufficient.extend(gated_members)
        final_sufficient.extend(final_members)
        preserved.extend(final_members)
        gate_dropped.extend(
            record_id for record_id in members if record_id not in gated
        )
        final_dropped.extend(
            record_id for record_id in gated_members if record_id not in final
        )
        if final_members:
            preserved_groups += 1
        elif gated_members:
            final_dropped_groups += 1
        else:
            gate_dropped_groups += 1

    if not sufficient_groups:
        status = "no_sufficient_evidence"
    elif preserved_groups == len(sufficient_groups):
        status = "preserved"
    elif preserved_groups:
        status = "partially_preserved"
    elif gate_dropped_groups and final_dropped_groups:
        status = "dropped_across_stages"
    elif gate_dropped_groups:
        status = "dropped_by_gate"
    else:
        status = "dropped_in_final_selection"

    # A deduplicated group may contain several record IDs. Look up an expected
    # ID through its group so a non-canonical duplicate still reports the
    # group's coverage and sufficiency instead of a bare zero.
    record_by_member: dict[str, CandidateEvidence] = {}
    for group_record in view.records:
        for member_id in group_record.member_ids:
            record_by_member[member_id] = group_record
    candidate_set = set(candidate_ids)
    probes: list[ExpectedEvidenceProbe] = []
    for record_id in dict.fromkeys(expected_ids):
        evidence_group = record_by_member.get(record_id)
        in_pool = record_id in candidate_set
        in_gated = record_id in gated
        in_final = record_id in final
        coverage = evidence_group.coverage if evidence_group is not None else 0.0
        matched = (
            evidence_group.matched_term_count if evidence_group is not None else 0
        )
        sufficient = evidence_group.sufficient if evidence_group is not None else False
        if not in_pool:
            outcome, miss_reason = "not_retrieved", "missing_from_candidate_pool"
        elif not in_gated:
            outcome, miss_reason = "gate_dropped", "dropped_by_gate"
        elif not in_final:
            outcome, miss_reason = (
                "final_selection_dropped",
                "dropped_in_final_selection",
            )
        elif sufficient:
            outcome, miss_reason = "retained_sufficient", None
        else:
            outcome, miss_reason = (
                "retained_insufficient",
                "coverage_below_threshold",
            )
        probes.append(
            ExpectedEvidenceProbe(
                record_id=record_id,
                in_candidate_pool=in_pool,
                coverage=coverage if in_pool else None,
                matched_term_count=matched if in_pool else None,
                sufficient=sufficient if in_pool else None,
                in_gated=in_gated,
                in_final=in_final,
                outcome=outcome,
                miss_reason=miss_reason,
            )
        )

    return EvidencePosition(
        pre_gate_sufficient_ids=tuple(
            member_id
            for group_record in sufficient_groups
            for member_id in group_record.member_ids
        ),
        gated_sufficient_ids=tuple(gated_sufficient),
        final_sufficient_ids=tuple(final_sufficient),
        preserved_sufficient_ids=tuple(preserved),
        gate_dropped_sufficient_ids=tuple(gate_dropped),
        final_dropped_sufficient_ids=tuple(final_dropped),
        status=status,
        expected=tuple(probes),
    )


def _is_specific(term: str) -> bool:
    """ASCII terms carry proper nouns, constants, ports, paths and identifiers."""
    return term.isascii() and any(character.isalnum() for character in term)


def analyse_evidence(
    query: str,
    candidates: Sequence[MemoryRecord],
    params: RuleParams | None = None,
) -> EvidenceView:
    """Apply SER-1 to one query and its already-fetched candidate pool."""
    resolved = params if params is not None else RuleParams()
    terms = query_terms(query)
    candidate_list = list(candidates)

    if not terms:
        return EvidenceView(
            terms=(),
            empty_query_terms=True,
            candidate_count=len(candidate_list),
            raw_keyword_hit_count=0,
            keyword_hit_count=0,
            max_matched_terms=0,
            max_coverage=0.0,
            records=(),
            sufficient_record_ids=(),
            decision="refuse",
            decision_reason="empty_query_terms",
        )

    groups: dict[str, list[MemoryRecord]] = {}
    for record in candidate_list:
        groups.setdefault(normalise_content(record.content), []).append(record)

    evidence: list[CandidateEvidence] = []
    raw_hit_count = 0
    for records in groups.values():
        canonical = min(records, key=lambda item: item.record_id)
        _, matched = keyword_score(canonical.content, terms)
        matched_terms = tuple(matched)
        if matched_terms:
            raw_hit_count += len(records)
        specific_terms = tuple(term for term in matched_terms if _is_specific(term))
        coverage = len(matched_terms) / len(terms)
        sufficient = coverage >= resolved.coverage_threshold or (
            bool(specific_terms) and coverage >= resolved.coverage_floor
        )
        if coverage >= resolved.coverage_threshold:
            basis = "single_record_coverage"
        elif sufficient:
            basis = "specific_term"
        else:
            basis = "none"
        if matched_terms:
            evidence.append(
                CandidateEvidence(
                    record_id=canonical.record_id,
                    matched_terms=matched_terms,
                    specific_terms=specific_terms,
                    query_term_count=len(terms),
                    duplicate_count=len(records),
                    coverage=coverage,
                    sufficient=sufficient,
                    basis=basis,
                    record_ids=tuple(sorted(item.record_id for item in records)),
                )
            )

    evidence.sort(key=lambda item: (-item.coverage, -item.matched_term_count, item.record_id))
    sufficient_ids = tuple(item.record_id for item in evidence if item.sufficient)
    max_matched_terms = max((item.matched_term_count for item in evidence), default=0)
    max_coverage = max((item.coverage for item in evidence), default=0.0)

    if sufficient_ids:
        decision = "return"
        if any(item.basis == "single_record_coverage" for item in evidence):
            decision_reason = "single_record_coverage"
        else:
            decision_reason = "specific_term"
    elif evidence:
        decision = "refuse"
        decision_reason = "insufficient_evidence"
    else:
        decision = "refuse"
        decision_reason = "no_keyword_hits"

    return EvidenceView(
        terms=terms,
        empty_query_terms=False,
        candidate_count=len(candidate_list),
        raw_keyword_hit_count=raw_hit_count,
        keyword_hit_count=len(evidence),
        max_matched_terms=max_matched_terms,
        max_coverage=max_coverage,
        records=tuple(evidence),
        sufficient_record_ids=sufficient_ids,
        decision=decision,
        decision_reason=decision_reason,
    )


def should_return(group: str, view: EvidenceView) -> bool:
    """Return whether a comparison group keeps the baseline result for ``view``."""
    if group == GROUP_BASELINE:
        return True
    if group == GROUP_ZERO_KEYWORD:
        return not view.empty_query_terms and view.max_matched_terms > 0
    if group == GROUP_STRUCTURAL:
        return view.sufficient
    raise ValueError(f"unknown comparison group {group!r}")
