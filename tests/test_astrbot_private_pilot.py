"""Acceptance tests for the synthetic AstrBot private-chat shadow pilot.

These tests reuse the existing :class:`AstrBotShadowAdapter`, the existing
``MemoryApplicationService`` and the real SQLite runtime. All messages,
accounts and memories below are synthetic; no host data is read.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from cyrene_mind.adapters.astrbot_mapping import to_event_envelope
from cyrene_mind.adapters.astrbot_shadow import (
    SKIP_MISSING_NAMESPACE,
    SKIP_NO_RESOLVER,
    SKIP_NON_PRIVATE,
    SKIP_UNKNOWN_ACTOR,
    STAGE_RECALL,
)
from cyrene_mind.runtime.composition import Runtime
from eval.astrbot_private_pilot import (
    ALICE_MEMORY,
    BOB_MEMORY,
    QQ_MEMORY,
    SESSION_ALICE_A,
    SESSION_ALICE_B,
    SESSION_BOB,
    SESSION_QQ_10001,
    SESSION_SHARED,
    SESSION_TG_10001,
    SUBJECT_ALICE,
    SUBJECT_BOB,
    SUBJECT_MAP,
    SUBJECT_QQ_10001,
    SUBJECT_TG_10001,
    TG_MEMORY,
    CountingService,
    FailingService,
    build_pilot_adapter,
    make_message,
    run_pilot,
    seed_runtime,
)


@pytest.fixture()
def runtime(tmp_path: Path) -> Iterator[Runtime]:
    rt = seed_runtime(tmp_path / "core.db")
    try:
        yield rt
    finally:
        rt.close()


# --- identity relationships ------------------------------------------------


def test_same_subject_two_sessions_share_recall(runtime: Runtime) -> None:
    counted = CountingService(runtime.service)
    adapter = build_pilot_adapter(counted)

    # Only the actor identity is configured; session B has never been seen.
    assert SUBJECT_MAP["qq"]["alice"] == SUBJECT_ALICE
    assert all(SESSION_ALICE_B not in actors for actors in SUBJECT_MAP.values())

    diff_a = adapter.compare(
        make_message(SESSION_ALICE_A, "alice", "jasmine tea"), ["legacy-a"]
    )
    diff_b = adapter.compare(
        make_message(SESSION_ALICE_B, "alice", "jasmine tea"), ["legacy-b"]
    )

    assert diff_a is not None and diff_b is not None
    assert diff_a.subject_id == SUBJECT_ALICE
    assert diff_b.subject_id == SUBJECT_ALICE
    assert diff_a.shadow == (ALICE_MEMORY,)
    assert diff_b.shadow == (ALICE_MEMORY,)
    assert [query.subject_id for query in counted.queries] == [
        SUBJECT_ALICE,
        SUBJECT_ALICE,
    ]


def test_different_accounts_are_isolated(runtime: Runtime) -> None:
    adapter = build_pilot_adapter(CountingService(runtime.service))

    alice = adapter.compare(
        make_message(SESSION_ALICE_A, "alice", "jasmine tea"), ["legacy-alice"]
    )
    bob = adapter.compare(
        make_message(SESSION_BOB, "bob", "black coffee"), ["legacy-bob"]
    )

    assert alice is not None and bob is not None
    assert alice.subject_id == SUBJECT_ALICE
    assert bob.subject_id == SUBJECT_BOB
    assert alice.shadow == (ALICE_MEMORY,)
    assert bob.shadow == (BOB_MEMORY,)
    assert BOB_MEMORY not in alice.shadow
    assert ALICE_MEMORY not in bob.shadow


def test_same_actor_across_namespaces_is_isolated(runtime: Runtime) -> None:
    adapter = build_pilot_adapter(CountingService(runtime.service))

    qq = adapter.compare(
        make_message(
            SESSION_QQ_10001,
            "10001",
            "red notebook",
            host_namespace="qq",
        ),
        ["legacy-qq"],
    )
    telegram = adapter.compare(
        make_message(
            SESSION_TG_10001,
            "10001",
            "blue notebook",
            host_namespace="telegram",
        ),
        ["legacy-tg"],
    )

    assert qq is not None and telegram is not None
    assert qq.subject_id == SUBJECT_QQ_10001
    assert telegram.subject_id == SUBJECT_TG_10001
    assert qq.subject_id != telegram.subject_id
    assert qq.shadow == (QQ_MEMORY,)
    assert telegram.shadow == (TG_MEMORY,)
    assert TG_MEMORY not in qq.shadow
    assert QQ_MEMORY not in telegram.shadow


def test_same_session_key_with_different_actor_is_isolated(runtime: Runtime) -> None:
    adapter = build_pilot_adapter(CountingService(runtime.service))
    shared_alice = make_message(SESSION_SHARED, "alice", "jasmine tea")
    shared_bob = make_message(SESSION_SHARED, "bob", "black coffee")
    assert shared_alice["session_id"] == shared_bob["session_id"]

    alice = adapter.compare(shared_alice, ["legacy-alice"])
    bob = adapter.compare(shared_bob, ["legacy-bob"])

    assert alice is not None and bob is not None
    assert alice.subject_id == SUBJECT_ALICE
    assert bob.subject_id == SUBJECT_BOB
    assert alice.shadow == (ALICE_MEMORY,)
    assert bob.shadow == (BOB_MEMORY,)
    assert BOB_MEMORY not in alice.shadow
    assert ALICE_MEMORY not in bob.shadow


# --- pilot gates -----------------------------------------------------------


def test_unknown_actor_is_skipped_before_core(runtime: Runtime) -> None:
    counted = CountingService(runtime.service)
    adapter = build_pilot_adapter(counted)

    assert (
        adapter.compare(
            make_message(SESSION_ALICE_A, "stranger", "jasmine tea"), ["legacy"]
        )
        is None
    )

    assert counted.queries == []
    assert adapter.skip_counts() == {SKIP_UNKNOWN_ACTOR: 1, "total": 1}
    assert adapter.failure_counts() == {"total": 0}


def test_missing_namespace_is_skipped_before_core(runtime: Runtime) -> None:
    counted = CountingService(runtime.service)
    adapter = build_pilot_adapter(counted)

    assert (
        adapter.compare(
            make_message(
                SESSION_ALICE_A,
                "alice",
                "jasmine tea",
                host_namespace=None,
            ),
            ["legacy"],
        )
        is None
    )

    assert counted.queries == []
    assert adapter.skip_counts() == {SKIP_MISSING_NAMESPACE: 1, "total": 1}
    assert adapter.failure_counts() == {"total": 0}


def test_private_mode_without_resolver_is_skipped_before_core(
    runtime: Runtime,
) -> None:
    counted = CountingService(runtime.service)
    adapter = build_pilot_adapter(counted, subject_map=None)

    assert (
        adapter.compare(make_message(SESSION_ALICE_A, "alice", "jasmine tea"), ["legacy"])
        is None
    )

    assert counted.queries == []
    assert adapter.skip_counts() == {SKIP_NO_RESOLVER: 1, "total": 1}
    assert adapter.failure_counts() == {"total": 0}


def test_subject_resolver_receives_namespace_and_actor(runtime: Runtime) -> None:
    counted = CountingService(runtime.service)
    calls: list[tuple[str, str]] = []

    def resolver(namespace: str, actor: str) -> str | None:
        calls.append((namespace, actor))
        if (namespace, actor) == ("qq", "alice"):
            return SUBJECT_ALICE
        return None

    adapter = build_pilot_adapter(
        counted, subject_map=None, subject_resolver=resolver
    )

    diff = adapter.compare(
        make_message(SESSION_ALICE_B, "alice", "jasmine tea"), ["legacy"]
    )

    assert calls == [("qq", "alice")]
    assert diff is not None
    assert diff.subject_id == SUBJECT_ALICE
    assert diff.shadow == (ALICE_MEMORY,)


def test_non_private_input_is_skipped_before_core(runtime: Runtime) -> None:
    counted = CountingService(runtime.service)
    adapter = build_pilot_adapter(counted)

    assert (
        adapter.compare(
            make_message(
                SESSION_ALICE_A,
                "alice",
                "jasmine tea",
                message_type="GroupMessage",
            ),
            ["legacy"],
        )
        is None
    )

    assert counted.queries == []
    assert adapter.skip_counts() == {SKIP_NON_PRIVATE: 1, "total": 1}
    assert adapter.failure_counts() == {"total": 0}


# --- legacy isolation ------------------------------------------------------


def test_disabled_shadow_does_not_call_core_or_touch_legacy(runtime: Runtime) -> None:
    counted = CountingService(runtime.service)
    adapter = build_pilot_adapter(counted, enabled=False)
    legacy = ["legacy answer"]
    memories_before = runtime.store.count_memories()
    events_before = runtime.store.count_events()

    assert (
        adapter.compare(make_message(SESSION_ALICE_A, "alice", "jasmine tea"), legacy)
        is None
    )

    assert counted.queries == []
    assert legacy == ["legacy answer"]
    assert runtime.store.count_memories() == memories_before
    assert runtime.store.count_events() == events_before
    assert adapter.failure_counts() == {"total": 0}
    assert adapter.skip_counts() == {"total": 0}


def test_core_failure_leaves_legacy_candidates_untouched(runtime: Runtime) -> None:
    failing = FailingService()
    adapter = build_pilot_adapter(failing)
    legacy = ["legacy answer"]
    memories_before = runtime.store.count_memories()
    events_before = runtime.store.count_events()

    assert (
        adapter.compare(make_message(SESSION_ALICE_A, "alice", "jasmine tea"), legacy)
        is None
    )

    assert legacy == ["legacy answer"]
    assert [query.subject_id for query in failing.queries] == [SUBJECT_ALICE]
    assert adapter.failure_counts() == {STAGE_RECALL: 1, "total": 1}
    assert runtime.store.count_memories() == memories_before
    assert runtime.store.count_events() == events_before


def test_closed_real_core_also_leaves_legacy_untouched(runtime: Runtime) -> None:
    adapter = build_pilot_adapter(CountingService(runtime.service))
    runtime.close()
    legacy = ["legacy answer"]

    assert (
        adapter.compare(make_message(SESSION_ALICE_A, "alice", "jasmine tea"), legacy)
        is None
    )

    assert legacy == ["legacy answer"]
    assert adapter.failure_counts() == {STAGE_RECALL: 1, "total": 1}


# --- side effects ----------------------------------------------------------


def test_compare_writes_no_rows_and_does_not_mutate_inputs(runtime: Runtime) -> None:
    adapter = build_pilot_adapter(CountingService(runtime.service))
    message = make_message(SESSION_ALICE_A, "alice", "jasmine tea")
    message_snapshot = dict(message)
    legacy = ["legacy answer"]
    memories_before = runtime.store.count_memories()
    events_before = runtime.store.count_events()

    diff = adapter.compare(message, legacy)

    assert diff is not None
    assert message == message_snapshot
    assert legacy == ["legacy answer"]
    assert runtime.store.count_memories() == memories_before
    assert runtime.store.count_events() == events_before
    synthetic_event_id = to_event_envelope(message).event_id
    assert runtime.store.get_event(synthetic_event_id) is None


# --- log shape -------------------------------------------------------------


def test_diff_log_contains_only_hashed_ids_and_counts(
    runtime: Runtime, caplog: pytest.LogCaptureFixture
) -> None:
    adapter = build_pilot_adapter(
        CountingService(runtime.service), logger=logging.getLogger("test.pilot.diff")
    )

    with caplog.at_level(logging.INFO):
        diff = adapter.compare(
            make_message(SESSION_ALICE_A, "alice", "jasmine tea"), ["legacy answer"]
        )

    assert diff is not None
    record = json.loads(caplog.records[-1].getMessage())
    assert record == {
        "event": "shadow_diff",
        "event_ref": record["event_ref"],
        "subject_ref": record["subject_ref"],
        "query_chars": len("jasmine tea"),
        "legacy_count": 1,
        "shadow_count": 1,
        "common_count": 0,
        "only_legacy_count": 1,
        "only_shadow_count": 1,
        "order_equal": False,
        "dropped_missing_source_refs": 0,
    }
    assert record["event_ref"].startswith("sha256:")
    assert record["subject_ref"].startswith("sha256:")

    logged = caplog.records[-1].getMessage()
    assert "jasmine tea" not in logged
    assert ALICE_MEMORY not in logged
    assert SESSION_ALICE_A not in logged
    assert SUBJECT_ALICE not in logged


def test_skip_log_contains_only_reason_and_counts(
    runtime: Runtime, caplog: pytest.LogCaptureFixture
) -> None:
    adapter = build_pilot_adapter(
        CountingService(runtime.service), logger=logging.getLogger("test.pilot.skip")
    )

    with caplog.at_level(logging.INFO):
        assert (
            adapter.compare(
                make_message(
                    SESSION_ALICE_A,
                    "alice",
                    "jasmine tea",
                    message_type="GroupMessage",
                ),
                ["legacy"],
            )
            is None
        )

    assert json.loads(caplog.records[-1].getMessage()) == {
        "event": "shadow_skip",
        "reason": SKIP_NON_PRIVATE,
        "reason_count": 1,
        "total_count": 1,
    }
    logged = caplog.records[-1].getMessage()
    assert "jasmine tea" not in logged
    assert SESSION_ALICE_A not in logged
    assert SUBJECT_ALICE not in logged


def test_failure_log_does_not_carry_raw_exception_text(
    runtime: Runtime, caplog: pytest.LogCaptureFixture
) -> None:
    adapter = build_pilot_adapter(
        FailingService(), logger=logging.getLogger("test.pilot.failure")
    )

    with caplog.at_level(logging.WARNING):
        assert (
            adapter.compare(
                make_message(SESSION_ALICE_A, "alice", "jasmine tea"),
                ["legacy"],
            )
            is None
        )

    record = json.loads(caplog.records[-1].getMessage())
    assert record == {
        "event": "shadow_failure",
        "stage": STAGE_RECALL,
        "error_type": "StorageError",
        "message_chars": len("core unavailable"),
        "stage_count": 1,
        "total_count": 1,
    }
    assert "core unavailable" not in caplog.records[-1].getMessage()


# --- machine-readable replay ----------------------------------------------


def test_replay_report_is_all_green_and_safe_to_publish(tmp_path: Path) -> None:
    report = run_pilot(tmp_path / "pilot.db")
    payload = report.to_dict()

    assert report.all_passed
    assert payload["schema"] == "astrbot-private-pilot/v1"
    assert payload["all_passed"] is True
    assert payload["memories_before"] == payload["memories_after"]
    assert payload["events_before"] == payload["events_after"]
    cases = payload["cases"]
    assert isinstance(cases, list)
    assert len(cases) == 11
    assert all(case["passed"] is True for case in cases)

    encoded = json.dumps(payload, ensure_ascii=False)
    for secret in (
        ALICE_MEMORY,
        BOB_MEMORY,
        QQ_MEMORY,
        TG_MEMORY,
        SESSION_ALICE_A,
        SESSION_ALICE_B,
        SESSION_BOB,
        SESSION_QQ_10001,
        SESSION_SHARED,
        SESSION_TG_10001,
        SUBJECT_ALICE,
        SUBJECT_BOB,
        SUBJECT_QQ_10001,
        SUBJECT_TG_10001,
        "jasmine tea",
        "black coffee",
    ):
        assert secret not in encoded
