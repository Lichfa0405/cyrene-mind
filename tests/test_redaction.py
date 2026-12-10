"""读取层脱敏的行为约定。

这组测试钉住三件事：

1 默认读出来的事件不含凭据与学号；
2 库里存的原值没被改动（保真原则不能被读取层顺手破坏）；
3 遮蔽是幂等的，可以在多处重复调用而不产生 ``<REDACTED><REDACTED>``。
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cyrene_mind.adapters.redaction import has_credentials, redact, redact_payload
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.domain.models import EventEnvelope, SourceRef

RAW_PAYLOAD = {
    "content": (
        "面板 key abk_0T2pRRKKaxQUqEfsq4VySRWkLs2-QCOBzpitswrpcnM，"
        "模型 sk-abc123456789xyz，Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig，"
        "学号 2026000000，端口 6185，时间 2026-12-04T12:00:00Z"
    ),
    "role": "tool",
}


def _event() -> EventEnvelope:
    when = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
    return EventEnvelope(
        event_id="ev-redact-1",
        subject_id="100000000",
        event_type="tool",
        occurred_at=when,
        recorded_at=when,
        source_refs=(SourceRef(source_system="chat", source_id="s1"),),
        payload=dict(RAW_PAYLOAD),
    )


def test_redact_masks_every_credential_family() -> None:
    masked, counts = redact(RAW_PAYLOAD["content"])

    assert "abk_0T2p" not in masked
    assert "sk-abc123" not in masked
    assert "eyJhbGciOiJIUzI1NiJ9" not in masked
    assert "2026000000" not in masked
    # Bearer 规则先吃掉整段 JWT，jwt 规则因此不会再命中——这是顺序设计，不是漏
    assert set(counts) == {"panel_key", "openai_key", "bearer", "student_id"}


def test_redact_keeps_harmless_text_intact() -> None:
    """端口与时间不是凭据，不该被吃掉——过度遮蔽会毁掉溯源价值。"""
    masked, _ = redact(RAW_PAYLOAD["content"])

    assert "6185" in masked
    assert "2026-12-04T12:00:00Z" in masked


def test_redact_is_idempotent() -> None:
    once, _ = redact(RAW_PAYLOAD["content"])
    twice, counts = redact(once)

    assert twice == once
    assert counts == {}


def test_payload_dict_structure_survives() -> None:
    cleaned = redact_payload(dict(RAW_PAYLOAD))

    assert set(cleaned) == {"content", "role"}
    assert cleaned["role"] == "tool"
    assert not has_credentials(str(cleaned["content"]))


def test_store_returns_redacted_payload_but_keeps_raw_on_disk(
    tmp_path: Path,
) -> None:
    db = tmp_path / "events.db"
    with SQLiteStore(db) as store:
        store.append_event(_event(), idempotency_key="k1")
        loaded = store.get_event("ev-redact-1")

    assert loaded is not None
    content = str(loaded.payload["content"])
    assert "abk_0T2p" not in content
    assert "2026000000" not in content

    # 原值仍在库里：读取层遮蔽不许改写入层的事实
    raw = db.read_bytes()
    assert b"abk_0T2pRRKK" in raw


def test_payload_redaction_does_not_touch_other_columns(tmp_path: Path) -> None:
    db = tmp_path / "events.db"
    with SQLiteStore(db) as store:
        store.append_event(_event(), idempotency_key="k1")

    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT events.subject_id, event_source_refs.source_system, "
            "event_source_refs.source_id FROM events "
            "JOIN event_source_refs ON event_source_refs.event_id = events.id"
        ).fetchone()

    assert row == ("100000000", "chat", "s1")


@pytest.mark.parametrize(
    "text",
    [
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "sk-ant-api03-abcdefghijklmnop",
        "abk_0T2pRRKKaxQUqEfsq4VySRWkLs2-QCOBzpitswrpcnM",
    ],
)
def test_each_family_is_flagged_by_the_cheap_check(text: str) -> None:
    assert has_credentials(text) is True
    masked, counts = redact(text)
    assert counts
    assert text not in masked
