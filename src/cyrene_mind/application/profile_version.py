"""Per-attribute version stamps for ``ProfileSnapshot`` writes.

``ProfileSnapshot`` is read-modify-write: a caller reads ``attributes``, edits a
field and writes the whole map back. Two writers (say the chat thread and the
offline consolidation pass) touching different fields therefore silently
overwrite each other, because the map itself carries no version.

This module adds the missing piece without changing the frozen DTOs or the
ports. ``attributes`` is wrapped as ``{key: (value, version, updated_at)}``:

* :meth:`VersionedAttributes.stamp` increments one key's version on write;
* :func:`detect_conflict` compares the caller's expected versions with the
  stored ones and reports ``stale_write`` / ``unknown_key`` instead of raising,
  leaving the reaction to the caller;
* :func:`merge` folds a write in key by key (higher version wins, then the later
  ``updated_at``) and never replaces the whole map: a key nobody mentioned is
  kept exactly as it was;
* :func:`describe` renders a report as one line for logs.

Everything here is pure: no I/O, no clock, no repository. ``now`` is supplied by
the caller, so a result is reproducible from its arguments. Version numbers are
per key and start at 1 on the first :meth:`VersionedAttributes.stamp`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, NamedTuple

__all__ = [
    "ConflictKind",
    "ConflictReport",
    "ProfileConflict",
    "VersionedAttributes",
    "VersionedEntry",
    "detect_conflict",
    "describe",
    "merge",
]


class VersionedEntry(NamedTuple):
    """One attribute value together with its per-key version and write time.

    A ``NamedTuple`` so the stored shape is literally the documented
    ``(value, version, updated_at)`` triple, while call sites can still read
    ``entry.version`` instead of a positional ``entry[1]``.
    """

    value: Any
    version: int
    updated_at: datetime


class ConflictKind(StrEnum):
    """Why an expected version does not match the stored one."""

    STALE_WRITE = "stale_write"
    """The key exists, but the stored version is not the expected one.

    In the normal monotonic case the stored version has moved ahead of the
    caller's expectation, so writing back would drop a newer value.
    """

    UNKNOWN_KEY = "unknown_key"
    """The caller expected a version for a key that does not exist."""


@dataclass(frozen=True, slots=True)
class ProfileConflict:
    """One mismatch between an expected version and the stored version."""

    key: str
    kind: ConflictKind
    expected_version: int
    actual_version: int | None


@dataclass(frozen=True, slots=True)
class ConflictReport:
    """Result of one :func:`detect_conflict` pass.

    ``conflicts`` lists every mismatch; ``safe_keys`` lists the expected keys
    whose versions matched. A report is data, never an exception: the caller
    decides whether to abort, retry or merge.
    """

    conflicts: tuple[ProfileConflict, ...] = ()
    safe_keys: tuple[str, ...] = ()

    @property
    def has_conflicts(self) -> bool:
        return bool(self.conflicts)


@dataclass(frozen=True, slots=True)
class VersionedAttributes:
    """A profile attribute map with a version and timestamp per key."""

    entries: Mapping[str, VersionedEntry] = field(default_factory=dict)

    @classmethod
    def from_attributes(
        cls,
        attributes: Mapping[str, Any],
        *,
        version: int = 1,
        now: datetime,
    ) -> VersionedAttributes:
        """Wrap a plain ``attributes`` map at one common version and time."""
        return cls(
            {
                key: VersionedEntry(value=value, version=version, updated_at=now)
                for key, value in attributes.items()
            }
        )

    def stamp(self, key: str, value: Any, now: datetime) -> VersionedAttributes:
        """Return a copy with ``key`` written at version ``current + 1``.

        A key that did not exist yet starts at version 1. Other keys are left
        untouched, and the receiver is never mutated.
        """
        current = self.entries.get(key)
        version = 1 if current is None else current.version + 1
        entries = dict(self.entries)
        entries[key] = VersionedEntry(value=value, version=version, updated_at=now)
        return VersionedAttributes(entries=entries)

    def version_of(self, key: str) -> int | None:
        """Return the stored version of ``key``, or ``None`` if absent."""
        entry = self.entries.get(key)
        return None if entry is None else entry.version


def detect_conflict(
    current: VersionedAttributes,
    expected_versions: Mapping[str, int],
) -> ConflictReport:
    """Compare the caller's expected versions with the stored ones.

    ``expected_versions`` is what the caller believes it read. A key that is
    absent from ``current`` is reported as ``unknown_key``; a key whose stored
    version differs is reported as ``stale_write``. Both lists are sorted by
    key, so the report and :func:`describe` are stable across runs.

    This function never raises for a mismatch; the caller decides how to react.
    """
    conflicts: list[ProfileConflict] = []
    safe_keys: list[str] = []

    for key in sorted(expected_versions):
        expected = expected_versions[key]
        entry = current.entries.get(key)
        if entry is None:
            conflicts.append(
                ProfileConflict(
                    key=key,
                    kind=ConflictKind.UNKNOWN_KEY,
                    expected_version=expected,
                    actual_version=None,
                )
            )
        elif entry.version != expected:
            conflicts.append(
                ProfileConflict(
                    key=key,
                    kind=ConflictKind.STALE_WRITE,
                    expected_version=expected,
                    actual_version=entry.version,
                )
            )
        else:
            safe_keys.append(key)

    return ConflictReport(conflicts=tuple(conflicts), safe_keys=tuple(safe_keys))


def merge(
    current: VersionedAttributes,
    incoming: VersionedAttributes,
    now: datetime,
) -> VersionedAttributes:
    """Fold ``incoming`` into ``current`` key by key and return the result.

    Per key: the higher version wins; on equal versions the later
    ``updated_at`` wins; when both agree the original entry is kept, which
    makes a repeated merge idempotent. Keys absent from ``incoming`` are copied
    from ``current`` unchanged — the merge is never a whole-table overwrite.
    Keys only in ``incoming`` are added as they are.

    ``now`` is the caller-supplied merge instant. It is deliberately not used
    to re-stamp winning entries: rewriting ``updated_at`` would make the same
    merge produce a different result each time.
    """
    del now  # The document is the contract; entries carry their own timestamps.

    entries = dict(current.entries)
    for key, incoming_entry in incoming.entries.items():
        current_entry = entries.get(key)
        if current_entry is None:
            entries[key] = incoming_entry
            continue
        if incoming_entry.version > current_entry.version:
            entries[key] = incoming_entry
        elif (
            incoming_entry.version == current_entry.version
            and incoming_entry.updated_at > current_entry.updated_at
        ):
            entries[key] = incoming_entry
        # Otherwise keep ``current``: its version is newer, or the entries agree
        # and the original value must survive (idempotency).

    return VersionedAttributes(entries=entries)


def describe(report: ConflictReport) -> str:
    """Render ``report`` as one human-readable line for logs (never multiline)."""
    if not report.conflicts:
        return (
            f"profile versions consistent: {len(report.safe_keys)} key(s) verified, "
            "no conflicts"
        )

    parts = ", ".join(
        f"{conflict.key}={conflict.kind.value}"
        f"(expected v{conflict.expected_version}, "
        f"actual {'missing' if conflict.actual_version is None else f'v{conflict.actual_version}'})"
        for conflict in report.conflicts
    )
    safe = ", ".join(report.safe_keys) if report.safe_keys else "none"
    return (
        f"profile version conflicts: {len(report.conflicts)} of "
        f"{len(report.conflicts) + len(report.safe_keys)} key(s): {parts}; safe: {safe}"
    )
