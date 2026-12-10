"""Small, dependency-free domain DTOs. Not a persistence schema."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from cyrene_mind.errors import ValidationError


class MemoryKind(StrEnum):
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"
    RELATIONAL = "relational"
    AFFECTIVE = "affective"
    PROSPECTIVE = "prospective"


@dataclass(frozen=True, slots=True)
class SourceRef:
    source_system: str
    source_id: str
    content_hash: str | None = None
    session_id: str | None = None
    message_id: str | None = None


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    record_id: str
    subject_id: str
    kind: MemoryKind
    content: str
    created_at: datetime
    source_refs: tuple[SourceRef, ...] = ()
    confidence: float = 0.5
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    superseded_by: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_utc(self.created_at, "created_at")
        if self.valid_from is not None:
            _require_utc(self.valid_from, "valid_from")
        if self.valid_to is not None:
            _require_utc(self.valid_to, "valid_to")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValidationError("confidence must be between 0 and 1")
        if not self.subject_id.strip():
            raise ValidationError("subject_id must not be blank")
        if not self.content.strip():
            raise ValidationError("content must not be blank")


@dataclass(frozen=True, slots=True)
class RecallQuery:
    subject_id: str
    query: str
    limit: int = 10
    kinds: tuple[MemoryKind, ...] = ()

    def __post_init__(self) -> None:
        if self.limit < 1:
            raise ValidationError("limit must be >= 1")
        if not self.subject_id.strip():
            raise ValidationError("subject_id must not be blank")


@dataclass(frozen=True, slots=True)
class RecallHit:
    memory: MemoryRecord
    score: float
    explanation: str
    source_refs: tuple[SourceRef, ...] = ()


@dataclass(frozen=True, slots=True)
class ProfileSnapshot:
    subject_id: str
    version: int
    attributes: dict[str, Any]
    updated_at: datetime

    def __post_init__(self) -> None:
        _require_utc(self.updated_at, "updated_at")
        if self.version < 0:
            raise ValidationError("version must be >= 0")


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    event_id: str
    subject_id: str
    event_type: str
    occurred_at: datetime
    recorded_at: datetime
    source_refs: tuple[SourceRef, ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_utc(self.occurred_at, "occurred_at")
        _require_utc(self.recorded_at, "recorded_at")


def _require_utc(value: datetime, field_name: str) -> None:
    offset = value.utcoffset()
    if value.tzinfo is None or offset is None:
        raise ValidationError(f"{field_name} must be timezone-aware")
    if offset.total_seconds() != 0:
        raise ValidationError(f"{field_name} must be UTC")
