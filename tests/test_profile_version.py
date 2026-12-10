"""Tests for per-attribute version conflict detection (``application/profile_version.py``).

The suite locks the contract from the dispatch note: a lagging expected version
is a ``stale_write``, an expected key that is not stored is an ``unknown_key``,
matching versions are clean, ``stamp`` increments monotonically, ``merge`` is
per-key and never a whole-table overwrite, and ``describe`` always returns one
line.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from cyrene_mind.application.profile_version import (
    ConflictKind,
    ConflictReport,
    VersionedAttributes,
    VersionedEntry,
    describe,
    detect_conflict,
    merge,
)

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
EARLIER = NOW - timedelta(hours=1)


def _attrs(
    values: dict[str, tuple[Any, int, datetime]],
) -> VersionedAttributes:
    """Build ``VersionedAttributes`` from ``{key: (value, version, updated_at)}``."""
    return VersionedAttributes(
        {
            key: VersionedEntry(value=value, version=version, updated_at=updated_at)
            for key, (value, version, updated_at) in values.items()
        }
    )


# --- stamp -----------------------------------------------------------------


def test_stamp_first_write_starts_at_version_one() -> None:
    attrs = VersionedAttributes().stamp("tone", "concise", NOW)

    assert attrs.entries["tone"] == VersionedEntry("concise", 1, NOW)


def test_stamp_same_key_increments_version() -> None:
    attrs = VersionedAttributes()
    versions: list[int] = []
    for step in range(3):
        attrs = attrs.stamp("tone", f"value-{step}", NOW + timedelta(minutes=step))
        versions.append(attrs.entries["tone"].version)

    assert versions == [1, 2, 3]
    assert attrs.entries["tone"].value == "value-2"
    assert attrs.entries["tone"].updated_at == NOW + timedelta(minutes=2)


def test_stamp_leaves_other_keys_untouched() -> None:
    original = _attrs({"name": ("Cyrene", 4, EARLIER)})

    stamped = original.stamp("tone", "concise", NOW)

    assert stamped.entries["name"] == VersionedEntry("Cyrene", 4, EARLIER)
    assert "tone" in stamped.entries
    # The receiver is immutable.
    assert "tone" not in original.entries


def test_from_attributes_wraps_every_value_at_one_version() -> None:
    attrs = VersionedAttributes.from_attributes({"name": "Cyrene", "tone": "concise"}, version=7, now=NOW)

    assert attrs.entries == {
        "name": VersionedEntry("Cyrene", 7, NOW),
        "tone": VersionedEntry("concise", 7, NOW),
    }


# --- detect_conflict -------------------------------------------------------


def test_all_matching_versions_have_no_conflict() -> None:
    current = _attrs({"name": ("Cyrene", 3, NOW), "tone": ("concise", 2, EARLIER)})

    report = detect_conflict(current, {"name": 3, "tone": 2})

    assert report.conflicts == ()
    assert report.safe_keys == ("name", "tone")
    assert report.has_conflicts is False


def test_lagging_expected_version_is_stale_write() -> None:
    current = _attrs({"tone": ("concise", 5, NOW)})

    report = detect_conflict(current, {"tone": 4})

    assert len(report.conflicts) == 1
    conflict = report.conflicts[0]
    assert conflict.kind == ConflictKind.STALE_WRITE
    assert conflict.kind == "stale_write"
    assert conflict.key == "tone"
    assert conflict.expected_version == 4
    assert conflict.actual_version == 5
    assert report.safe_keys == ()


def test_expected_key_absent_from_store_is_unknown_key() -> None:
    current = _attrs({"tone": ("concise", 1, NOW)})

    report = detect_conflict(current, {"tone": 1, "nickname": 1})

    assert len(report.conflicts) == 1
    conflict = report.conflicts[0]
    assert conflict.kind == ConflictKind.UNKNOWN_KEY
    assert conflict.kind == "unknown_key"
    assert conflict.key == "nickname"
    assert conflict.expected_version == 1
    assert conflict.actual_version is None
    assert report.safe_keys == ("tone",)


def test_conflicts_and_safe_keys_are_sorted_by_key() -> None:
    current = _attrs({"b": (2, 2, NOW), "a": (1, 1, NOW), "c": (3, 3, NOW)})

    report = detect_conflict(current, {"b": 1, "a": 1, "d": 1, "c": 3})

    assert [conflict.key for conflict in report.conflicts] == ["b", "d"]
    assert report.safe_keys == ("a", "c")


def test_empty_expectations_produce_an_empty_clean_report() -> None:
    report = detect_conflict(_attrs({"tone": ("concise", 1, NOW)}), {})

    assert report == ConflictReport()
    assert report.has_conflicts is False


# --- merge -----------------------------------------------------------------


def test_higher_version_wins_even_with_an_older_timestamp() -> None:
    current = _attrs({"tone": ("old", 1, LATER)})
    incoming = _attrs({"tone": ("new", 2, EARLIER)})

    merged = merge(current, incoming, NOW)

    assert merged.entries["tone"] == VersionedEntry("new", 2, EARLIER)


def test_same_version_takes_the_later_updated_at() -> None:
    current = _attrs({"tone": ("old", 2, EARLIER)})
    incoming = _attrs({"tone": ("new", 2, LATER)})

    merged = merge(current, incoming, NOW)

    assert merged.entries["tone"] == VersionedEntry("new", 2, LATER)


def test_same_version_and_time_keeps_the_original_value() -> None:
    current = _attrs({"tone": ("old", 2, NOW)})
    incoming = _attrs({"tone": ("new", 2, NOW)})

    merged = merge(current, incoming, NOW)

    assert merged.entries["tone"] == VersionedEntry("old", 2, NOW)


def test_merge_is_idempotent_when_reapplied() -> None:
    current = _attrs({"a": (1, 1, NOW), "b": ("old", 2, EARLIER)})
    incoming = _attrs({"b": ("new", 2, LATER), "c": (3, 1, NOW)})

    first = merge(current, incoming, NOW)
    second = merge(first, incoming, LATER)

    assert second == first


def test_merge_preserves_keys_that_incoming_does_not_mention() -> None:
    current = _attrs(
        {"name": ("Cyrene", 1, EARLIER), "tone": ("old", 2, EARLIER), "lang": ("zh", 3, EARLIER)}
    )
    incoming = _attrs({"tone": ("concise", 3, LATER)})

    merged = merge(current, incoming, NOW)

    assert merged.entries["name"] == VersionedEntry("Cyrene", 1, EARLIER)
    assert merged.entries["lang"] == VersionedEntry("zh", 3, EARLIER)
    assert merged.entries["tone"] == VersionedEntry("concise", 3, LATER)
    assert set(merged.entries) == {"name", "tone", "lang"}


def test_merge_adds_new_keys_and_keeps_existing_ones() -> None:
    current = _attrs({"name": ("Cyrene", 1, EARLIER)})
    incoming = _attrs({"nickname": ("Cy", 1, NOW)})

    merged = merge(current, incoming, NOW)

    assert merged.entries["name"] == VersionedEntry("Cyrene", 1, EARLIER)
    assert merged.entries["nickname"] == VersionedEntry("Cy", 1, NOW)


def test_merge_does_not_mutate_its_inputs() -> None:
    current = _attrs({"tone": ("old", 2, EARLIER)})
    incoming = _attrs({"tone": ("new", 2, LATER), "lang": ("zh", 1, LATER)})
    current_before = dict(current.entries)
    incoming_before = dict(incoming.entries)

    merge(current, incoming, NOW)

    assert dict(current.entries) == current_before
    assert dict(incoming.entries) == incoming_before


# --- describe --------------------------------------------------------------


def test_describe_without_conflicts_is_one_line() -> None:
    report = detect_conflict(_attrs({"a": (1, 1, NOW)}), {"a": 1})

    text = describe(report)

    assert "\n" not in text
    assert "no conflicts" in text
    assert "1 key" in text


def test_describe_with_conflicts_names_keys_and_kinds() -> None:
    report = detect_conflict(_attrs({"a": (1, 2, NOW)}), {"a": 1, "b": 1})

    text = describe(report)

    assert "\n" not in text
    assert "stale_write" in text
    assert "unknown_key" in text
    assert "a" in text
    assert "b" in text
    assert "missing" in text


def test_describe_empty_report_still_returns_output() -> None:
    text = describe(ConflictReport())

    assert text
    assert "\n" not in text
    assert "no conflicts" in text
