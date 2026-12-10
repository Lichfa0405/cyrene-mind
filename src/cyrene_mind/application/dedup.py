"""Content-hash pre-deduplication for candidate memories.

The module is a *decision* layer only: it reads a batch of ``MemoryRecord``
candidates and returns a ``DedupPlan`` saying which records to keep and which
to drop. It never touches a repository, never writes, and never changes a
record. Writing stays with ``MemoryApplicationService``; this layer is the
cheap filter that runs before an expensive write.

Why hash instead of comparing text: the same fact arrives repeatedly with
different spacing, punctuation width, or letter case, so the comparison key has
to be a normalised digest. The normalisation rules are a constant table
(``WIDTH_FOLD``, ``NUMERIC_PUNCTUATION``) so an auditor can read exactly what
counts as "same content" without reverse-engineering a regex.

Dedup rules (fixed, not configurable):

R1 same ``subject_id`` + same content hash + same ``kind`` -> keep one record.
R2 the survivor is the one with the higher importance, then the earlier
   ``created_at``, then the smaller ``record_id`` (deterministic tie-break).
R3 same hash but different ``kind`` -> *not* a duplicate: keep one record per
   kind and report the group as a conflict for the caller to look at.
R4 different ``subject_id`` -> never deduplicated. The same sentence said by
   two different subjects is two different facts.

Importance has no field on the frozen ``MemoryRecord`` DTO. The ranking weight
is therefore read from ``record.metadata[IMPORTANCE_METADATA_KEY]`` when that
entry is a finite number in ``[0, 1]``; otherwise ``record.confidence`` is used
as the documented proxy. Confidence is *not* importance (see
``docs/migration/03_两库映射与冲突清单.md`` C3), so the metadata key is the
supported way to pass a real importance score.
"""

from __future__ import annotations

import hashlib
import math
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from cyrene_mind.domain.models import MemoryKind, MemoryRecord

__all__ = [
    "DEFAULT_IMPORTANCE_KEY",
    "HASH_ALGORITHM",
    "NUMERIC_PUNCTUATION",
    "WIDTH_FOLD",
    "DedupConflict",
    "DedupPlan",
    "DedupPlanner",
    "DedupStats",
    "KindStats",
    "content_hash",
    "importance_of",
    "normalize_text",
]

HASH_ALGORITHM = "sha256"
"""Digest used by :func:`content_hash`. Named so a stored hash stays auditable."""

DEFAULT_IMPORTANCE_KEY = "importance"
"""``MemoryRecord.metadata`` key read as the importance score (rule R2)."""

# --- normalisation (rules live here, not inside the function body) ---------

WIDTH_FOLD: Mapping[str, str] = {
    # ASCII full-width block is folded separately (see ``_ASCII_FOLD``); this
    # table covers the CJK punctuation that is *not* in that block, so the
    # intent stays readable instead of hiding behind a code-point offset.
    "，": ",",
    "。": ".",
    "、": ",",
    "；": ";",
    "：": ":",
    "？": "?",
    "！": "!",
    "（": "(",
    "）": ")",
    "【": "[",
    "】": "]",
    "《": "<",
    "》": ">",
    "「": '"',
    "」": '"',
    "『": '"',
    "』": '"',
    "“": '"',
    "”": '"',
    "‘": "'",
    "’": "'",
    "—": "-",
    "–": "-",
    "～": "~",
    "／": "/",
    "＼": "\\",
    "％": "%",
    "＃": "#",
    "＠": "@",
    "＆": "&",
    "＊": "*",
    "＋": "+",
    "＝": "=",
    "＜": "<",
    "＞": ">",
    "｜": "|",
}

NUMERIC_PUNCTUATION = frozenset(".,:/-")
"""Punctuation kept when it sits between two digits (``3.14``, ``2026-12-04``)."""

_ELIDED_BETWEEN_LETTERS = frozenset("'")
"""Punctuation dropped without a space when it sits between two letters."""

_ASCII_FOLD: dict[int, str] = {ord(src): dst for src, dst in WIDTH_FOLD.items()}
# U+FF01..U+FF5E are the full-width twins of U+0021..U+007E; U+3000 is the
# ideographic space. Folding the whole block keeps full-width letters and digits
# consistent with their half-width forms.
_ASCII_FOLD.update({code: chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)})
_ASCII_FOLD[0x3000] = " "


def _collapse_whitespace(text: str) -> str:
    """Collapse every whitespace run to one ASCII space and trim the ends."""
    out: list[str] = []
    pending_space = False
    for char in text:
        if char.isspace():
            pending_space = True
            continue
        if pending_space and out:
            out.append(" ")
        pending_space = False
        out.append(char)
    return "".join(out)


def normalize_text(text: str) -> str:
    """Return the comparison form of ``text``.

    Steps, in order: case folding, width folding (constant tables), whitespace
    collapsing, punctuation removal, whitespace collapsing again. Punctuation
    becomes a space so that ``"Hello, world!"`` and ``"hello world"`` converge;
    punctuation between two digits survives so ``"3.14"`` does not collide with
    ``"314"``.
    """
    folded = _collapse_whitespace(text.casefold().translate(_ASCII_FOLD))
    pieces: list[str] = []
    for index, char in enumerate(folded):
        if not unicodedata.category(char).startswith("P"):
            pieces.append(char)
            continue
        previous = folded[index - 1] if index else ""
        following = folded[index + 1] if index + 1 < len(folded) else ""
        if char in NUMERIC_PUNCTUATION and previous.isdigit() and following.isdigit():
            pieces.append(char)
        elif char in _ELIDED_BETWEEN_LETTERS and previous.isalpha() and following.isalpha():
            continue
        else:
            pieces.append(" ")
    return _collapse_whitespace("".join(pieces))


def content_hash(text: str) -> str:
    """Return the hex ``sha256`` digest of the normalised ``text``."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


# --- planning --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class KindStats:
    """Per-``kind`` counters behind a :class:`DedupStats` total."""

    input_count: int
    kept: int
    dropped: int


@dataclass(frozen=True, slots=True)
class DedupStats:
    """Batch-level counters: how much came in, stayed, and was reported."""

    input_count: int = 0
    kept: int = 0
    dropped: int = 0
    conflicts: int = 0
    by_kind: Mapping[MemoryKind, KindStats] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DedupConflict:
    """A ``(subject_id, hash)`` group whose members disagree on ``kind``.

    Rule R3 keeps these records; the conflict exists so the caller can see that
    one piece of text is being stored under several kinds instead of silently
    assuming a duplicate.
    """

    subject_id: str
    content_hash: str
    kinds: tuple[MemoryKind, ...]
    record_ids: tuple[str, ...]
    reason: str = "kind-mismatch"


@dataclass(frozen=True, slots=True)
class DedupPlan:
    """Outcome of one planning pass. ``keep`` + ``drop`` covers the whole batch."""

    keep: tuple[MemoryRecord, ...] = ()
    drop: tuple[MemoryRecord, ...] = ()
    conflicts: tuple[DedupConflict, ...] = ()
    stats: DedupStats = field(default_factory=DedupStats)


def importance_of(record: MemoryRecord) -> float:
    """Return the ranking weight for ``record`` (rule R2).

    Reads ``metadata["importance"]`` when it is a finite number in ``[0, 1]``,
    otherwise falls back to ``confidence`` because the DTO has no importance
    field. Out-of-range values are not trusted; they fall back too, so a bad
    metadata write cannot dominate a batch.
    """
    raw: Any = record.metadata.get(DEFAULT_IMPORTANCE_KEY)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return record.confidence
    value = float(raw)
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        return record.confidence
    return value


def _survivor_key(record: MemoryRecord) -> tuple[float, datetime, str]:
    """Sort key picking the survivor: higher importance, earlier, then id."""
    return (-importance_of(record), record.created_at, record.record_id)


class DedupPlanner:
    """Plan content-hash pre-deduplication over one batch of records.

    The planner is stateless and pure: same batch in, same plan out, no I/O.
    """

    def plan(self, records: Sequence[MemoryRecord]) -> DedupPlan:
        """Return the keep/drop/conflict decision for ``records``.

        ``keep`` and ``drop`` preserve the input order, so a caller can zip the
        plan back onto its own batch without re-sorting.
        """
        hashed = [(record, content_hash(record.content)) for record in records]
        groups: dict[tuple[str, str], list[int]] = {}
        for index, (record, digest) in enumerate(hashed):
            groups.setdefault((record.subject_id, digest), []).append(index)

        kept_indexes: list[int] = []
        dropped_indexes: list[int] = []
        conflicts: list[DedupConflict] = []

        for (subject_id, digest), indexes in groups.items():
            by_kind: dict[MemoryKind, list[int]] = {}
            for index in indexes:
                by_kind.setdefault(hashed[index][0].kind, []).append(index)

            for kind_indexes in by_kind.values():
                survivor = min(
                    kind_indexes, key=lambda index: _survivor_key(hashed[index][0])
                )
                kept_indexes.append(survivor)
                dropped_indexes.extend(index for index in kind_indexes if index != survivor)

            if len(by_kind) > 1:
                conflicts.append(
                    DedupConflict(
                        subject_id=subject_id,
                        content_hash=digest,
                        kinds=tuple(sorted(by_kind, key=lambda kind: kind.value)),
                        record_ids=tuple(hashed[index][0].record_id for index in indexes),
                    )
                )

        keep = tuple(hashed[index][0] for index in sorted(kept_indexes))
        drop = tuple(hashed[index][0] for index in sorted(dropped_indexes))

        return DedupPlan(
            keep=keep,
            drop=drop,
            conflicts=tuple(conflicts),
            stats=self._stats(records, keep, drop, len(conflicts)),
        )

    @staticmethod
    def _stats(
        records: Sequence[MemoryRecord],
        keep: Sequence[MemoryRecord],
        drop: Sequence[MemoryRecord],
        conflicts: int,
    ) -> DedupStats:
        totals: dict[MemoryKind, list[int]] = {}

        def bump(kind: MemoryKind, position: int) -> None:
            counters = totals.setdefault(kind, [0, 0, 0])
            counters[position] += 1

        for record in records:
            bump(record.kind, 0)
        for record in keep:
            bump(record.kind, 1)
        for record in drop:
            bump(record.kind, 2)

        return DedupStats(
            input_count=len(records),
            kept=len(keep),
            dropped=len(drop),
            conflicts=conflicts,
            by_kind={
                kind: KindStats(input_count=counters[0], kept=counters[1], dropped=counters[2])
                for kind, counters in sorted(totals.items(), key=lambda item: item[0].value)
            },
        )
