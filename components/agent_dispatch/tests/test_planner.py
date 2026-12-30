"""Plan validation, DAG checks, authorization and idempotency."""
from __future__ import annotations

import pytest
from agent_dispatch.errors import (
    AuthorizationError,
    BackpressureError,
    ConflictError,
    ValidationError,
)
from agent_dispatch.planner import SyntheticPlanner
from support import (
    OTHER_PROJECT,
    OTHER_SUBJECT,
    PROJECT,
    SUBJECT,
    World,
    task,
)


def test_submit_plan_creates_parsed_tasks_and_blocks_dependents(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    receipt = w.submit([task("a"), task("b", deps=["a"])])
    assert receipt["replayed"] is False
    assert receipt["source"] == "user"
    by = {t["local_key"]: t for t in receipt["tasks"]}
    assert by["a"]["status"] == "queued" and by["b"]["status"] == "blocked"
    assert by["b"]["depends_on"] == [by["a"]["task_id"]]
    assert by["a"]["requirement_version"] == 1


def test_cycle_dependency_is_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    with pytest.raises(ValidationError):
        w.submit([task("a", deps=["b"]), task("b", deps=["a"])])


def test_self_dependency_is_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    with pytest.raises(ValidationError):
        w.submit([task("a", deps=["a"])])


def test_unknown_dependency_is_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    with pytest.raises(ValidationError):
        w.submit([task("a", deps=["missing"])])


def test_parent_cycle_is_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    with pytest.raises(ValidationError):
        w.submit([task("a", parent="b"), task("b", parent="a")])


def test_parent_referencing_unknown_task_is_rejected(world_free):
    w = World(world_free)
    with pytest.raises(ValidationError):
        w.submit([task("a", parent="ghost")])


def test_duplicate_task_keys_are_rejected(world_free):
    w = World(world_free)
    with pytest.raises(ValidationError):
        w.submit([task("a"), task("a")])


def test_cross_project_task_reference_is_rejected(world_free):
    w = World(world_free)
    with pytest.raises(AuthorizationError):
        w.submit([task("a", project_id=OTHER_PROJECT)])


def test_cross_subject_executor_reference_is_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-other", subject=OTHER_SUBJECT, projects=(PROJECT,))
    with pytest.raises(AuthorizationError):
        w.submit([task("a", allowed=["exec-other"])])
    assert w.svc.list_tasks(SUBJECT) == []
    assert w.svc.list_tasks(OTHER_SUBJECT) == []


def test_executor_not_authorized_for_project_is_rejected(world_free):
    w = World(world_free)
    w.add_executor("exec-narrow", projects=(OTHER_PROJECT,))
    with pytest.raises(AuthorizationError):
        w.submit([task("a", allowed=["exec-narrow"])])


def test_unknown_executor_id_is_allowed_at_plan_time_and_reported(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    receipt = w.submit([task("a", allowed=["not-registered-yet"])])
    task_id = receipt["tasks"][0]["task_id"]
    preview = w.svc.selection_preview(SUBJECT, task_id)
    assert preview["selected"] is None
    assert preview["rejected"][0]["reasons"] == ["executor_unknown"]


def test_unknown_plan_fields_are_rejected(world_free):
    w = World(world_free)
    bad = task("a")
    bad["unexpected"] = 1
    with pytest.raises(ValidationError):
        w.submit([bad])


def test_past_deadline_validation(world_free):
    w = World(world_free)
    with pytest.raises(ValidationError):
        w.submit([task("a", deadline=w.clock() - 5)])


def test_task_deadline_after_plan_deadline_is_rejected(world_free):
    w = World(world_free)
    with pytest.raises(ValidationError):
        w.submit([task("a", deadline=w.clock() + 5000)], deadline=w.clock() + 100)


def test_duplicate_submit_replays_original_receipt(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    first = w.submit([task("a")], key="stable-key")
    second = w.submit([task("a")], key="stable-key")
    assert second["replayed"] is True
    assert second["plan_id"] == first["plan_id"]
    assert len(w.svc.list_tasks(SUBJECT)) == 1


def test_duplicate_submit_with_different_payload_conflicts(world_free):
    w = World(world_free)
    first = w.submit([task("a")], key="stable-key")
    with pytest.raises(ConflictError):
        w.submit([task("b")], key="stable-key")
    assert len(w.svc.list_tasks(SUBJECT)) == 1
    assert w.svc.get_plan(SUBJECT, first["plan_id"])["replayed"] is False


def test_expired_plan_can_still_be_replayed_historically(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    deadline = w.clock() + 100
    first = w.submit([task("a", deadline=w.clock() + 100)], key="old-key", deadline=deadline)
    w.clock.advance(500)  # everything about this plan is now in the past
    w.svc.set_executor_online(SUBJECT, "exec-a", "offline")
    replay = w.submit([task("a", deadline=deadline)], key="old-key", deadline=deadline)
    assert replay["replayed"] is True
    assert replay["plan_id"] == first["plan_id"]
    assert len(w.svc.list_tasks(SUBJECT)) == 1


def test_old_plan_replay_with_changed_payload_conflicts(world_free):
    w = World(world_free)
    deadline = w.clock() + 100
    w.submit([task("a", deadline=deadline)], key="old-key", deadline=deadline)
    w.clock.advance(500)
    with pytest.raises(ConflictError):
        w.submit([task("b", deadline=deadline)], key="old-key", deadline=deadline)


def test_queue_backpressure_rejects_oversized_plan(world_free):
    w = World(world_free, queue_limit=2)
    w.add_executor("exec-a")
    with pytest.raises(BackpressureError):
        w.submit([task("a"), task("b"), task("c")], key="big")
    assert w.svc.list_tasks(SUBJECT) == []


def test_synthetic_planner_submits_three_task_plan(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    planner = SyntheticPlanner(w.svc)
    receipt = planner.submit_goal(SUBJECT, "Build demo", PROJECT, idempotency_key="planner-1")
    assert receipt["source"] == "demiurge"
    by = {t["local_key"]: t for t in receipt["tasks"]}
    assert set(by) == {"part-a", "part-b", "merge"}
    assert by["merge"]["status"] == "blocked"
    assert len(by["merge"]["depends_on"]) == 2
    with pytest.raises(ConflictError):
        planner.submit_goal(SUBJECT, "Different goal", PROJECT, idempotency_key="planner-1")


def test_same_plan_allowed_under_different_idempotency_keys(world_free):
    w = World(world_free)
    w.add_executor("exec-a")
    first = w.submit([task("a")], key="k1")
    second = w.submit([task("a")], key="k2")
    assert first["plan_id"] != second["plan_id"]
    assert len([t for t in w.svc.list_tasks(SUBJECT) if t["local_key"] == "a"]) == 2
