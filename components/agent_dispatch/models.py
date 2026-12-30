"""Small validation and encoding helpers shared by the dispatch component.

Only the Python standard library is used. Timestamps are stored as UTC epoch
seconds (float) and rendered as ISO-8601 ``Z`` strings at the public edge.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from datetime import UTC, datetime
from typing import Any

from .errors import ValidationError

ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
CAPABILITY_RE = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")
SHA256_RE = re.compile(r"[a-f0-9]{64}\Z")
COMMIT_RE = re.compile(r"[a-fA-F0-9]{7,40}\Z")
PR_URL_RE = re.compile(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/pull/[0-9]+\Z")

MAX_TEXT = 4000
MAX_LIST = 64


def now_ts() -> float:
    """Current UTC epoch seconds."""
    return time.time()


def require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValidationError(f"{field} must match [A-Za-z0-9][A-Za-z0-9._:-]{{0,127}}")
    return value


def require_text(value: Any, field: str, *, allow_empty: bool = False, max_len: int = MAX_TEXT) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a string")
    if not allow_empty and not value.strip():
        raise ValidationError(f"{field} must not be empty")
    if len(value) > max_len:
        raise ValidationError(f"{field} is too long (max {max_len})")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
        raise ValidationError(f"{field} contains control characters")
    return value


def require_int(value: Any, field: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be an integer")
    if not minimum <= value <= maximum:
        raise ValidationError(f"{field} must be in [{minimum}, {maximum}]")
    return value


def require_number(value: Any, field: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValidationError(f"{field} must be in [{minimum}, {maximum}]")
    return number


def parse_time(value: Any, field: str, *, allow_none: bool = True) -> float | None:
    """Parse epoch seconds or an ISO-8601 UTC timestamp into epoch seconds."""
    if value is None:
        if allow_none:
            return None
        raise ValidationError(f"{field} is required")
    if isinstance(value, bool):
        raise ValidationError(f"{field} must be a timestamp")
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number) or number < 0 or number > 253402300799:
            raise ValidationError(f"{field} is out of range")
        return number
    if isinstance(value, str):
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValidationError(f"{field} must be an ISO-8601 UTC timestamp") from exc
        if parsed.tzinfo is None:
            raise ValidationError(f"{field} must include a UTC offset")
        try:
            ts = parsed.astimezone(UTC).timestamp()
        except (OverflowError, OSError, ValueError) as exc:
            raise ValidationError(f"{field} is out of range") from exc
        if ts < 0 or ts > 253402300799:
            raise ValidationError(f"{field} is out of range")
        return ts
    raise ValidationError(f"{field} must be a timestamp")


def format_time(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def require_string_list(value: Any, field: str, *, item_check=None, max_items: int = MAX_LIST) -> list[str]:
    if not isinstance(value, list):
        raise ValidationError(f"{field} must be a list")
    if len(value) > max_items:
        raise ValidationError(f"{field} has too many items (max {max_items})")
    result: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ValidationError(f"{field}[{index}] must be a non-empty string")
        if len(item) > 200:
            raise ValidationError(f"{field}[{index}] is too long")
        if item_check is not None:
            item_check(item, f"{field}[{index}]")
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def require_hex_digest(value: Any, field: str) -> str:
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise ValidationError(f"{field} must be a lowercase sha256 hex digest")
    return value


def canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValidationError("value is not canonical-JSON serialisable") from exc


def digest_value(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def load_json_text(text: str, field: str) -> Any:
    """Parse JSON while rejecting duplicate object keys and NaN/Infinity."""
    def reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                raise ValidationError(f"{field} contains duplicate JSON key '{key}'")
            result[key] = item
        return result

    def reject_constant(token: str) -> Any:
        raise ValidationError(f"{field} contains non-finite number {token}")

    try:
        return json.loads(text, object_pairs_hook=reject_duplicates, parse_constant=reject_constant)
    except ValidationError:
        raise
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{field} is not valid JSON: {exc.msg}") from exc
