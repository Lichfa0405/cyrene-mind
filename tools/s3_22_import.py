"""S3-22 JSONL → SQLite importer (S3-23).

Consumes the neutral JSONL produced by ``tools/s3_22_extract.py --write`` and
writes memories into a :class:`~cyrene_mind.adapters.sqlite_store.SQLiteStore`.

Idempotency key = ``s322:<source_table>:<source_pk>:<content_sha256>``. Re-running
the same file is a no-op: the second run reports ``新增 0 条``.

Usage::

    python tools/s3_22_import.py --input <jsonl> --db <target.db> [--limit N] [--dry-run]

``--dry-run`` prints the planned count, the per-source-table split and a content
digest without opening a write transaction. Without ``--dry-run`` the import
runs and is followed by reconciliation of counts, content sha256 sets and the
per-table split; any mismatch exits non-zero.

Note on the dispatch wording: the ticket says "默认 --dry-run" but its own drill
runs the importer three times without that flag and expects real writes. This
tool follows the drill: writing is the default, ``--dry-run`` opts into a
preview. The delivery note records the deviation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cyrene_mind.runtime import build_runtime, legacy_pipeline  # noqa: E402
from cyrene_mind.domain.models import (  # noqa: E402
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    SourceRef,
)
from cyrene_mind.errors import CyreneError  # noqa: E402

DEFAULT_SUBJECT: Final = "cyrene"
EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)

_TABLE_KIND: Final[dict[str, MemoryKind]] = {
    "event_stream": MemoryKind.EPISODIC,
    "l2_events": MemoryKind.EPISODIC,
    "l0_profile": MemoryKind.SEMANTIC,
}

_METADATA_KEYS: Final[tuple[str, ...]] = (
    "user_id",
    "session_id",
    "event_type",
    "role",
    "content_hash",
    "pointer",
    "source_system",
    "sentiment",
    "importance",
    "tags",
    "category",
    "key",
    "confidence",
    "updated_at",
    "event_time",
    "emotion_note",
    "message_id",
    "created_at",
)

_NUMERIC = re.compile(r"-?\d+(?:\.\d+)?")

# 事件流与画像各归各位：事件进 EventRepository，画像与事实进 memories。
EVENT_TABLE: Final = "event_stream"
PROFILE_TABLE: Final = "l0_profile"


@dataclass(frozen=True, slots=True)
class PlannedMemory:
    """One validated JSONL row, ready to write."""

    line_no: int
    source_table: str
    source_pk: str
    idempotency_key: str
    content_sha256: str
    memory: MemoryRecord


@dataclass(frozen=True, slots=True)
class PlannedEvent:
    """One ``event_stream`` row, routed to ``EventRepository`` instead of memories."""

    line_no: int
    source_table: str
    source_pk: str
    idempotency_key: str
    content_sha256: str
    event: EventEnvelope


@dataclass(frozen=True, slots=True)
class Plan:
    planned: tuple[PlannedMemory, ...]
    events: tuple[PlannedEvent, ...]
    errors: tuple[str, ...]


def _content_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _optional_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_timestamp(value: object) -> datetime:
    """Accept epoch seconds (extractor default) or ISO8601; missing → epoch."""
    if value is None or value == "":
        return EPOCH
    if isinstance(value, bool):
        raise ValueError(f"created_at must be a timestamp, got {value!r}")
    if isinstance(value, int | float):
        return datetime.fromtimestamp(float(value), UTC)
    text = str(value).strip()
    if _NUMERIC.fullmatch(text):
        return datetime.fromtimestamp(float(text), UTC)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"created_at is not a timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _confidence(value: object) -> float:
    if value is None:
        return 0.5
    if not isinstance(value, (int, float, str)):
        return 0.5
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.5
    return number if 0.0 <= number <= 1.0 else 0.5


def _require_field(row: dict[str, Any], name: str) -> str:
    value = row.get(name)
    text = "" if value is None else str(value).strip()
    if not text:
        raise ValueError(f"missing required field {name!r}")
    return text


def _build_record(line_no: int, row: dict[str, Any]) -> PlannedMemory | PlannedEvent:
    source_table = _require_field(row, "source_table")
    source_pk = _require_field(row, "source_pk")

    content = row.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("content is missing or blank")

    full_sha = _content_sha(content)
    declared = row.get("content_sha256")
    if declared is None:
        content_sha = full_sha[:16]
    else:
        declared_text = str(declared).strip().lower()
        if declared_text not in (full_sha, full_sha[:16]):
            raise ValueError(
                f"content_sha256 mismatch: declared {declared_text!r}, "
                f"content hashes to {full_sha[:16]!r}"
            )
        content_sha = declared_text

    idempotency_key = f"s322:{source_table}:{source_pk}:{content_sha}"
    record_id = "s322-" + hashlib.sha256(idempotency_key.encode()).hexdigest()[:24]
    subject_id = _optional_str(row.get("user_id")) or DEFAULT_SUBJECT

    metadata: dict[str, Any] = {
        "source_table": source_table,
        "source_pk": source_pk,
    }
    for key in _METADATA_KEYS:
        if row.get(key) is not None:
            metadata[key] = row[key]

    memory = MemoryRecord(
        record_id=record_id,
        subject_id=subject_id,
        kind=_TABLE_KIND.get(source_table, MemoryKind.SEMANTIC),
        content=content,
        created_at=_parse_timestamp(row.get("created_at")),
        source_refs=(
            SourceRef(
                source_system=source_table,
                source_id=source_pk,
                content_hash=content_sha,
                session_id=_optional_str(row.get("session_id")),
                message_id=_optional_str(row.get("message_id")),
            ),
        ),
        confidence=_confidence(row.get("confidence")),
        metadata=metadata,
    )
    if source_table == EVENT_TABLE:
        return PlannedEvent(
            line_no=line_no,
            source_table=source_table,
            source_pk=source_pk,
            idempotency_key=idempotency_key,
            content_sha256=full_sha,
            event=EventEnvelope(
                event_id="s322-ev-" + hashlib.sha256(idempotency_key.encode()).hexdigest()[:24],
                subject_id=subject_id,
                event_type=_optional_str(row.get("event_type")) or "message",
                occurred_at=_parse_timestamp(row.get("created_at")),
                recorded_at=_parse_timestamp(row.get("created_at")),
                source_refs=(
                    SourceRef(
                        source_system=source_table,
                        source_id=source_pk,
                        content_hash=content_sha,
                        session_id=_optional_str(row.get("session_id")),
                    ),
                ),
                payload={"content": content, "role": _optional_str(row.get("role"))},
            ),
        )
    return PlannedMemory(
        line_no=line_no,
        source_table=source_table,
        source_pk=source_pk,
        idempotency_key=idempotency_key,
        content_sha256=full_sha,
        memory=memory,
    )


def load_jsonl(path: Path, *, limit: int | None) -> tuple[list[tuple[int, dict[str, Any]]], list[str]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    errors: list[str] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            if limit is not None and len(rows) >= limit:
                break
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"line {line_no}: invalid JSON ({exc.msg})")
                continue
            if not isinstance(value, dict):
                errors.append(f"line {line_no}: expected a JSON object")
                continue
            rows.append((line_no, value))
    return rows, errors


def build_plan(rows: list[tuple[int, dict[str, Any]]]) -> Plan:
    planned: list[PlannedMemory] = []
    events: list[PlannedEvent] = []
    errors: list[str] = []
    for line_no, row in rows:
        try:
            item = _build_record(line_no, row)
        except ValueError as exc:
            errors.append(f"line {line_no}: {exc}")
            continue
        if isinstance(item, PlannedEvent):
            events.append(item)
        else:
            planned.append(item)
    return Plan(planned=tuple(planned), events=tuple(events), errors=tuple(errors))


def _unique_by_key(items: list[PlannedMemory]) -> list[PlannedMemory]:
    seen: set[str] = set()
    unique: list[PlannedMemory] = []
    for item in items:
        if item.idempotency_key in seen:
            continue
        seen.add(item.idempotency_key)
        unique.append(item)
    return unique


def _unique_events(items: list[PlannedEvent]) -> list[PlannedEvent]:
    seen: set[str] = set()
    unique: list[PlannedEvent] = []
    for item in items:
        if item.idempotency_key in seen:
            continue
        seen.add(item.idempotency_key)
        unique.append(item)
    return unique


def _digest(items: list[PlannedMemory]) -> str:
    payload = "\n".join(
        sorted(
            f"{item.source_table}\x1f{item.source_pk}\x1f{item.content_sha256}"
            for item in items
        )
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _print_plan(
    items: list[PlannedMemory], events: Sequence[PlannedEvent] = ()
) -> None:
    by_table = Counter(item.source_table for item in items)
    by_event_table = Counter(item.source_table for item in events)
    total = len(items) + len(events)
    print(f"计划写入 {total} 条（去重后）")
    for table in sorted(by_table):
        target = "memories" if table != PROFILE_TABLE else "memories(画像)"
        print(f"  {table:<14} {by_table[table]:>4} 条 → {target}")
    for table in sorted(by_event_table):
        print(f"  {table:<14} {by_event_table[table]:>4} 条 → events")
    print(f"内容 digest {_digest(items)}")


def _reconcile(
    store: SQLiteStore,
    items: list[PlannedMemory],
    events: Sequence[PlannedEvent] = (),
) -> list[str]:
    keys = [item.idempotency_key for item in items]
    expected_hashes = {item.content_sha256 for item in items}
    expected_by_table = Counter(item.source_table for item in items)
    stored, hashes, counts, memory_ids = store.summarize_keys(keys)

    problems: list[str] = []
    expected_count = len(items)
    if len(stored) != expected_count:
        problems.append(f"条数不符：期望 {expected_count}，库内命中 {len(stored)}")
    if len(memory_ids) != expected_count:
        problems.append(
            f"memory id 数不符：期望 {expected_count}，实得 {len(memory_ids)}"
        )
    missing_hashes = expected_hashes - hashes
    if missing_hashes:
        problems.append(f"缺少 {len(missing_hashes)} 个内容 sha256")
    if dict(counts) != dict(expected_by_table):
        problems.append(f"分表条数不符：期望 {dict(expected_by_table)}，实得 {dict(counts)}")
    if store.count_memories() != expected_count:
        problems.append(
            f"库内 memories 总数不符：期望 {expected_count}，实得 {store.count_memories()}"
        )

    if events:
        expected_events = len(events)
        actual_events = store.count_events()
        if actual_events != expected_events:
            problems.append(
                f"events 条数不符：期望 {expected_events}，实得 {actual_events}"
            )
        missing_event_keys = {
            item.idempotency_key for item in events
        } - store.stored_event_idempotency_keys()
        if missing_event_keys:
            problems.append(f"events 缺少 {len(missing_event_keys)} 个幂等键")

    print(
        "对账："
        f"memories {len(stored)}/{expected_count}，"
        f"events {store.count_events()}/{len(events)}，"
        f"内容 sha256 {len(expected_hashes) - len(missing_hashes)}/{len(expected_hashes)}，"
        f"分表 {dict(sorted(counts.items()))}"
    )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="S3-22 JSONL → SQLite 导入器")
    parser.add_argument("--input", required=True, type=Path, help="s322_extract.jsonl")
    parser.add_argument("--db", required=True, type=Path, help="目标 SQLite 库")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 条源行")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只打印计划，不打开写事务（默认执行写入）",
    )
    args = parser.parse_args(argv)

    if not args.input.exists():
        sys.stderr.write(f"输入不存在: {args.input}\n")
        return 2
    if args.limit is not None and args.limit < 0:
        sys.stderr.write("--limit 必须 >= 0\n")
        return 2

    rows, read_errors = load_jsonl(args.input, limit=args.limit)
    plan = build_plan(rows)
    errors = [*read_errors, *plan.errors]
    if errors:
        sys.stderr.write(f"读取 {args.input} 发现 {len(errors)} 个问题：\n")
        for error in errors:
            sys.stderr.write(f"  {error}\n")
        return 1

    items = _unique_by_key(list(plan.planned))
    event_items = _unique_events(list(plan.events))
    print(
        f"读取 {args.input}：{len(rows)} 行，"
        f"去重后 memories {len(items)} 条 / events {len(event_items)} 条"
    )
    _print_plan(items, event_items)
    if not items and not event_items:
        print("没有可导入的记录")
        return 0

    if args.dry_run:
        print("dry-run：未打开写事务")
        return 0

    try:
        # 写入一律走 Service：迁移不再是旁路直写 store。还原路径用
        # import_events / import_memories（键原样透传），实时路径才是 record()。
        with build_runtime(args.db, legacy_pipeline()) as runtime:
            store = runtime.store
            service = runtime.service
            before = store.stored_idempotency_keys()
            before_events = store.stored_event_idempotency_keys()
            skipped_events = sum(
                1 for item in event_items if item.idempotency_key in before_events
            )
            fresh_events = [
                (item.event, item.idempotency_key)
                for item in event_items
                if item.idempotency_key not in before_events
            ]
            appended_events = service.import_events(fresh_events)
            inserted = service.import_memories(
                [(item.memory, item.idempotency_key) for item in items]
            )
            skipped = sum(
                1 for item in items if item.idempotency_key in before
            )
            print(
                f"写入完成（经 Service）：memories 新增 {inserted} 条、跳过 {skipped} 条；"
                f"events 新增 {appended_events} 条、跳过 {skipped_events} 条"
            )
            print(
                f"库内 memories {store.count_memories()} 条，"
                f"events {store.count_events()} 条"
            )
            problems = _reconcile(store, items, event_items)
    except CyreneError as exc:
        sys.stderr.write(f"导入失败：{exc}\n")
        return 1

    if problems:
        sys.stderr.write("对账失败：\n")
        for problem in problems:
            sys.stderr.write(f"  {problem}\n")
        return 1
    print("对账通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
