"""Executor registry: hard filters, elimination reasons, ordering, quota pools."""
from __future__ import annotations

import pytest
from agent_dispatch.errors import ValidationError
from support import (
    OTHER_PROJECT,
    PROJECT,
    SUBJECT,
    World,
    ok_behaviour,
    rejection,
    task,
    task_by_key,
)


def _preview_for(w: World, task_key: str, *, key="k1"):
    receipt = w.submit([task(task_key)])
    task_id = next(t["task_id"] for t in receipt["tasks"] if t["local_key"] == task_key)
    return w.svc.selection_preview(SUBJECT, task_id)


def test_missing_capabilities_and_tools_are_hard_filters(world_free):
    w = World(world_free)
    w.add_executor("exec-a", caps=("text",), tools=("shell",))
    receipt = w.submit([task("t1", caps=("code", "vision"), tools=("pytest",))])
    preview = w.svc.selection_preview(SUBJECT, receipt["tasks"][0]["task_id"])
    assert preview["selected"] is None
    reasons = rejection(preview, "exec-a")["reasons"]
    assert "missing_capabilities" in reasons and "missing_tools" in reasons
    details = rejection(preview, "exec-a")["details"]
    assert details["missing_capabilities"]["missing"] == ["code", "vision"]
    assert details["missing_tools"]["missing"] == ["pytest"]


def test_project_authorization_is_a_hard_filter(world_free):
    w = World(world_free)
    w.add_executor("exec-a", projects=(OTHER_PROJECT,))
    receipt = w.submit([task("t1")], project=PROJECT)
    preview = w.svc.selection_preview(SUBJECT, receipt["tasks"][0]["task_id"])
    assert preview["selected"] is None
    assert "project_not_authorized" in rejection(preview, "exec-a")["reasons"]


@pytest.mark.parametrize("state,reason", [
    ("offline", "executor_offline"),
    ("unknown", "online_unknown"),
])
def test_offline_and_unknown_online_states_are_rejected(world_free, state, reason):
    w = World(world_free)
    w.add_executor("exec-a", online=state)
    w.add_executor("exec-b")
    preview = _preview_for(w, "t1")
    assert "adapter_unavailable" not in rejection(preview, "exec-a")["reasons"] or state == "offline"
    assert reason in rejection(preview, "exec-a")["reasons"]
    assert preview["selected"] == "exec-b"


def test_stale_and_missing_heartbeat_are_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-old", heartbeat_at=w.clock() - 500)
    w.add_executor("exec-fresh")
    w.svc.set_executor_online(SUBJECT, "exec-fresh", "online")
    preview = _preview_for(w, "t1")
    assert "heartbeat_stale" in rejection(preview, "exec-old")["reasons"]
    stale_details = rejection(preview, "exec-old")["details"]["heartbeat_stale"]
    assert stale_details["age_seconds"] == pytest.approx(500.0)
    assert preview["selected"] == "exec-fresh"
    # Heartbeat staleness is visible on the executor record too, never hidden.
    public = w.svc.get_executor(SUBJECT, "exec-old")
    assert public["heartbeat_fresh"] is False


def test_future_heartbeat_is_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-future")
    w.svc.set_executor_online(SUBJECT, "exec-future", "online", heartbeat_at=w.clock() + 100)
    preview = _preview_for(w, "t1")
    assert "heartbeat_invalid_future" in rejection(preview, "exec-future")["reasons"]


def test_concurrency_full_is_a_hard_filter(world_free):
    w = World(world_free)
    w.add_executor("exec-a", max_conc=1)
    w.add_executor("exec-b", max_conc=1)
    w.submit([task("t1"), task("t2")])
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w", limit=2)
    tasks = w.svc.list_tasks(SUBJECT)
    # Re-queue t1 is not possible; instead inspect the next plan's selection.
    receipt = w.submit([task("t3")], key="k2")
    preview = w.svc.selection_preview(SUBJECT, receipt["tasks"][0]["task_id"])
    assert preview["selected"] is None
    for eid in ("exec-a", "exec-b"):
        assert "concurrency_full" in rejection(preview, eid)["reasons"]
    assert {t["status"] for t in tasks} <= {"running", "queued"}


def test_adapter_unavailable_and_unknown_executor_reasons(world_free):
    w = World(world_free)
    w.add_executor("exec-no-adapter", register_adapter=False)
    receipt = w.submit([task("t1", allowed=["exec-no-adapter", "ghost"])])
    preview = w.svc.selection_preview(SUBJECT, receipt["tasks"][0]["task_id"])
    assert preview["selected"] is None
    assert rejection(preview, "exec-no-adapter")["reasons"] == ["adapter_unavailable"]
    assert rejection(preview, "ghost")["reasons"] == ["executor_unknown"]


def test_quota_unknown_zero_and_reserve_only(world_free):
    w = World(world_free)
    w.add_executor("exec-unknown", remaining=None)
    w.add_executor("exec-zero", remaining=0.0)
    w.add_executor("exec-reserve", remaining=5.0, reserve=10.0)
    preview = _preview_for(w, "t1")
    assert preview["selected"] is None
    assert rejection(preview, "exec-unknown")["reasons"] == ["quota_unknown"]
    assert rejection(preview, "exec-zero")["reasons"] == ["quota_exhausted"]
    assert rejection(preview, "exec-reserve")["reasons"] == ["quota_reserve_only"]
    public = w.svc.get_executor(SUBJECT, "exec-reserve")
    assert public["remaining_percent"] == 5.0
    assert public["quota_usable_percent"] == 0.0
    assert public["quota_status"] == "quota_reserve_only"
    assert public["reserve_percent"] == 10.0


def test_quota_reset_requires_fresh_report_not_assumed_full(world_free):
    w = World(world_free)
    w.add_executor("exec-a", remaining=80.0, reset_at=w.clock() + 50)
    w.add_executor("exec-b", remaining=50.0)
    preview = _preview_for(w, "t1")
    assert preview["selected"] == "exec-a"  # 80 usable beats 50 before reset

    w.clock.advance(60)
    w.svc.set_executor_online(SUBJECT, "exec-a", "online")
    w.svc.set_executor_online(SUBJECT, "exec-b", "online")
    preview = w.svc.selection_preview(SUBJECT, preview["task_id"])
    assert "quota_reset_recheck_required" in rejection(preview, "exec-a")["reasons"]
    assert preview["selected"] == "exec-b"  # NOT automatically treated as 100%
    public = w.svc.get_executor(SUBJECT, "exec-a")
    assert public["quota_status"] == "quota_reset_recheck_required"
    assert public["remaining_percent"] == 80.0  # old value kept, not assumed refilled

    w.svc.report_quota(SUBJECT, executor_id="exec-a", remaining_percent=100.0,
                       reset_at=w.clock() + 600, source="adapter")
    preview = w.svc.selection_preview(SUBJECT, preview["task_id"])
    assert preview["selected"] == "exec-a"
    assert w.svc.get_executor(SUBJECT, "exec-a")["quota_status"] == "ok"


def test_shared_pool_never_double_allocates(world_free):
    w = World(world_free)
    w.svc.register_quota_pool(SUBJECT, {"pool_id": "pool-1", "remaining_percent": 25.0,
                                        "reserve_percent": 10.0, "slot_percent": 10.0,
                                        "source": "adapter"})
    w.add_executor("exec-a", pool="pool-1", remaining=None)
    w.add_executor("exec-b", pool="pool-1", remaining=None)
    w.submit([task("t1"), task("t2")])
    w.clock.advance(1)
    first = w.svc.dispatch_once(SUBJECT, worker_id="w", limit=1)["outcomes"]
    assert first[0]["dispatched"] is True and first[0]["executor_id"] == "exec-a"
    # Pool usable: 25 - 10 reserve - 10 allocated by exec-a's active attempt = 5 < slot 10.
    second = w.svc.dispatch_once(SUBJECT, worker_id="w", limit=1)
    assert second["outcomes"][0]["dispatched"] is False
    for item in second["outcomes"][0]["skipped"]:
        for rejected in item["rejected"]:
            assert "quota_pool_exhausted" in rejected["reasons"]
    counts = w.svc.submachine_counts(SUBJECT)
    assert counts["attempts"]["running"] == 1 and counts["tasks"]["queued"] == 1
    assert w.adapters["exec-a"].counts["new_executions"] == 1
    assert w.adapters["exec-b"].counts["new_executions"] == 0
    public = w.svc.get_executor(SUBJECT, "exec-b")
    assert public["quota_status"] == "quota_pool_exhausted"
    assert public["quota_reasons"] == ["quota_pool_exhausted"]


def test_pool_slot_freed_after_attempt_finishes(world_free):
    w = World(world_free)
    w.svc.register_quota_pool(SUBJECT, {"pool_id": "pool-1", "remaining_percent": 45.0,
                                        "reserve_percent": 10.0, "slot_percent": 15.0})
    w.add_executor("exec-a", pool="pool-1", remaining=None)
    w.add_executor("exec-b", pool="pool-1", remaining=None, behaviours=[ok_behaviour("second")])
    w.submit([task("t1"), task("t2")])
    w.clock.advance(1)
    first = w.svc.dispatch_once(SUBJECT, worker_id="w", limit=1)["outcomes"][0]
    assert first["dispatched"] is True
    w.clock.advance(1)
    w.svc.poll_once(SUBJECT, worker_id="w")  # first attempt completes; allocation released
    assert w.svc.get_task(SUBJECT, first["task_id"])["status"] == "completed"
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w", limit=1)["outcomes"]
    assert out[0]["dispatched"] is True
    # Both executors are eligible again only because the finished attempt released its slot.
    assert out[0]["executor_id"] in ("exec-a", "exec-b")
    assert w.svc.get_task(SUBJECT, out[0]["task_id"])["status"] == "running"


def test_pool_quota_reported_on_executor_is_rejected(world_free):
    w = World(world_free)
    w.svc.register_quota_pool(SUBJECT, {"pool_id": "pool-1", "remaining_percent": 50.0})
    w.add_executor("exec-a", pool="pool-1", remaining=None)
    with pytest.raises(ValidationError):
        w.svc.report_quota(SUBJECT, executor_id="exec-a", remaining_percent=80.0)
    w.svc.report_quota(SUBJECT, pool_id="pool-1", remaining_percent=20.0)
    assert w.svc.get_executor(SUBJECT, "exec-a")["remaining_percent"] == 20.0


def test_selection_orders_by_load_then_usable_quota(world_free):
    w = World(world_free)
    w.add_executor("exec-low", remaining=20.0, max_conc=4)    # lighter load
    w.add_executor("exec-high", remaining=90.0, max_conc=1)   # heavy quota, will be busy
    w.submit([task("t1"), task("t2")])
    w.clock.advance(1)
    first = w.svc.dispatch_once(SUBJECT, worker_id="w", limit=1)["outcomes"][0]
    # Both load 0 -> usable quota decides: exec-high (80 usable) over exec-low (10 usable).
    assert first["executor_id"] == "exec-high"
    w.clock.advance(1)
    second = w.svc.dispatch_once(SUBJECT, worker_id="w", limit=1)["outcomes"][0]
    # exec-high is full (load 1/1) -> exec-low (load 0/4) wins despite lower quota.
    assert second["executor_id"] == "exec-low"


def test_aged_low_priority_task_overtakes_newer_high_priority_task(world_free):
    w = World(world_free, aging_seconds=10.0, stale_after=10_000.0)
    w.add_executor("exec-a")
    w.submit([task("low", priority=10)], key="k-low")
    w.clock.advance(100)  # low task ages: 10 + min(100, (100/10)*10) = 110 > 50
    w.submit([task("high", priority=50)], key="k-high")
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w", limit=1)["outcomes"]
    assert out[0]["dispatched"] is True
    dispatched_task = [t for t in w.svc.list_tasks(SUBJECT) if t["status"] == "running"]
    assert len(dispatched_task) == 1
    assert dispatched_task[0]["local_key"] == "low"


def test_queue_order_prefers_priority_and_deadline(world_free):
    w = World(world_free, aging_seconds=0.0)
    w.add_executor("exec-a")
    w.submit([task("mid", priority=50, deadline=w.clock() + 900),
              task("urgent", priority=90, deadline=w.clock() + 500),
              task("soon", priority=50, deadline=w.clock() + 100)], key="k1")
    summary = w.svc.summary(SUBJECT)
    assert [q["title"] for q in summary["queue"]] == ["Task urgent", "Task soon", "Task mid"]


def test_reported_quota_source_and_updated_time_are_recorded(world_free):
    w = World(world_free)
    w.add_executor("exec-a", remaining=90.0)
    w.clock.advance(30)
    w.svc.report_quota(SUBJECT, executor_id="exec-a", remaining_percent=42.5,
                       reset_at=w.clock() + 3600, source="adapter", actor="adapter-sync")
    public = w.svc.get_executor(SUBJECT, "exec-a")
    assert public["remaining_percent"] == 42.5
    assert public["source"] == "adapter"
    assert public["quota_usable_percent"] == pytest.approx(32.5)
    assert public["reset_at"] is not None


def test_quota_out_of_range_is_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    with pytest.raises(ValidationError):
        w.svc.report_quota(SUBJECT, executor_id="exec-a", remaining_percent=101)
    with pytest.raises(ValidationError):
        w.add_executor("exec-bad", remaining=-1)


def test_pinned_task_only_considers_pinned_executor(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    w.add_executor("exec-b")
    receipt = w.submit([task("t1")])
    task_id = receipt["tasks"][0]["task_id"]
    w.svc.assign_executor(SUBJECT, task_id, "exec-b")
    preview = w.svc.selection_preview(SUBJECT, task_id)
    assert [r["executor_id"] for r in preview["ranked"]] == ["exec-b"]
    assert preview["selected"] == "exec-b"
    assert task_by_key(w.svc, "t1")["pinned_executor_id"] == "exec-b"
