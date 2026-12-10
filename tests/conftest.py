"""Shared test fixtures: DTO factories and a controllable clock."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import pytest

from cyrene_mind.adapters.fakes import FakeClock
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    SourceRef,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock(NOW)


@pytest.fixture
def make_memory() -> Callable[..., MemoryRecord]:
    def _make(**overrides: object) -> MemoryRecord:
        values: dict[str, object] = {
            "record_id": "mem-1",
            "subject_id": "cyrene",
            "kind": MemoryKind.SEMANTIC,
            "content": "prefers concise summaries",
            "created_at": NOW,
            "source_refs": (SourceRef("chat_jsonl", "msg-1"),),
        }
        values.update(overrides)
        return MemoryRecord(**values)  # type: ignore[arg-type]

    return _make


@pytest.fixture
def make_event() -> Callable[..., EventEnvelope]:
    def _make(**overrides: object) -> EventEnvelope:
        values: dict[str, object] = {
            "event_id": "evt-1",
            "subject_id": "cyrene",
            "event_type": "chat.message",
            "occurred_at": NOW,
            "recorded_at": NOW,
            "source_refs": (SourceRef("chat_jsonl", "msg-1"),),
            "payload": {"text": "hello"},
        }
        values.update(overrides)
        return EventEnvelope(**values)  # type: ignore[arg-type]

    return _make
