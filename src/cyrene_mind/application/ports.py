"""Ports define what the application needs from storage and providers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
)


class MemoryRepository(Protocol):
    def save_memory(self, memory: MemoryRecord, *, idempotency_key: str) -> None: ...
    def recall(self, query: RecallQuery) -> Sequence[RecallHit]: ...
    def get_profile(self, subject_id: str) -> ProfileSnapshot | None: ...


class EventRepository(Protocol):
    def append_event(self, event: EventEnvelope, *, idempotency_key: str) -> None: ...
    def get_event(self, event_id: str) -> EventEnvelope | None: ...


class ModelProvider(Protocol):
    async def generate_structured(
        self, *, task: str, input_data: dict[str, Any], output_schema: dict[str, Any]
    ) -> dict[str, Any]: ...


class PolicyEngine(Protocol):
    def evaluate(self, *, subject_id: str, operation: str, risk_level: str) -> str: ...


class Clock(Protocol):
    def now_utc(self) -> datetime: ...
