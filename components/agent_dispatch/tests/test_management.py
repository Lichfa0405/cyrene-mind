import sqlite3
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from agent_dispatch.errors import AuthorizationError, ConflictError, DispatchError
from agent_dispatch.management import ProjectDesk
from agent_dispatch.pull import PullAdapter
from agent_dispatch.service import AgentDispatchService


def yes():
    return True


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "orders.db"
    s = AgentDispatchService(path)
    adapters = {}
    for name in ("alpha", "beta", "visitor", "fake"):
        kind = "synthetic" if name == "fake" else "pull"
        spec = {
            "executor_id": name,
            "adapter_kind": kind,
            "capabilities": ["text_review", "python_syntax"],
            "authorized_projects": ["other" if name == "visitor" else "proj"],
            "online_state": "online",
            "remaining_percent": 99,
        }
        s.register_executor("owner", spec)
        if kind == "pull":
            adapters[name] = PullAdapter(s, "owner", name, "proj")
            s.register_adapter(name, adapters[name])
    desk = ProjectDesk(path, "owner", "proj")
    data = dict(
        executor="alpha",
        profile="text_review",
        title="Review",
        description="Only text",
        key="1" * 32,
    )
    tid = desk.apply("create", authorized=yes, **data)["task"]

    def act(op, **kwargs):
        return desk.apply(
            op, authorized=yes, task=tid, version=desk.inspect(tid)["version"], **kwargs
        )

    return SimpleNamespace(
        path=path, svc=s, desk=desk, tid=tid, act=act, data=data, adapters=adapters
    )


def deliver(env, executor="alpha"):
    out = env.svc.dispatch_once("owner")["outcomes"][0]
    assert out["dispatched"] and out["executor_id"] == executor
    a = env.adapters[executor]
    claim = a.claim()
    a.worker("finish", claim["job_id"], claim["token"], {"status": "succeeded", "summary": "ready"})
    env.svc.poll_once("owner")
    assert env.desk.inspect(env.tid)["state"] == "awaiting_review"
    return claim


def test_flow(env):
    assert sorted(env.desk.listing()["agents"]) == ["alpha", "beta"]
    env.act("pause")
    assert not env.svc.dispatch_once("owner")["outcomes"][0]["dispatched"]
    env.act("append", text="include context")
    env.act("assign", executor="beta")
    env.act("resume")
    first = deliver(env, "beta")
    assert first["task"]["additional_requirements"] == ["include context"]
    env.act("rework", text="verify again")
    second = deliver(env, "beta")
    assert second["task"]["additional_requirements"] == ["include context", "verify again"]
    assert second["attempt_id"] != first["attempt_id"]
    env.act("approve")
    assert env.desk.inspect(env.tid)["state"] == "completed"
    assert not env.desk.inspect(env.tid)["actions"]


def test_create_idempotent(env):
    assert env.desk.apply("create", authorized=yes, **env.data) == {
        "task": env.tid,
        "replayed": True,
    }
    with pytest.raises(ConflictError):
        env.desk.apply("create", authorized=yes, **{**env.data, "title": "changed"})
    assert len(env.desk.listing()["orders"]) == 1


def test_concurrent_review(env):
    deliver(env)
    version = env.desk.inspect(env.tid)["version"]

    def decide(op):
        try:
            env.desk.apply(op, task=env.tid, version=version, authorized=yes, text="again")
            return 1
        except ConflictError:
            return 0

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(decide, ["approve", "rework"])) == 1


@pytest.mark.parametrize("op", ["append", "pause", "cancel", "assign", "approve", "rework"])
def test_revoked_before_commit(env, op):
    if op in ("approve", "rework"):
        deliver(env)
    before = env.desk.inspect(env.tid)
    allowed = iter([True, True, False])
    with pytest.raises(AuthorizationError):
        env.desk.apply(
            op,
            authorized=lambda: next(allowed),
            task=env.tid,
            version=before["version"],
            executor="beta",
            text="reason",
        )
    assert env.desk.inspect(env.tid) == before


@pytest.mark.parametrize("who", ["visitor", "fake", "missing"])
def test_wrong_executor(env, who):
    with pytest.raises(DispatchError):
        env.act("assign", executor=who)
    with pytest.raises(DispatchError):
        env.desk.apply("create", authorized=yes, **{**env.data, "executor": who, "key": "2" * 32})


@pytest.mark.parametrize("scope", [("owner", "other"), ("OWNER", "proj"), ("owner", "PROJ")])
def test_wrong_scope(env, scope):
    desk = ProjectDesk(env.path, *scope)
    assert desk.listing()["orders"] == []
    with pytest.raises(AuthorizationError):
        desk.inspect(env.tid)


def test_only_standalone_orders(env):
    rec = env.svc.submit_plan(
        "owner",
        {
            "project_id": "proj",
            "goal": "other",
            "tasks": [{"key": "normal", "title": "Ordinary", "description": "not a desk task"}],
        },
    )
    other = rec["tasks"][0]["task_id"]
    with pytest.raises(AuthorizationError):
        env.desk.inspect(other)
    with sqlite3.connect(env.path) as db:
        db.execute("UPDATE tasks SET parent_task_id=? WHERE task_id=?", (env.tid, other))
    assert env.desk.listing()["orders"] == []


def test_no_implicit_store(tmp_path):
    path = tmp_path / "missing"
    with pytest.raises(AuthorizationError):
        ProjectDesk(path, "s", "p")
    assert not path.exists()


@pytest.mark.parametrize("phase", ["ready", "offered", "claimed"])
def test_cooperative_cancel(env, phase):
    a = env.adapters["alpha"]
    if phase != "ready":
        env.svc.dispatch_once("owner")
    if phase == "claimed":
        job = a.claim()
    env.act("cancel")
    if phase == "claimed":
        assert env.desk.inspect(env.tid)["state"] == "cancelling"
        assert a.worker("check", job["job_id"], job["token"])["stop"]
        a.worker("stopped", job["job_id"], job["token"])
    env.svc.poll_once("owner")
    assert not a.claim()["claimed"]
    assert env.desk.inspect(env.tid)["state"] == "cancelled"


def test_no_unknown_or_changed_profile(env):
    env.svc.dispatch_once("owner")
    with sqlite3.connect(env.path) as db:
        db.execute("UPDATE attempts SET submitted_at=0")
    env.svc.poll_once("owner")
    assert env.desk.inspect(env.tid)["actions"] == []
    with pytest.raises(DispatchError):
        env.act("resume")


def test_no_downgrade(env):
    from agent_dispatch.adapters import SyntheticAdapter

    env.svc.register_adapter("alpha", SyntheticAdapter("alpha"))
    with sqlite3.connect(env.path) as db:
        db.execute("UPDATE executors SET adapter_kind='synthetic'")
    assert not env.svc.dispatch_once("owner")["outcomes"][0]["dispatched"]


def test_reserved_prefix_alone_cannot_publish_existing_task(env):
    env.svc.submit_plan(
        "owner",
        {
            "project_id": "proj",
            "goal": "internal",
            "tasks": [{"key": "order", "title": "private", "description": "keep out"}],
        },
        idempotency_key="matrix-b03-other",
    )
    assert [r["task_id"] for r in env.desk.listing()["orders"]] == [env.tid]


def test_create_revoked(env):
    answers = iter([True, True, False])
    with pytest.raises(AuthorizationError):
        env.desk.apply("create", authorized=lambda: next(answers), **{**env.data, "key": "2" * 32})
    assert len(env.desk.listing()["orders"]) == 1


def test_replaced_db(env):
    env.path.rename(env.path.with_suffix(".old"))
    AgentDispatchService(env.path)
    with pytest.raises(AuthorizationError):
        env.desk.listing()


def test_replay_old_revision(env):
    old = env.desk.inspect(env.tid)
    env.act("pause")
    env.act("resume")
    with pytest.raises(ConflictError):
        env.desk.apply("cancel", task=env.tid, version=old["version"], authorized=yes)


def test_cannot_override_order_with_direct_pin(env):
    env.svc.assign_executor("owner", env.tid, "beta")
    assert not env.svc.dispatch_once("owner")["outcomes"][0]["dispatched"]
    assert not env.adapters["beta"].claim()["claimed"]


def test_stale_result_cannot_be_reviewed(env):
    deliver(env)
    old = env.desk.inspect(env.tid)
    with sqlite3.connect(env.path) as db:
        db.execute("UPDATE attempts SET requirement_version=2")
    with pytest.raises(ConflictError):
        env.desk.apply("approve", task=env.tid, version=old["version"], authorized=yes)


def test_limit_rework(env):
    for i in range(3):
        deliver(env)
        env.act("rework", text=f"step {i}")
    assert env.desk.inspect(env.tid)["state"] == "needs_user"
    assert not env.svc.dispatch_once("owner")["outcomes"][0]["dispatched"]


def test_create_competing_requests(env):
    def create(_):
        return env.desk.apply("create", authorized=yes, **{**env.data, "key": "2" * 32})

    with ThreadPoolExecutor(4) as pool:
        out = list(pool.map(create, range(8)))
    assert len({o["task"] for o in out}) == 1
    assert sum(o["replayed"] for o in out) == 7


def test_non_text_review_flow(env):
    env.act("cancel")
    task = env.desk.apply(
        "create",
        authorized=yes,
        **{**env.data, "key": "2" * 32, "profile": "python_syntax", "description": "pass"},
    )["task"]
    assert "append" not in env.desk.inspect(task)["actions"]
    out = env.svc.dispatch_once("owner")["outcomes"][0]
    from agent_dispatch.worker import run

    assert run(env.adapters["alpha"], "syntax", out["attempt_id"])["state"] == "succeeded"
    env.svc.poll_once("owner")
    assert env.desk.inspect(task)["tests"] == [{"name": "compile-only", "exit_code": 0}]
