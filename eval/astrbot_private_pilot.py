#!/usr/bin/env python3
"""Synthetic private-chat shadow pilot replay for Issue #14 (Trae track).

The replay reuses the existing :class:`AstrBotShadowAdapter`, the existing
``MemoryApplicationService`` and the real SQLite runtime. It seeds a temporary
Core with synthetic relationships only — no real host data is read or written.

The fixture exercises four identity relationships:

* one person with two private sessions, both mapped to one Core subject;
* two different accounts, each mapped to its own subject;
* the same ``sender_id`` on two platforms/connections, mapped separately;
* an unmapped session and a group message, both kept out of the pilot path.

The replay also proves that a disabled shadow and a failing Core leave the
legacy candidate list untouched, and that shadow comparison writes neither an
event nor a memory. Reports contain only case names, counts and hashed ids.
"""

from __future__ import annotations

import argparse
import json
import logging
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from cyrene_mind.adapters.astrbot_mapping import to_event_envelope
from cyrene_mind.adapters.astrbot_shadow import (
    SKIP_MISSING_NAMESPACE,
    SKIP_NO_RESOLVER,
    SKIP_NON_PRIVATE,
    SKIP_UNKNOWN_ACTOR,
    STAGE_RECALL,
    AstrBotShadowAdapter,
    RecallService,
    ShadowDiff,
)
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    RecallHit,
    RecallQuery,
    SourceRef,
)
from cyrene_mind.errors import StorageError
from cyrene_mind.runtime.composition import (
    Runtime,
    build_runtime,
    legacy_pipeline,
)

__all__ = [
    "ALICE_MEMORY",
    "BOB_MEMORY",
    "PilotReport",
    "QQ_MEMORY",
    "SESSION_ALICE_A",
    "SESSION_ALICE_B",
    "SESSION_BOB",
    "SESSION_QQ_10001",
    "SESSION_SHARED",
    "SESSION_TG_10001",
    "SUBJECT_ALICE",
    "SUBJECT_BOB",
    "SUBJECT_MAP",
    "SUBJECT_QQ_10001",
    "SUBJECT_TG_10001",
    "TG_MEMORY",
    "CaseResult",
    "Check",
    "CountingService",
    "FailingService",
    "build_pilot_adapter",
    "main",
    "make_message",
    "run_pilot",
    "seed_runtime",
]

TS: Final = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)

# Trusted, fixture-only subject map keyed by (host namespace, actor), never by
# session id. A new session from the same namespace/actor inherits the mapping.
# Production identity keys stay undecided; this map is the explicit stand-in
# the acceptance uses.
SUBJECT_ALICE: Final = "person:alice"
SUBJECT_BOB: Final = "person:bob"
SUBJECT_QQ_10001: Final = "person:qq-10001"
SUBJECT_TG_10001: Final = "person:tg-10001"

SESSION_ALICE_A: Final = "qq:private:alice-session-a"
SESSION_ALICE_B: Final = "qq:private:alice-session-b"
SESSION_BOB: Final = "qq:private:bob-session"
SESSION_QQ_10001: Final = "qq:private:10001"
SESSION_TG_10001: Final = "telegram:private:10001"
SESSION_SHARED: Final = "qq:private:shared-session"

# Only one identity per (namespace, actor) is configured. SESSION_ALICE_B is
# deliberately absent: it is the "first new session" regression.
SUBJECT_MAP: Final[dict[str, dict[str, str]]] = {
    "qq": {
        "alice": SUBJECT_ALICE,
        "bob": SUBJECT_BOB,
        "10001": SUBJECT_QQ_10001,
    },
    "telegram": {"10001": SUBJECT_TG_10001},
}

ALICE_MEMORY: Final = "alice prefers jasmine tea"
BOB_MEMORY: Final = "bob prefers black coffee"
QQ_MEMORY: Final = "qq account keeps a red notebook"
TG_MEMORY: Final = "telegram account keeps a blue notebook"


@dataclass(frozen=True, slots=True)
class _Seed:
    record_id: str
    subject_id: str
    content: str
    session_id: str


_SEEDS: Final[tuple[_Seed, ...]] = (
    _Seed("mem-alice", SUBJECT_ALICE, ALICE_MEMORY, SESSION_ALICE_A),
    _Seed("mem-bob", SUBJECT_BOB, BOB_MEMORY, SESSION_BOB),
    _Seed("mem-qq", SUBJECT_QQ_10001, QQ_MEMORY, SESSION_QQ_10001),
    _Seed("mem-tg", SUBJECT_TG_10001, TG_MEMORY, SESSION_TG_10001),
)


class CountingService:
    """Forward recall to the real service and record each query subject."""

    def __init__(self, inner: MemoryApplicationService) -> None:
        self._inner = inner
        self.queries: list[RecallQuery] = []

    def recall(self, query: RecallQuery) -> Sequence[RecallHit]:
        self.queries.append(query)
        return self._inner.recall(query)


class FailingService:
    """A Core recall failure used to prove the legacy path is isolated."""

    def __init__(self) -> None:
        self.queries: list[RecallQuery] = []

    def recall(self, query: RecallQuery) -> Sequence[RecallHit]:
        self.queries.append(query)
        raise StorageError("core unavailable")


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    passed: bool

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "passed": self.passed}


@dataclass(frozen=True, slots=True)
class CaseResult:
    case: str
    passed: bool
    checks: tuple[Check, ...]
    shadow_count: int
    legacy_count: int
    common_count: int
    failure_counts: dict[str, int]
    skip_counts: dict[str, int]

    def to_dict(self) -> dict[str, object]:
        return {
            "case": self.case,
            "passed": self.passed,
            "checks": [check.to_dict() for check in self.checks],
            "shadow_count": self.shadow_count,
            "legacy_count": self.legacy_count,
            "common_count": self.common_count,
            "failure_counts": self.failure_counts,
            "skip_counts": self.skip_counts,
        }


@dataclass(frozen=True, slots=True)
class PilotReport:
    """Machine-readable replay result; never contains message text or host ids."""

    cases: tuple[CaseResult, ...]
    memories_before: int
    memories_after: int
    events_before: int
    events_after: int
    log_samples: tuple[dict[str, Any], ...]

    @property
    def all_passed(self) -> bool:
        writes_unchanged = (
            self.memories_before == self.memories_after
            and self.events_before == self.events_after
        )
        return writes_unchanged and all(case.passed for case in self.cases)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": "astrbot-private-pilot/v1",
            "all_passed": self.all_passed,
            "memories_before": self.memories_before,
            "memories_after": self.memories_after,
            "events_before": self.events_before,
            "events_after": self.events_after,
            "cases": [case.to_dict() for case in self.cases],
            "log_samples": list(self.log_samples),
        }


class _CaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def make_message(
    session_id: str,
    sender_id: str,
    content: str,
    *,
    message_type: str = "FriendMessage",
    sender_name: str = "synthetic",
    timestamp: datetime = TS,
    host_namespace: str | None = "qq",
) -> dict[str, object]:
    """Build one synthetic AstrBot message mapping.

    ``host_namespace`` stands for the trusted platform/connection instance the
    host would supply; pass ``None`` to omit it and exercise the missing
    namespace gate.
    """
    message: dict[str, object] = {
        "session_id": session_id,
        "sender_id": sender_id,
        "sender_name": sender_name,
        "content": content,
        "timestamp": timestamp,
        "message_type": message_type,
    }
    if host_namespace is not None:
        message["host_namespace"] = host_namespace
    return message


def build_pilot_adapter(
    service: RecallService,
    *,
    enabled: bool = True,
    logger: logging.Logger | None = None,
    subject_map: Mapping[str, Mapping[str, str]] | None = SUBJECT_MAP,
    subject_resolver: Callable[[str, str], str | None] | None = None,
) -> AstrBotShadowAdapter:
    """Wire the existing adapter with the fixture-only trusted subject map."""
    return AstrBotShadowAdapter(
        service,
        enabled=enabled,
        subject_map=subject_map,
        subject_resolver=subject_resolver,
        private_only=True,
        logger=logger,
    )


def seed_runtime(db_path: str | Path) -> Runtime:
    """Build the real SQLite runtime and seed synthetic memories/events."""
    runtime = build_runtime(db_path, legacy_pipeline())
    for seed in _SEEDS:
        ref = SourceRef(
            source_system="astrbot",
            source_id=f"seed-{seed.record_id}",
            session_id=seed.session_id,
        )
        memory = MemoryRecord(
            record_id=seed.record_id,
            subject_id=seed.subject_id,
            kind=MemoryKind.SEMANTIC,
            content=seed.content,
            created_at=TS,
            source_refs=(ref,),
            confidence=0.9,
        )
        event = EventEnvelope(
            event_id=f"seed-evt-{seed.record_id}",
            subject_id=seed.subject_id,
            event_type="astrbot.message.received",
            occurred_at=TS,
            recorded_at=TS,
            source_refs=(ref,),
            payload={"content": seed.content, "role": "user"},
        )
        runtime.service.record(
            memory, event, idempotency_key=f"seed-{seed.record_id}"
        )
    return runtime


def _case(
    name: str,
    checks: Sequence[Check],
    *,
    diffs: Sequence[ShadowDiff | None],
    adapter: AstrBotShadowAdapter,
) -> CaseResult:
    present = [diff for diff in diffs if diff is not None]
    return CaseResult(
        case=name,
        passed=all(check.passed for check in checks),
        checks=tuple(checks),
        shadow_count=sum(len(diff.shadow) for diff in present),
        legacy_count=sum(len(diff.legacy) for diff in present),
        common_count=sum(len(diff.common) for diff in present),
        failure_counts=adapter.failure_counts(),
        skip_counts=adapter.skip_counts(),
    )


def _diff_has_only(diff: ShadowDiff | None, expected: str, forbidden: str) -> bool:
    return (
        diff is not None
        and expected in diff.shadow
        and forbidden not in diff.shadow
    )


def _run_pilot(db_path: str | Path) -> PilotReport:
    runtime = seed_runtime(db_path)
    handler = _CaptureHandler()
    logger = logging.Logger("astrbot-private-pilot")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        memories_before = runtime.store.count_memories()
        events_before = runtime.store.count_events()
        counted = CountingService(runtime.service)
        adapter = build_pilot_adapter(counted, logger=logger)
        cases: list[CaseResult] = []

        # 1) One actor identity configured; a first-seen session inherits it.
        msg_a = make_message(SESSION_ALICE_A, "alice", "jasmine tea")
        msg_b = make_message(SESSION_ALICE_B, "alice", "jasmine tea")
        msg_a_snapshot = dict(msg_a)
        msg_b_snapshot = dict(msg_b)
        legacy_a = ["legacy-a"]
        legacy_b = ["legacy-b"]
        diff_a = adapter.compare(msg_a, legacy_a)
        diff_b = adapter.compare(msg_b, legacy_b)
        cases.append(
            _case(
                "same_subject_two_sessions",
                (
                    Check("only_actor_identity_configured", SUBJECT_MAP["qq"]["alice"] == SUBJECT_ALICE),
                    Check("new_session_not_preconfigured", all(SESSION_ALICE_B not in actors for actors in SUBJECT_MAP.values())),
                    Check("session_a_resolves", diff_a is not None and diff_a.subject_id == SUBJECT_ALICE),
                    Check("session_b_resolves", diff_b is not None and diff_b.subject_id == SUBJECT_ALICE),
                    Check("session_a_hits_shared_memory", _diff_has_only(diff_a, ALICE_MEMORY, BOB_MEMORY)),
                    Check("session_b_hits_shared_memory", _diff_has_only(diff_b, ALICE_MEMORY, BOB_MEMORY)),
                    Check("input_message_unchanged", msg_a == msg_a_snapshot and msg_b == msg_b_snapshot),
                    Check("legacy_candidates_unchanged", legacy_a == ["legacy-a"] and legacy_b == ["legacy-b"]),
                ),
                diffs=(diff_a, diff_b),
                adapter=adapter,
            )
        )

        # 2) Different accounts stay isolated.
        diff_alice = adapter.compare(
            make_message(SESSION_ALICE_A, "alice", "jasmine tea"),
            ["legacy-alice"],
        )
        diff_bob = adapter.compare(
            make_message(SESSION_BOB, "bob", "black coffee"),
            ["legacy-bob"],
        )
        cases.append(
            _case(
                "different_accounts_isolated",
                (
                    Check("alice_only", _diff_has_only(diff_alice, ALICE_MEMORY, BOB_MEMORY)),
                    Check("bob_only", _diff_has_only(diff_bob, BOB_MEMORY, ALICE_MEMORY)),
                ),
                diffs=(diff_alice, diff_bob),
                adapter=adapter,
            )
        )

        # 3) Same actor id, two platform/connection namespaces.
        diff_qq = adapter.compare(
            make_message(SESSION_QQ_10001, "10001", "red notebook", host_namespace="qq"),
            ["legacy-qq"],
        )
        diff_tg = adapter.compare(
            make_message(
                SESSION_TG_10001,
                "10001",
                "blue notebook",
                host_namespace="telegram",
            ),
            ["legacy-tg"],
        )
        cases.append(
            _case(
                "same_actor_cross_namespace_isolated",
                (
                    Check("qq_subject", diff_qq is not None and diff_qq.subject_id == SUBJECT_QQ_10001),
                    Check("telegram_subject", diff_tg is not None and diff_tg.subject_id == SUBJECT_TG_10001),
                    Check("subjects_differ", diff_qq is not None and diff_tg is not None and diff_qq.subject_id != diff_tg.subject_id),
                    Check("qq_only", _diff_has_only(diff_qq, QQ_MEMORY, TG_MEMORY)),
                    Check("telegram_only", _diff_has_only(diff_tg, TG_MEMORY, QQ_MEMORY)),
                ),
                diffs=(diff_qq, diff_tg),
                adapter=adapter,
            )
        )

        # 4) Same session key, different actor: the session must not drive lookup.
        shared_alice_message = make_message(SESSION_SHARED, "alice", "jasmine tea")
        shared_bob_message = make_message(SESSION_SHARED, "bob", "black coffee")
        shared_alice = adapter.compare(
            shared_alice_message,
            ["legacy-shared-alice"],
        )
        shared_bob = adapter.compare(
            shared_bob_message,
            ["legacy-shared-bob"],
        )
        cases.append(
            _case(
                "same_session_different_actor_isolated",
                (
                    Check(
                        "same_session_key",
                        shared_alice_message["session_id"]
                        == shared_bob_message["session_id"],
                    ),
                    Check("alice_subject", shared_alice is not None and shared_alice.subject_id == SUBJECT_ALICE),
                    Check("bob_subject", shared_bob is not None and shared_bob.subject_id == SUBJECT_BOB),
                    Check("subjects_differ", shared_alice is not None and shared_bob is not None and shared_alice.subject_id != shared_bob.subject_id),
                    Check("alice_only", _diff_has_only(shared_alice, ALICE_MEMORY, BOB_MEMORY)),
                    Check("bob_only", _diff_has_only(shared_bob, BOB_MEMORY, ALICE_MEMORY)),
                ),
                diffs=(shared_alice, shared_bob),
                adapter=adapter,
            )
        )

        # 5) Unknown actor never reaches Core.
        queries_before_actor = len(counted.queries)
        diff_actor = adapter.compare(
            make_message(SESSION_ALICE_A, "stranger", "jasmine tea"),
            ["legacy-unknown-actor"],
        )
        cases.append(
            _case(
                "unknown_actor_skipped",
                (
                    Check("skipped", diff_actor is None),
                    Check("core_not_called", len(counted.queries) == queries_before_actor),
                    Check("skip_counted", adapter.skip_counts()[SKIP_UNKNOWN_ACTOR] == 1),
                    Check("failure_not_counted", adapter.failure_counts()["total"] == 0),
                ),
                diffs=(diff_actor,),
                adapter=adapter,
            )
        )

        # 6) Missing trusted host namespace never reaches Core.
        queries_before_namespace = len(counted.queries)
        diff_namespace = adapter.compare(
            make_message(
                SESSION_ALICE_A,
                "alice",
                "jasmine tea",
                host_namespace=None,
            ),
            ["legacy-missing-namespace"],
        )
        cases.append(
            _case(
                "missing_namespace_skipped",
                (
                    Check("skipped", diff_namespace is None),
                    Check("core_not_called", len(counted.queries) == queries_before_namespace),
                    Check("skip_counted", adapter.skip_counts()[SKIP_MISSING_NAMESPACE] == 1),
                    Check("failure_not_counted", adapter.failure_counts()["total"] == 0),
                ),
                diffs=(diff_namespace,),
                adapter=adapter,
            )
        )

        # 7) Private mode without a map/resolver must skip, never use session id.
        no_resolver = build_pilot_adapter(counted, subject_map=None)
        queries_before_resolver = len(counted.queries)
        diff_resolver = no_resolver.compare(
            make_message(SESSION_ALICE_A, "alice", "jasmine tea"),
            ["legacy-no-resolver"],
        )
        cases.append(
            _case(
                "no_resolver_skipped",
                (
                    Check("skipped", diff_resolver is None),
                    Check("core_not_called", len(counted.queries) == queries_before_resolver),
                    Check("skip_counted", no_resolver.skip_counts()[SKIP_NO_RESOLVER] == 1),
                    Check("failure_not_counted", no_resolver.failure_counts()["total"] == 0),
                ),
                diffs=(diff_resolver,),
                adapter=no_resolver,
            )
        )

        # 8) Group message never reaches the private pilot path.
        queries_before_group = len(counted.queries)
        diff_group = adapter.compare(
            make_message(
                SESSION_ALICE_A,
                "alice",
                "jasmine tea",
                message_type="GroupMessage",
            ),
            ["legacy-group"],
        )
        cases.append(
            _case(
                "non_private_skipped",
                (
                    Check("skipped", diff_group is None),
                    Check("core_not_called", len(counted.queries) == queries_before_group),
                    Check("skip_counted", adapter.skip_counts()[SKIP_NON_PRIVATE] == 1),
                    Check("failure_not_counted", adapter.failure_counts()["total"] == 0),
                ),
                diffs=(diff_group,),
                adapter=adapter,
            )
        )

        # 9) Default-off switch: no Core call, no candidate rewrite.
        disabled = build_pilot_adapter(counted, enabled=False)
        queries_before_disabled = len(counted.queries)
        legacy_disabled = ["legacy-disabled"]
        diff_disabled = disabled.compare(
            make_message(SESSION_ALICE_A, "alice", "jasmine tea"),
            legacy_disabled,
        )
        cases.append(
            _case(
                "shadow_disabled",
                (
                    Check("skipped", diff_disabled is None),
                    Check("core_not_called", len(counted.queries) == queries_before_disabled),
                    Check("legacy_candidates_unchanged", legacy_disabled == ["legacy-disabled"]),
                    Check("failure_not_counted", disabled.failure_counts()["total"] == 0),
                ),
                diffs=(diff_disabled,),
                adapter=disabled,
            )
        )

        # 10) Core failure: recall is counted, legacy reply still intact.
        failing = FailingService()
        broken = build_pilot_adapter(failing, logger=logger)
        legacy_failure = ["legacy-failure"]
        diff_failure = broken.compare(
            make_message(SESSION_ALICE_A, "alice", "jasmine tea"),
            legacy_failure,
        )
        cases.append(
            _case(
                "core_failure_legacy_intact",
                (
                    Check("skipped", diff_failure is None),
                    Check("core_called_once", len(failing.queries) == 1),
                    Check("legacy_candidates_unchanged", legacy_failure == ["legacy-failure"]),
                    Check("recall_failure_counted", broken.failure_counts()[STAGE_RECALL] == 1),
                ),
                diffs=(diff_failure,),
                adapter=broken,
            )
        )

        # 11) Shadow wrote nothing: same row counts, synthetic event absent.
        synthetic_event_id = to_event_envelope(
            make_message(SESSION_ALICE_A, "alice", "jasmine tea")
        ).event_id
        cases.append(
            _case(
                "shadow_writes_nothing",
                (
                    Check(
                        "no_memory_rows_added",
                        runtime.store.count_memories() == memories_before,
                    ),
                    Check(
                        "no_event_rows_added",
                        runtime.store.count_events() == events_before,
                    ),
                    Check(
                        "synthetic_event_not_stored",
                        runtime.store.get_event(synthetic_event_id) is None,
                    ),
                ),
                diffs=(),
                adapter=adapter,
            )
        )

        memories_after = runtime.store.count_memories()
        events_after = runtime.store.count_events()
        parsed_samples = [json.loads(item) for item in handler.messages]
        diff_samples = [
            sample for sample in parsed_samples if sample.get("event") == "shadow_diff"
        ]
        skip_samples = [
            sample for sample in parsed_samples if sample.get("event") == "shadow_skip"
        ]
        samples = (diff_samples[:2] + skip_samples[:1])[:3]
        return PilotReport(
            cases=tuple(cases),
            memories_before=memories_before,
            memories_after=memories_after,
            events_before=events_before,
            events_after=events_after,
            log_samples=tuple(samples),
        )
    finally:
        runtime.close()


def run_pilot(db_path: str | Path | None = None) -> PilotReport:
    """Run every synthetic case against a fresh temporary Core by default."""
    if db_path is None:
        with tempfile.TemporaryDirectory(prefix="astrbot-private-pilot-") as tmp:
            return _run_pilot(Path(tmp) / "core.db")
    return _run_pilot(db_path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replay the synthetic AstrBot private shadow pilot offline."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("docs/deliveries/S3-31-data/replay.json"),
        help="machine-readable JSON report path",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="optional SQLite path; defaults to a temporary database",
    )
    args = parser.parse_args(argv)

    report = run_pilot(args.db)
    payload = report.to_dict()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    summary = {
        "all_passed": report.all_passed,
        "case_count": len(report.cases),
        "failed_cases": [case.case for case in report.cases if not case.passed],
        "memories_written": report.memories_after - report.memories_before,
        "events_written": report.events_after - report.events_before,
        "out": str(args.out),
    }
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0 if report.all_passed else 1


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
