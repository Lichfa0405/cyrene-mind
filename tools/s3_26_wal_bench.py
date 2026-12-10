#!/usr/bin/env python3
"""S3-26 WAL concurrency bench (standard library only).

Build a 50k-row synthetic database and run three loads against it. Everything
must live under ``/tmp`` or ``/var/tmp``; any other path is refused before a
byte is written.

1. ``--build --rows 50000``                 synthetic DB from the repo schema
2. ``--import-memories PATH``               import real ``memories.jsonl`` rows
3. ``--readers 32 --writers 0``             pure read
4. ``--readers 8 --writers 2``              read/write mix
5. ``--readers 0 --writers 1 --scenario checkpoint``
   one read transaction is held open for 10 s while writers run.

Every read operation is the recall access path described by the dispatch:
one ``SELECT ... WHERE subject_id = ?`` fetches the candidate set, then the
worker scores/sorts it in Python and takes the top 10. The heavy
per-row ``source_refs`` reads done by ``SQLiteStore.recall`` are intentionally
out of scope (the dispatch pins the load to one statement).

Writer rows use the isolated subject ``bench_writer`` and the ``bench-`` id
prefix, and are deleted again at the end of a run so a rerun starts from the
same row counts.

Examples::

    python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --build --rows 50000
    python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 32 --writers 0 --seconds 60
    python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 8 --writers 2 --seconds 120
    python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 0 --writers 1 \
        --scenario checkpoint --long-reader-seconds 10 --seconds 60
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sqlite3
import sys
import threading
import time
from array import array
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

ALLOWED_ROOTS: Final = (Path("/tmp").resolve(), Path("/var/tmp").resolve())
BENCH_PREFIX: Final = "bench-"
WRITER_SUBJECT: Final = "bench_writer"
DEFAULT_SUBJECT: Final = "cyrene"
DEFAULT_SEED: Final = 26
LIMIT: Final = 10

READ_TERMS: Final = ("用户", "书房", "睡眠", "压力", "家人", "任务", "约定", "关灯")
READ_SQL: Final = (
    "SELECT id, subject_id, kind, content, created_at, superseded_by, confidence, "
    "valid_from, valid_to, metadata_json FROM memories WHERE subject_id = ?"
)
WRITE_CONTENT: Final = (
    "压测写入：用户提到今天的工作安排需要调整，先把三件小事做完，"
    "晚上十一点前关灯休息。这个片段只用来产生 WAL 帧。"
) * 4


# ---------------------------------------------------------------------------
# guards and stats helpers
# ---------------------------------------------------------------------------


def _assert_allowed(path: Path, label: str) -> Path:
    """Refuse anything that is not a path under /tmp or /var/tmp."""
    try:
        resolved = path.resolve()
    except OSError as exc:  # pragma: no cover - path is supplied by the operator
        raise SystemExit(f"{label}: cannot resolve {path!r}: {exc}") from exc
    if not any(resolved == root or resolved.is_relative_to(root) for root in ALLOWED_ROOTS):
        roots = ", ".join(str(root) for root in ALLOWED_ROOTS)
        raise SystemExit(f"refusing to run: {label} must live under {roots}, got {resolved}")
    return resolved


def _wal_path(db: Path) -> Path:
    return Path(f"{db}-wal")


def _wal_bytes(db: Path) -> int:
    try:
        return _wal_path(db).stat().st_size
    except FileNotFoundError:
        return 0


def _percentile(sorted_values: list[int], p: float) -> float:
    """Nearest-rank percentile, values in microseconds."""
    n = len(sorted_values)
    if not n:
        return 0.0
    rank = max(1, math.ceil(p / 100.0 * n))
    return sorted_values[rank - 1] / 1_000.0


def _summarise(values: array, label: str) -> dict[str, Any]:
    if not values:
        return {
            "label": label,
            "ops": 0,
            "p50_ms": None,
            "p95_ms": None,
            "p99_ms": None,
            "max_ms": None,
            "mean_ms": None,
        }
    ordered = sorted(values)
    return {
        "label": label,
        "ops": len(ordered),
        "p50_ms": round(_percentile(ordered, 50), 3),
        "p95_ms": round(_percentile(ordered, 95), 3),
        "p99_ms": round(_percentile(ordered, 99), 3),
        "max_ms": round(ordered[-1] / 1_000.0, 3),
        "mean_ms": round(sum(ordered) / len(ordered) / 1_000.0, 3),
    }


def _merge(arrays: list[array]) -> array:
    merged = array("I")
    for values in arrays:
        merged.extend(values)
    return merged


# ---------------------------------------------------------------------------
# shared state
# ---------------------------------------------------------------------------


@dataclass
class Tally:
    lat_us: array = field(default_factory=lambda: array("I"))
    sql_lat_us: array = field(default_factory=lambda: array("I"))
    windows: dict[int, array] = field(default_factory=dict)
    errors: int = 0
    locked: int = 0
    locked_marks: list[dict[str, Any]] = field(default_factory=list)
    rows: int = 0

    @property
    def ops(self) -> int:
        return len(self.lat_us)


class InFlight:
    """Read-transaction start times, for the 5 s sampler."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started: dict[str, int | None] = {}

    def begin(self, key: str) -> None:
        with self._lock:
            self._started[key] = time.perf_counter_ns()

    def end(self, key: str) -> None:
        with self._lock:
            self._started[key] = None

    def longest_ms(self) -> float:
        now = time.perf_counter_ns()
        with self._lock:
            ages = [now - start for start in self._started.values() if start is not None]
        return round(max(ages) / 1_000_000.0, 3) if ages else 0.0


# ---------------------------------------------------------------------------
# connections
# ---------------------------------------------------------------------------


def _connect(db: Path, busy_timeout_ms: int, *, read_only: bool) -> sqlite3.Connection:
    conn = sqlite3.connect(
        db,
        timeout=busy_timeout_ms / 1_000.0,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
    conn.execute("PRAGMA foreign_keys = ON")
    if read_only:
        conn.execute("PRAGMA query_only = ON")
    return conn


def _record_error(
    tally: Tally,
    exc: sqlite3.Error,
    db: Path | None = None,
    started_at: float | None = None,
    op_started_ns: int | None = None,
) -> None:
    tally.errors += 1
    if "locked" in str(exc).lower():
        tally.locked += 1
        if db is not None:
            tally.locked_marks.append(
                {
                    "t_s": round(time.monotonic() - started_at, 3)
                    if started_at is not None
                    else None,
                    "wal_bytes": _wal_bytes(db),
                    "waited_ms": round((time.perf_counter_ns() - op_started_ns) / 1_000_000.0, 3)
                    if op_started_ns is not None
                    else None,
                    "error": str(exc),
                }
            )


# ---------------------------------------------------------------------------
# workers
# ---------------------------------------------------------------------------


def _read_worker(
    db: Path,
    busy_timeout_ms: int,
    subject: str,
    deadline: float,
    seed: int,
    worker_id: int,
    stop: threading.Event,
    inflight: InFlight,
    tally: Tally,
    start_at: float,
    sample_interval: float,
) -> None:
    if stop.wait(max(0.0, start_at - time.monotonic())):
        return
    conn = _connect(db, busy_timeout_ms, read_only=True)
    rng = random.Random(seed * 1_000 + worker_id)
    key = f"r{worker_id}"
    try:
        while time.monotonic() < deadline and not stop.is_set():
            terms = tuple(rng.sample(READ_TERMS, rng.randint(1, 3)))
            query = " ".join(terms)
            inflight.begin(key)
            started = time.perf_counter_ns()
            try:
                rows = conn.execute(READ_SQL, (subject,)).fetchall()
            except sqlite3.Error as exc:
                inflight.end(key)
                _record_error(tally, exc, db, start_at, started)
                continue
            inflight.end(key)
            tally.sql_lat_us.append((time.perf_counter_ns() - started) // 1_000)

            scored: list[tuple[float, str]] = []
            for row in rows:
                content = str(row[3]).casefold()
                matched = sum(1 for term in terms if term in content)
                scored.append((-matched / len(terms), str(row[0])))
            scored.sort()
            scored[:LIMIT]

            elapsed_us = (time.perf_counter_ns() - started) // 1_000
            tally.lat_us.append(elapsed_us)
            bucket = int((time.monotonic() - start_at) // sample_interval)
            tally.windows.setdefault(bucket, array("I")).append(elapsed_us)
            tally.rows += len(rows)
    finally:
        conn.close()


def _write_worker(
    db: Path,
    busy_timeout_ms: int,
    deadline: float,
    seed: int,
    worker_id: int,
    run_id: str,
    stop: threading.Event,
    tally: Tally,
    lock_wait: Tally,
    start_at: float,
    keep_open: list[sqlite3.Connection],
) -> None:
    if stop.wait(max(0.0, start_at - time.monotonic())):
        return
    conn = _connect(db, busy_timeout_ms, read_only=False)
    handed_off = False
    rng = random.Random(seed * 7_919 + worker_id)
    seq = 0
    try:
        while time.monotonic() < deadline and not stop.is_set():
            seq += 1
            record_id = f"{BENCH_PREFIX}{run_id}-{worker_id}-{seq}"
            content = f"{WRITE_CONTENT}（{record_id}）"
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            created = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            idem = f"bench:{record_id}:{digest[:16]}"
            started = time.perf_counter_ns()
            try:
                conn.execute("BEGIN IMMEDIATE")
                locked_at = time.perf_counter_ns()
                conn.execute(
                    "INSERT INTO memories (id, subject_id, kind, content, importance, "
                    "created_at, superseded_by, idempotency_key, content_sha256, confidence, "
                    "valid_from, valid_to, metadata_json) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        record_id,
                        WRITER_SUBJECT,
                        "semantic",
                        content,
                        None,
                        created,
                        None,
                        idem,
                        digest,
                        0.8,
                        created,
                        None,
                        "{}",
                    ),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO source_refs (memory_id, source_system, source_id, "
                    "content_hash, session_id, message_id) VALUES (?,?,?,?,?,?)",
                    (record_id, "bench", f"src-{seq}", digest, "bench-session", record_id),
                )
                conn.execute("COMMIT")
            except sqlite3.Error as exc:
                _record_error(tally, exc, db, start_at, started)
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                continue
            finished = time.perf_counter_ns()
            tally.lat_us.append((finished - started) // 1_000)
            lock_wait.lat_us.append((locked_at - started) // 1_000)
            rng.random()  # keep the RNG state deterministic and used
        keep_open.append(conn)
        handed_off = True
    finally:
        if not handed_off:
            conn.close()


def _long_reader(
    db: Path,
    busy_timeout_ms: int,
    subject: str,
    hold_seconds: float,
    delay_seconds: float,
    stop: threading.Event,
    inflight: InFlight,
) -> None:
    """Hold one read transaction open, then release it."""
    conn = _connect(db, busy_timeout_ms, read_only=True)
    try:
        if stop.wait(delay_seconds):
            return
        inflight.begin("long")
        conn.execute("BEGIN")
        conn.execute(READ_SQL, (subject,)).fetchall()
        if stop.wait(hold_seconds):
            conn.execute("COMMIT")
            inflight.end("long")
            return
        conn.execute("COMMIT")
        inflight.end("long")
    except sqlite3.Error:
        inflight.end("long")
    finally:
        conn.close()


def _checkpoint_worker(
    db: Path,
    busy_timeout_ms: int,
    stop: threading.Event,
    samples: list[dict[str, Any]],
    guard: threading.Lock,
) -> None:
    conn = _connect(db, busy_timeout_ms, read_only=False)
    started_run = time.monotonic()
    try:
        while not stop.wait(1.0):
            started = time.perf_counter_ns()
            try:
                row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            except sqlite3.Error as exc:
                with guard:
                    samples.append(
                        {
                            "t_s": round(time.monotonic() - started_run, 3),
                            "duration_ms": round(
                                (time.perf_counter_ns() - started) / 1_000_000.0, 3
                            ),
                            "error": str(exc),
                        }
                    )
                continue
            with guard:
                samples.append(
                    {
                        "t_s": round(time.monotonic() - started_run, 3),
                        "duration_ms": round((time.perf_counter_ns() - started) / 1_000_000.0, 3),
                        "busy": int(row[0]) if row else None,
                        "log_frames": int(row[1]) if row else None,
                        "checkpointed_frames": int(row[2]) if row else None,
                    }
                )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# setup / teardown
# ---------------------------------------------------------------------------

SYNTH_SENTENCES: Final = (
    "用户今天提到最近睡眠不好，工作压力大，但又不想让家人担心。",
    "我们约定先把每天的任务拆小，晚上十一点前关灯。",
    "他在书房里聊了很久，说这句话的时候语气很轻，像是在自言自语。",
    "用户希望周末能留出两个小时，不安排任何会议。",
    "上次提到的体检报告还没有拿到，需要再提醒一次。",
    "她喜欢在晚饭后散步，路线通常是从小区东门绕一圈。",
    "这个项目最难的阶段已经过去，剩下的是收尾和验收。",
    "用户对新版界面的第一反应是信息太多，找不到重点。",
    "我们决定把这件事记下来，等下周复盘时再看要不要调整。",
    "他不太喜欢被追问细节，更愿意先听完再给结论。",
    "今天的会议改到下午三点，地点还是原来的会议室。",
    "用户提到家里老人最近在学用手机支付，需要耐心一点。",
)


def _cn_text(rng: random.Random, target: int) -> str:
    parts: list[str] = []
    total = 0
    while total < target:
        sentence = rng.choice(SYNTH_SENTENCES)
        parts.append(sentence)
        total += len(sentence)
    return "".join(parts)[:target]


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_synth_db(
    db: Path, rows: int, events: int, seed: int, subjects: int
) -> dict[str, Any]:
    """Create a fresh synthetic DB using the repo's real v1 schema.

    ``rows`` is the number of memories across ``subjects`` subjects; the recall
    subject ``cyrene`` gets ``ceil(rows / subjects)`` of them, so a read stays
    selective while the table itself is 50k rows. Lengths are deliberately
    mixed: ~25% short profile-like rows, 50% medium, 25% long episodic rows.
    Events are long payloads. Everything is seeded.
    """
    if rows < 1:
        raise SystemExit("--rows must be >= 1")
    if events < 0:
        raise SystemExit("--events must be >= 0")
    if subjects < 1:
        raise SystemExit("--subjects must be >= 1")

    for suffix in ("", "-wal", "-shm"):
        Path(f"{db}{suffix}").unlink(missing_ok=True)

    repo_src = Path(__file__).resolve().parents[1] / "src"
    if str(repo_src) not in sys.path:
        sys.path.insert(0, str(repo_src))
    from cyrene_mind.adapters.sqlite_schema import (  # noqa: PLC0415
        CURRENT_SCHEMA_VERSION,
        create_schema_v1,
    )

    rng = random.Random(seed)
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN")
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        create_schema_v1(conn)
        conn.execute(
            "INSERT INTO schema_version (version) VALUES (?)", (CURRENT_SCHEMA_VERSION,)
        )

        base = datetime(2024, 1, 1, tzinfo=UTC)
        buckets = {"short": 0, "medium": 0, "long": 0}
        for index in range(rows):
            roll = rng.random()
            if roll < 0.25:
                length = rng.randint(20, 80)
                kind = rng.choice(("semantic", "affective", "relational"))
                bucket = "short"
            elif roll < 0.75:
                length = rng.randint(100, 400)
                kind = rng.choice(("semantic", "episodic", "procedural"))
                bucket = "medium"
            else:
                length = rng.randint(500, 2_000)
                kind = "episodic"
                bucket = "long"
            buckets[bucket] += 1
            content = _cn_text(rng, length)
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            record_id = f"synth_mem_{index:06d}"
            created = base + timedelta(seconds=index * 613 + rng.randint(0, 300))
            subject = DEFAULT_SUBJECT if index % subjects == 0 else f"subject_{index % subjects:04d}"
            conn.execute(
                "INSERT INTO memories (id, subject_id, kind, content, importance, "
                "created_at, superseded_by, idempotency_key, content_sha256, confidence, "
                "valid_from, valid_to, metadata_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    record_id,
                    subject,
                    kind,
                    content,
                    None,
                    _iso(created),
                    None,
                    f"synth:mem:{index}:{digest[:16]}",
                    digest,
                    round(0.5 + rng.random() * 0.49, 3),
                    _iso(created),
                    None,
                    json.dumps({"source": "synth", "bucket": bucket}, ensure_ascii=False),
                ),
            )
            conn.execute(
                "INSERT OR IGNORE INTO source_refs (memory_id, source_system, source_id, "
                "content_hash, session_id, message_id) VALUES (?,?,?,?,?,?)",
                (
                    record_id,
                    "synth",
                    f"msg_{index:06d}",
                    digest,
                    f"sess_{index % 97:03d}",
                    f"m_{index:06d}",
                ),
            )

        for index in range(events):
            text = _cn_text(rng, rng.randint(500, 2_000))
            event_id = f"synth_evt_{index:06d}"
            occurred = base + timedelta(seconds=index * 997 + rng.randint(0, 300))
            payload = {
                "event_id": event_id,
                "event_type": "message.received",
                "subject_id": DEFAULT_SUBJECT
                if index % subjects == 0
                else f"subject_{index % subjects:04d}",
                "occurred_at": _iso(occurred),
                "payload": {
                    "text": text,
                    "session_id": f"sess_{index % 97:03d}",
                    "message_id": f"m_{index:06d}",
                    "channel": "synth",
                },
            }
            payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            digest = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
            conn.execute(
                "INSERT INTO events (id, subject_id, kind, content, occurred_at, "
                "source_system, source_id, idempotency_key, created_at, payload_json) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    payload["subject_id"],
                    "message.received",
                    text[:120],
                    _iso(occurred),
                    "synth",
                    f"m_{index:06d}",
                    f"synth:evt:{index}:{digest[:16]}",
                    _iso(occurred + timedelta(seconds=1)),
                    payload_json,
                ),
            )
            conn.execute(
                "INSERT OR IGNORE INTO event_source_refs (event_id, source_system, source_id, "
                "content_hash, session_id, message_id) VALUES (?,?,?,?,?,?)",
                (
                    event_id,
                    "synth",
                    f"m_{index:06d}",
                    digest,
                    f"sess_{index % 97:03d}",
                    f"m_{index:06d}",
                ),
            )

        conn.execute("COMMIT")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()

    return {
        "db": str(db),
        "db_bytes": db.stat().st_size,
        "rows": rows,
        "events": events,
        "buckets": buckets,
        "seed": seed,
        "subjects": subjects,
        "cyrene_memories": sum(1 for i in range(rows) if i % subjects == 0),
    }


def _build_real_db(db: Path, source: Path, subject: str, seed: int) -> dict[str, Any]:
    """Create a fresh DB from a real ``memories.jsonl`` export.

    The export carries only ``id / kind / content / importance / created_at``.
    ``confidence`` is absent, so it defaults to 0.9 (the value
    ``eval/generate_from_db.py`` uses for generated records); the provenance row
    follows that file's ``SourceRef`` shape — ``source_system`` + ``source_id``,
    with ``content_hash`` filled from the content. No events are imported: the
    export has none.
    """
    source = source.expanduser()
    if not source.is_file():
        raise SystemExit(f"--import-memories not found: {source}")
    subject = subject.strip()
    if not subject:
        raise SystemExit("--import-subject must be a non-blank string")

    allowed_kinds = {
        "episodic",
        "semantic",
        "procedural",
        "relational",
        "affective",
        "prospective",
    }
    records: list[tuple[str, str, str, str]] = []
    kinds: dict[str, int] = {}
    file_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    with source.open("r", encoding="utf-8") as handle:
        for lineno, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{source}:{lineno}: not JSON: {exc}") from exc
            if not isinstance(raw, dict):
                raise SystemExit(f"{source}:{lineno}: line is not a JSON object")
            record_id = str(raw.get("id") or "").strip()
            content = str(raw.get("content") or "").strip()
            kind = str(raw.get("kind") or "").strip()
            created_raw = str(raw.get("created_at") or "").strip()
            if not record_id or not content or not kind or not created_raw:
                raise SystemExit(f"{source}:{lineno}: id/content/kind/created_at must be non-blank")
            if kind not in allowed_kinds:
                raise SystemExit(f"{source}:{lineno}: unsupported kind {kind!r}")
            text = created_raw[:-1] + "+00:00" if created_raw.endswith(("Z", "z")) else created_raw
            try:
                created = datetime.fromisoformat(text).astimezone(UTC)
            except ValueError as exc:
                raise SystemExit(
                    f"{source}:{lineno}: created_at is not ISO-8601: {created_raw!r}"
                ) from exc
            kinds[kind] = kinds.get(kind, 0) + 1
            records.append((record_id, kind, content, _iso(created)))

    if not records:
        raise SystemExit(f"{source}: no memory rows found")

    for suffix in ("", "-wal", "-shm"):
        Path(f"{db}{suffix}").unlink(missing_ok=True)

    repo_src = Path(__file__).resolve().parents[1] / "src"
    if str(repo_src) not in sys.path:
        sys.path.insert(0, str(repo_src))
    from cyrene_mind.adapters.sqlite_schema import (  # noqa: PLC0415
        CURRENT_SCHEMA_VERSION,
        create_schema_v1,
    )

    lengths: list[int] = []
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN")
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        create_schema_v1(conn)
        conn.execute(
            "INSERT INTO schema_version (version) VALUES (?)", (CURRENT_SCHEMA_VERSION,)
        )
        for record_id, kind, content, created in records:
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            lengths.append(len(content))
            conn.execute(
                "INSERT INTO memories (id, subject_id, kind, content, importance, "
                "created_at, superseded_by, idempotency_key, content_sha256, confidence, "
                "valid_from, valid_to, metadata_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    record_id,
                    subject,
                    kind,
                    content,
                    None,
                    created,
                    None,
                    f"real:{record_id}:{digest[:16]}",
                    digest,
                    0.9,
                    created,
                    None,
                    json.dumps({"source": "memories.jsonl", "seed": seed}, ensure_ascii=False),
                ),
            )
            conn.execute(
                "INSERT OR IGNORE INTO source_refs (memory_id, source_system, source_id, "
                "content_hash, session_id, message_id) VALUES (?,?,?,?,?,?)",
                (record_id, "memories-jsonl", record_id, digest, None, record_id),
            )
        conn.execute("COMMIT")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()

    return {
        "db": str(db),
        "db_bytes": db.stat().st_size,
        "rows": len(records),
        "events": 0,
        "subject": subject,
        "kinds": kinds,
        "source": str(source),
        "source_sha256": file_sha,
        "content_chars": {
            "min": min(lengths),
            "max": max(lengths),
            "mean": round(sum(lengths) / len(lengths), 1),
        },
        "seed": seed,
    }


def _probe_pragmas(db: Path) -> dict[str, Any]:
    """Read-only probe. journal_mode persists; synchronous/busy_timeout are
    connection-scoped, so a fresh connection reports defaults, not the app's
    per-connection values."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        synchronous = int(conn.execute("PRAGMA synchronous").fetchone()[0])
        busy_timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
    finally:
        conn.close()
    return {
        "journal_mode": journal,
        "synchronous": synchronous,
        "busy_timeout_probe_ms": busy_timeout,
    }


def _prepare(db: Path) -> int:
    """Delete rows left by a crashed run and truncate the WAL.

    Returns the number of stale rows removed.
    """
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        stale = int(
            conn.execute(
                "SELECT count(*) FROM memories WHERE id LIKE ?", (f"{BENCH_PREFIX}%",)
            ).fetchone()[0]
        )
        if stale:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "DELETE FROM source_refs WHERE memory_id LIKE ?", (f"{BENCH_PREFIX}%",)
            )
            conn.execute("DELETE FROM memories WHERE id LIKE ?", (f"{BENCH_PREFIX}%",))
            conn.execute("COMMIT")
        freelist = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
        if stale or freelist:
            conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return stale


def _cleanup(db: Path) -> dict[str, float]:
    conn = sqlite3.connect(db, isolation_level=None)
    started = time.perf_counter_ns()
    try:
        drain_started = time.perf_counter_ns()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        drain_ms = (time.perf_counter_ns() - drain_started) / 1_000_000.0
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM source_refs WHERE memory_id LIKE ?", (f"{BENCH_PREFIX}%",))
        conn.execute("DELETE FROM memories WHERE id LIKE ?", (f"{BENCH_PREFIX}%",))
        conn.execute("COMMIT")
        freelist = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
        if freelist:
            conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return {
        "drain_checkpoint_ms": round(drain_ms, 3),
        "total_ms": round((time.perf_counter_ns() - started) / 1_000_000.0, 3),
    }


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


def run(args: argparse.Namespace) -> dict[str, Any]:
    db = _assert_allowed(Path(args.db), "--db")
    if not db.is_file():
        raise SystemExit(f"--db does not exist: {db}")
    if args.readers < 0 or args.writers < 0:
        raise SystemExit("--readers/--writers must be >= 0")
    if args.seconds <= 0:
        raise SystemExit("--seconds must be > 0")
    if args.busy_timeout_ms < 0:
        raise SystemExit("--busy-timeout-ms must be >= 0")

    scenario = args.scenario
    if scenario == "auto":
        if args.long_reader_seconds > 0:
            scenario = "checkpoint"
        elif args.writers > 0:
            scenario = "mixed"
        else:
            scenario = "read"
    if scenario == "checkpoint" and args.writers == 0:
        raise SystemExit("checkpoint scenario needs at least one writer")
    if scenario == "checkpoint" and args.long_reader_seconds <= 0:
        args.long_reader_seconds = 10.0
    if scenario == "read" and args.writers:
        raise SystemExit("read scenario cannot have writers")
    if scenario == "mixed" and args.writers == 0:
        raise SystemExit("mixed scenario needs at least one writer")

    pragmas = _probe_pragmas(db)
    if pragmas["journal_mode"] != "wal":
        raise SystemExit(
            f"--db is not in WAL mode (journal_mode={pragmas['journal_mode']}); "
            "this bench only measures WAL"
        )

    stale = _prepare(db)
    start_db_bytes = db.stat().st_size
    run_id = f"{os.getpid()}-{int(time.time())}"
    stop = threading.Event()
    inflight = InFlight()
    read_tallies = [Tally() for _ in range(args.readers)]
    write_tallies = [Tally() for _ in range(args.writers)]
    lock_tallies = [Tally() for _ in range(args.writers)]
    writer_connections: list[sqlite3.Connection] = []
    wal_samples: list[dict[str, Any]] = []
    checkpoint_samples: list[dict[str, Any]] = []
    checkpoint_guard = threading.Lock()

    start_at = time.monotonic() + 0.3
    deadline = start_at + args.seconds
    threads: list[threading.Thread] = []

    for wid in range(args.readers):
        threads.append(
            threading.Thread(
                target=_read_worker,
                args=(
                    db,
                    args.busy_timeout_ms,
                    args.subject,
                    deadline,
                    args.seed,
                    wid,
                    stop,
                    inflight,
                    read_tallies[wid],
                    start_at,
                    args.sample_interval,
                ),
                name=f"reader-{wid}",
            )
        )
    for wid in range(args.writers):
        threads.append(
            threading.Thread(
                target=_write_worker,
                args=(
                    db,
                    args.busy_timeout_ms,
                    deadline,
                    args.seed,
                    wid,
                    run_id,
                    stop,
                    write_tallies[wid],
                    lock_tallies[wid],
                    start_at,
                    writer_connections,
                ),
                name=f"writer-{wid}",
            )
        )
    if scenario == "checkpoint":
        threads.append(
            threading.Thread(
                target=_long_reader,
                args=(
                    db,
                    args.busy_timeout_ms,
                    args.subject,
                    args.long_reader_seconds,
                    min(2.0, args.seconds * 0.1),
                    stop,
                    inflight,
                ),
                name="long-reader",
                daemon=True,
            )
        )
        threads.append(
            threading.Thread(
                target=_checkpoint_worker,
                args=(db, args.busy_timeout_ms, stop, checkpoint_samples, checkpoint_guard),
                name="checkpointer",
                daemon=True,
            )
        )

    def sampler() -> None:
        next_sample = start_at + args.sample_interval
        window_index = 0
        while next_sample <= deadline + 1e-6:
            delay = next_sample - time.monotonic()
            if delay > 0 and stop.wait(delay):
                return
            if stop.is_set():
                return
            wal_samples.append(
                {
                    "t_s": round(time.monotonic() - start_at, 3),
                    "window": window_index,
                    "wal_bytes": _wal_bytes(db),
                    "longest_read_ms": inflight.longest_ms(),
                }
            )
            window_index += 1
            next_sample += args.sample_interval

    threads.append(threading.Thread(target=sampler, args=(), name="sampler", daemon=True))

    started_wall = time.perf_counter()
    for thread in threads:
        thread.start()
    time.sleep(max(0.0, deadline - time.monotonic()) + 0.1)
    stop.set()
    for thread in threads:
        thread.join(timeout=5.0)
    elapsed = time.perf_counter() - started_wall

    final_checkpoint: dict[str, Any] | None = None
    if writer_connections:
        checkpoint_started = time.perf_counter_ns()
        row = writer_connections[0].execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        final_checkpoint = {
            "duration_ms": round(
                (time.perf_counter_ns() - checkpoint_started) / 1_000_000.0, 3
            ),
            "busy": int(row[0]) if row else None,
            "log_frames": int(row[1]) if row else None,
            "checkpointed_frames": int(row[2]) if row else None,
        }
        for connection in writer_connections:
            connection.close()
        writer_connections.clear()

    wal_final = _wal_bytes(db)
    wal_peak = max([sample["wal_bytes"] for sample in wal_samples] + [wal_final])
    read_lat = _merge([tally.lat_us for tally in read_tallies])
    read_sql_lat = _merge([tally.sql_lat_us for tally in read_tallies])
    write_lat = _merge([tally.lat_us for tally in write_tallies])
    lock_lat = _merge([tally.lat_us for tally in lock_tallies])
    read_errors = sum(tally.errors for tally in read_tallies)
    read_locked = sum(tally.locked for tally in read_tallies)
    read_rows = sum(tally.rows for tally in read_tallies)
    write_errors = sum(tally.errors for tally in write_tallies)
    write_locked = sum(tally.locked for tally in write_tallies)
    read_summary = _summarise(read_lat, "read")
    read_sql_summary = _summarise(read_sql_lat, "read_sql")
    write_summary = _summarise(write_lat, "write")
    lock_summary = _summarise(lock_lat, "write_lock_wait")
    read_summary.update(
        {
            "errors": read_errors,
            "database_is_locked": read_locked,
            "rows_fetched": read_rows,
            "rows_per_op": round(read_rows / len(read_lat), 1) if read_lat else None,
            "throughput_ops_s": round(len(read_lat) / elapsed, 2) if elapsed else None,
        }
    )
    write_summary.update(
        {
            "errors": write_errors,
            "database_is_locked": write_locked,
            "throughput_ops_s": round(len(write_lat) / elapsed, 2) if elapsed else None,
            "locked_marks": [mark for tally in write_tallies for mark in tally.locked_marks],
        }
    )
    read_summary["locked_marks"] = [
        mark for tally in read_tallies for mark in tally.locked_marks
    ]

    window_values: dict[int, array] = {}
    for tally in read_tallies:
        for index, values in tally.windows.items():
            window_values.setdefault(index, array("I")).extend(values)
    for sample in wal_samples:
        window = _summarise(window_values.get(int(sample.get("window", -1)), array("I")), "window")
        sample["read_ops"] = window["ops"]
        sample["read_p50_ms"] = window["p50_ms"]
        sample["read_p95_ms"] = window["p95_ms"]
        sample["read_p99_ms"] = window["p99_ms"]

    result: dict[str, Any] = {
        "scenario": scenario,
        "db": str(db),
        "seed": args.seed,
        "subject": args.subject,
        "seconds": args.seconds,
        "elapsed_s": round(elapsed, 2),
        "readers": args.readers,
        "writers": args.writers,
        "long_reader_seconds": args.long_reader_seconds if scenario == "checkpoint" else 0,
        "busy_timeout_used_ms": args.busy_timeout_ms,
        "pragmas": pragmas,
        "db_bytes": start_db_bytes,
        "stale_rows_removed": stale,
        "read": read_summary,
        "read_sql": read_sql_summary,
        "write": write_summary,
        "write_lock_wait": lock_summary,
        "final_checkpoint": final_checkpoint,
        "wal_peak_bytes": wal_peak,
        "wal_final_bytes": wal_final,
        "wal_samples": wal_samples,
        "checkpoint_samples": checkpoint_samples,
    }

    result["cleanup"] = _cleanup(db)
    result["wal_after_cleanup_bytes"] = _wal_bytes(db)
    return result


# ---------------------------------------------------------------------------
# reporting
# ---------------------------------------------------------------------------


def _fmt_ms(value: float | None) -> str:
    return f"{value:.3f}ms" if value is not None else "n/a"


def _print_report(result: dict[str, Any]) -> None:
    pragmas = result["pragmas"]
    print("== S3-26 WAL bench ==")
    print(
        f"scenario={result['scenario']} db={result['db']} "
        f"seconds={result['seconds']} readers={result['readers']} "
        f"writers={result['writers']} seed={result['seed']}"
    )
    print(
        "pragmas: "
        f"journal_mode={pragmas['journal_mode']} "
        f"synchronous={pragmas['synchronous']} "
        f"busy_timeout_probe={pragmas['busy_timeout_probe_ms']}ms "
        f"busy_timeout_used={result['busy_timeout_used_ms']}ms"
    )
    print(f"db_bytes={result['db_bytes']} stale_rows_removed={result['stale_rows_removed']}")

    read = result["read"]
    print(
        f"read: ops={read['ops']} errors={read['errors']} "
        f"locked={read['database_is_locked']} rows/op={read['rows_per_op']} "
        f"throughput={read['throughput_ops_s']}/s"
    )
    print(
        f"  P50={_fmt_ms(read['p50_ms'])} P95={_fmt_ms(read['p95_ms'])} "
        f"P99={_fmt_ms(read['p99_ms'])} max={_fmt_ms(read['max_ms'])} "
        f"mean={_fmt_ms(read['mean_ms'])}"
    )
    read_sql = result["read_sql"]
    print(
        f"  SQL-only (execute+fetch): P50={_fmt_ms(read_sql['p50_ms'])} "
        f"P95={_fmt_ms(read_sql['p95_ms'])} P99={_fmt_ms(read_sql['p99_ms'])} "
        f"max={_fmt_ms(read_sql['max_ms'])}"
    )

    write = result["write"]
    if write["ops"] or write["errors"]:
        lock = result["write_lock_wait"]
        print(
            f"write: ops={write['ops']} errors={write['errors']} "
            f"locked={write['database_is_locked']} throughput={write['throughput_ops_s']}/s"
        )
        print(
            f"  P50={_fmt_ms(write['p50_ms'])} P95={_fmt_ms(write['p95_ms'])} "
            f"P99={_fmt_ms(write['p99_ms'])} max={_fmt_ms(write['max_ms'])} "
            f"mean={_fmt_ms(write['mean_ms'])}"
        )
        print(
            f"  lock-wait P50={_fmt_ms(lock['p50_ms'])} P95={_fmt_ms(lock['p95_ms'])} "
            f"P99={_fmt_ms(lock['p99_ms'])} max={_fmt_ms(lock['max_ms'])}"
        )
        if write["locked_marks"]:
            print("  locked moments (wal_bytes at the moment):")
            for mark in write["locked_marks"]:
                print(
                    f"    t={mark['t_s']}s waited={mark['waited_ms']}ms "
                    f"wal={mark['wal_bytes']}B ({mark['wal_bytes'] / 1024 / 1024:.2f} MiB)"
                )

    print(f"WAL samples ({result['wal_samples'][0]['t_s'] if result['wal_samples'] else 0}s ->):")
    for sample in result["wal_samples"]:
        print(
            f"  t={sample['t_s']:>6.2f}s wal={sample['wal_bytes']:>10d}B "
            f"({sample['wal_bytes'] / 1024 / 1024:.2f} MiB) "
            f"read_ops={sample['read_ops']} read_P95={_fmt_ms(sample['read_p95_ms'])} "
            f"longest_read={sample['longest_read_ms']:.3f}ms"
        )
    if result["checkpoint_samples"]:
        print("checkpoint attempts (wal_checkpoint(TRUNCATE)):")
        for item in result["checkpoint_samples"]:
            if "error" in item:
                print(f"  t={item['t_s']:>6.2f}s error={item['error']} {item['duration_ms']}ms")
            else:
                print(
                    f"  t={item['t_s']:>6.2f}s busy={item['busy']} "
                    f"log={item['log_frames']} checkpointed={item['checkpointed_frames']} "
                    f"duration={item['duration_ms']}ms"
                )
    print(
        f"wal_peak={result['wal_peak_bytes']}B "
        f"({result['wal_peak_bytes'] / 1024 / 1024:.2f} MiB) "
        f"wal_final={result['wal_final_bytes']}B "
        f"wal_after_cleanup={result['wal_after_cleanup_bytes']}B"
    )
    cleanup = result["cleanup"]
    print(
        f"cleanup: drain_checkpoint={cleanup['drain_checkpoint_ms']:.1f}ms "
        f"total(delete+vacuum+truncate)={cleanup['total_ms']:.1f}ms"
    )
    final_checkpoint = result["final_checkpoint"]
    if final_checkpoint:
        print(
            f"final checkpoint after stop: busy={final_checkpoint['busy']} "
            f"log={final_checkpoint['log_frames']} "
            f"checkpointed={final_checkpoint['checkpointed_frames']} "
            f"duration={final_checkpoint['duration_ms']:.1f}ms"
        )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="S3-26 WAL concurrency bench (copy only)")
    parser.add_argument("--db", required=True, help="path to the .db copy under /tmp or /var/tmp")
    parser.add_argument(
        "--build",
        action="store_true",
        help="create a fresh synthetic database at --db, then exit",
    )
    parser.add_argument("--rows", type=int, default=50_000, help="memories to synthesize")
    parser.add_argument(
        "--import-memories",
        metavar="PATH",
        help="create a fresh database from a real memories.jsonl export, then exit",
    )
    parser.add_argument(
        "--import-subject",
        default=DEFAULT_SUBJECT,
        help=f"subject_id assigned to imported rows (default {DEFAULT_SUBJECT})",
    )
    parser.add_argument(
        "--subjects",
        type=int,
        default=200,
        help="number of subjects the memories are split across (default 200)",
    )
    parser.add_argument(
        "--events",
        type=int,
        default=None,
        help="events to synthesize (default: rows // 10)",
    )
    parser.add_argument("--readers", type=int, default=8)
    parser.add_argument("--writers", type=int, default=0)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument(
        "--scenario",
        choices=("auto", "read", "mixed", "checkpoint"),
        default="auto",
        help="auto: checkpoint if --long-reader-seconds > 0, else mixed if writers > 0",
    )
    parser.add_argument(
        "--long-reader-seconds",
        type=float,
        default=0.0,
        help="how long the checkpoint scenario holds its read transaction (default 10 s)",
    )
    parser.add_argument(
        "--busy-timeout-ms",
        type=int,
        default=5_000,
        help="per-connection busy_timeout used by every worker (default 5000, like SQLiteStore)",
    )
    parser.add_argument("--subject", default=DEFAULT_SUBJECT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--sample-interval", type=float, default=5.0)
    parser.add_argument(
        "--json-out",
        help="optional JSON summary path (must be under /tmp or /var/tmp)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.sample_interval <= 0:
        raise SystemExit("--sample-interval must be > 0")
    if args.build and args.import_memories:
        raise SystemExit("--build and --import-memories are mutually exclusive")
    if args.build or args.import_memories:
        db = _assert_allowed(Path(args.db), "--db")
        if args.import_memories:
            info = _build_real_db(
                db, Path(args.import_memories), args.import_subject, args.seed
            )
        else:
            events = args.events if args.events is not None else max(1, args.rows // 10)
            info = _build_synth_db(db, args.rows, events, args.seed, args.subjects)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    json_out: Path | None = None
    if args.json_out:
        json_out = _assert_allowed(Path(args.json_out), "--json-out")
    result = run(args)
    _print_report(result)
    if json_out is not None:
        json_out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"json written: {json_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
