"""Plan validation, DAG checks and a synthetic planner stub.

A plan contains one goal and a set of structured subtasks. Dependency and
parent links must be acyclic; cross-project task references and unauthorized
executor references are rejected before anything is persisted.
"""
from __future__ import annotations

import itertools
from typing import Any

from .errors import AuthorizationError, ValidationError
from .models import (
    CAPABILITY_RE,
    canonical_json,
    digest_value,
    parse_time,
    require_id,
    require_int,
    require_number,
    require_string_list,
    require_text,
)

PLAN_SCHEMA = "agent_dispatch.plan.v1"
PLAN_FIELDS = {"schema_version", "goal", "project_id", "deadline", "tasks"}
TASK_FIELDS = {
    "key", "title", "description", "parent", "depends_on", "priority", "deadline",
    "required_capabilities", "required_tools", "deliverables", "acceptance_rules",
    "allowed_executors", "timeout_seconds", "project_id",
}
AUTO_RULES = (
    "summary_present",
    "tests_passed",
    "commit_sha_present",
    "pr_url_present",
    "files_present",
    "failure_reason_absent",
)
ALL_RULES = AUTO_RULES + ("manual_review",)
DEFAULT_TIMEOUT_SECONDS = 300.0
MAX_TIMEOUT_SECONDS = 86400.0


def _check_unknown(obj: dict[str, Any], allowed: set[str], context: str) -> None:
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise ValidationError(f"{context}: unknown field(s): {', '.join(unknown)}")


def _check_capability(item: str, field: str) -> None:
    if not CAPABILITY_RE.fullmatch(item):
        raise ValidationError(f"{field} must match [a-z][a-z0-9_]{{0,39}}")


def _normalize_task(
    raw: Any, index: int, plan_project: str, now: float, *, check_deadlines: bool = True
) -> dict[str, Any]:
    context = f"tasks[{index}]"
    if not isinstance(raw, dict):
        raise ValidationError(f"{context} must be an object")
    _check_unknown(raw, TASK_FIELDS, context)
    for required in ("key", "title", "description"):
        if required not in raw:
            raise ValidationError(f"{context}: missing field '{required}'")
    key = require_id(raw["key"], f"{context}.key")
    title = require_text(raw["title"], f"{context}.title", max_len=300)
    description = require_text(raw["description"], f"{context}.description")
    task_project = raw.get("project_id")
    if task_project is not None:
        if not isinstance(task_project, str) or not task_project:
            raise ValidationError(f"{context}.project_id must be a string")
        if task_project != plan_project:
            raise AuthorizationError(
                f"{context}: cross-project reference is not allowed ({task_project!r} != {plan_project!r})"
            )
    parent = raw.get("parent")
    if parent is not None:
        parent = require_id(parent, f"{context}.parent")
    depends_on = require_string_list(raw.get("depends_on", []), f"{context}.depends_on")
    for dep in depends_on:
        require_id(dep, f"{context}.depends_on")
    priority = require_int(raw.get("priority", 50), f"{context}.priority", minimum=0, maximum=100)
    deadline = parse_time(raw.get("deadline"), f"{context}.deadline")
    if check_deadlines and deadline is not None and deadline <= now:
        raise ValidationError(f"{context}.deadline must be in the future")
    capabilities = require_string_list(
        raw.get("required_capabilities", []), f"{context}.required_capabilities",
        item_check=_check_capability,
    )
    tools = require_string_list(
        raw.get("required_tools", []), f"{context}.required_tools", item_check=_check_capability
    )
    deliverables = require_string_list(raw.get("deliverables", []), f"{context}.deliverables")
    acceptance_rules = require_string_list(raw.get("acceptance_rules", []), f"{context}.acceptance_rules")
    for rule in acceptance_rules:
        if rule not in ALL_RULES:
            raise ValidationError(f"{context}.acceptance_rules: unsupported rule '{rule}'")
    allowed_executors = require_string_list(raw.get("allowed_executors", []), f"{context}.allowed_executors")
    for executor_id in allowed_executors:
        require_id(executor_id, f"{context}.allowed_executors")
    timeout_seconds = require_number(
        raw.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS), f"{context}.timeout_seconds",
        minimum=0.001, maximum=MAX_TIMEOUT_SECONDS,
    )
    return {
        "key": key,
        "title": title,
        "description": description,
        "parent": parent,
        "depends_on": depends_on,
        "priority": priority,
        "deadline": deadline,
        "required_capabilities": capabilities,
        "required_tools": tools,
        "deliverables": deliverables,
        "acceptance_rules": acceptance_rules,
        "allowed_executors": allowed_executors,
        "timeout_seconds": timeout_seconds,
    }


def _check_cycles(tasks: dict[str, dict[str, Any]]) -> None:
    # Dependency cycles (Kahn's algorithm).
    indegree = {key: 0 for key in tasks}
    children: dict[str, list[str]] = {key: [] for key in tasks}
    for key, task in tasks.items():
        for dep in task["depends_on"]:
            if dep == key:
                raise ValidationError(f"tasks[{key}]: task cannot depend on itself")
            if dep not in tasks:
                raise ValidationError(f"tasks[{key}]: depends_on references unknown task '{dep}'")
            children[dep].append(key)
            indegree[key] += 1
    ready = sorted(key for key, value in indegree.items() if value == 0)
    visited = 0
    while ready:
        key = ready.pop(0)
        visited += 1
        for child in children[key]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
                ready.sort()
    if visited != len(tasks):
        raise ValidationError("tasks: dependency graph contains a cycle")

    # Parent cycles.
    for key in tasks:
        seen: set[str] = set()
        current: str | None = key
        while current is not None:
            if current in seen:
                raise ValidationError(f"tasks[{key}]: parent chain contains a cycle")
            seen.add(current)
            parent = tasks[current]["parent"]
            if parent is not None and parent not in tasks:
                raise ValidationError(f"tasks[{current}]: parent references unknown task '{parent}'")
            current = parent


def normalize_plan(
    raw: Any,
    *,
    now: float,
    subject_id: str | None = None,
    known_executors: dict[str, dict[str, Any]] | None = None,
    check_deadlines: bool = True,
    check_authorization: bool = True,
) -> dict[str, Any]:
    """Validate and normalise a plan. ``known_executors`` maps id -> registry row.

    Unknown executor ids are allowed at plan time (selection reports them as
    ``executor_unknown``); a known executor from another subject or without
    authorization for this project is rejected as an unauthorized reference.
    """
    if not isinstance(raw, dict):
        raise ValidationError("plan must be an object")
    _check_unknown(raw, PLAN_FIELDS, "plan")
    schema = raw.get("schema_version", PLAN_SCHEMA)
    if schema != PLAN_SCHEMA:
        raise ValidationError(f"plan.schema_version must be '{PLAN_SCHEMA}'")
    goal = require_text(raw.get("goal"), "plan.goal", max_len=1000)
    project_id = require_id(raw.get("project_id"), "plan.project_id")
    deadline = parse_time(raw.get("deadline"), "plan.deadline")
    if check_deadlines and deadline is not None and deadline <= now:
        raise ValidationError("plan.deadline must be in the future")
    raw_tasks = raw.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise ValidationError("plan.tasks must be a non-empty list")
    if len(raw_tasks) > 100:
        raise ValidationError("plan.tasks has too many tasks (max 100)")
    tasks: dict[str, dict[str, Any]] = {}
    for index, raw_task in enumerate(raw_tasks):
        task = _normalize_task(raw_task, index, project_id, now, check_deadlines=check_deadlines)
        if task["key"] in tasks:
            raise ValidationError(f"plan.tasks: duplicate task key '{task['key']}'")
        tasks[task["key"]] = task
    _check_cycles(tasks)
    # Resolve parent/deadline inheritance only as validation: children may not
    # outlive the plan deadline.
    for key, task in tasks.items():
        if deadline is not None and task["deadline"] is not None and task["deadline"] > deadline:
            raise ValidationError(f"tasks[{key}].deadline is later than plan.deadline")
        if deadline is not None and task["deadline"] is None:
            task["deadline"] = deadline
        if not check_authorization:
            continue
        for executor_id in task["allowed_executors"]:
            info = (known_executors or {}).get(executor_id)
            if info is not None:
                if subject_id is not None and info["subject_id"] != subject_id:
                    raise AuthorizationError(
                        f"tasks[{key}].allowed_executors: executor '{executor_id}' belongs to another subject"
                    )
                if project_id not in info["authorized_projects"]:
                    raise AuthorizationError(
                        f"tasks[{key}].allowed_executors: executor '{executor_id}' is not authorized for project '{project_id}'"
                    )
    return {
        "schema_version": PLAN_SCHEMA,
        "goal": goal,
        "project_id": project_id,
        "deadline": deadline,
        "tasks": [tasks[key] for key in tasks],  # insertion-ordered, stable
    }


def plan_digest(normalized: dict[str, Any]) -> str:
    return digest_value(normalized)


class SyntheticPlanner:
    """Deterministic planner stand-in for the Demiurge plan-port demo.

    It does not call a model and only produces synthetic task descriptions.
    The trusted host supplies ``subject_id`` and ``project_id``; the planner
    never selects a subject from untrusted input.
    """

    def __init__(self, submitter: Any) -> None:
        self._submitter = submitter

    def build_plan(
        self,
        goal: str,
        project_id: str,
        *,
        deadline: float | None = None,
        executor_ids: list[str] | None = None,
        manual_review: bool = True,
    ) -> dict[str, Any]:
        goal = require_text(goal, "goal", max_len=1000)
        project_id = require_id(project_id, "project_id")
        shared_rules = ["summary_present", "tests_passed"]
        if manual_review:
            shared_rules.append("manual_review")
        allowed = list(executor_ids or [])
        tasks = [
            {
                "key": "part-a",
                "title": "Synthetic part A",
                "description": f"Complete part A of goal: {goal}",
                "deliverables": ["part-a-report"],
                "acceptance_rules": shared_rules,
                "allowed_executors": allowed,
            },
            {
                "key": "part-b",
                "title": "Synthetic part B",
                "description": f"Complete part B of goal: {goal}",
                "deliverables": ["part-b-report"],
                "acceptance_rules": shared_rules,
                "allowed_executors": allowed,
            },
            {
                "key": "merge",
                "title": "Merge synthetic parts",
                "description": f"Merge the delivered parts for goal: {goal}",
                "depends_on": ["part-a", "part-b"],
                "deliverables": ["merged-summary"],
                "acceptance_rules": ["summary_present", "files_present"] + (["manual_review"] if manual_review else []),
                "allowed_executors": allowed,
            },
        ]
        plan: dict[str, Any] = {"goal": goal, "project_id": project_id, "tasks": tasks}
        if deadline is not None:
            plan["deadline"] = deadline
        return plan

    def submit_goal(
        self,
        subject_id: str,
        goal: str,
        project_id: str,
        *,
        idempotency_key: str,
        deadline: float | None = None,
        executor_ids: list[str] | None = None,
        manual_review: bool = True,
    ) -> dict[str, Any]:
        plan = self.build_plan(
            goal, project_id, deadline=deadline, executor_ids=executor_ids, manual_review=manual_review
        )
        return self._submitter.submit_plan(
            subject_id, plan, idempotency_key=idempotency_key, source="demiurge"
        )


def iter_pairs(items: list[str]):
    """Small helper used in tests for readability."""
    return itertools.combinations(items, 2)


def canonical_plan(plan: dict[str, Any]) -> str:
    return canonical_json(plan)
