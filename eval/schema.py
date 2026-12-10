"""Frozen data structures for the memory evaluation harness.

Two JSONL files drive a run:

``queries.jsonl``
    One :class:`QueryItem` per line. Every field is required except ``notes``;
    ``expected_ids`` / ``expected_refs`` may be empty only for the refusal
    slice.

``evidence.jsonl``
    One :class:`EvidenceItem` per line. It carries the synthetic corpus a
    question is asked against, plus the same expectations as the query line so
    the two files can be cross-checked. The corpus is stored here (rather than
    in a third file) because every question needs its own memory store: the
    evidence table *is* the answer key plus the data the answer is scored on.

Parsing is strict on purpose. A typo in a field name or a naive timestamp must
fail loudly before any metric is computed, otherwise the harness silently
scores the wrong thing.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

from cyrene_mind.domain.models import MemoryKind, MemoryRecord, SourceRef

__all__ = [
    "EvalDataError",
    "EvidenceItem",
    "QueryItem",
    "Slice",
    "corpus_sources",
    "load_evidence",
    "load_queries",
    "memory_from_dict",
    "memory_to_dict",
    "parse_iso_utc",
    "source_ref_from_dict",
    "source_ref_to_dict",
    "validate_dataset",
]


class EvalDataError(ValueError):
    """Raised when a dataset line cannot be trusted."""


class Slice(StrEnum):
    """The five evaluation slices. Values match the dispatch wording."""

    SINGLE_HOP = "单跳"
    MULTI_HOP = "多跳"
    TEMPORAL = "时序"
    UPDATE = "更新"
    REFUSAL = "拒答"


def parse_iso_utc(value: str, field_name: str) -> datetime:
    """Parse an ISO-8601 timestamp and normalise it to UTC.

    A trailing ``Z`` is accepted because that is what most JSON producers emit;
    a naive timestamp is rejected because it would make ``as_of`` ambiguous.
    """
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise EvalDataError(f"{field_name} is not a valid ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise EvalDataError(f"{field_name} must be timezone-aware: {value!r}")
    return parsed.astimezone(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _mapping(value: object, context: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise EvalDataError(f"{context} must be a JSON object")
    raw = cast(Mapping[object, object], value)
    if not all(isinstance(key, str) for key in raw):
        raise EvalDataError(f"{context} has a non-string key")
    return cast(Mapping[str, object], raw)


def _str_field(raw: Mapping[str, object], key: str, context: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise EvalDataError(f"{context}.{key} must be a non-blank string")
    return value.strip()


def _optional_str(raw: Mapping[str, object], key: str, context: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise EvalDataError(f"{context}.{key} must be a string or null")
    stripped = value.strip()
    return stripped or None


def _str_list(raw: Mapping[str, object], key: str, context: str) -> tuple[str, ...]:
    value = raw.get(key)
    if not isinstance(value, list):
        raise EvalDataError(f"{context}.{key} must be a list of strings")
    items: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise EvalDataError(f"{context}.{key}[{index}] must be a non-blank string")
        items.append(item.strip())
    return tuple(items)


def source_ref_from_dict(value: object, context: str = "source_ref") -> SourceRef:
    """Build a :class:`SourceRef` from its JSON object form."""
    raw = _mapping(value, context)
    return SourceRef(
        source_system=_str_field(raw, "source_system", context),
        source_id=_str_field(raw, "source_id", context),
        content_hash=_optional_str(raw, "content_hash", context),
        session_id=_optional_str(raw, "session_id", context),
        message_id=_optional_str(raw, "message_id", context),
    )


def source_ref_to_dict(ref: SourceRef) -> dict[str, object]:
    return {
        "source_system": ref.source_system,
        "source_id": ref.source_id,
        "content_hash": ref.content_hash,
        "session_id": ref.session_id,
        "message_id": ref.message_id,
    }


def memory_from_dict(value: object, context: str = "memory") -> MemoryRecord:
    """Build a :class:`MemoryRecord` from its JSON object form."""
    raw = _mapping(value, context)
    refs_raw = raw.get("source_refs", [])
    if not isinstance(refs_raw, list):
        raise EvalDataError(f"{context}.source_refs must be a list")
    refs = tuple(
        source_ref_from_dict(item, f"{context}.source_refs[{index}]")
        for index, item in enumerate(refs_raw)
    )
    kind_text = _str_field(raw, "kind", context)
    try:
        kind = MemoryKind(kind_text)
    except ValueError as exc:
        raise EvalDataError(f"{context}.kind is not a MemoryKind: {kind_text!r}") from exc

    confidence_raw = raw.get("confidence", 0.5)
    if isinstance(confidence_raw, bool) or not isinstance(confidence_raw, (int, float)):
        raise EvalDataError(f"{context}.confidence must be a number")
    confidence = float(confidence_raw)
    if not 0.0 <= confidence <= 1.0:
        raise EvalDataError(f"{context}.confidence must be in [0, 1]")

    metadata_raw = raw.get("metadata", {})
    metadata = _mapping(metadata_raw, f"{context}.metadata")

    valid_from_raw = _optional_str(raw, "valid_from", context)
    valid_to_raw = _optional_str(raw, "valid_to", context)
    return MemoryRecord(
        record_id=_str_field(raw, "record_id", context),
        subject_id=_str_field(raw, "subject_id", context),
        kind=kind,
        content=_str_field(raw, "content", context),
        created_at=parse_iso_utc(_str_field(raw, "created_at", context), f"{context}.created_at"),
        source_refs=refs,
        confidence=confidence,
        valid_from=(
            parse_iso_utc(valid_from_raw, f"{context}.valid_from")
            if valid_from_raw is not None
            else None
        ),
        valid_to=(
            parse_iso_utc(valid_to_raw, f"{context}.valid_to")
            if valid_to_raw is not None
            else None
        ),
        superseded_by=_optional_str(raw, "superseded_by", context),
        metadata=dict(metadata),
    )


def memory_to_dict(memory: MemoryRecord) -> dict[str, object]:
    return {
        "record_id": memory.record_id,
        "subject_id": memory.subject_id,
        "kind": memory.kind.value,
        "content": memory.content,
        "created_at": _iso(memory.created_at),
        "source_refs": [source_ref_to_dict(ref) for ref in memory.source_refs],
        "confidence": memory.confidence,
        "valid_from": _iso(memory.valid_from) if memory.valid_from is not None else None,
        "valid_to": _iso(memory.valid_to) if memory.valid_to is not None else None,
        "superseded_by": memory.superseded_by,
        "metadata": dict(memory.metadata),
    }


@dataclass(frozen=True, slots=True)
class QueryItem:
    """One frozen evaluation question."""

    qid: str
    slice: Slice
    subject_id: str
    query: str
    as_of: datetime
    expected_ids: tuple[str, ...]
    expected_refs: tuple[str, ...]
    notes: str = ""

    @classmethod
    def from_dict(cls, value: object) -> QueryItem:
        raw = _mapping(value, "query")
        slice_text = _str_field(raw, "slice", "query")
        try:
            slice_value = Slice(slice_text)
        except ValueError as exc:
            allowed = ", ".join(item.value for item in Slice)
            raise EvalDataError(
                f"query.slice must be one of {allowed}: {slice_text!r}"
            ) from exc
        notes_raw = raw.get("notes", "")
        if not isinstance(notes_raw, str):
            raise EvalDataError("query.notes must be a string")
        return cls(
            qid=_str_field(raw, "qid", "query"),
            slice=slice_value,
            subject_id=_str_field(raw, "subject_id", "query"),
            query=_str_field(raw, "query", "query.query"),
            as_of=parse_iso_utc(_str_field(raw, "as_of", "query"), "query.as_of"),
            expected_ids=_str_list(raw, "expected_ids", "query"),
            expected_refs=_str_list(raw, "expected_refs", "query"),
            notes=notes_raw.strip(),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "qid": self.qid,
            "slice": self.slice.value,
            "subject_id": self.subject_id,
            "query": self.query,
            "as_of": _iso(self.as_of),
            "expected_ids": list(self.expected_ids),
            "expected_refs": list(self.expected_refs),
            "notes": self.notes,
        }


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """The corpus one question is asked against, plus its answer key."""

    qid: str
    memories: tuple[MemoryRecord, ...]
    expected_ids: tuple[str, ...]
    expected_refs: tuple[str, ...]
    notes: str = ""

    @classmethod
    def from_dict(cls, value: object) -> EvidenceItem:
        raw = _mapping(value, "evidence")
        memories_raw = raw.get("memories")
        if not isinstance(memories_raw, list):
            raise EvalDataError("evidence.memories must be a list")
        memories = tuple(
            memory_from_dict(item, f"evidence.memories[{index}]")
            for index, item in enumerate(memories_raw)
        )
        notes_raw = raw.get("notes", "")
        if not isinstance(notes_raw, str):
            raise EvalDataError("evidence.notes must be a string")
        return cls(
            qid=_str_field(raw, "qid", "evidence"),
            memories=memories,
            expected_ids=_str_list(raw, "expected_ids", "evidence"),
            expected_refs=_str_list(raw, "expected_refs", "evidence"),
            notes=notes_raw.strip(),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "qid": self.qid,
            "memories": [memory_to_dict(memory) for memory in self.memories],
            "expected_ids": list(self.expected_ids),
            "expected_refs": list(self.expected_refs),
            "notes": self.notes,
        }


def _read_jsonl(path: Path) -> list[object]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise EvalDataError(f"cannot read {path}: {exc}") from exc
    values: list[object] = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            values.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise EvalDataError(f"{path}:{number} is not valid JSON: {exc}") from exc
    return values


def load_queries(path: Path) -> tuple[QueryItem, ...]:
    """Load ``queries.jsonl``; duplicate ``qid`` values are rejected."""
    queries = tuple(QueryItem.from_dict(value) for value in _read_jsonl(path))
    seen: set[str] = set()
    for query in queries:
        if query.qid in seen:
            raise EvalDataError(f"duplicate qid in {path}: {query.qid!r}")
        seen.add(query.qid)
    return queries


def load_evidence(path: Path) -> tuple[EvidenceItem, ...]:
    """Load ``evidence.jsonl``; duplicate ``qid`` values are rejected."""
    evidence = tuple(EvidenceItem.from_dict(value) for value in _read_jsonl(path))
    seen: set[str] = set()
    for item in evidence:
        if item.qid in seen:
            raise EvalDataError(f"duplicate qid in {path}: {item.qid!r}")
        seen.add(item.qid)
    return evidence


def validate_dataset(
    queries: Sequence[QueryItem], evidence: Sequence[EvidenceItem]
) -> None:
    """Cross-check the two files before scoring.

    Every query must have exactly one evidence row, the expectations must be
    identical, and every expected id/ref must resolve inside that row's corpus.
    """
    evidence_by_qid = {item.qid: item for item in evidence}
    query_qids = {query.qid for query in queries}
    missing = sorted(query_qids - evidence_by_qid.keys())
    extra = sorted(evidence_by_qid.keys() - query_qids)
    if missing:
        raise EvalDataError(f"queries missing evidence rows: {missing}")
    if extra:
        raise EvalDataError(f"evidence rows have no query: {extra}")

    for query in queries:
        item = evidence_by_qid[query.qid]
        if item.expected_ids != query.expected_ids:
            raise EvalDataError(f"{query.qid}: expected_ids differ between query and evidence")
        if item.expected_refs != query.expected_refs:
            raise EvalDataError(f"{query.qid}: expected_refs differ between query and evidence")
        known_ids = {memory.record_id for memory in item.memories}
        if known_ids.intersection(query.expected_ids) != set(query.expected_ids):
            unknown = sorted(set(query.expected_ids) - known_ids)
            raise EvalDataError(f"{query.qid}: expected ids not in evidence corpus: {unknown}")
        known_refs = {
            ref.source_id for memory in item.memories for ref in memory.source_refs
        }
        if known_refs.intersection(query.expected_refs) != set(query.expected_refs):
            unknown_refs = sorted(set(query.expected_refs) - known_refs)
            raise EvalDataError(f"{query.qid}: expected refs not in evidence corpus: {unknown_refs}")


def corpus_sources(memories: Iterable[MemoryRecord]) -> frozenset[str]:
    """Return every source id present in a corpus (the trusted source table)."""
    return frozenset(
        ref.source_id for memory in memories for ref in memory.source_refs
    )
