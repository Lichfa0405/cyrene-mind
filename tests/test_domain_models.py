from datetime import UTC, datetime

import pytest

from cyrene_mind.domain.models import (
    MemoryKind,
    MemoryRecord,
    RecallQuery,
    SourceRef,
)
from cyrene_mind.errors import ValidationError


def test_memory_record_requires_utc_and_valid_confidence():
    now = datetime.now(UTC)
    record = MemoryRecord(
        record_id="m-1",
        subject_id="cyrene",
        kind=MemoryKind.SEMANTIC,
        content="prefers concise summaries",
        created_at=now,
        source_refs=(SourceRef("chat_jsonl", "msg-1"),),
        confidence=0.9,
    )
    assert record.subject_id == "cyrene"

    with pytest.raises(ValidationError):
        MemoryRecord(
            record_id="m-2",
            subject_id="cyrene",
            kind=MemoryKind.SEMANTIC,
            content="fact",
            created_at=datetime(2026, 1, 1),  # noqa: DTZ001 - naive on purpose
        )


def test_recall_query_requires_positive_limit():
    with pytest.raises(ValidationError):
        RecallQuery(subject_id="cyrene", query="where is the project", limit=0)
