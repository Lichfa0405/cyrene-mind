"""Offline projection of normalized L0 profile rows into versioned snapshots.

Input is the neutral JSONL shape produced by ``tools/s3_22_extract.py``: one
row per source record carrying ``source_table``, ``source_pk``, ``user_id``,
``category``, ``key``, ``content``/``value``, ``created_at`` and ``updated_at``.
The extractor maps the plugin's ``value`` column to ``content``; hand-written
fixtures may use ``value``. Both are accepted, but if both are present and
disagree the row is rejected instead of picking one silently.

The work is split in two:

* this module is pure -- validation, grouping, ordering and conflict detection;
* the caller (``tools/l0_profile_projection.py``) owns the SQLite transaction.

Snapshot shape
--------------
``ProfileSnapshot.attributes`` keeps the flat ``{key: value}`` contract used by
legacy snapshots. A projected entry is a self-describing value::

    {
      "tone": {
        "schema": "l0-profile-entry/v1",
        "key": "tone",
        "category": "preference",
        "value": "concise",
        "source_table": "l0_profile",
        "source_pk": "130",
        "updated_at": "2026-10-23T12:00:00Z"
      }
    }

The attribute map key is the bare ``key`` for a legacy/no-category entry and
``category:key`` when a category is present, because the plugin's identity key
includes the category. A value without the ``schema`` marker is a legacy scalar
and is read exactly as stored.

Bridging a legacy bare key
--------------------------
A legacy snapshot has no category. When a categorized row arrives for the same
bare key and no ``category:key`` entry exists yet, the projection bridges it
explicitly instead of creating a second active value:

* the same value plus a verifiable ``updated_at`` promotes the legacy entry to
  ``category:key``; the old snapshot version stays readable in history;
* the same value without a timestamp keeps the legacy entry unchanged;
* a different value is a conflict, because the legacy value has no timestamp to
  prove ordering;
* if the bare key could belong to more than one category (multiple categories
  claim it in the batch, or another category already has ``category:key``), the
  bridge is ambiguous and every claim is a conflict.

Legacy values are never silently replaced or guessed.

Ordering rules
--------------
For one logical entry ``(subject_id, category, key)``:

* the latest verifiable ``updated_at`` wins;
* the same ``updated_at`` with different values is an identity conflict;
* a missing ``updated_at`` with a different value is an unorderable conflict;
* a stored legacy value has no timestamp, so a differing incoming value is an
  unorderable conflict as well; the only legacy upgrade allowed is the same
  value under an unambiguous category with a verifiable time;
* observing the same value at a later ``updated_at`` refreshes the entry's
  evidence time, so a late different value between the two observations is
  rejected as stale instead of overwriting the current value;
* a later run that only repeats already-stored values changes nothing, so both
  the snapshot version and the row count stay flat.

A conflict is reported, never written. Other keys in the same batch are still
allowed to advance, and one subject's projection is one transaction, so a
failing write leaves that subject exactly as it was.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from cyrene_mind.domain.models import ProfileSnapshot

__all__ = [
    "ENTRY_SCHEMA",
    "FindingKind",
    "L0ProfileRow",
    "ProfileProjectionError",
    "ProfileSnapshotStore",
    "ProjectionFinding",
    "ProjectionInputError",
    "ProjectionReport",
    "SubjectProjection",
    "apply_subject",
    "merge_subject",
    "parse_row",
    "parse_source_timestamp",
    "plan_subject",
]

#: Marker that tells a projected entry apart from a legacy scalar value.
ENTRY_SCHEMA = "l0-profile-entry/v1"

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class ProfileProjectionError(ValueError):
    """Base class for projection input errors with locatable context."""

    def __init__(
        self,
        message: str,
        *,
        subject_id: str | None = None,
        key: str | None = None,
        source_table: str | None = None,
        source_pk: str | None = None,
        line_no: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.subject_id = subject_id
        self.key = key
        self.source_table = source_table
        self.source_pk = source_pk
        self.line_no = line_no


ProjectionInputError = ProfileProjectionError


class FindingKind(StrEnum):
    """Outcome of one logical entry in a projection pass."""

    ADDED = "added"
    UPDATED = "updated"
    OBSERVED = "observed"
    """Same value seen at a later ``updated_at``; the entry was refreshed."""

    PROMOTED = "promoted"
    """A legacy bare key was upgraded to ``category:key`` with the same value."""

    UNCHANGED = "unchanged"
    STALE = "stale"
    CONFLICT = "conflict"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ProjectionFinding:
    """One locatable outcome, suitable for a CLI or JSON report."""

    subject_id: str | None
    key: str | None
    kind: FindingKind
    detail: str
    category: str | None = None
    source_table: str | None = None
    source_pk: str | None = None
    line_no: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "subject_id": self.subject_id,
            "category": self.category,
            "key": self.key,
            "kind": self.kind.value,
            "detail": self.detail,
            "source_table": self.source_table,
            "source_pk": self.source_pk,
            "line_no": self.line_no,
        }


@dataclass(frozen=True, slots=True)
class L0ProfileRow:
    """One validated L0 source row, normalized for projection."""

    subject_id: str
    key: str
    value: str
    category: str | None
    source_table: str
    source_pk: str
    updated_at: datetime | None
    line_no: int = 0


@dataclass(frozen=True, slots=True)
class _StoredEntry:
    """What an existing attribute value means for ordering."""

    value: object
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class SubjectProjection:
    """Merged result for one subject.

    ``new_version`` is ``None`` when the input adds nothing, which is the
    signal that no snapshot row must be written.
    """

    subject_id: str
    base_version: int
    new_version: int | None
    updated_at: datetime
    attributes: dict[str, object]
    findings: tuple[ProjectionFinding, ...]

    @property
    def changed(self) -> bool:
        return self.new_version is not None

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for finding in self.findings:
            name = finding.kind.value
            counts[name] = counts.get(name, 0) + 1
        return counts


@dataclass(frozen=True, slots=True)
class ProjectionReport:
    """All subject results plus the rows that never reached a subject."""

    subjects: tuple[SubjectProjection, ...] = ()
    errors: tuple[ProjectionFinding, ...] = ()

    @property
    def has_conflicts(self) -> bool:
        for subject in self.subjects:
            if any(f.kind is FindingKind.CONFLICT for f in subject.findings):
                return True
        return bool(self.errors)

    @property
    def has_errors(self) -> bool:
        if self.errors:
            return True
        return any(
            f.kind is FindingKind.ERROR
            for subject in self.subjects
            for f in subject.findings
        )


class ProfileSnapshotStore(Protocol):
    """The subset of the store that a projection needs.

    ``SQLiteStore`` satisfies this structurally; keeping the Protocol local
    avoids widening the frozen v1 Ports with an offline-only writer.
    """

    def get_profile(self, subject_id: str) -> ProfileSnapshot | None: ...

    def save_profile(self, snapshot: ProfileSnapshot) -> None: ...

    def transaction(self) -> AbstractContextManager[None]: ...

    def close(self) -> None: ...


# --- input parsing ---------------------------------------------------------


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _first_text(row: Mapping[str, object], names: Sequence[str]) -> str | None:
    for name in names:
        text = _text(row.get(name))
        if text is not None:
            return text
    return None


def _epoch_seconds(number: float) -> float:
    """Disambiguate seconds from millisecond/microsecond integers.

    The legacy ``l0_profile.updated_at`` column stores Unix time as REAL, but
    historical imports also contain integer microsecond values. Treating those
    as seconds would land the update tens of thousands of years in the future
    and make every later revision look stale.
    """

    magnitude = abs(number)
    if magnitude >= 1e14:
        return number / 1_000_000
    if magnitude >= 1e11:
        return number / 1_000
    return number


def parse_source_timestamp(value: object) -> datetime | None:
    """Parse epoch seconds/millis/micros or ISO8601 into aware UTC.

    ``None``/blank means "no verifiable time" and returns ``None``. Anything
    that looks like a timestamp but cannot be parsed raises ``ValueError`` so
    the caller can report it instead of inventing an ordering.
    """

    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"updated_at must be a timestamp, got {value!r}")
    if isinstance(value, int | float):
        return _from_epoch(float(value))

    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        number = None
    if number is not None:
        if not math.isfinite(number):
            raise ValueError(f"updated_at is not finite: {value!r}")
        return _from_epoch(number)

    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"updated_at is not a timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _from_epoch(number: float) -> datetime:
    if not math.isfinite(number):
        raise ValueError("updated_at is not finite")
    try:
        return datetime.fromtimestamp(_epoch_seconds(number), UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError(f"updated_at is out of range: {number!r}") from exc


def parse_row(
    raw: Mapping[str, object],
    *,
    line_no: int,
    source_table: str,
) -> L0ProfileRow:
    """Validate one JSONL row against the declared input source.

    The ticket limits the first delivery to one explicit source, so a row from
    another table is rejected loudly rather than mixed in silently.
    """

    subject_id = _first_text(raw, ("subject_id", "user_id"))
    actual_table = _text(raw.get("source_table"))
    key = _text(raw.get("key"))
    source_pk = _first_text(raw, ("source_pk", "id"))

    if subject_id is None:
        raise ProfileProjectionError(
            "missing subject_id/user_id",
            subject_id=subject_id,
            key=key,
            source_table=actual_table,
            source_pk=source_pk,
            line_no=line_no,
        )
    if actual_table != source_table:
        raise ProfileProjectionError(
            f"unexpected source_table {actual_table!r}, expected {source_table!r}",
            subject_id=subject_id,
            key=key,
            source_table=actual_table,
            source_pk=source_pk,
            line_no=line_no,
        )
    if key is None:
        raise ProfileProjectionError(
            "missing key",
            subject_id=subject_id,
            key=key,
            source_table=actual_table,
            source_pk=source_pk,
            line_no=line_no,
        )
    if source_pk is None:
        raise ProfileProjectionError(
            "missing source_pk/id",
            subject_id=subject_id,
            key=key,
            source_table=actual_table,
            source_pk=source_pk,
            line_no=line_no,
        )

    # The S3-22 extractor maps the plugin's ``value`` column to ``content``;
    # hand-written fixtures may use ``value``. Accept either, but never let two
    # disagreeing copies choose a winner silently.
    value_text = _text(raw.get("value"))
    content_text = _text(raw.get("content"))
    if (
        value_text is not None
        and content_text is not None
        and value_text != content_text
    ):
        raise ProfileProjectionError(
            f"value and content disagree: {value_text!r} != {content_text!r}",
            subject_id=subject_id,
            key=key,
            source_table=actual_table,
            source_pk=source_pk,
            line_no=line_no,
        )
    value = value_text if value_text is not None else content_text
    if value is None:
        raise ProfileProjectionError(
            "missing value/content",
            subject_id=subject_id,
            key=key,
            source_table=actual_table,
            source_pk=source_pk,
            line_no=line_no,
        )

    try:
        updated_at = parse_source_timestamp(raw.get("updated_at"))
    except ValueError as exc:
        raise ProfileProjectionError(
            str(exc),
            subject_id=subject_id,
            key=key,
            source_table=actual_table,
            source_pk=source_pk,
            line_no=line_no,
        ) from exc

    return L0ProfileRow(
        subject_id=subject_id,
        key=key,
        value=value,
        category=_text(raw.get("category")),
        source_table=actual_table,
        source_pk=source_pk,
        updated_at=updated_at,
        line_no=line_no,
    )


# --- merge -----------------------------------------------------------------


def _logical_key(category: str | None, key: str) -> str:
    """Snapshot attribute key for one logical entry.

    The plugin's identity key includes ``category``, so ``(preference, tone)``
    and ``(identity, tone)`` are distinct entries. Legacy snapshots have no
    category and stay addressable by the bare key (``category is None``).
    """

    return key if category is None else f"{category}:{key}"


def _entry_payload(row: L0ProfileRow) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema": ENTRY_SCHEMA,
        "key": row.key,
        "value": row.value,
        "source_table": row.source_table,
        "source_pk": row.source_pk,
    }
    if row.category is not None:
        payload["category"] = row.category
    if row.updated_at is not None:
        payload["updated_at"] = _utc_text(row.updated_at)
    return payload


def _utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _projected_entry(raw: object) -> Mapping[str, object] | None:
    """Return the projected-entry mapping, or ``None`` for a legacy value."""

    if isinstance(raw, Mapping) and raw.get("schema") == ENTRY_SCHEMA:
        return raw
    return None


def _stored_entry(raw: object) -> _StoredEntry:
    entry = _projected_entry(raw)
    if entry is not None:
        value = entry.get("value")
        try:
            updated_at = parse_source_timestamp(entry.get("updated_at"))
        except ValueError:
            updated_at = None
        return _StoredEntry(value=value, updated_at=updated_at)
    # A legacy scalar (or a foreign dict) has no verifiable timestamp.
    return _StoredEntry(value=raw, updated_at=None)


def _sort_key(row: L0ProfileRow) -> tuple[int, datetime, str, int]:
    has_time = 1 if row.updated_at is not None else 0
    return (
        has_time,
        row.updated_at or _EPOCH,
        row.source_pk,
        row.line_no,
    )


def _conflict_for_group(
    subject_id: str,
    key: str,
    category: str | None,
    group: Sequence[L0ProfileRow],
) -> ProjectionFinding | None:
    """Report same-time or missing-time value disagreement for one key."""

    by_time: dict[datetime | None, list[L0ProfileRow]] = {}
    for row in group:
        by_time.setdefault(row.updated_at, []).append(row)

    same_time = {
        instant: rows
        for instant, rows in by_time.items()
        if len({row.value for row in rows}) > 1
    }
    if same_time:
        parts = []
        for instant, rows in sorted(
            same_time.items(), key=lambda item: (item[0] is None, item[0] or _EPOCH)
        ):
            rendered = ", ".join(
                f"source_pk={row.source_pk} value={row.value!r}" for row in rows
            )
            label = "no-time" if instant is None else _utc_text(instant)
            parts.append(f"{label}: {rendered}")
        return _finding(
            subject_id,
            key,
            category,
            FindingKind.CONFLICT,
            "identity conflict: same updated_at with different values ("
            + "; ".join(parts)
            + ")",
            group,
        )

    values = {row.value for row in group}
    if len(values) > 1 and any(row.updated_at is None for row in group):
        rendered = ", ".join(
            f"source_pk={row.source_pk} value={row.value!r}" for row in group
        )
        return _finding(
            subject_id,
            key,
            category,
            FindingKind.CONFLICT,
            f"identity conflict: updated_at missing while values differ ({rendered})",
            group,
        )
    return None


def _finding(
    subject_id: str | None,
    key: str | None,
    category: str | None,
    kind: FindingKind,
    detail: str,
    group: Sequence[L0ProfileRow] = (),
) -> ProjectionFinding:
    first = group[0] if group else None
    return ProjectionFinding(
        subject_id=subject_id,
        key=key,
        category=category,
        kind=kind,
        detail=detail,
        source_table=first.source_table if first is not None else None,
        source_pk=first.source_pk if first is not None else None,
        line_no=first.line_no if first is not None else None,
    )


def _latest_entry_time(
    attributes: Mapping[str, object], fallback: datetime | None
) -> datetime:
    times: list[datetime] = []
    if fallback is not None:
        times.append(fallback)
    for raw in attributes.values():
        stored = _stored_entry(raw)
        if stored.updated_at is not None:
            times.append(stored.updated_at)
    return max(times) if times else _EPOCH


def merge_subject(
    current: ProfileSnapshot | None,
    rows: Sequence[L0ProfileRow],
) -> SubjectProjection:
    """Fold ``rows`` into the current snapshot without writing anything."""

    subject_id = rows[0].subject_id if rows else (current.subject_id if current else "")
    base_version = current.version if current is not None else 0
    base_updated = current.updated_at if current is not None else None
    attributes: dict[str, object] = dict(current.attributes) if current is not None else {}

    findings: list[ProjectionFinding] = []
    changed = False

    grouped: dict[str, list[L0ProfileRow]] = {}
    for row in rows:
        grouped.setdefault(_logical_key(row.category, row.key), []).append(row)

    # Categories that could own a legacy bare key: every category in this batch
    # plus every category already projected for the same raw key. More than one
    # means the legacy entry cannot be mapped without guessing.
    claims_by_raw_key: dict[str, set[str]] = {}
    for row in rows:
        if row.category is not None:
            claims_by_raw_key.setdefault(row.key, set()).add(row.category)
    existing_categories_by_raw: dict[str, set[str]] = {}
    for raw in attributes.values():
        entry = _projected_entry(raw)
        if entry is None:
            continue
        entry_category = entry.get("category")
        entry_key = entry.get("key")
        if isinstance(entry_category, str) and isinstance(entry_key, str):
            existing_categories_by_raw.setdefault(entry_key, set()).add(entry_category)

    for logical_key in sorted(grouped):
        group = sorted(grouped[logical_key], key=_sort_key)
        key = group[0].key
        category = group[0].category
        conflict = _conflict_for_group(subject_id, key, category, group)
        if conflict is not None:
            findings.append(conflict)
            continue

        candidate = group[-1]
        stored_raw = attributes.get(logical_key)

        if stored_raw is None and category is not None:
            legacy_raw = attributes.get(key)
            if legacy_raw is not None and _projected_entry(legacy_raw) is None:
                categories = claims_by_raw_key.get(key, set()) | existing_categories_by_raw.get(
                    key, set()
                )
                if len(categories) > 1:
                    findings.append(
                        _finding(
                            subject_id,
                            key,
                            category,
                            FindingKind.CONFLICT,
                            f"legacy flat key {key!r} cannot be uniquely mapped to "
                            f"category {category!r}; also claimed by "
                            f"{', '.join(sorted(categories - {category}))}; not written",
                            group,
                        )
                    )
                    continue

                legacy = _stored_entry(legacy_raw)
                if legacy.value != candidate.value:
                    findings.append(
                        _finding(
                            subject_id,
                            key,
                            category,
                            FindingKind.CONFLICT,
                            f"legacy flat key {key!r} has no updated_at; cannot prove "
                            f"{candidate.value!r} replaces {legacy.value!r}; not written",
                            group,
                        )
                    )
                    continue
                if candidate.updated_at is None:
                    findings.append(
                        _finding(
                            subject_id,
                            key,
                            category,
                            FindingKind.UNCHANGED,
                            f"legacy flat key {key!r} matches but has no updated_at; "
                            "kept as legacy",
                            group,
                        )
                    )
                    continue

                attributes.pop(key, None)
                attributes[logical_key] = _entry_payload(candidate)
                findings.append(
                    _finding(
                        subject_id,
                        key,
                        category,
                        FindingKind.PROMOTED,
                        f"legacy flat key {key!r} promoted to {logical_key!r} with the "
                        "same value; the old snapshot version remains in history",
                        group,
                    )
                )
                changed = True
                continue

        if stored_raw is None:
            if candidate.updated_at is None:
                findings.append(
                    _finding(
                        subject_id,
                        key,
                        category,
                        FindingKind.ERROR,
                        "new entry has no updated_at; cannot record a verifiable time",
                        group,
                    )
                )
                continue
            attributes[logical_key] = _entry_payload(candidate)
            findings.append(
                _finding(
                    subject_id, key, category, FindingKind.ADDED, "new entry", group
                )
            )
            changed = True
            continue

        stored = _stored_entry(stored_raw)
        if stored.value == candidate.value:
            # A later observation of the same value advances the entry's
            # evidence time, so a late different value between the two
            # observations is correctly rejected as stale.
            if (
                candidate.updated_at is not None
                and stored.updated_at is not None
                and candidate.updated_at > stored.updated_at
            ):
                attributes[logical_key] = _entry_payload(candidate)
                findings.append(
                    _finding(
                        subject_id,
                        key,
                        category,
                        FindingKind.OBSERVED,
                        f"same value observed later at {_utc_text(candidate.updated_at)}; "
                        "observation time refreshed",
                        group,
                    )
                )
                changed = True
            else:
                findings.append(
                    _finding(
                        subject_id,
                        key,
                        category,
                        FindingKind.UNCHANGED,
                        "value already present; no version change",
                        group,
                    )
                )
            continue

        if candidate.updated_at is None:
            findings.append(
                _finding(
                    subject_id,
                    key,
                    category,
                    FindingKind.CONFLICT,
                    "updated_at missing while value differs; not written",
                    group,
                )
            )
            continue
        if stored.updated_at is None:
            findings.append(
                _finding(
                    subject_id,
                    key,
                    category,
                    FindingKind.CONFLICT,
                    "stored entry has no updated_at; cannot prove the incoming "
                    "value is newer; not written",
                    group,
                )
            )
            continue
        if candidate.updated_at == stored.updated_at:
            findings.append(
                _finding(
                    subject_id,
                    key,
                    category,
                    FindingKind.CONFLICT,
                    "same updated_at with a different value; not written",
                    group,
                )
            )
            continue
        if candidate.updated_at < stored.updated_at:
            findings.append(
                _finding(
                    subject_id,
                    key,
                    category,
                    FindingKind.STALE,
                    f"incoming updated_at {_utc_text(candidate.updated_at)} is older "
                    f"than stored {_utc_text(stored.updated_at)}; kept current",
                    group,
                )
            )
            continue

        attributes[logical_key] = _entry_payload(candidate)
        findings.append(
            _finding(
                subject_id,
                key,
                category,
                FindingKind.UPDATED,
                f"revision {_utc_text(candidate.updated_at)} supersedes stored entry",
                group,
            )
        )
        changed = True

    new_version = base_version + 1 if changed else None
    updated_at = _latest_entry_time(attributes, base_updated)
    return SubjectProjection(
        subject_id=subject_id,
        base_version=base_version,
        new_version=new_version,
        updated_at=updated_at,
        attributes=attributes,
        findings=tuple(findings),
    )


# --- application to a store ------------------------------------------------


def plan_subject(
    store: ProfileSnapshotStore,
    subject_id: str,
    rows: Sequence[L0ProfileRow],
) -> SubjectProjection:
    """Read the latest snapshot and compute the projection without writing."""

    return merge_subject(store.get_profile(subject_id), rows)


def apply_subject(
    store: ProfileSnapshotStore,
    subject_id: str,
    rows: Sequence[L0ProfileRow],
) -> SubjectProjection:
    """Compute and persist one subject's projection in one transaction.

    The read-modify-write is wrapped in ``BEGIN IMMEDIATE`` by the store, and
    ``save_profile`` refuses to overwrite the same ``(subject, version)`` with a
    different payload. Together they keep re-runs and concurrent writers from
    silently replacing a snapshot.
    """

    with store.transaction():
        current = store.get_profile(subject_id)
        result = merge_subject(current, rows)
        if result.new_version is not None:
            store.save_profile(
                ProfileSnapshot(
                    subject_id=subject_id,
                    version=result.new_version,
                    attributes=result.attributes,
                    updated_at=result.updated_at,
                )
            )
        return result
