"""Shared test helpers: fake clock, synthetic executors, plan builders."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_dispatch.adapters import SyntheticAdapter  # noqa: E402
from agent_dispatch.service import AgentDispatchService  # noqa: E402

SUBJECT = "subj-a"
OTHER_SUBJECT = "subj-b"
PROJECT = "proj-a"
OTHER_PROJECT = "proj-b"


class Clock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += float(seconds)


def report(summary: str = "done", exit_code: int = 0, files: tuple[str, ...] = ("out.md",), **extra):
    data = {
        "summary": summary,
        "tests": [{"name": "unit", "exit_code": exit_code}],
        "files": list(files),
    }
    data.update(extra)
    return data


def ok_behaviour(summary: str = "done", exit_code: int = 0, **extra):
    return {"result": report(summary=summary, exit_code=exit_code, **extra)}


def task(key: str, *, caps=("code",), tools=("pytest",), rules=("summary_present", "tests_passed"),
         deps=(), parent=None, allowed=(), priority=50, timeout_seconds=300.0, deadline=None,
         title=None, description=None, project_id=None):
    item = {
        "key": key,
        "title": title or f"Task {key}",
        "description": description or f"Description for {key}",
        "required_capabilities": list(caps),
        "required_tools": list(tools),
        "acceptance_rules": list(rules),
        "depends_on": list(deps),
        "allowed_executors": list(allowed),
        "priority": priority,
        "timeout_seconds": timeout_seconds,
    }
    if parent is not None:
        item["parent"] = parent
    if deadline is not None:
        item["deadline"] = deadline
    if project_id is not None:
        item["project_id"] = project_id
    return item


def plan(*tasks, goal: str = "test goal", project: str = PROJECT, deadline=None):
    data = {"goal": goal, "project_id": project, "tasks": list(tasks)}
    if deadline is not None:
        data["deadline"] = deadline
    return data


class World:
    def __init__(self, tmp_path: Path, **kwargs) -> None:
        self.tmp_path = tmp_path
        self.clock = Clock()
        self.db_path = str(tmp_path / "dispatch.db")
        self.service_kwargs = dict(kwargs)
        self.svc = self.new_service()
        self.adapters: dict[str, object] = {}

    def new_service(self, **kwargs) -> AgentDispatchService:
        merged = {**self.service_kwargs, **kwargs}
        return AgentDispatchService(self.db_path, clock=self.clock, **merged)

    def restart(self, **kwargs) -> AgentDispatchService:
        svc = self.new_service(**kwargs)
        for executor_id, adapter in self.adapters.items():
            svc.register_adapter(executor_id, adapter)
        self.svc = svc
        return svc

    def add_executor(
        self,
        executor_id: str,
        *,
        behaviours=None,
        adapter=None,
        adapter_kind="synthetic",
        register_adapter=True,
        svc: AgentDispatchService | None = None,
        subject: str = SUBJECT,
        caps=("code",),
        tools=("pytest",),
        projects=(PROJECT,),
        remaining=100.0,
        reserve=10.0,
        reset_at=None,
        pool=None,
        online="online",
        heartbeat_at=None,
        max_conc=1,
    ):
        svc = svc or self.svc
        if adapter is None:
            adapter = SyntheticAdapter(
                executor_id,
                profile={"platform": "synthetic", "model": f"model-{executor_id}",
                         "capabilities": list(caps), "tools": list(tools)},
                behaviours=list(behaviours) if behaviours is not None else [ok_behaviour()],
            )
        self.adapters[executor_id] = adapter
        if register_adapter:
            svc.register_adapter(executor_id, adapter)
        spec = {
            "executor_id": executor_id,
            "platform": "synthetic",
            "model": f"model-{executor_id}",
            "capabilities": list(caps),
            "tools": list(tools),
            "authorized_projects": list(projects),
            "max_concurrency": max_conc,
            "online_state": online,
            "remaining_percent": remaining,
            "reserve_percent": reserve,
            "reset_at": reset_at,
            "source": "synthetic",
            "adapter_kind": adapter_kind,
        }
        if pool is not None:
            spec["quota_pool_id"] = pool
        if heartbeat_at is not None:
            spec["heartbeat_at"] = heartbeat_at
        svc.register_executor(subject, spec)
        return adapter

    def submit(self, tasks, *, key="plan-key-1", svc=None, subject=SUBJECT, project=PROJECT, **kwargs):
        svc = svc or self.svc
        return svc.submit_plan(subject, plan(*tasks, project=project, **kwargs), idempotency_key=key)


def by_key(tasks, key, n=0):
    return [t for t in tasks if t["local_key"] == key][n]


def task_by_key(svc: AgentDispatchService, key: str, *, subject=SUBJECT, n=0):
    return by_key(svc.list_tasks(subject), key, n)


def attempts(svc: AgentDispatchService, task_id: str, *, subject=SUBJECT):
    return svc.get_task(subject, task_id).get("attempts", [])


def drain(world: World, *, svc=None, rounds: int = 4, limit: int = 4, step: float = 1.0,
          subject=SUBJECT, worker="worker-a"):
    """Dispatch and poll until nothing changes (bounded)."""
    svc = svc or world.svc
    history = []
    for _ in range(rounds):
        world.clock.advance(step)
        dispatched = svc.dispatch_once(subject, worker_id=worker, limit=limit)
        world.clock.advance(step)
        polled = svc.poll_once(subject, worker_id=worker)
        history.append((dispatched, polled))
        if not any(o.get("dispatched") for o in dispatched["outcomes"]) and polled["polled"] == 0:
            break
    return history


def rejection(selection, executor_id):
    for item in selection["rejected"]:
        if item["executor_id"] == executor_id:
            return item
    return None
