"""S3-22 抽取前序工具：把指定范围的旧库记录导出成中立的 JSONL。

设计约束（与 S3-22 派发单一致）：

* 源库以 ``mode=ro`` 打开，绝不允许写入、VACUUM 或 ANALYZE；
* 默认 dry-run，只统计与打哈希，不产出文件；``--write`` 才落盘；
* 输出是**中立格式**（字段映射后），不绑定任何目标 schema：
  目标库就绪后由导入器消费，今天的产物不会因为目标 schema 变动而作废；
* 每条记录带 ``content_sha256``，导入前后可逐条对账；
* 记录 ``source_table`` / ``source_pk``，回滚时可精确反查。

用法::

    python tools/s3_22_extract.py --cyrene-db <path> --days 14 --limit 200
    python tools/s3_22_extract.py --cyrene-db <path> --write --out-dir /tmp/s322
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from urllib.parse import quote

DEFAULT_DAYS: Final = 14
DEFAULT_LIMIT: Final = 200


@dataclass(slots=True)
class ExtractReport:
    """What one extraction run saw and produced."""

    event_stream_total: int = 0
    event_stream_selected: int = 0
    l2_total: int = 0
    l2_selected: int = 0
    l0_total: int = 0
    l0_selected: int = 0
    skipped_empty: int = 0
    digests: dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        lines = [
            f"event_stream  源 {self.event_stream_total} 条 → 选中 {self.event_stream_selected} 条",
            f"l2_events     源 {self.l2_total} 条 → 选中 {self.l2_selected} 条",
            f"l0_profile    源 {self.l0_total} 条 → 选中 {self.l0_selected} 条",
            f"内容为空跳过  {self.skipped_empty} 条",
        ]
        for name, digest in sorted(self.digests.items()):
            lines.append(f"digest {name:<14} {digest}")
        return "\n".join(lines)


def _ro_connect(path: Path) -> sqlite3.Connection:
    uri = f"file:{quote(str(path.resolve()), safe='/')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA query_only = ON")
    return conn


def _digest(rows: list[dict[str, object]]) -> str:
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()[:16]


def _content_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _event_rows(conn: sqlite3.Connection, cutoff: float, limit: int) -> list[dict[str, object]]:
    cur = conn.execute(
        """
        SELECT id, session AS session_id, user_id, kind AS event_type, role, content,
               sha256 AS content_hash, ref AS pointer, source AS source_system, created_at
        FROM event_stream
        WHERE created_at >= ? AND content IS NOT NULL AND trim(content) != ''
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (cutoff, limit),
    )
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def _l2_rows(conn: sqlite3.Connection) -> list[dict[str, object]]:
    cur = conn.execute(
        """
        SELECT id, user_id, event_time, content, sentiment, tags, importance,
               created_at, emotion_note
        FROM l2_events
        WHERE content IS NOT NULL AND trim(content) != ''
        ORDER BY id
        """
    )
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def _l0_rows(conn: sqlite3.Connection) -> list[dict[str, object]]:
    cur = conn.execute(
        """
        SELECT id, user_id, category, key, value, confidence, created_at, updated_at
        FROM l0_profile
        WHERE value IS NOT NULL AND trim(value) != ''
        ORDER BY id
        """
    )
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def _normalise(table: str, row: dict[str, object]) -> dict[str, object]:
    """Map a source row onto the neutral envelope used by the importer."""
    content = str(row.get("content") or row.get("value") or "")
    out: dict[str, object] = {
        "source_table": table,
        "source_pk": row.get("id"),
        "content": content,
        "content_sha256": _content_sha(content),
    }
    for key in (
        "session_id",
        "user_id",
        "event_type",
        "role",
        "content_hash",
        "pointer",
        "source_system",
        "created_at",
        "sentiment",
        "importance",
        "tags",
        "category",
        "key",
        "confidence",
        "updated_at",
        "event_time",
        "emotion_note",
    ):
        if key in row and row[key] is not None:
            out[key] = row[key]
    return out


def extract(
    cyrene_db: Path, *, days: int, limit: int
) -> tuple[list[dict[str, object]], ExtractReport]:
    report = ExtractReport()
    cutoff = time.time() - days * 86400
    with _ro_connect(cyrene_db) as conn:
        report.event_stream_total = int(
            conn.execute("SELECT COUNT(*) FROM event_stream").fetchone()[0]
        )
        report.l2_total = int(conn.execute("SELECT COUNT(*) FROM l2_events").fetchone()[0])
        report.l0_total = int(conn.execute("SELECT COUNT(*) FROM l0_profile").fetchone()[0])

        events = _event_rows(conn, cutoff, limit)
        l2 = _l2_rows(conn)
        l0 = _l0_rows(conn)

    report.event_stream_selected = len(events)
    report.l2_selected = len(l2)
    report.l0_selected = len(l0)

    rows: list[dict[str, object]] = []
    for table, batch in (("event_stream", events), ("l2_events", l2), ("l0_profile", l0)):
        for raw in batch:
            record = _normalise(table, raw)
            if not record["content"]:
                report.skipped_empty += 1
                continue
            rows.append(record)

    for table in ("event_stream", "l2_events", "l0_profile"):
        subset = [r for r in rows if r["source_table"] == table]
        report.digests[table] = _digest(subset)
    report.digests["all"] = _digest(rows)
    return rows, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="S3-22 抽取前序（默认 dry-run）")
    parser.add_argument("--cyrene-db", required=True, type=Path)
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--write", action="store_true", help="真正落盘 JSONL")
    parser.add_argument("--out-dir", type=Path, default=Path("/tmp/s322"))
    args = parser.parse_args(argv)

    if not args.cyrene_db.exists():
        sys.stderr.write(f"库不存在: {args.cyrene_db}\n")
        return 2

    rows, report = extract(args.cyrene_db, days=args.days, limit=args.limit)
    print(report.summary())
    print(f"合计待迁 {len(rows)} 条")

    if not args.write:
        print("dry-run：未写任何文件")
        return 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / "s322_extract.jsonl"
    with out.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"已写出 {out}（{len(rows)} 行）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
