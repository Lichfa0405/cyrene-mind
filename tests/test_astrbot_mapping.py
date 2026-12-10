from datetime import UTC, datetime, timedelta, timezone

import pytest

from cyrene_mind.adapters.astrbot_mapping import (
    EVENT_TYPE_MESSAGE_RECEIVED,
    FIELD_MAPPING,
    MESSAGE_TYPE_TO_CHANNEL,
    ROLE_INBOUND,
    SOURCE_SYSTEM,
    memory_candidate_to_record,
    to_event_envelope,
)
from cyrene_mind.errors import ValidationError

RECORDED_AT = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)


def _private_message(**overrides: object) -> dict[str, object]:
    message: dict[str, object] = {
        "session_id": "astrbot:private:10001",
        "sender_id": "10001",
        "sender_name": "阿娓",
        "content": "记住：我偏好简洁的总结。",
        "timestamp": 1796281200,
        "message_type": "FriendMessage",
    }
    message.update(overrides)
    return message


def _group_message(**overrides: object) -> dict[str, object]:
    message: dict[str, object] = {
        "session_id": "astrbot:group:20002",
        "sender_id": "30003",
        "sender_name": "小明",
        "content": "群里也有人说话",
        "timestamp": "2026-12-03T09:30:00Z",
        "message_type": "GroupMessage",
    }
    message.update(overrides)
    return message


def test_private_message_maps_to_event_envelope() -> None:
    event = to_event_envelope(_private_message(), recorded_at=RECORDED_AT)

    assert event.event_id.startswith(f"{SOURCE_SYSTEM}:")
    assert event.subject_id == "astrbot:private:10001"
    assert event.event_type == EVENT_TYPE_MESSAGE_RECEIVED
    assert event.recorded_at == RECORDED_AT
    assert event.payload["actor"] == "10001"
    assert event.payload["actor_name"] == "阿娓"
    assert event.payload["role"] == ROLE_INBOUND
    assert event.payload["message_type"] == "private"
    assert len(event.source_refs) == 1
    source = event.source_refs[0]
    assert source.source_system == SOURCE_SYSTEM
    assert source.session_id == "astrbot:private:10001"
    assert source.source_id == event.event_id
    assert source.content_hash is not None


def test_group_message_maps_to_event_envelope() -> None:
    event = to_event_envelope(_group_message(), recorded_at=RECORDED_AT)

    assert event.subject_id == "astrbot:group:20002"
    assert event.payload["message_type"] == "group"
    assert event.payload["content"] == "群里也有人说话"


@pytest.mark.parametrize(
    ("raw_type", "channel"),
    [
        ("FriendMessage", "private"),
        ("private", "private"),
        ("GroupMessage", "group"),
        ("group", "group"),
    ],
)
def test_message_type_aliases(raw_type: str, channel: str) -> None:
    event = to_event_envelope(
        _private_message(message_type=raw_type), recorded_at=RECORDED_AT
    )
    assert event.payload["message_type"] == channel
    assert MESSAGE_TYPE_TO_CHANNEL[raw_type] == channel


@pytest.mark.parametrize(
    ("raw_timestamp", "expected"),
    [
        (1796281200, datetime(2026, 12, 3, 7, 0, tzinfo=UTC)),
        ("1796281200", datetime(2026, 12, 3, 7, 0, tzinfo=UTC)),
        ("2026-12-03T15:00:00+08:00", datetime(2026, 12, 3, 7, 0, tzinfo=UTC)),
        ("2026-12-03T07:00:00Z", datetime(2026, 12, 3, 7, 0, tzinfo=UTC)),
        ("2026-12-03T07:00:00", datetime(2026, 12, 3, 7, 0, tzinfo=UTC)),
        (
            datetime(2026, 12, 3, 15, 0, tzinfo=timezone(timedelta(hours=8))),
            datetime(2026, 12, 3, 7, 0, tzinfo=UTC),
        ),
        (datetime(2026, 12, 3, 7, 0), datetime(2026, 12, 3, 7, 0, tzinfo=UTC)),
    ],
)
def test_timestamps_are_normalised_to_utc(
    raw_timestamp: object, expected: datetime
) -> None:
    event = to_event_envelope(
        _private_message(timestamp=raw_timestamp), recorded_at=RECORDED_AT
    )
    assert event.occurred_at == expected
    assert event.occurred_at.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "field",
    ["session_id", "sender_id", "sender_name", "content", "timestamp", "message_type"],
)
def test_missing_field_raises_validation_error_not_key_error(field: str) -> None:
    message = _private_message()
    del message[field]

    with pytest.raises(ValidationError) as excinfo:
        to_event_envelope(message, recorded_at=RECORDED_AT)

    assert not isinstance(excinfo.value, KeyError)
    assert field in excinfo.value.message


@pytest.mark.parametrize("field", ["session_id", "sender_id", "content", "message_type"])
def test_blank_required_field_raises_validation_error(field: str) -> None:
    with pytest.raises(ValidationError):
        to_event_envelope(
            _private_message(**{field: "   "}), recorded_at=RECORDED_AT
        )


def test_unknown_message_type_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        to_event_envelope(
            _private_message(message_type="SystemMessage"), recorded_at=RECORDED_AT
        )


def test_invalid_timestamp_raises_validation_error() -> None:
    with pytest.raises(ValidationError):
        to_event_envelope(
            _private_message(timestamp="not-a-timestamp"), recorded_at=RECORDED_AT
        )


def test_naive_recorded_at_is_rejected() -> None:
    with pytest.raises(ValidationError):
        to_event_envelope(
            _private_message(), recorded_at=datetime(2026, 12, 3, 9, 30)
        )


def test_chinese_and_special_characters_are_preserved() -> None:
    content = '第一行：中文，标点「引号」；第二行\t制表\nemoji 😀 & <tag> \\ 反斜杠 100%'

    event = to_event_envelope(
        _private_message(content=content), recorded_at=RECORDED_AT
    )

    assert event.payload["content"] == content
    assert event.source_refs[0].content_hash is not None


def test_same_message_yields_same_event_id() -> None:
    first = to_event_envelope(_private_message(), recorded_at=RECORDED_AT)
    second = to_event_envelope(
        _private_message(timestamp="2026-12-03T07:00:00Z"), recorded_at=RECORDED_AT
    )

    assert first.event_id == second.event_id


def test_different_messages_yield_different_event_ids() -> None:
    first = to_event_envelope(_private_message(), recorded_at=RECORDED_AT)
    second = to_event_envelope(
        _private_message(content="换一句话"), recorded_at=RECORDED_AT
    )

    assert first.event_id != second.event_id


def test_field_mapping_table_covers_every_input_field() -> None:
    assert set(FIELD_MAPPING) == {
        "session_id",
        "sender_id",
        "sender_name",
        "content",
        "timestamp",
        "message_type",
    }


def test_memory_candidate_stub_is_not_wired() -> None:
    with pytest.raises(NotImplementedError):
        memory_candidate_to_record({"content": "候选记忆"})
