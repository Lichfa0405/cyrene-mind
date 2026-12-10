"""Issue #12 acceptance scenario: cross-session trustworthy recall (offline).

This is a thin, reproducible runner. It composes existing pieces instead of
re-implementing them:

* :func:`cyrene_mind.runtime.build_runtime` + :class:`FixedClock` for the Core
  sessions and the reopen boundaries;
* ``tools/s3_22_extract.py`` to turn synthetic L0 rows into neutral JSONL;
* ``tools/l0_profile_projection.py`` to project those rows into versioned
  ``profile_snapshots``;
* the existing recall pipeline (ranking / provenance gate / budget) for the
  session C questions.

Only temporary SQLite files are used. Nothing here reads the production
database, the plugin, the AstrBot host, or the network.

The output is deliberately machine-readable: one JSON object per check and one
JSONL line per check. A check is ``pass`` when the observed value matches the
expected capability, ``gap`` when the current mechanism is missing a capability
the scenario needs, and ``fail`` when the run observed something unexpected.

Exit codes: 0 = every check passed, 1 = at least one gap/failure was reported,
2 = setup error (a tool or fixture could not run).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from cyrene_mind.adapters.astrbot_mapping import to_event_envelope  # noqa: E402
from cyrene_mind.application.pipeline import PipelineConfig  # noqa: E402
from cyrene_mind.domain.models import (  # noqa: E402
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
    SourceRef,
)
from cyrene_mind.runtime import FixedClock, build_runtime  # noqa: E402

ISSUE_NUMBER: Final = 12
ISSUE_URL: Final = "https://github.com/Lichfa0405/Cyrene-Mind/issues/12"
BASELINE: Final = "bd039210147b35dd4a3273a59690321dff086b2a"
BRANCH: Final = "s3/cross-session-memory-acceptance"
SCOPE: Final = "Core layer only: no live AstrBot host, no plugin, no production data"

SUBJECT_ALPHA: Final = "subject-alpha"
SUBJECT_BETA: Final = "subject-beta"
SESSION_A: Final = "session-A"
SESSION_B: Final = "session-B"
SESSION_C: Final = "session-C"

T_SESSION_A: Final = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
T_SESSION_B: Final = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
T_QUERY: Final = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)

SOURCE_SYSTEM: Final = "synthetic_chat"

# The write pipeline stays off so the synthetic records are stored verbatim;
# the recall pipeline is fully on, which is what session C exercises.
SCENARIO_CONFIG: Final = PipelineConfig(
    enable_extraction=False,
    enable_dedup=False,
    enable_ranking=True,
    enable_gate=True,
    enable_budget=True,
)

EXIT_OK: Final = 0
EXIT_GAPS: Final = 1
EXIT_SETUP_ERROR: Final = 2


# --- deterministic synthetic records ---------------------------------------


def _source_ref(session_id: str, source_id: str, content: str) -> SourceRef:
    return SourceRef(
        source_system=SOURCE_SYSTEM,
        source_id=source_id,
        content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        session_id=session_id,
        message_id=source_id,
    )


def _memory(
    record_id: str,
    subject_id: str,
    when: datetime,
    content: str,
    session_id: str,
    source_id: str,
) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id=subject_id,
        kind=MemoryKind.EPISODIC,
        content=content,
        created_at=when,
        confidence=0.9,
        source_refs=(_source_ref(session_id, source_id, content),),
    )


def _event(
    event_id: str,
    subject_id: str,
    when: datetime,
    content: str,
    session_id: str,
    source_id: str,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id,
        subject_id=subject_id,
        event_type="chat.message",
        occurred_at=when,
        recorded_at=when,
        source_refs=(_source_ref(session_id, source_id, content),),
        payload={"content": content, "session_id": session_id},
    )


def _record(
    runtime: Any,
    *,
    record_id: str,
    subject_id: str,
    when: datetime,
    content: str,
    session_id: str,
    source_id: str,
    idempotency_key: str,
) -> None:
    runtime.service.record(
        _memory(record_id, subject_id, when, content, session_id, source_id),
        _event(f"evt-{record_id}", subject_id, when, content, session_id, source_id),
        idempotency_key=idempotency_key,
    )


# --- fixtures and offline tools -------------------------------------------


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        text = line.strip()
        if not text:
            continue
        row = json.loads(text)
        if not isinstance(row, dict):
            raise ValueError(f"{path}:{line_no}: row is not a JSON object")
        rows.append(row)
    return rows


def _epoch(value: object) -> float:
    text = str(value).strip()
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _seed_source_db(path: Path, rows: list[dict[str, Any]]) -> None:
    """Create the three tables ``s3_22_extract.py`` reads and fill L0 rows."""

    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE event_stream (
                id TEXT, session TEXT, user_id TEXT, kind TEXT, role TEXT,
                content TEXT, sha256 TEXT, ref TEXT, source TEXT,
                created_at REAL
            );
            CREATE TABLE l2_events (
                id TEXT, user_id TEXT, event_time REAL, content TEXT,
                sentiment TEXT, tags TEXT, importance REAL, created_at REAL,
                emotion_note TEXT
            );
            CREATE TABLE l0_profile (
                id INTEGER, user_id TEXT, category TEXT, key TEXT, value TEXT,
                confidence REAL, created_at REAL, updated_at REAL
            );
            """
        )
        for row in rows:
            if row.get("source_table") != "l0_profile":
                continue
            conn.execute(
                "INSERT INTO l0_profile VALUES (?,?,?,?,?,?,?,?)",
                (
                    int(str(row["source_pk"])),
                    row["user_id"],
                    row.get("category"),
                    row["key"],
                    row["content"],
                    0.9,
                    _epoch(row["created_at"]),
                    _epoch(row["updated_at"]),
                ),
            )
        conn.commit()
    finally:
        conn.close()


def _run_tool(command: list[str], *, label: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, *command],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(
            f"{label} failed with exit {result.returncode}: "
            f"{result.stdout.strip()} {result.stderr.strip()}"
        )
    return result


def _extract_l0(work: Path, name: str, rows: list[dict[str, Any]]) -> tuple[Path, str]:
    source_db = work / f"source_{name}.db"
    out_dir = work / f"extract_{name}"
    _seed_source_db(source_db, rows)
    result = _run_tool(
        [
            str(REPO_ROOT / "tools" / "s3_22_extract.py"),
            "--cyrene-db",
            str(source_db),
            "--days",
            "3650",
            "--limit",
            "10",
            "--write",
            "--out-dir",
            str(out_dir),
        ],
        label=f"s3_22_extract({name})",
    )
    return out_dir / "s322_extract.jsonl", result.stdout


def _project_l0(
    work: Path, name: str, input_path: Path, core_db: Path
) -> tuple[dict[str, Any], str]:
    report_path = work / f"projection_{name}.json"
    result = _run_tool(
        [
            str(REPO_ROOT / "tools" / "l0_profile_projection.py"),
            "--input",
            str(input_path),
            "--db",
            str(core_db),
            "--write",
            "--json",
            str(report_path),
        ],
        label=f"l0_profile_projection({name})",
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if result.returncode != 0:
        raise RuntimeError(
            f"l0_profile_projection({name}) reported conflicts/errors: "
            f"{result.stdout.strip()}"
        )
    return report, result.stdout


# --- observation helpers ---------------------------------------------------


def _profile_entry(
    snapshot: ProfileSnapshot | None, attribute_key: str
) -> dict[str, Any] | None:
    if snapshot is None:
        return None
    raw = snapshot.attributes.get(attribute_key)
    return raw if isinstance(raw, dict) else None


def _profile_view(snapshot: ProfileSnapshot | None) -> dict[str, Any] | None:
    if snapshot is None:
        return None
    return {
        "subject_id": snapshot.subject_id,
        "version": snapshot.version,
        "updated_at": snapshot.updated_at.isoformat().replace("+00:00", "Z"),
        "attributes": snapshot.attributes,
    }


def _hit_view(hit: RecallHit) -> dict[str, Any]:
    return {
        "record_id": hit.memory.record_id,
        "subject_id": hit.memory.subject_id,
        "content": hit.memory.content,
        "score": round(hit.score, 6),
        "source_refs": [
            {
                "source_system": ref.source_system,
                "source_id": ref.source_id,
                "session_id": ref.session_id,
                "message_id": ref.message_id,
            }
            for ref in hit.source_refs
        ],
    }


def _hit_ids(hits: tuple[RecallHit, ...]) -> list[str]:
    return [hit.memory.record_id for hit in hits]


def _rank_of(ids: list[str], target: str) -> int | None:
    try:
        return ids.index(target) + 1
    except ValueError:
        return None


def _check(
    *,
    check_id: str,
    session: str,
    category: str,
    description: str,
    expected: Any,
    observed: Any,
    status: str,
    gap: str | None = None,
    evidence_ids: list[str] | None = None,
    detail: str = "",
) -> dict[str, Any]:
    return {
        "id": check_id,
        "session": session,
        "category": category,
        "description": description,
        "expected": expected,
        "observed": observed,
        "status": status,
        "gap": gap,
        "evidence_ids": evidence_ids or [],
        "detail": detail,
    }


def _pass_fail(condition: bool) -> str:
    return "pass" if condition else "fail"


# --- the scenario ----------------------------------------------------------


def _session_a(core_db: Path) -> dict[str, Any]:
    with build_runtime(core_db, SCENARIO_CONFIG, clock=FixedClock(T_QUERY)) as runtime:
        _record(
            runtime,
            record_id="mem-alpha-decision-old",
            subject_id=SUBJECT_ALPHA,
            when=T_SESSION_A,
            content="决定把发布窗口改到周四晚十点",
            session_id=SESSION_A,
            source_id="msg-A-001",
            idempotency_key="cross-session:A:alpha:decision",
        )
        _record(
            runtime,
            record_id="mem-alpha-rationale-old",
            subject_id=SUBJECT_ALPHA,
            when=T_SESSION_A,
            content="理由是避开周五的数据库备份，周四值班人手更足",
            session_id=SESSION_A,
            source_id="msg-A-002",
            idempotency_key="cross-session:A:alpha:rationale",
        )
        _record(
            runtime,
            record_id="mem-beta-decision-old",
            subject_id=SUBJECT_BETA,
            when=T_SESSION_A,
            content="决定把发布窗口改到周二早八点",
            session_id=SESSION_A,
            source_id="msg-A-101",
            idempotency_key="cross-session:A:beta:decision",
        )
        _record(
            runtime,
            record_id="mem-beta-rationale-old",
            subject_id=SUBJECT_BETA,
            when=T_SESSION_A,
            content="理由是周二设备维护结束，发布窗口更稳妥",
            session_id=SESSION_A,
            source_id="msg-A-102",
            idempotency_key="cross-session:A:beta:rationale",
        )

        hits = runtime.service.recall(
            RecallQuery(subject_id=SUBJECT_ALPHA, query="发布窗口", limit=10)
        )
        return {
            "event_ids": sorted(
                event_id
                for event_id in (
                    "evt-mem-alpha-decision-old",
                    "evt-mem-alpha-rationale-old",
                )
                if runtime.store.get_event(event_id) is not None
            ),
            "recall_ids": _hit_ids(hits),
            "memory_count": runtime.store.count_memories(),
            "event_count": runtime.store.count_events(),
        }


def _session_b(core_db: Path) -> dict[str, Any]:
    with build_runtime(core_db, SCENARIO_CONFIG, clock=FixedClock(T_QUERY)) as runtime:
        _record(
            runtime,
            record_id="mem-alpha-decision-new",
            subject_id=SUBJECT_ALPHA,
            when=T_SESSION_B,
            content="更正：发布窗口改到周三晚九点",
            session_id=SESSION_B,
            source_id="msg-B-001",
            idempotency_key="cross-session:B:alpha:decision",
        )
        _record(
            runtime,
            record_id="mem-alpha-rationale-new",
            subject_id=SUBJECT_ALPHA,
            when=T_SESSION_B,
            content="理由是周四要开评审会，周三更稳妥",
            session_id=SESSION_B,
            source_id="msg-B-002",
            idempotency_key="cross-session:B:alpha:rationale",
        )
        _record(
            runtime,
            record_id="mem-beta-decision-new",
            subject_id=SUBJECT_BETA,
            when=T_SESSION_B,
            content="更正：发布窗口改到周二晚八点",
            session_id=SESSION_B,
            source_id="msg-B-101",
            idempotency_key="cross-session:B:beta:decision",
        )
        _record(
            runtime,
            record_id="mem-beta-rationale-new",
            subject_id=SUBJECT_BETA,
            when=T_SESSION_B,
            content="这一轮的理由是周二设备维护延后，晚间更稳妥",
            session_id=SESSION_B,
            source_id="msg-B-102",
            idempotency_key="cross-session:B:beta:rationale",
        )
        return {
            "memory_count": runtime.store.count_memories(),
            "event_count": runtime.store.count_events(),
        }


def _build_source_index(core_db: Path) -> dict[tuple[str, str], list[str]]:
    """Map a returned source ref to the stored event(s) that carry it."""

    conn = sqlite3.connect(core_db)
    try:
        rows = conn.execute(
            """
            SELECT r.source_system, r.source_id, e.id
            FROM event_source_refs AS r
            JOIN events AS e ON e.id = r.event_id
            ORDER BY e.created_at ASC, e.id ASC
            """
        ).fetchall()
    finally:
        conn.close()
    index: dict[tuple[str, str], list[str]] = {}
    for source_system, source_id, event_id in rows:
        index.setdefault((str(source_system), str(source_id)), []).append(
            str(event_id)
        )
    return index


def _resolve_source_ref(
    runtime: Any,
    index: dict[tuple[str, str], list[str]],
    memory: MemoryRecord,
    ref: SourceRef,
) -> dict[str, Any]:
    """Resolve one ref through the index and re-read the event via the store."""

    base: dict[str, Any] = {
        "record_id": memory.record_id,
        "source_system": ref.source_system,
        "source_id": ref.source_id,
        "ref_session_id": ref.session_id,
    }
    event_ids = index.get((ref.source_system, ref.source_id), [])
    if not event_ids:
        return {**base, "ok": False, "reason": "dangling", "resolved_event_id": None}

    failures: list[dict[str, Any]] = []
    for event_id in event_ids:
        event = runtime.store.get_event(event_id)
        if event is None:
            failures.append(
                {**base, "ok": False, "reason": "missing_event", "resolved_event_id": event_id}
            )
            continue
        event_session = next(
            (
                candidate.session_id
                for candidate in event.source_refs
                if candidate.source_system == ref.source_system
                and candidate.source_id == ref.source_id
            ),
            None,
        )
        subject_ok = event.subject_id == memory.subject_id
        session_ok = event_session == ref.session_id
        content_ok = event.payload.get("content") == memory.content
        message_ok = ref.message_id is None or any(
            candidate.message_id == ref.message_id
            for candidate in event.source_refs
            if candidate.source_system == ref.source_system
            and candidate.source_id == ref.source_id
        )
        if subject_ok and session_ok and content_ok and message_ok:
            return {
                **base,
                "ok": True,
                "reason": "resolved",
                "resolved_event_id": event_id,
                "event_subject_id": event.subject_id,
                "event_session_id": event_session,
                "content_matches": True,
            }
        reason = (
            "wrong_subject"
            if not subject_ok
            else "session_mismatch"
            if not session_ok
            else "content_mismatch"
            if not content_ok
            else "message_mismatch"
        )
        failures.append(
            {
                **base,
                "ok": False,
                "reason": reason,
                "resolved_event_id": event_id,
                "event_subject_id": event.subject_id,
                "event_session_id": event_session,
                "content_matches": content_ok,
            }
        )
    return failures[0]


def _verify_hit_sources(
    runtime: Any,
    index: dict[tuple[str, str], list[str]],
    hit: RecallHit,
) -> dict[str, Any]:
    refs = [
        _resolve_source_ref(runtime, index, hit.memory, ref)
        for ref in hit.source_refs
    ]
    return {
        "record_id": hit.memory.record_id,
        "ok": bool(refs) and all(item["ok"] for item in refs),
        "refs": refs,
    }


def _fabricated_hit(
    *,
    record_id: str,
    content: str,
    refs: tuple[SourceRef, ...],
) -> RecallHit:
    memory = MemoryRecord(
        record_id=record_id,
        subject_id=SUBJECT_ALPHA,
        kind=MemoryKind.EPISODIC,
        content=content,
        created_at=T_QUERY,
        source_refs=refs,
    )
    return RecallHit(
        memory=memory,
        score=0.5,
        explanation="fabricated regression",
        source_refs=refs,
    )


def _session_c_checks(core_db: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    with build_runtime(core_db, SCENARIO_CONFIG, clock=FixedClock(T_QUERY)) as runtime:
        current = runtime.store.get_profile(SUBJECT_ALPHA)
        current_entry = _profile_entry(current, "preference:tone")
        current_ok = bool(
            current is not None
            and current.version == 2
            and current_entry is not None
            and current_entry.get("value") == "detailed"
            and str(current_entry.get("source_pk")) == "102"
        )
        checks.append(
            _check(
                check_id="C-01",
                session=SESSION_C,
                category="profile",
                description="当前画像读取正确",
                expected={
                    "subject_id": SUBJECT_ALPHA,
                    "version": 2,
                    "preference:tone.value": "detailed",
                    "preference:tone.source_pk": "102",
                },
                observed={
                    "snapshot": _profile_view(current),
                    "preference:tone": current_entry,
                },
                status=_pass_fail(current_ok),
                evidence_ids=["102"],
                detail="get_profile returns only the newest snapshot.",
            )
        )

        history = runtime.store.get_profile_history(SUBJECT_ALPHA)
        history_view = [
            {
                "version": snapshot.version,
                "preference:tone": _profile_entry(snapshot, "preference:tone"),
            }
            for snapshot in history
        ]
        history_ok = (
            [snapshot.version for snapshot in history] == [1, 2]
            and _profile_entry(history[0], "preference:tone") is not None
            and _profile_entry(history[0], "preference:tone")["value"] == "concise"
            and str(_profile_entry(history[0], "preference:tone")["source_pk"]) == "101"
            and _profile_entry(history[1], "preference:tone")["value"] == "detailed"
            and str(_profile_entry(history[1], "preference:tone")["source_pk"]) == "102"
        )
        checks.append(
            _check(
                check_id="C-02",
                session=SESSION_C,
                category="profile-history",
                description="历史画像及来源可回查",
                expected={
                    "versions": [1, 2],
                    "v1": {"value": "concise", "source_pk": "101"},
                    "v2": {"value": "detailed", "source_pk": "102"},
                },
                observed={"history": history_view},
                status=_pass_fail(history_ok),
                evidence_ids=["101", "102"],
                detail="SQLiteStore.get_profile_history keeps old versions readable.",
            )
        )

        previous = runtime.service.recall(
            RecallQuery(
                subject_id=SUBJECT_ALPHA,
                query="上一轮的理由是什么",
                limit=10,
            )
        )
        previous_ids = _hit_ids(previous)
        both_rationales = (
            "mem-alpha-rationale-old" in previous_ids
            and "mem-alpha-rationale-new" in previous_ids
        )
        checks.append(
            _check(
                check_id="C-03",
                session=SESSION_C,
                category="recall",
                description="上一轮理由返回了哪些证据",
                expected={
                    "contains": [
                        "mem-alpha-rationale-old",
                        "mem-alpha-rationale-new",
                    ]
                },
                observed={"ids": previous_ids, "hits": [_hit_view(h) for h in previous]},
                status=_pass_fail(both_rationales),
                evidence_ids=previous_ids,
                detail="Both rounds are present as evidence; ordering is checked separately.",
            )
        )

        old_rank = _rank_of(previous_ids, "mem-alpha-rationale-old")
        new_rank = _rank_of(previous_ids, "mem-alpha-rationale-new")
        old_first = old_rank is not None and new_rank is not None and old_rank < new_rank
        checks.append(
            _check(
                check_id="C-04",
                session=SESSION_C,
                category="recall-ordering",
                description="上一轮理由应排在当前轮理由之前",
                expected="mem-alpha-rationale-old before mem-alpha-rationale-new",
                observed={
                    "ids": previous_ids,
                    "old_rank": old_rank,
                    "new_rank": new_rank,
                },
                status="pass" if old_first else "gap",
                gap=None if old_first else "old_value_ordering",
                evidence_ids=previous_ids,
                detail=(
                    "Observed order is new-round first. The query has no temporal "
                    "keyword recognised by classify_intent, so freshness outranks "
                    "the older rationale."
                    if not old_first
                    else ""
                ),
            )
        )

        unknown = runtime.service.recall(
            RecallQuery(
                subject_id=SUBJECT_ALPHA,
                query="我们上次讨论的量子计算项目叫什么名字",
                limit=10,
            )
        )
        checks.append(
            _check(
                check_id="C-05",
                session=SESSION_C,
                category="recall-abstention",
                description="从未记录的细节不应返回内容",
                expected={"hits": []},
                observed={"ids": _hit_ids(unknown), "hits": [_hit_view(h) for h in unknown]},
                status="pass" if not unknown else "gap",
                gap=None if not unknown else "no_evidence_returns_content",
                evidence_ids=_hit_ids(unknown),
                detail=(
                    "The fused score keeps positive freshness and min_top_score is 0, "
                    "so unrelated records are returned instead of an empty result."
                    if unknown
                    else ""
                ),
            )
        )

        alpha_window = runtime.service.recall(
            RecallQuery(subject_id=SUBJECT_ALPHA, query="发布窗口", limit=10)
        )
        beta_window = runtime.service.recall(
            RecallQuery(subject_id=SUBJECT_BETA, query="发布窗口", limit=10)
        )
        alpha_ids = _hit_ids(alpha_window)
        beta_ids = _hit_ids(beta_window)
        alpha_clean = all(
            hit.memory.subject_id == SUBJECT_ALPHA for hit in alpha_window
        ) and not any(record_id.startswith("mem-beta-") for record_id in alpha_ids)
        beta_clean = all(
            hit.memory.subject_id == SUBJECT_BETA for hit in beta_window
        ) and not any(record_id.startswith("mem-alpha-") for record_id in beta_ids)
        checks.append(
            _check(
                check_id="C-06",
                session=SESSION_C,
                category="isolation",
                description="另一主体的数据不出现在本主体召回中",
                expected={
                    SUBJECT_ALPHA: "only subject-alpha records",
                    SUBJECT_BETA: "only subject-beta records",
                },
                observed={
                    "alpha_ids": alpha_ids,
                    "beta_ids": beta_ids,
                },
                status=_pass_fail(alpha_clean and beta_clean),
                evidence_ids=alpha_ids + beta_ids,
                detail="Recall is filtered by subject_id at the store boundary.",
            )
        )

        source_index = _build_source_index(core_db)
        resolutions = [
            _verify_hit_sources(runtime, source_index, hit) for hit in previous
        ]
        traceable = all(item["ok"] for item in resolutions)
        checks.append(
            _check(
                check_id="C-07",
                session=SESSION_C,
                category="provenance",
                description="召回证据的来源可回查原文、主体与会话",
                expected={
                    "each_ref_resolves": True,
                    "subject_matches": True,
                    "session_matches": True,
                    "content_matches": True,
                },
                observed={
                    "index_entries": len(source_index),
                    "hits": resolutions,
                },
                status=_pass_fail(traceable),
                evidence_ids=previous_ids,
                detail=(
                    "Each returned ref is resolved through a synthetic source index "
                    "built from event_source_refs, then re-read with "
                    "SQLiteStore.get_event; subject, session and original text are checked."
                ),
            )
        )

        current_decision = runtime.service.recall(
            RecallQuery(
                subject_id=SUBJECT_ALPHA,
                query="现在的发布窗口是哪天",
                limit=10,
            )
        )
        current_decision_ids = _hit_ids(current_decision)
        new_first = (
            current_decision_ids[:1] == ["mem-alpha-decision-new"]
        )
        checks.append(
            _check(
                check_id="C-08",
                session=SESSION_C,
                category="recall",
                description="当前发布窗口应召回更正后的决定",
                expected="mem-alpha-decision-new at rank 1",
                observed={"ids": current_decision_ids},
                status=_pass_fail(new_first),
                evidence_ids=current_decision_ids,
                detail="Query contains 现在, which classifies as LATEST.",
            )
        )

        fabricated = [
            _fabricated_hit(
                record_id="mem-fabricated-dangling",
                content="理由是避开周五的数据库备份，周四值班人手更足",
                refs=(
                    SourceRef(
                        source_system=SOURCE_SYSTEM,
                        source_id="msg-DOES-NOT-EXIST",
                        session_id=SESSION_A,
                        message_id="msg-DOES-NOT-EXIST",
                    ),
                ),
            ),
            _fabricated_hit(
                record_id="mem-fabricated-wrong-session",
                content="理由是避开周五的数据库备份，周四值班人手更足",
                refs=(
                    SourceRef(
                        source_system=SOURCE_SYSTEM,
                        source_id="msg-A-002",
                        session_id=SESSION_B,
                        message_id="msg-A-002",
                    ),
                ),
            ),
        ]
        fabricated_results = [
            _verify_hit_sources(runtime, source_index, hit) for hit in fabricated
        ]
        fabricated_reasons = [
            result["refs"][0]["reason"] for result in fabricated_results
        ]
        negative_ok = set(fabricated_reasons) == {"dangling", "session_mismatch"}
        checks.append(
            _check(
                check_id="C-09",
                session=SESSION_C,
                category="provenance-negative",
                description="非空但悬空或指错会话的引用必须被拒绝",
                expected={
                    "dangling": "rejected",
                    "wrong_session": "rejected",
                },
                observed={
                    "reasons": fabricated_reasons,
                    "hits": fabricated_results,
                },
                status=_pass_fail(negative_ok),
                evidence_ids=[hit.memory.record_id for hit in fabricated],
                detail=(
                    "One ref points at a missing source id; the other points at a "
                    "real source id but changes the session. Both must fail resolution."
                ),
            )
        )

    return checks


def _session_wiring_check(work: Path) -> dict[str, Any]:
    """Show what the current host adapter does with two sessions of one user."""

    message_a = {
        "session_id": SESSION_A,
        "sender_id": "user-alpha",
        "sender_name": "Alpha",
        "content": "我喜欢简洁的回答",
        "timestamp": T_SESSION_A,
        "message_type": "FriendMessage",
    }
    message_b = {
        "session_id": SESSION_B,
        "sender_id": "user-alpha",
        "sender_name": "Alpha",
        "content": "我之前喜欢什么回答风格",
        "timestamp": T_SESSION_B,
        "message_type": "FriendMessage",
    }
    event_a = to_event_envelope(message_a)
    event_b = to_event_envelope(message_b)

    with build_runtime(
        work / "wiring.db", SCENARIO_CONFIG, clock=FixedClock(T_QUERY)
    ) as runtime:
        runtime.service.record(
            _memory(
                "mem-wiring-preference",
                event_a.subject_id,
                T_SESSION_A,
                "我喜欢简洁的回答",
                SESSION_A,
                "msg-wiring-001",
            ),
            event_a,
            idempotency_key="cross-session:wiring:preference",
        )
        same_session = runtime.service.recall(
            RecallQuery(subject_id=event_a.subject_id, query="喜欢什么回答风格", limit=10)
        )
        next_session = runtime.service.recall(
            RecallQuery(subject_id=event_b.subject_id, query="喜欢什么回答风格", limit=10)
        )

    contiguous = event_a.subject_id == event_b.subject_id and bool(next_session)
    return _check(
        check_id="W-01",
        session="A→B",
        category="session-wiring",
        description="同一用户跨会话应落在同一主体并可召回上一轮数据",
        expected={
            "stable_subject_id": "one id for both sessions",
            "next_session_hits": "> 0",
        },
        observed={
            "session_a_subject_id": event_a.subject_id,
            "session_b_subject_id": event_b.subject_id,
            "session_a_source_session": event_a.source_refs[0].session_id,
            "same_session_ids": _hit_ids(same_session),
            "next_session_ids": _hit_ids(next_session),
        },
        status="pass" if contiguous else "gap",
        gap=None if contiguous else "session_subject_wiring",
        evidence_ids=_hit_ids(same_session) + _hit_ids(next_session),
        detail=(
            "astrbot_mapping.to_event_envelope maps session_id to subject_id, so "
            "session-B cannot see data recorded under session-A. The Core itself "
            "is subject-scoped; the gap is at the host adapter boundary."
            if not contiguous
            else ""
        ),
    )


def run_scenario(
    *, fixture_dir: Path, artifacts_dir: Path
) -> dict[str, Any]:
    """Run the whole scenario and return the machine-readable result."""

    fixture_a = fixture_dir / "l0_session_a.jsonl"
    fixture_b = fixture_dir / "l0_session_b.jsonl"
    rows_a = _load_jsonl(fixture_a)
    rows_b = _load_jsonl(fixture_b)

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="cyrene-cross-session-") as tmp:
        work = Path(tmp)
        core_db = work / "core.db"

        # Session A: record the first decision/rationale and the beta control.
        session_a = _session_a(core_db)

        # S3-22 extraction + L0 offline projection for A's profile preference.
        extract_a, extract_a_stdout = _extract_l0(work, "a", rows_a)
        projection_a, projection_a_stdout = _project_l0(
            work, "a", extract_a, core_db
        )
        shutil.copy2(extract_a, artifacts_dir / "s322_extract_a.jsonl")
        shutil.copy2(
            work / "projection_a.json",
            artifacts_dir / "projection_a.json",
        )

        with build_runtime(core_db, SCENARIO_CONFIG, clock=FixedClock(T_QUERY)) as runtime:
            profile_a = runtime.store.get_profile(SUBJECT_ALPHA)
            entry_a = _profile_entry(profile_a, "preference:tone")
            beta_a = runtime.store.get_profile(SUBJECT_BETA)
            beta_entry_a = _profile_entry(beta_a, "preference:tone")

        a_ok = (
            session_a["event_ids"]
            == ["evt-mem-alpha-decision-old", "evt-mem-alpha-rationale-old"]
            and "mem-alpha-decision-old" in session_a["recall_ids"]
            and "mem-alpha-rationale-old" in session_a["recall_ids"]
        )
        checks.append(
            _check(
                check_id="A-01",
                session=SESSION_A,
                category="write",
                description="会话 A 写入决定、理由与来源",
                expected={
                    "events": [
                        "evt-mem-alpha-decision-old",
                        "evt-mem-alpha-rationale-old",
                    ],
                    "recall_contains": [
                        "mem-alpha-decision-old",
                        "mem-alpha-rationale-old",
                    ],
                },
                observed=session_a,
                status=_pass_fail(a_ok),
                evidence_ids=["msg-A-001", "msg-A-002"],
                detail="Recorded through build_runtime + MemoryApplicationService.",
            )
        )

        a_profile_ok = bool(
            profile_a is not None
            and profile_a.version == 1
            and entry_a is not None
            and entry_a.get("value") == "concise"
            and str(entry_a.get("source_pk")) == "101"
        )
        checks.append(
            _check(
                check_id="A-02",
                session=SESSION_A,
                category="profile",
                description="会话 A 的带时间画像偏好已投影为 v1",
                expected={
                    "version": 1,
                    "preference:tone.value": "concise",
                    "preference:tone.source_pk": "101",
                },
                observed={
                    "snapshot": _profile_view(profile_a),
                    "preference:tone": entry_a,
                    "projection_summary": _projection_summary(projection_a),
                },
                status=_pass_fail(a_profile_ok),
                evidence_ids=["101"],
                detail="S3-22 extractor -> L0 projection CLI.",
            )
        )

        b_profile_ok = bool(
            beta_a is not None
            and beta_a.version == 1
            and beta_entry_a is not None
            and beta_entry_a.get("value") == "formal"
            and str(beta_entry_a.get("source_pk")) == "201"
        )
        checks.append(
            _check(
                check_id="A-03",
                session=SESSION_A,
                category="isolation",
                description="对照主体写入同名键，初始画像独立",
                expected={
                    "version": 1,
                    "preference:tone.value": "formal",
                    "preference:tone.source_pk": "201",
                },
                observed={
                    "snapshot": _profile_view(beta_a),
                    "preference:tone": beta_entry_a,
                },
                status=_pass_fail(b_profile_ok),
                evidence_ids=["201"],
                detail="Same key, different subject, separate snapshot.",
            )
        )

        # Session B: record the correction memories, then project B's L0 rows.
        _session_b(core_db)
        extract_b, extract_b_stdout = _extract_l0(work, "b", rows_b)
        projection_b, projection_b_stdout = _project_l0(
            work, "b", extract_b, core_db
        )
        shutil.copy2(extract_b, artifacts_dir / "s322_extract_b.jsonl")
        shutil.copy2(
            work / "projection_b.json",
            artifacts_dir / "projection_b.json",
        )

        with build_runtime(core_db, SCENARIO_CONFIG, clock=FixedClock(T_QUERY)) as runtime:
            profile_b = runtime.store.get_profile(SUBJECT_ALPHA)
            entry_b = _profile_entry(profile_b, "preference:tone")
            history_b = runtime.store.get_profile_history(SUBJECT_ALPHA)
            beta_b = runtime.store.get_profile(SUBJECT_BETA)
            beta_entry_b = _profile_entry(beta_b, "preference:tone")

        b_ok = bool(
            profile_b is not None
            and profile_b.version == 2
            and entry_b is not None
            and entry_b.get("value") == "detailed"
            and str(entry_b.get("source_pk")) == "102"
            and [snapshot.version for snapshot in history_b] == [1, 2]
        )
        checks.append(
            _check(
                check_id="B-01",
                session=SESSION_B,
                category="profile",
                description="会话 B 更正画像偏好，保留旧版与来源",
                expected={
                    "current_version": 2,
                    "current_value": "detailed",
                    "current_source_pk": "102",
                    "history_versions": [1, 2],
                    "old_value": "concise",
                    "old_source_pk": "101",
                },
                observed={
                    "snapshot": _profile_view(profile_b),
                    "preference:tone": entry_b,
                    "history": [
                        {
                            "version": snapshot.version,
                            "preference:tone": _profile_entry(
                                snapshot, "preference:tone"
                            ),
                        }
                        for snapshot in history_b
                    ],
                    "projection_summary": _projection_summary(projection_b),
                },
                status=_pass_fail(b_ok),
                evidence_ids=["101", "102"],
                detail="The offline projection adds v2 and keeps v1.",
            )
        )

        beta_b_ok = bool(
            beta_b is not None
            and beta_b.version == 2
            and beta_entry_b is not None
            and beta_entry_b.get("value") == "casual"
            and str(beta_entry_b.get("source_pk")) == "202"
        )
        checks.append(
            _check(
                check_id="B-02",
                session=SESSION_B,
                category="isolation",
                description="对照主体同步更正，仍与本主体互不覆盖",
                expected={
                    "version": 2,
                    "preference:tone.value": "casual",
                    "preference:tone.source_pk": "202",
                },
                observed={
                    "snapshot": _profile_view(beta_b),
                    "preference:tone": beta_entry_b,
                },
                status=_pass_fail(beta_b_ok),
                evidence_ids=["202"],
                detail="Both subjects write the same key; each has its own history.",
            )
        )

        # Session C: reopen and inspect.
        checks.extend(_session_c_checks(core_db))
        checks.append(_session_wiring_check(work))

        artifacts = {
            "s322_extract_a": "s322_extract_a.jsonl",
            "s322_extract_b": "s322_extract_b.jsonl",
            "projection_a": "projection_a.json",
            "projection_b": "projection_b.json",
        }

        # Keep the stdout summary available in the JSON result for audit, but do
        # not dump the whole tool output into every check.
        tool_output = {
            "s3_22_extract_a": _compact(extract_a_stdout),
            "s3_22_extract_b": _compact(extract_b_stdout),
            "l0_projection_a": _compact(projection_a_stdout),
            "l0_projection_b": _compact(projection_b_stdout),
        }

    counts = Counter(check["status"] for check in checks)
    gap_names = sorted(
        {check["gap"] for check in checks if check["gap"] is not None}
    )
    exit_code = EXIT_GAPS if (counts["gap"] or counts["fail"]) else EXIT_OK
    return {
        "schema_version": "1.0",
        "issue": ISSUE_NUMBER,
        "issue_url": ISSUE_URL,
        "baseline": BASELINE,
        "branch": BRANCH,
        "scope": SCOPE,
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "fixtures": {
            "l0_session_a": str(fixture_a),
            "l0_session_b": str(fixture_b),
        },
        "artifacts": artifacts,
        "tool_output": tool_output,
        "checks": checks,
        "summary": {
            "total": len(checks),
            "passed": counts["pass"],
            "gaps": counts["gap"],
            "failed": counts["fail"],
            "gap_names": gap_names,
        },
        "exit_code": exit_code,
    }


def _projection_summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "rows_valid": report.get("rows_valid"),
        "rows_rejected": report.get("rows_rejected"),
        "subjects": [
            {
                "subject_id": subject.get("subject_id"),
                "base_version": subject.get("base_version"),
                "new_version": subject.get("new_version"),
                "counts": subject.get("counts"),
            }
            for subject in report.get("subjects", [])
        ],
        "exit_code": report.get("exit_code"),
    }


def _compact(text: str, limit: int = 600) -> str:
    cleaned = " ".join(text.split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 3] + "..."


def _write_results(result: dict[str, Any], json_path: Path, jsonl_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for check in result["checks"]:
            handle.write(json.dumps(check, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the Issue #12 cross-session acceptance scenario offline and "
            "write per-check JSON/JSONL."
        )
    )
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=REPO_ROOT / "tests" / "fixtures" / "cross_session",
        help="directory holding l0_session_a.jsonl and l0_session_b.jsonl",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "docs" / "deliveries" / "cross-session",
        help="directory for results and copied artifacts",
    )
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("--jsonl", type=Path, default=None)
    args = parser.parse_args(argv)

    json_path = args.json or args.out_dir / "results.json"
    jsonl_path = args.jsonl or args.out_dir / "results.jsonl"

    try:
        result = run_scenario(
            fixture_dir=args.fixtures,
            artifacts_dir=args.out_dir,
        )
    except Exception as exc:  # noqa: BLE001 - the CLI turns setup errors into exit 2
        sys.stderr.write(f"cross-session scenario failed: {type(exc).__name__}: {exc}\n")
        return EXIT_SETUP_ERROR

    _write_results(result, json_path, jsonl_path)
    summary = result["summary"]
    print(
        f"Issue #{ISSUE_NUMBER} cross-session scenario: "
        f"{summary['passed']} passed, {summary['gaps']} gaps, "
        f"{summary['failed']} failed, exit={result['exit_code']}"
    )
    if summary["gap_names"]:
        print("gaps: " + ", ".join(summary["gap_names"]))
    print(f"json:  {json_path}")
    print(f"jsonl: {jsonl_path}")
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
