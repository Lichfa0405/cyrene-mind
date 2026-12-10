"""Map one AstrBot chat message onto the Core DTOs.

This adapter is deliberately host-agnostic: it never imports ``astrbot`` and
takes a plain mapping as input. The whole module is pure mapping logic; it does
not touch a database, a network service or the running plugin.

Stage 2 boundary (STAGE2_PLAN section 4.5): an ordinary chat message only ever
becomes an :class:`~cyrene_mind.domain.models.EventEnvelope` held in memory.
It is *not* a memory. :func:`memory_candidate_to_record` is only a signature and
stays unimplemented until an explicit candidate source exists.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from cyrene_mind.domain.models import EventEnvelope, MemoryRecord, SourceRef
from cyrene_mind.errors import ValidationError

SOURCE_SYSTEM: Final = "astrbot"
EVENT_TYPE_MESSAGE_RECEIVED: Final = "astrbot.message.received"
ROLE_INBOUND: Final = "user"

#: AstrBot message type -> channel stored in the event payload. Long forms are
#: the AstrBot ``MessageType`` values; short aliases are accepted so callers do
#: not have to normalise before calling the mapper.
MESSAGE_TYPE_TO_CHANNEL: Final[dict[str, str]] = {
    "GroupMessage": "group",
    "group": "group",
    "FriendMessage": "private",
    "private": "private",
}

#: Human-reviewable field mapping. Keys are the input mapping's keys, values
#: name the Core field(s) they end up in. Kept in sync with the code below and
#: with ``docs/adapters_astrbot.md``.
FIELD_MAPPING: Final[dict[str, str]] = {
    "session_id": "EventEnvelope.subject_id / SourceRef.session_id / payload['session_id']",
    "sender_id": "payload['actor']",
    "sender_name": "payload['actor_name']",
    "content": "payload['content'] / SourceRef.content_hash",
    "timestamp": "EventEnvelope.occurred_at (UTC)",
    "message_type": "payload['message_type'] (group | private)",
}

_REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "session_id",
    "sender_id",
    "sender_name",
    "content",
    "timestamp",
    "message_type",
)


def to_event_envelope(
    message: Mapping[str, Any],
    *,
    recorded_at: datetime | None = None,
) -> EventEnvelope:
    """Convert one AstrBot message mapping into an ``EventEnvelope``.

    Args:
        message: Mapping with ``session_id``, ``sender_id``, ``sender_name``,
            ``content``, ``timestamp`` and ``message_type``. Missing keys raise
            :class:`ValidationError`, never ``KeyError``.
        recorded_at: When the Core observed the message. Defaults to
            ``datetime.now(UTC)``; pass an explicit value to keep the call
            fully deterministic. Must be timezone-aware.

    Returns:
        An ``EventEnvelope`` whose ``occurred_at`` is normalised to UTC.

    Raises:
        ValidationError: A required field is missing, blank, has the wrong
            type, or a timestamp/message type cannot be interpreted.
    """
    session_id = _require_text(message, "session_id")
    sender_id = _require_text(message, "sender_id")
    sender_name = _require_text(message, "sender_name", allow_blank=True)
    content = _require_text(message, "content")
    raw_message_type = _require_text(message, "message_type")
    channel = _normalize_message_type(raw_message_type)
    occurred_at = _normalize_timestamp(_require_value(message, "timestamp"))
    observed_at = _normalize_recorded_at(recorded_at)

    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    event_id = _derive_event_id(
        session_id=session_id,
        sender_id=sender_id,
        occurred_at=occurred_at,
        content=content,
    )
    source_ref = SourceRef(
        source_system=SOURCE_SYSTEM,
        source_id=event_id,
        content_hash=content_hash,
        session_id=session_id,
    )
    payload: dict[str, Any] = {
        "session_id": session_id,
        "actor": sender_id,
        "actor_name": sender_name,
        "role": ROLE_INBOUND,
        "message_type": channel,
        "content": content,
    }
    return EventEnvelope(
        event_id=event_id,
        subject_id=session_id,
        event_type=EVENT_TYPE_MESSAGE_RECEIVED,
        occurred_at=occurred_at,
        recorded_at=observed_at,
        source_refs=(source_ref,),
        payload=payload,
    )


def memory_candidate_to_record(candidate: Mapping[str, Any]) -> MemoryRecord:
    """Signature-only step from an explicit memory candidate to a record.

    Stage 2 has no real candidate source, so this stays unwired on purpose.
    Ordinary chat messages must go through :func:`to_event_envelope`; turning
    each chat message into a ``MemoryRecord`` is forbidden (STAGE2_PLAN 4.5).

    Raises:
        NotImplementedError: Always, until a candidate source lands.
    """
    raise NotImplementedError(
        "memory candidates are not wired in Stage 2: ordinary chat messages "
        "only produce EventEnvelope values"
    )


def _require_value(message: Mapping[str, Any], field: str) -> Any:
    try:
        value = message[field]
    except KeyError:
        raise ValidationError(
            f"astrbot message is missing required field: {field}"
        ) from None
    if value is None:
        raise ValidationError(f"astrbot message field must not be null: {field}")
    return value


def _require_text(
    message: Mapping[str, Any], field: str, *, allow_blank: bool = False
) -> str:
    value = _require_value(message, field)
    if not isinstance(value, str):
        raise ValidationError(
            f"astrbot message field must be a string: {field}"
        )
    if not allow_blank and not value.strip():
        raise ValidationError(f"astrbot message field must not be blank: {field}")
    return value


def _normalize_message_type(raw: str) -> str:
    try:
        return MESSAGE_TYPE_TO_CHANNEL[raw]
    except KeyError:
        allowed = ", ".join(sorted(MESSAGE_TYPE_TO_CHANNEL))
        raise ValidationError(
            f"unsupported astrbot message_type {raw!r}; expected one of: {allowed}"
        ) from None


def _normalize_recorded_at(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if not isinstance(value, datetime):
        raise ValidationError("recorded_at must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValidationError("recorded_at must be timezone-aware")
    return value.astimezone(UTC)


def _normalize_timestamp(value: Any) -> datetime:
    """Normalise an AstrBot timestamp to an aware UTC datetime.

    Accepts epoch seconds (int/float or numeric string), ISO-8601 strings, and
    ``datetime`` instances. Naive datetimes and ISO strings without an offset
    are treated as UTC; everything else is converted with ``astimezone(UTC)``.
    """
    if isinstance(value, bool):
        raise ValidationError("timestamp must not be a boolean")
    if isinstance(value, datetime):
        return _as_utc(value)
    if isinstance(value, (int, float)):
        return _from_epoch(float(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValidationError("timestamp must not be blank")
        try:
            return _from_epoch(float(text))
        except ValueError:
            pass
        iso_text = text
        if iso_text.endswith(("Z", "z")):
            iso_text = f"{iso_text[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(iso_text)
        except ValueError as exc:
            raise ValidationError(
                f"timestamp is neither an epoch number nor ISO-8601: {value!r}"
            ) from exc
        return _as_utc(parsed)
    raise ValidationError(
        f"timestamp must be epoch seconds, an ISO-8601 string or a datetime, got {type(value).__name__}"
    )


def _from_epoch(value: float) -> datetime:
    try:
        return datetime.fromtimestamp(value, tz=UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise ValidationError(f"timestamp is out of range: {value!r}") from exc


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _derive_event_id(
    *,
    session_id: str,
    sender_id: str,
    occurred_at: datetime,
    content: str,
) -> str:
    """Build a stable event id from the message itself (no host message id yet)."""
    parts = "\x1f".join(
        (session_id, sender_id, occurred_at.isoformat(), content)
    )
    digest = hashlib.sha256(parts.encode("utf-8")).hexdigest()
    return f"{SOURCE_SYSTEM}:{digest}"
