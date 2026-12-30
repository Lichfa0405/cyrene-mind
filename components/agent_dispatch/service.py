"""Core service for unified Agent dispatch and result recovery.

The service is host-independent: all subjects, projects, reviewers and
planner inputs are passed by a trusted host. It uses one SQLite database and
plain executor adapters. See README.md for the Matrix query contract and the
state machines.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from typing import Any

from . import registry
from .errors import (
    AdapterError,
    AuthorizationError,
    BackpressureError,
    ConflictError,
    NotFoundError,
    ResultRejected,
    TaskStateError,
    ValidationError,
)
from .models import (
    COMMIT_RE,
    MAX_LIST,
    PR_URL_RE,
    digest_value,
    format_time,
    now_ts,
    parse_time,
    require_id,
    require_int,
    require_number,
    require_string_list,
    require_text,
)
from .planner import AUTO_RULES, normalize_plan, plan_digest
from .store import (
    ACTIVE_ATTEMPT_STATUSES,
    TERMINAL_ATTEMPT_STATUSES,
    TERMINAL_TASK_STATUSES,
    connect,
    initialize,
)

CONTRACT_VERSION = "agent_dispatch.matrix.v1"
REPORT_FIELDS = (
    "status", "summary", "commit_sha", "pr_url", "files", "tests",
    "failure_reason", "artifacts", "duration_ms",
)
RESULT_WRAPPER_FIELDS = {
    "attempt_id", "attempt_no", "executor_id", "job_id", "task_id", "project_id",
    "requirement_version", "idempotency_key", "payload_digest", "result_id", "reviewer",
}


def _loads(raw: str | None, default: Any = None) -> Any:
    if raw is None:
        return default
    return json.loads(raw)


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _task_effective_rules(rules: list[str]) -> list[str]:
    return [rule for rule in rules if rule in AUTO_RULES]


def _has_manual_review(rules: list[str]) -> bool:
    return "manual_review" in rules


class AgentDispatchService:
    def __init__(
        self,
        db_path: str,
        *,
        clock: Callable[[], float] = now_ts,
        stale_after: float = 120.0,
        queue_limit: int = 64,
        max_attempts: int = 3,
        reserve_percent: float = 10.0,
        pool_slot_percent: float = 1.0,
        lease_seconds: float = 30.0,
        poll_interval_seconds: float = 0.05,
        aging_seconds: float = 60.0,
        max_steps_per_poll: int = 200,
    ) -> None:
        self.db_path = db_path
        self.clock = clock
        self.stale_after = float(stale_after)
        self.queue_limit = int(queue_limit)
        self.max_attempts = int(max_attempts)
        if not 1 <= self.max_attempts <= 3:
            raise ValueError("max_attempts must be between 1 and 3")
        self.reserve_percent = float(reserve_percent)
        self.pool_slot_percent = float(pool_slot_percent)
        self.lease_seconds = float(lease_seconds)
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.aging_seconds = float(aging_seconds)
        self.max_steps_per_poll = int(max_steps_per_poll)
        self._adapters: dict[str, Any] = {}
        self._lock = threading.RLock()
        self._initialize_store()

    def _initialize_store(self) -> None:
        initialize(self.db_path)

    def _begin_change(self, db: sqlite3.Connection) -> None:
        """Operator commands can recheck scope after the write lock is acquired."""
        db.execute("BEGIN IMMEDIATE")

    def _commit_change(self, db: sqlite3.Connection) -> None:
        db.commit()

    # ------------------------------------------------------------------ setup
    def now(self) -> float:
        return float(self.clock())

    def _connect(self) -> sqlite3.Connection:
        return connect(self.db_path)

    def register_adapter(self, executor_id: str, adapter: Any) -> None:
        require_id(executor_id, "executor_id")
        for method in ("capabilities", "health", "submit", "status", "cancel", "result"):
            if not callable(getattr(adapter, method, None)):
                raise ValidationError(f"adapter is missing method '{method}'")
        self._adapters[executor_id] = adapter

    def adapter_stats(self) -> dict[str, Any]:
        result = {}
        for executor_id, adapter in sorted(self._adapters.items()):
            if hasattr(adapter, "stats"):
                result[executor_id] = adapter.stats()
        return result

    def _audit(
        self, db: sqlite3.Connection, now: float, *, subject_id: str, actor: str, event: str,
        project_id: str | None = None, task_id: str | None = None, attempt_id: str | None = None,
        detail: Any = None,
    ) -> None:
        db.execute(
            """INSERT INTO audit_events(at, subject_id, project_id, task_id, attempt_id, actor, event, detail)
               VALUES(?,?,?,?,?,?,?,?)""",
            (now, subject_id, project_id, task_id, attempt_id, actor, event, _dumps(detail or {})),
        )

    def register_executor(self, subject_id: str, spec: dict[str, Any], *, actor: str = "host") -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        if isinstance(spec, dict) and "adapter_kind" not in spec:
            executor_id = spec.get("executor_id")
            adapter = self._adapters.get(executor_id) if isinstance(executor_id, str) else None
            if adapter is not None:
                spec = {**spec, "adapter_kind": getattr(adapter, "adapter_kind", "custom")}
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                result = registry.register_executor(db, subject_id, spec, now)
                self._audit(db, now, subject_id=subject_id, actor=actor, event="executor_registered",
                            detail={"executor_id": result["executor_id"], "source": result["source"]})
                db.commit()
            except Exception:
                db.rollback()
                raise
            return result

    def register_quota_pool(self, subject_id: str, spec: dict[str, Any], *, actor: str = "host") -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        if isinstance(spec, dict) and "slot_percent" not in spec:
            spec = {**spec, "slot_percent": self.pool_slot_percent}
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                result = registry.register_quota_pool(db, subject_id, spec, now)
                self._audit(db, now, subject_id=subject_id, actor=actor, event="quota_pool_registered",
                            detail={"pool_id": result["pool_id"]})
                db.commit()
            except Exception:
                db.rollback()
                raise
            return result

    def report_quota(
        self, subject_id: str, *, executor_id: str | None = None, pool_id: str | None = None,
        remaining_percent: Any, reset_at: Any = None, reserve_percent: Any = None,
        slot_percent: Any = None, source: str = "manual", actor: str = "host",
    ) -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                result = registry.report_quota(
                    db, subject_id, executor_id=executor_id, pool_id=pool_id,
                    remaining_percent=remaining_percent, reset_at=reset_at,
                    reserve_percent=reserve_percent, slot_percent=slot_percent,
                    source=source, now=now,
                )
                self._audit(db, now, subject_id=subject_id, actor=actor, event="quota_reported",
                            detail={"executor_id": executor_id, "pool_id": pool_id,
                                    "remaining_percent": remaining_percent, "source": source})
                db.commit()
            except Exception:
                db.rollback()
                raise
            return result

    def set_executor_online(
        self, subject_id: str, executor_id: str, online_state: str,
        *, heartbeat_at: Any = None, actor: str = "host",
    ) -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        heartbeat = parse_time(heartbeat_at, "heartbeat_at")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                result = registry.set_online(db, subject_id, executor_id, online_state, heartbeat, now)
                self._audit(db, now, subject_id=subject_id, actor=actor, event="executor_online",
                            detail=result)
                db.commit()
            except Exception:
                db.rollback()
                raise
            return result

    # -------------------------------------------------------------- plan APIs
    def submit_plan(
        self, subject_id: str, plan: dict[str, Any], *, idempotency_key: str | None = None,
        source: str = "user", actor: str = "host",
    ) -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        if source not in ("user", "demiurge"):
            raise ValidationError("source must be 'user' or 'demiurge'")
        if idempotency_key is None:
            idempotency_key = "plan-" + digest_value(plan)[:32]
        idempotency_key = require_id(idempotency_key, "idempotency_key")
        with self._connect() as db:
            now = self.now()
            self._begin_change(db)
            try:
                existing = db.execute(
                    "SELECT * FROM plans WHERE subject_id=? AND idempotency_key=?",
                    (subject_id, idempotency_key),
                ).fetchone()
                if existing is not None:
                    # Replay compares the structural normal form so an old plan can
                    # still be replayed after its deadlines passed or executors changed.
                    try:
                        replayed_plan = normalize_plan(
                            plan, now=now, subject_id=subject_id,
                            known_executors=self._known_executors(db),
                            check_deadlines=False, check_authorization=False,
                        )
                    except (ValidationError, AuthorizationError) as exc:
                        raise ConflictError(
                            f"idempotency_key is already bound to another plan ({exc})"
                        ) from exc
                    if plan_digest(replayed_plan) != existing["payload_digest"]:
                        raise ConflictError("idempotency_key is already bound to another plan")
                    db.rollback()
                    return self._plan_receipt(db, existing, replayed=True)
                known = self._known_executors(db)
                normalized = normalize_plan(plan, now=now, subject_id=subject_id, known_executors=known)
                digest = plan_digest(normalized)
                queued = db.execute(
                    """SELECT count(*) FROM tasks WHERE subject_id=? AND status IN
                       ('queued','blocked','rework','paused')""",
                    (subject_id,),
                ).fetchone()[0]
                if queued + len(normalized["tasks"]) > self.queue_limit:
                    raise BackpressureError(
                        f"queue limit reached ({queued + len(normalized['tasks'])} > {self.queue_limit})"
                    )
                plan_id = uuid.uuid4().hex
                db.execute(
                    """INSERT INTO plans(plan_id, subject_id, project_id, goal, source, idempotency_key,
                           payload_digest, created_at) VALUES(?,?,?,?,?,?,?,?)""",
                    (plan_id, subject_id, normalized["project_id"], normalized["goal"], source,
                     idempotency_key, digest, now),
                )
                key_to_id: dict[str, str] = {}
                for item in normalized["tasks"]:
                    key_to_id[item["key"]] = uuid.uuid4().hex
                for item in normalized["tasks"]:
                    task_id = key_to_id[item["key"]]
                    parent_id = key_to_id[item["parent"]] if item["parent"] else None
                    status = "blocked" if item["depends_on"] else "queued"
                    db.execute(
                        """INSERT INTO tasks(task_id, plan_id, subject_id, project_id, local_key,
                               parent_task_id, title, description, deliverables, acceptance_rules,
                               additional_requirements, required_capabilities, required_tools,
                               allowed_executors, priority, deadline, timeout_seconds, pinned_executor_id,
                               requirement_version, revision, status, block_reason, cancel_requested,
                               attempts_count, ready_since, created_at, updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            task_id, plan_id, subject_id, normalized["project_id"], item["key"],
                            parent_id, item["title"], item["description"], _dumps(item["deliverables"]),
                            _dumps(item["acceptance_rules"]), "[]", _dumps(item["required_capabilities"]),
                            _dumps(item["required_tools"]), _dumps(item["allowed_executors"]),
                            item["priority"], item["deadline"], item["timeout_seconds"], None,
                            1, 1, status, None, 0, 0, now if status == "queued" else None, now, now,
                        ),
                    )
                    for dep_key in item["depends_on"]:
                        db.execute(
                            "INSERT INTO task_dependencies(task_id, depends_on_task_id) VALUES(?,?)",
                            (task_id, key_to_id[dep_key]),
                        )
                self._audit(db, now, subject_id=subject_id, actor=actor, event="plan_submitted",
                            project_id=normalized["project_id"],
                            detail={"plan_id": plan_id, "source": source, "tasks": len(normalized["tasks"])})
                self._commit_change(db)
            except Exception:
                db.rollback()
                raise
            row = db.execute("SELECT * FROM plans WHERE plan_id=?", (plan_id,)).fetchone()
            return self._plan_receipt(db, row, replayed=False)

    def _known_executors(self, db: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        rows = db.execute("SELECT * FROM executors").fetchall()
        return {
            row["executor_id"]: {
                "subject_id": row["subject_id"],
                "authorized_projects": _loads(row["authorized_projects"]),
            }
            for row in rows
        }

    def _plan_receipt(self, db: sqlite3.Connection, plan_row: Any, *, replayed: bool) -> dict[str, Any]:
        tasks = db.execute(
            "SELECT * FROM tasks WHERE plan_id=? ORDER BY created_at, rowid", (plan_row["plan_id"],)
        ).fetchall()
        return {
            "contract_version": CONTRACT_VERSION,
            "plan_id": plan_row["plan_id"],
            "project_id": plan_row["project_id"],
            "goal": plan_row["goal"],
            "source": plan_row["source"],
            "idempotency_key": plan_row["idempotency_key"],
            "payload_digest": plan_row["payload_digest"],
            "replayed": replayed,
            "created_at": format_time(plan_row["created_at"]),
            "tasks": [self._task_public(db, row) for row in tasks],
        }

    # -------------------------------------------------------------- selectors
    def _task_public(self, db: sqlite3.Connection, row: Any) -> dict[str, Any]:
        deps = [
            r[0] for r in db.execute(
                """SELECT t.task_id FROM task_dependencies d JOIN tasks t ON t.task_id=d.depends_on_task_id
                   WHERE d.task_id=? ORDER BY t.created_at, t.rowid""", (row["task_id"],)
            )
        ]
        attempt = db.execute(
            "SELECT * FROM attempts WHERE task_id=? ORDER BY attempt_no DESC LIMIT 1", (row["task_id"],)
        ).fetchone()
        return {
            "task_id": row["task_id"],
            "plan_id": row["plan_id"],
            "project_id": row["project_id"],
            "local_key": row["local_key"],
            "parent_task_id": row["parent_task_id"],
            "title": row["title"],
            "description": row["description"],
            "deliverables": _loads(row["deliverables"], []),
            "acceptance_rules": _loads(row["acceptance_rules"], []),
            "additional_requirements": _loads(row["additional_requirements"], []),
            "required_capabilities": _loads(row["required_capabilities"], []),
            "required_tools": _loads(row["required_tools"], []),
            "allowed_executors": _loads(row["allowed_executors"], []),
            "priority": row["priority"],
            "deadline": format_time(row["deadline"]),
            "timeout_seconds": row["timeout_seconds"],
            "pinned_executor_id": row["pinned_executor_id"],
            "requirement_version": row["requirement_version"],
            "revision": row["revision"],
            "status": row["status"],
            "block_reason": row["block_reason"],
            "cancel_requested": bool(row["cancel_requested"]),
            "attempts_count": row["attempts_count"],
            "depends_on": deps,
            "created_at": format_time(row["created_at"]),
            "updated_at": format_time(row["updated_at"]),
            "completed_at": format_time(row["completed_at"]),
            "current_attempt": self._attempt_public(attempt) if attempt else None,
        }

    def _attempt_public(self, row: Any) -> dict[str, Any]:
        return {
            "attempt_id": row["attempt_id"],
            "task_id": row["task_id"],
            "attempt_no": row["attempt_no"],
            "executor_id": row["executor_id"],
            "job_id": row["job_id"],
            "idempotency_key": row["idempotency_key"],
            "payload_digest": row["payload_digest"],
            "requirement_version": row["requirement_version"],
            "status": row["status"],
            "may_dispatch": bool(row["may_dispatch"]),
            "cancel_requested": bool(row["cancel_requested"]),
            "lease_until": format_time(row["lease_until"]),
            "poll_interval_seconds": row["poll_interval_seconds"],
            "poll_count": row["poll_count"],
            "execution_ms": row["execution_ms"],
            "reason": row["reason"],
            "result_digest": row["result_digest"],
            "result": _loads(row["result_json"], None),
            "submitted_at": format_time(row["submitted_at"]),
            "finished_at": format_time(row["finished_at"]),
            "created_at": format_time(row["created_at"]),
            "updated_at": format_time(row["updated_at"]),
        }

    def _get_task(self, db: sqlite3.Connection, subject_id: str, task_id: str) -> Any:
        require_id(task_id, "task_id")
        row = db.execute(
            "SELECT * FROM tasks WHERE subject_id=? AND task_id=?", (subject_id, task_id)
        ).fetchone()
        if row is None:
            raise NotFoundError("task not found")
        return row

    def _get_attempt(self, db: sqlite3.Connection, subject_id: str, attempt_id: str) -> Any:
        row = db.execute(
            """SELECT a.*, t.status AS task_status, t.title AS task_title, t.description AS task_description
             FROM attempts a JOIN tasks t ON t.task_id=a.task_id
             WHERE a.subject_id=? AND a.attempt_id=?""", (subject_id, attempt_id)
        ).fetchone()
        if row is None:
            raise NotFoundError("attempt not found")
        return row

    def get_task(self, subject_id: str, task_id: str) -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                self._refresh_tasks(db, subject_id, now)
                db.commit()
            except Exception:
                db.rollback()
                raise
            row = self._get_task(db, subject_id, task_id)
            result = self._task_public(db, row)
            result["attempts"] = [
                self._attempt_public(a)
                for a in db.execute(
                    "SELECT * FROM attempts WHERE task_id=? ORDER BY attempt_no", (task_id,)
                )
            ]
            result["events"] = self._task_events(db, subject_id, task_id)
            return result

    def get_plan(self, subject_id: str, plan_id: str) -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        require_id(plan_id, "plan_id")
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM plans WHERE subject_id=? AND plan_id=?", (subject_id, plan_id)
            ).fetchone()
            if row is None:
                raise NotFoundError("plan not found")
            return self._plan_receipt(db, row, replayed=False)

    def list_tasks(self, subject_id: str, *, project_id: str | None = None) -> list[dict[str, Any]]:
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                self._refresh_tasks(db, subject_id, now)
                db.commit()
            except Exception:
                db.rollback()
                raise
            if project_id is not None:
                rows = db.execute(
                    "SELECT * FROM tasks WHERE subject_id=? AND project_id=? ORDER BY created_at, rowid",
                    (subject_id, project_id),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM tasks WHERE subject_id=? ORDER BY created_at, rowid", (subject_id,)
                ).fetchall()
            return [self._task_public(db, row) for row in rows]

    def list_audit(self, subject_id: str, *, task_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        subject_id = require_id(subject_id, "subject_id")
        limit = require_int(limit, "limit", minimum=1, maximum=1000)
        with self._connect() as db:
            if task_id is not None:
                rows = db.execute(
                    "SELECT * FROM audit_events WHERE subject_id=? AND task_id=? ORDER BY seq DESC LIMIT ?",
                    (subject_id, task_id, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM audit_events WHERE subject_id=? ORDER BY seq DESC LIMIT ?",
                    (subject_id, limit),
                ).fetchall()
        result = []
        for row in reversed(rows):
            result.append({
                "seq": row["seq"], "at": format_time(row["at"]), "subject_id": row["subject_id"],
                "project_id": row["project_id"], "task_id": row["task_id"],
                "attempt_id": row["attempt_id"], "actor": row["actor"], "event": row["event"],
                "detail": _loads(row["detail"], {}),
            })
        return result

    def _task_events(self, db: sqlite3.Connection, subject_id: str, task_id: str) -> list[dict[str, Any]]:
        rows = db.execute(
            "SELECT * FROM audit_events WHERE subject_id=? AND task_id=? ORDER BY seq", (subject_id, task_id)
        ).fetchall()
        return [
            {"seq": row["seq"], "at": format_time(row["at"]), "actor": row["actor"],
             "event": row["event"], "attempt_id": row["attempt_id"], "detail": _loads(row["detail"], {})}
            for row in rows
        ]

    # --------------------------------------------------------- state refresh
    def _refresh_tasks(self, db: sqlite3.Connection, subject_id: str, now: float) -> None:
        for _ in range(8):
            changed = False
            rows = db.execute(
                """SELECT * FROM tasks WHERE subject_id=? AND status IN
                   ('blocked','queued','rework','paused','awaiting_acceptance')""",
                (subject_id,),
            ).fetchall()
            for row in rows:
                task_id = row["task_id"]
                if row["status"] == "blocked":
                    deps = db.execute(
                        """SELECT t.task_id, t.status FROM task_dependencies d
                           JOIN tasks t ON t.task_id=d.depends_on_task_id WHERE d.task_id=?""",
                        (task_id,),
                    ).fetchall()
                    if all(dep["status"] == "completed" for dep in deps):
                        db.execute(
                            """UPDATE tasks SET status='queued', block_reason=NULL, ready_since=?,
                                   revision=revision+1, updated_at=? WHERE task_id=?""",
                            (now, now, task_id),
                        )
                        self._audit(db, now, subject_id=subject_id, project_id=row["project_id"],
                                    task_id=task_id, actor="scheduler", event="task_ready")
                        changed = True
                        continue
                    if any(dep["status"] in ("failed", "cancelled") for dep in deps):
                        db.execute(
                            """UPDATE tasks SET status='needs_user', block_reason='dependency_failed',
                                   revision=revision+1, updated_at=? WHERE task_id=?""",
                            (now, task_id),
                        )
                        self._audit(db, now, subject_id=subject_id, project_id=row["project_id"],
                                    task_id=task_id, actor="scheduler", event="dependency_failed")
                        changed = True
                        continue
                if row["status"] in ("blocked", "queued", "rework"):
                    deadline = row["deadline"]
                    if deadline is not None and deadline <= now:
                        db.execute(
                            """UPDATE tasks SET status='failed', block_reason='deadline_exceeded',
                                   revision=revision+1, updated_at=?, completed_at=? WHERE task_id=?""",
                            (now, now, task_id),
                        )
                        self._audit(db, now, subject_id=subject_id, project_id=row["project_id"],
                                    task_id=task_id, actor="scheduler", event="task_deadline_exceeded")
                        changed = True
            if not changed:
                break

    # ------------------------------------------------------------- task ops
    def _descendants(self, db: sqlite3.Connection, task_id: str) -> list[str]:
        rows = db.execute(
            """WITH RECURSIVE d(id) AS (
                   SELECT task_id FROM tasks WHERE parent_task_id=?
                   UNION ALL
                   SELECT t.task_id FROM tasks t JOIN d ON t.parent_task_id=d.id
               ) SELECT id FROM d""",
            (task_id,),
        ).fetchall()
        return [row["id"] for row in rows]

    def pause_task(self, subject_id: str, task_id: str, *, actor: str = "user") -> dict[str, Any]:
        """Pause undispatched tasks in this subtree. Running attempts settle normally."""
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            now = self.now()
            self._begin_change(db)
            try:
                row = self._get_task(db, subject_id, task_id)
                if row["status"] in TERMINAL_TASK_STATUSES:
                    raise TaskStateError("cannot pause a terminal task")
                ids = [task_id] + self._descendants(db, task_id)
                paused: list[str] = []
                for item in ids:
                    t = self._get_task(db, subject_id, item)
                    if t["status"] in ("queued", "blocked", "rework", "needs_user"):
                        db.execute(
                            """UPDATE tasks SET status='paused', revision=revision+1, updated_at=?
                               WHERE task_id=?""", (now, item),
                        )
                        paused.append(item)
                self._audit(db, now, subject_id=subject_id, project_id=row["project_id"], task_id=task_id,
                            actor=actor, event="task_paused", detail={"paused": paused})
                self._commit_change(db)
            except Exception:
                db.rollback()
                raise
            return self._task_public(db, self._get_task(db, subject_id, task_id))

    def resume_task(self, subject_id: str, task_id: str, *, actor: str = "user") -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            now = self.now()
            self._begin_change(db)
            try:
                row = self._get_task(db, subject_id, task_id)
                ids = [task_id] + self._descendants(db, task_id)
                resumed: list[str] = []
                for item in ids:
                    t = self._get_task(db, subject_id, item)
                    if t["status"] != "paused":
                        continue
                    deps = db.execute(
                        """SELECT t.status FROM task_dependencies d JOIN tasks t ON t.task_id=d.depends_on_task_id
                           WHERE d.task_id=?""", (item,),
                    ).fetchall()
                    status = "queued" if all(d["status"] == "completed" for d in deps) else "blocked"
                    db.execute(
                        """UPDATE tasks SET status=?, block_reason=NULL, ready_since=?, revision=revision+1,
                               updated_at=? WHERE task_id=?""",
                        (status, now if status == "queued" else None, now, item),
                    )
                    resumed.append(item)
                self._refresh_tasks(db, subject_id, now)
                self._audit(db, now, subject_id=subject_id, project_id=row["project_id"], task_id=task_id,
                            actor=actor, event="task_resumed", detail={"resumed": resumed})
                self._commit_change(db)
            except Exception:
                db.rollback()
                raise
            return self._task_public(db, self._get_task(db, subject_id, task_id))

    def add_requirement(
        self, subject_id: str, task_id: str, requirement: str, *, actor: str = "user"
    ) -> dict[str, Any]:
        """Append a requirement and bump requirement_version for the subtree.

        Undispatched tasks use the new version on their next attempt. A running
        attempt keeps running, but a result bound to the older version is
        rejected as stale and the task returns to the rework queue.
        """
        subject_id = require_id(subject_id, "subject_id")
        requirement = require_text(requirement, "requirement", max_len=2000)
        with self._connect() as db:
            now = self.now()
            self._begin_change(db)
            try:
                row = self._get_task(db, subject_id, task_id)
                if row["status"] in TERMINAL_TASK_STATUSES:
                    raise TaskStateError("cannot change a terminal task")
                ids = [task_id] + self._descendants(db, task_id)
                for item in ids:
                    t = self._get_task(db, subject_id, item)
                    reqs = _loads(t["additional_requirements"], [])
                    if len(reqs) >= MAX_LIST:
                        raise ValidationError("too many additional requirements on a task")
                    reqs.append(requirement)
                    db.execute(
                        """UPDATE tasks SET additional_requirements=?, requirement_version=requirement_version+1,
                               revision=revision+1, updated_at=? WHERE task_id=?""",
                        (_dumps(reqs), now, item),
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=t["project_id"], task_id=item,
                                actor=actor, event="requirement_added",
                                detail={"requirement": requirement,
                                        "requirement_version": t["requirement_version"] + 1})
                self._commit_change(db)
            except Exception:
                db.rollback()
                raise
            return self._task_public(db, self._get_task(db, subject_id, task_id))

    def set_priority(self, subject_id: str, task_id: str, priority: int, *, actor: str = "user") -> dict[str, Any]:
        """Change priority. Only affects undispatched tasks."""
        subject_id = require_id(subject_id, "subject_id")
        priority = require_int(priority, "priority", minimum=0, maximum=100)
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._get_task(db, subject_id, task_id)
                if row["status"] in ("running", "cancelling", "awaiting_acceptance", "awaiting_review"):
                    raise TaskStateError("priority only affects undispatched tasks")
                if row["status"] in TERMINAL_TASK_STATUSES:
                    raise TaskStateError("cannot change a terminal task")
                db.execute(
                    """UPDATE tasks SET priority=?, revision=revision+1, updated_at=? WHERE task_id=?""",
                    (priority, now, task_id),
                )
                self._audit(db, now, subject_id=subject_id, project_id=row["project_id"], task_id=task_id,
                            actor=actor, event="priority_changed",
                            detail={"from": row["priority"], "to": priority})
                db.commit()
            except Exception:
                db.rollback()
                raise
            return self._task_public(db, self._get_task(db, subject_id, task_id))

    def assign_executor(
        self, subject_id: str, task_id: str, executor_id: str | None, *, actor: str = "user"
    ) -> dict[str, Any]:
        """Pin the executor for an undispatched task. Running tasks must be cancelled first."""
        subject_id = require_id(subject_id, "subject_id")
        if executor_id is not None:
            executor_id = require_id(executor_id, "executor_id")
        with self._connect() as db:
            now = self.now()
            self._begin_change(db)
            try:
                row = self._get_task(db, subject_id, task_id)
                if row["status"] in ("running", "cancelling", "awaiting_acceptance", "awaiting_review"):
                    raise TaskStateError("wait for external cancel confirmation before changing executor")
                if row["status"] in TERMINAL_TASK_STATUSES:
                    raise TaskStateError("cannot change a terminal task")
                if executor_id is not None:
                    exec_row = db.execute(
                        "SELECT * FROM executors WHERE subject_id=? AND executor_id=?",
                        (subject_id, executor_id),
                    ).fetchone()
                    if exec_row is not None:
                        if row["project_id"] not in _loads(exec_row["authorized_projects"], []):
                            raise AuthorizationError(
                                f"executor '{executor_id}' is not authorized for project '{row['project_id']}'"
                            )
                db.execute(
                    """UPDATE tasks SET pinned_executor_id=?, revision=revision+1, updated_at=?
                       WHERE task_id=?""", (executor_id, now, task_id),
                )
                self._audit(db, now, subject_id=subject_id, project_id=row["project_id"], task_id=task_id,
                            actor=actor, event="executor_assigned",
                            detail={"from": row["pinned_executor_id"], "to": executor_id})
                self._commit_change(db)
            except Exception:
                db.rollback()
                raise
            return self._task_public(db, self._get_task(db, subject_id, task_id))

    # Attempts that may still own an external job and therefore must be settled by
    # an explicit external confirmation rather than by a state change here.
    CANCEL_TRACKED_ATTEMPT_STATUSES = ACTIVE_ATTEMPT_STATUSES + ("unknown",)

    def cancel_task(self, subject_id: str, task_id: str, *, actor: str = "user") -> dict[str, Any]:
        """Cancel a task. Undispatched tasks stop now; running/unknown ones need confirmation."""
        subject_id = require_id(subject_id, "subject_id")
        cancel_call: dict[str, Any] | None = None
        with self._connect() as db:
            now = self.now()
            self._begin_change(db)
            try:
                row = self._get_task(db, subject_id, task_id)
                if row["status"] in TERMINAL_TASK_STATUSES:
                    db.rollback()
                    return self._task_public(db, self._get_task(db, subject_id, task_id))
                tracked = self.CANCEL_TRACKED_ATTEMPT_STATUSES
                active = db.execute(
                    f"""SELECT * FROM attempts WHERE task_id=? AND status IN ({",".join("?" for _ in tracked)})
                        ORDER BY attempt_no DESC LIMIT 1""",
                    (task_id, *tracked),
                ).fetchone()
                if active is None:
                    self._cancel_subtree(db, subject_id, task_id, now, actor)
                elif active["status"] == "dispatching":
                    db.execute(
                        "UPDATE attempts SET cancel_requested=1, updated_at=? WHERE attempt_id=?",
                        (now, active["attempt_id"]),
                    )
                    db.execute(
                        "UPDATE tasks SET cancel_requested=1, revision=revision+1, updated_at=? WHERE task_id=?",
                        (now, task_id),
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=row["project_id"],
                                task_id=task_id, attempt_id=active["attempt_id"], actor=actor,
                                event="cancel_requested_while_dispatching")
                elif active["status"] in ("running", "awaiting_acceptance", "cancelling", "unknown"):
                    db.execute(
                        "UPDATE attempts SET cancel_requested=1, status='cancelling', updated_at=? WHERE attempt_id=?",
                        (now, active["attempt_id"]),
                    )
                    db.execute(
                        """UPDATE tasks SET cancel_requested=1, status='cancelling', revision=revision+1,
                               updated_at=? WHERE task_id=?""", (now, task_id),
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=row["project_id"],
                                task_id=task_id, attempt_id=active["attempt_id"], actor=actor,
                                event="cancel_requested")
                    cancel_call = {
                        "attempt_id": active["attempt_id"], "executor_id": active["executor_id"],
                        "job_id": active["job_id"],
                    }
                self._commit_change(db)
            except Exception:
                db.rollback()
                raise
        if cancel_call is not None:
            self._request_external_cancel(subject_id, cancel_call, actor)
        with self._connect() as db:
            return self._task_public(db, self._get_task(db, subject_id, task_id))

    @staticmethod
    def _lookup_receipt(adapter: Any, attempt: Any) -> dict[str, Any]:
        lookup = getattr(adapter, "lookup_receipt", None)
        if not callable(lookup):
            raise AdapterError("receipt_lookup_unsupported")
        try:
            ack = lookup(attempt["executor_id"], attempt["idempotency_key"], attempt["attempt_id"])
        except AdapterError as exc:
            raise AdapterError("receipt_not_found") from exc
        if (not isinstance(ack, dict) or ack.get("accepted") is not True
                or not isinstance(ack.get("job_id"), str) or not ack["job_id"].strip()
                or ack.get("state") not in ("running", "awaiting_acceptance")
                or any(ack.get(k) != attempt[k] for k in ("executor_id", "attempt_id", "idempotency_key"))):
            raise AdapterError("invalid_receipt")
        return ack

    def _request_external_cancel(self, subject_id: str, info: dict[str, Any], actor: str) -> dict[str, Any]:
        adapter = self._adapters.get(info["executor_id"])
        confirmed = False
        detail = "adapter_unavailable"
        state = None
        if adapter is not None and not info["job_id"]:
            with self._connect() as db:
                attempt = self._get_attempt(db, subject_id, info["attempt_id"])
            try:
                receipt = self._lookup_receipt(adapter, attempt)
            except AdapterError as exc:
                detail = str(exc)
            else:
                with self._connect() as db:
                    changed = db.execute(
                        "UPDATE attempts SET job_id=? WHERE subject_id=? AND attempt_id=? "
                        "AND status='cancelling' AND job_id IS NULL",
                        (receipt["job_id"], subject_id, info["attempt_id"]),
                    ).rowcount
                    db.commit()
                if changed != 1:
                    return {"confirmed": False, "detail": "state_changed"}
                info = {**info, "job_id": receipt["job_id"]}
        if adapter is not None and info["job_id"]:
            try:
                response = adapter.cancel(info["executor_id"], info["job_id"])
                if not isinstance(response, dict) or response.get("job_id") != info["job_id"]:
                    raise AdapterError("invalid cancel receipt")
                confirmed = response.get("confirmed") is True and response.get("state") == "cancelled"
                detail = str(response.get("detail", ""))
                state = response.get("state")
            except AdapterError as exc:
                detail = f"adapter_error: {exc}"
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                attempt = db.execute("SELECT * FROM attempts WHERE attempt_id=?", (info["attempt_id"],)).fetchone()
                task = db.execute("SELECT * FROM tasks WHERE task_id=?", (attempt["task_id"],)).fetchone() if attempt else None
                if attempt is None or task is None or attempt["status"] not in self.CANCEL_TRACKED_ATTEMPT_STATUSES:
                    db.rollback()
                    return {"confirmed": confirmed, "detail": detail}
                if confirmed:
                    self._mark_attempt_terminal(
                        db, now, attempt, task, "cancelled", "cancelled_by_external_confirmation", actor=actor,
                        event_detail={"detail": detail},
                    )
                    self._cancel_subtree(db, subject_id, task["task_id"], now, actor, exclude_attempt=attempt["attempt_id"])
                else:
                    db.execute(
                        "UPDATE attempts SET reason=?, updated_at=? WHERE attempt_id=?",
                        (f"cancel_unconfirmed:{detail}", now, attempt["attempt_id"]),
                    )
                    if task["status"] != "cancelling":
                        db.execute(
                            "UPDATE tasks SET status='cancelling', cancel_requested=1, revision=revision+1, updated_at=? WHERE task_id=?",
                            (now, task["task_id"]),
                        )
                    self._audit(db, now, subject_id=subject_id, project_id=task["project_id"],
                                task_id=task["task_id"], attempt_id=attempt["attempt_id"], actor=actor,
                                event="cancel_unconfirmed", detail={"detail": detail, "external_state": state})
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {"confirmed": confirmed, "detail": detail}

    def confirm_cancel(self, subject_id: str, task_id: str, *, actor: str = "user") -> dict[str, Any]:
        """Ask the executor again whether a pending cancellation has completed."""
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            row = self._get_task(db, subject_id, task_id)
            if row["status"] != "cancelling":
                raise TaskStateError("task is not waiting for cancel confirmation")
            attempt = db.execute(
                """SELECT * FROM attempts WHERE task_id=? AND status IN ('cancelling','unknown')
                   ORDER BY attempt_no DESC LIMIT 1""",
                (task_id,),
            ).fetchone()
            if attempt is None:
                raise TaskStateError("no active cancelling attempt")
            info = {"attempt_id": attempt["attempt_id"], "executor_id": attempt["executor_id"], "job_id": attempt["job_id"]}
        self._request_external_cancel(subject_id, info, actor)
        with self._connect() as db:
            return self._task_public(db, self._get_task(db, subject_id, task_id))

    def _cascade_cancel_task(self, db: sqlite3.Connection, subject_id: str, task: Any, now: float, actor: str, reason: str) -> None:
        self._cancel_subtree(db, subject_id, task["task_id"], now, actor, reason=reason)

    def _cancel_subtree(
        self, db: sqlite3.Connection, subject_id: str, task_id: str, now: float, actor: str,
        *, reason: str = "cancelled", exclude_attempt: str | None = None,
    ) -> None:
        ids = [task_id] + self._descendants(db, task_id)
        for item in ids:
            t = self._get_task(db, subject_id, item)
            if t["status"] in TERMINAL_TASK_STATUSES:
                continue
            tracked = self.CANCEL_TRACKED_ATTEMPT_STATUSES
            active = db.execute(
                f"""SELECT * FROM attempts WHERE task_id=? AND status IN ({",".join("?" for _ in tracked)})
                    ORDER BY attempt_no DESC LIMIT 1""",
                (item, *tracked),
            ).fetchone()
            if active is not None and active["attempt_id"] != exclude_attempt:
                # A different task in the subtree still has an attempt running; it
                # must wait for external confirmation rather than being cancelled here.
                db.execute(
                    "UPDATE attempts SET cancel_requested=1, status='cancelling', updated_at=? WHERE attempt_id=?",
                    (now, active["attempt_id"]),
                )
                db.execute(
                    """UPDATE tasks SET status='cancelling', cancel_requested=1, revision=revision+1,
                           updated_at=? WHERE task_id=?""", (now, item),
                )
                self._audit(db, now, subject_id=subject_id, project_id=t["project_id"], task_id=item,
                            attempt_id=active["attempt_id"], actor=actor, event="cancel_requested")
                continue
            db.execute(
                """UPDATE tasks SET status='cancelled', block_reason=?, cancel_requested=1,
                       revision=revision+1, updated_at=?, completed_at=? WHERE task_id=?""",
                (reason, now, now, item),
            )
            self._audit(db, now, subject_id=subject_id, project_id=t["project_id"], task_id=item,
                        actor=actor, event="task_cancelled", detail={"reason": reason})
        # Dependents of a cancelled/failed task become needs_user(dependency_failed).
        self._refresh_tasks(db, subject_id, now)

    # --------------------------------------------------------- dispatch/poll
    def _minimal_payload(self, task: Any) -> dict[str, Any]:
        return {
            "task_id": task["task_id"],
            "title": task["title"],
            "description": task["description"],
            "deliverables": _loads(task["deliverables"], []),
            "acceptance_rules": _task_effective_rules(_loads(task["acceptance_rules"], [])),
            "additional_requirements": _loads(task["additional_requirements"], []),
            "required_capabilities": _loads(task["required_capabilities"], []),
            "required_tools": _loads(task["required_tools"], []),
            "deadline": format_time(task["deadline"]),
            "timeout_seconds": task["timeout_seconds"],
            "requirement_version": task["requirement_version"],
        }

    def _recover_dispatching(self, db: sqlite3.Connection, subject_id: str, now: float, *, force: bool) -> int:
        if force:
            rows = db.execute(
                "SELECT * FROM attempts WHERE subject_id=? AND status='dispatching'", (subject_id,)
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM attempts WHERE subject_id=? AND status='dispatching' AND lease_until<=?",
                (subject_id, now),
            ).fetchall()
        count = 0
        for attempt in rows:
            task = db.execute("SELECT * FROM tasks WHERE task_id=?", (attempt["task_id"],)).fetchone()
            db.execute(
                "UPDATE attempts SET status='unknown', reason=?, updated_at=? WHERE attempt_id=?",
                ("dispatch_result_unknown", now, attempt["attempt_id"]),
            )
            db.execute(
                """UPDATE tasks SET status='needs_user', block_reason='dispatch_result_unknown',
                       revision=revision+1, updated_at=? WHERE task_id=?""", (now, task["task_id"]),
            )
            self._audit(db, now, subject_id=subject_id, project_id=task["project_id"],
                        task_id=task["task_id"], attempt_id=attempt["attempt_id"], actor="scheduler",
                        event="dispatch_result_unknown", detail={"reason": "intent_without_ack"})
            count += 1
        return count

    def recover(self, subject_id: str, *, startup: bool = False) -> dict[str, Any]:
        """Convert dispatching intents without acknowledgement into UNKNOWN.

        Never re-dispatches. ``startup=True`` is used by a new service process
        after restart; otherwise only expired dispatch leases are recovered.
        """
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                count = self._recover_dispatching(db, subject_id, now, force=startup)
                db.commit()
            except Exception:
                db.rollback()
                raise
            return {"recovered": count, "startup": startup}

    def _available_adapters(self, db: sqlite3.Connection, task: Any) -> set[str]:
        pull_ids = {row[0] for row in db.execute(
            "SELECT executor_id FROM executors WHERE subject_id=? AND adapter_kind='pull'",
            (task["subject_id"],),
        )}
        pull_only = task["local_key"] == "order" and db.execute(
            "SELECT 1 FROM plans WHERE plan_id=? AND idempotency_key GLOB 'matrix-b03-*'",
            (task["plan_id"],),
        ).fetchone() is not None
        if pull_only:
            allowed = _loads(task["allowed_executors"], [])
            if (not isinstance(allowed, list) or len(allowed) != 1
                    or task["pinned_executor_id"] not in (None, allowed[0])):
                return set()
            pull_ids.intersection_update(allowed)
        available = set()
        for key, adapter in self._adapters.items():
            if pull_only and key not in pull_ids:
                continue
            if (key in pull_ids) != (getattr(adapter, "transport_kind", None) == "pull"):
                continue
            if key not in pull_ids or adapter.available_for(db, task, key):
                available.add(key)
        return available

    def _eligible_task(self, db: sqlite3.Connection, task: Any, now: float, adapters: set[str]) -> dict[str, Any]:
        return registry.select_executor(
            db, task["subject_id"], task, adapters_available=adapters, now=now,
            stale_after=self.stale_after, default_reserve=self.reserve_percent,
        )

    def _effective_priority(self, row: Any, now: float) -> float:
        ready_since = row["ready_since"] if row["ready_since"] is not None else row["created_at"]
        age = max(0.0, now - ready_since)
        bonus = 0.0
        if self.aging_seconds > 0:
            bonus = min(100.0, (age / self.aging_seconds) * 10.0)
        return float(row["priority"]) + bonus

    def dispatch_once(self, subject_id: str, *, worker_id: str = "worker", limit: int = 1) -> dict[str, Any]:
        """Claim and submit up to ``limit`` ready tasks. Safe for concurrent workers."""
        subject_id = require_id(subject_id, "subject_id")
        worker_id = require_id(worker_id, "worker_id")
        limit = require_int(limit, "limit", minimum=1, maximum=32)
        outcomes: list[dict[str, Any]] = []
        for _ in range(limit):
            now = self.now()
            with self._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    self._recover_dispatching(db, subject_id, now, force=False)
                    self._refresh_tasks(db, subject_id, now)
                    candidates = db.execute(
                        """SELECT * FROM tasks WHERE subject_id=? AND status IN ('queued','rework')""",
                        (subject_id,),
                    ).fetchall()
                    candidates.sort(key=lambda r: (
                        -self._effective_priority(r, now),
                        r["deadline"] if r["deadline"] is not None else float("inf"),
                        r["created_at"], r["task_id"],
                    ))
                    chosen = None
                    chosen_selection = None
                    skipped: list[dict[str, Any]] = []
                    for task in candidates:
                        if task["attempts_count"] >= self.max_attempts:
                            db.execute(
                                """UPDATE tasks SET status='needs_user', block_reason='rework_exhausted',
                                       revision=revision+1, updated_at=? WHERE task_id=?""", (now, task["task_id"]),
                            )
                            self._audit(db, now, subject_id=subject_id, project_id=task["project_id"],
                                        task_id=task["task_id"], actor="scheduler", event="rework_exhausted")
                            continue
                        available = self._available_adapters(db, task)
                        selection = self._eligible_task(db, task, now, available)
                        if selection["selected"] is None:
                            skipped.append({
                                "task_id": task["task_id"], "selected": None,
                                "rejected": selection["rejected"],
                            })
                            continue
                        chosen = task
                        chosen_selection = selection
                        break
                    if chosen is None:
                        db.commit()
                        outcomes.append({"dispatched": False, "reason": "no_eligible_executor", "skipped": skipped})
                        break
                    selected = chosen_selection["selected"]
                    ranked = next(r for r in chosen_selection["ranked"] if r["executor_id"] == selected)
                    attempt_no = chosen["attempts_count"] + 1
                    if attempt_no > self.max_attempts:
                        db.execute(
                            """UPDATE tasks SET status='needs_user', block_reason='rework_exhausted',
                                   revision=revision+1, updated_at=? WHERE task_id=?""", (now, chosen["task_id"]),
                        )
                        db.commit()
                        outcomes.append({"dispatched": False, "task_id": chosen["task_id"], "reason": "rework_exhausted"})
                        continue
                    attempt_id = uuid.uuid4().hex
                    lease_token = uuid.uuid4().hex
                    payload = self._minimal_payload(chosen)
                    payload_digest = digest_value(payload)
                    idempotency_key = f"ad-{attempt_id}"
                    db.execute(
                        """INSERT INTO attempts(attempt_id, task_id, subject_id, project_id, attempt_no,
                               executor_id, quota_pool_id, quota_slot_percent, job_id, idempotency_key,
                               payload_digest, requirement_version, lease_token, lease_until, status,
                               may_dispatch, cancel_requested, poll_interval_seconds, poll_count,
                               created_at, updated_at, submitted_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            attempt_id, chosen["task_id"], subject_id, chosen["project_id"], attempt_no,
                            selected, ranked["quota_pool_id"], ranked["quota_slot_percent"], None,
                            idempotency_key, payload_digest, chosen["requirement_version"], lease_token,
                            now + self.lease_seconds, "dispatching", 1, 0, self.poll_interval_seconds, 0,
                            now, now, now,
                        ),
                    )
                    db.execute(
                        """UPDATE tasks SET status='running', block_reason=NULL, attempts_count=?,
                               revision=revision+1, updated_at=?, pinned_executor_id=COALESCE(
                                   CASE WHEN status='rework' THEN ? ELSE pinned_executor_id END, pinned_executor_id)
                           WHERE task_id=?""",
                        (attempt_no, now, selected, chosen["task_id"]),
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=chosen["project_id"],
                                task_id=chosen["task_id"], attempt_id=attempt_id, actor=worker_id,
                                event="dispatch_intent",
                                detail={"executor_id": selected, "attempt_no": attempt_no,
                                        "idempotency_key": idempotency_key,
                                        "payload_digest": payload_digest,
                                        "requirement_version": chosen["requirement_version"],
                                        "selection": {"ranked": chosen_selection["ranked"],
                                                      "rejected": chosen_selection["rejected"]}})
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
            request = {
                "executor_id": selected, "attempt_id": attempt_id, "attempt_no": attempt_no,
                "idempotency_key": idempotency_key, "task": payload,
            }
            adapter = self._adapters[selected]
            try:
                ack = adapter.submit(request)
                if (not isinstance(ack, dict) or not isinstance(ack.get("job_id"), str)
                        or not ack["job_id"].strip() or ack.get("accepted") is not True
                        or ack.get("state") not in ("running", "awaiting_acceptance")):
                    raise AdapterError("invalid submit acknowledgement")
            except Exception as exc:  # adapter errors become UNKNOWN, never a retry
                outcomes.append(self._mark_dispatch_unknown(subject_id, attempt_id, worker_id, str(exc)))
                continue
            outcomes.append(self._apply_submit_ack(subject_id, attempt_id, ack, worker_id, request))
        return {"outcomes": outcomes, "stats": self.adapter_stats()}

    def _mark_dispatch_unknown(self, subject_id: str, attempt_id: str, worker_id: str, error: str) -> dict[str, Any]:
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                attempt = self._get_attempt(db, subject_id, attempt_id)
                if attempt["status"] != "dispatching":
                    self._audit(db, now, subject_id=subject_id, project_id=attempt["project_id"],
                                task_id=attempt["task_id"], attempt_id=attempt_id, actor=worker_id,
                                event="late_submit_error", detail={"error": error[:200], "status": attempt["status"]})
                    db.commit()
                    return {"dispatched": False, "attempt_id": attempt_id, "status": attempt["status"]}
                db.execute(
                    "UPDATE attempts SET status='unknown', reason='dispatch_result_unknown', updated_at=? WHERE attempt_id=?",
                    (now, attempt_id),
                )
                db.execute(
                    """UPDATE tasks SET status='needs_user', block_reason='dispatch_result_unknown',
                           revision=revision+1, updated_at=? WHERE task_id=?""",
                    (now, attempt["task_id"]),
                )
                self._audit(db, now, subject_id=subject_id, project_id=attempt["project_id"],
                            task_id=attempt["task_id"], attempt_id=attempt_id, actor=worker_id,
                            event="dispatch_unknown", detail={"error": error[:200]})
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {"dispatched": False, "task_id": attempt["task_id"], "attempt_id": attempt_id,
                "status": "unknown", "reason": "dispatch_result_unknown"}

    def _apply_submit_ack(
        self, subject_id: str, attempt_id: str, ack: dict[str, Any], worker_id: str, request: dict[str, Any]
    ) -> dict[str, Any]:
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                attempt = self._get_attempt(db, subject_id, attempt_id)
                if attempt["status"] != "dispatching":
                    self._audit(db, now, subject_id=subject_id, project_id=attempt["project_id"],
                                task_id=attempt["task_id"], attempt_id=attempt_id, actor=worker_id,
                                event="late_dispatch_ack",
                                detail={"job_id": ack.get("job_id"), "status": attempt["status"]})
                    db.commit()
                    return {"dispatched": False, "attempt_id": attempt_id, "status": attempt["status"],
                            "reason": "late_ack_after_state_change"}
                awaiting = ack.get("state") == "awaiting_acceptance"
                new_status = "awaiting_acceptance" if awaiting else "running"
                db.execute(
                    """UPDATE attempts SET status=?, job_id=?, lease_until=?, submitted_at=?, updated_at=?
                       WHERE attempt_id=?""",
                    (new_status, ack["job_id"], now + self.lease_seconds, now, now, attempt_id),
                )
                task = db.execute("SELECT * FROM tasks WHERE task_id=?", (attempt["task_id"],)).fetchone()
                if awaiting:
                    db.execute(
                        "UPDATE tasks SET status='awaiting_acceptance', updated_at=? WHERE task_id=?",
                        (now, task["task_id"]),
                    )
                db.execute(
                    "UPDATE tasks SET cancel_requested=CASE WHEN cancel_requested=1 THEN 1 ELSE 0 END WHERE task_id=?",
                    (task["task_id"],),
                )
                self._audit(db, now, subject_id=subject_id, project_id=attempt["project_id"],
                            task_id=attempt["task_id"], attempt_id=attempt_id, actor=worker_id,
                            event="dispatch_ack",
                            detail={"job_id": ack["job_id"], "state": new_status})
                task_cancel = bool(db.execute("SELECT cancel_requested FROM tasks WHERE task_id=?", (task["task_id"],)).fetchone()[0])
                db.commit()
            except Exception:
                db.rollback()
                raise
        outcome = {"dispatched": True, "task_id": attempt["task_id"], "attempt_id": attempt_id,
                   "executor_id": attempt["executor_id"], "job_id": ack["job_id"], "status": new_status}
        if task_cancel:
            # Cancellation raced with submit: now that a job id exists, ask the
            # executor to cancel and accept only a confirmed stop.
            cancel_result = self._request_external_cancel(
                subject_id,
                {"attempt_id": attempt_id, "executor_id": attempt["executor_id"], "job_id": ack["job_id"]},
                worker_id,
            )
            outcome["cancel_race_resolved"] = True
            outcome["status"] = "cancelled" if cancel_result.get("confirmed") else "cancelling"
        return outcome

    def poll_once(self, subject_id: str, *, worker_id: str = "worker", limit: int | None = None) -> dict[str, Any]:
        """Poll active attempts and settle completed/failed results."""
        subject_id = require_id(subject_id, "subject_id")
        worker_id = require_id(worker_id, "worker_id")
        max_items = self.max_steps_per_poll if limit is None else require_int(limit, "limit", minimum=1, maximum=1000)
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                self._recover_dispatching(db, subject_id, now, force=False)
                rows = db.execute(
                    """SELECT a.* FROM attempts a WHERE a.subject_id=? AND a.status IN
                       ('running','awaiting_acceptance','cancelling') ORDER BY a.created_at LIMIT ?""",
                    (subject_id, max_items),
                ).fetchall()
                db.commit()
            except Exception:
                db.rollback()
                raise
        transitions: list[dict[str, Any]] = []
        for attempt in rows:
            transitions.append(self._poll_attempt(subject_id, attempt["attempt_id"], worker_id))
        return {"polled": len(rows), "transitions": transitions, "stats": self.adapter_stats()}

    def _poll_attempt(self, subject_id: str, attempt_id: str, worker_id: str) -> dict[str, Any]:
        with self._connect() as db:
            attempt = self._get_attempt(db, subject_id, attempt_id)
            task = db.execute("SELECT * FROM tasks WHERE task_id=?", (attempt["task_id"],)).fetchone()
        adapter = self._adapters.get(attempt["executor_id"])
        now = self.now()
        if adapter is None or not attempt["job_id"]:
            return self._mark_result_unknown(subject_id, attempt_id, worker_id, "adapter_unavailable_or_no_job_id")
        # Record one poll step and its configured interval separately from execution time.
        try:
            status = adapter.status(attempt["executor_id"], attempt["job_id"])
            if not isinstance(status, dict) or status.get("job_id") != attempt["job_id"]:
                raise AdapterError("invalid status binding")
            state = status.get("state")
        except AdapterError as exc:
            return self._mark_result_unknown(subject_id, attempt_id, worker_id, f"status_error: {exc}")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """UPDATE attempts SET poll_count=poll_count+1, poll_interval_seconds=?,
                           lease_until=?, updated_at=? WHERE attempt_id=?""",
                    (self.poll_interval_seconds, now + self.lease_seconds, now, attempt_id),
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
        if attempt["status"] == "cancelling" or task["status"] == "cancelling":
            if state in ("cancelled", "succeeded", "failed"):
                return self._settle_cancelled(subject_id, attempt_id, worker_id, state)
            if state in ("running", "awaiting_acceptance", "queued", "accepted"):
                return {"attempt_id": attempt_id, "state": "cancelling", "external_state": state}
            return self._mark_result_unknown(subject_id, attempt_id, worker_id, f"cancel_status_unknown: {state}")
        if state == "awaiting_acceptance":
            return {"attempt_id": attempt_id, "state": "awaiting_acceptance"}
        if state in ("queued", "accepted", "running"):
            with self._connect() as db:
                now = self.now()
                db.execute("BEGIN IMMEDIATE")
                try:
                    db.execute(
                        "UPDATE attempts SET status='running', updated_at=? WHERE attempt_id=? AND status='awaiting_acceptance'",
                        (now, attempt_id),
                    )
                    db.execute(
                        "UPDATE tasks SET status='running', updated_at=? WHERE task_id=? AND status='awaiting_acceptance'",
                        (now, task["task_id"]),
                    )
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
            # A timeout is a scheduler-side fact only. The external job may still
            # be running, so the attempt becomes UNKNOWN and is never re-dispatched
            # or treated as stopped automatically. Execution time (submitted_at ->
            # now) is kept separate from poll_count / poll_interval_seconds.
            submitted_at = attempt["submitted_at"]
            now_check = self.now()
            timeout_seconds = float(task["timeout_seconds"])
            if submitted_at is not None and (now_check - submitted_at) > timeout_seconds:
                return self._mark_result_unknown(
                    subject_id, attempt_id, worker_id,
                    f"execution_timeout_result_unknown: external_state={state}",
                    detail={
                        "timed_out": True, "external_state": state,
                        "executed_seconds": round(now_check - submitted_at, 3),
                        "timeout_seconds": timeout_seconds,
                        "poll_count": attempt["poll_count"] + 1,
                        "poll_interval_seconds": self.poll_interval_seconds,
                        "external_stopped_assumed": False,
                    },
                )
            return {"attempt_id": attempt_id, "state": "running"}
        if state in ("succeeded", "failed"):
            try:
                report = adapter.result(attempt["executor_id"], attempt["job_id"])
            except AdapterError as exc:
                return self._mark_result_unknown(subject_id, attempt_id, worker_id, f"result_lost: {exc}")
            if not isinstance(report, dict):
                return self._mark_result_unknown(subject_id, attempt_id, worker_id, "invalid_result_payload")
            binding = {
                "attempt_id": attempt_id, "attempt_no": attempt["attempt_no"],
                "executor_id": attempt["executor_id"], "job_id": attempt["job_id"],
                "task_id": attempt["task_id"], "project_id": attempt["project_id"],
                "requirement_version": attempt["requirement_version"],
                "idempotency_key": attempt["idempotency_key"],
                "payload_digest": attempt["payload_digest"],
            }
            if any(k in report and (type(report[k]) is not type(v) or report[k] != v)
                   for k, v in binding.items()):
                return self._mark_result_unknown(subject_id, attempt_id, worker_id, "result_binding_conflict")
            full = {**report, **binding}
            if state == "failed":
                full["status"] = "failed"
            try:
                receipt = self._record_result(subject_id, full, actor=worker_id)
            except ResultRejected as exc:
                return {"attempt_id": attempt_id, "state": "result_rejected", "reason": exc.reason,
                        "message": str(exc)}
            return {"attempt_id": attempt_id, "state": "result_recorded", "receipt": receipt}
        if state == "cancelled":
            return self._settle_cancelled(subject_id, attempt_id, worker_id, state)
        return self._mark_result_unknown(subject_id, attempt_id, worker_id, f"status_unknown: {state}")

    def _settle_cancelled(self, subject_id: str, attempt_id: str, worker_id: str, external_state: str) -> dict[str, Any]:
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                attempt = self._get_attempt(db, subject_id, attempt_id)
                task = db.execute("SELECT * FROM tasks WHERE task_id=?", (attempt["task_id"],)).fetchone()
                if attempt["status"] in TERMINAL_ATTEMPT_STATUSES:
                    db.rollback()
                    return {"attempt_id": attempt_id, "state": attempt["status"]}
                self._mark_attempt_terminal(
                    db, now, attempt, task, "cancelled", "cancelled_external_confirmed", actor=worker_id,
                    event_detail={"external_state": external_state},
                )
                self._cancel_subtree(db, subject_id, task["task_id"], now, worker_id, exclude_attempt=attempt_id)
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {"attempt_id": attempt_id, "state": "cancelled", "external_state": external_state}

    def _mark_result_unknown(
        self, subject_id: str, attempt_id: str, worker_id: str, reason: str,
        *, detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                attempt = self._get_attempt(db, subject_id, attempt_id)
                if attempt["status"] in TERMINAL_ATTEMPT_STATUSES:
                    db.rollback()
                    return {"attempt_id": attempt_id, "state": attempt["status"]}
                if attempt["status"] == "awaiting_acceptance" or (
                    attempt["status"] == "cancelling"
                ):
                    # Awaiting human acceptance or external cancel confirmation is not UNKNOWN.
                    db.rollback()
                    return {"attempt_id": attempt_id, "state": attempt["status"]}
                db.execute(
                    "UPDATE attempts SET status='unknown', reason=?, updated_at=? WHERE attempt_id=?",
                    (reason[:200], now, attempt_id),
                )
                db.execute(
                    """UPDATE tasks SET status='needs_user', block_reason='result_unknown',
                           revision=revision+1, updated_at=? WHERE task_id=?""",
                    (now, attempt["task_id"]),
                )
                self._audit(db, now, subject_id=subject_id, project_id=attempt["project_id"],
                            task_id=attempt["task_id"], attempt_id=attempt_id, actor=worker_id,
                            event="result_unknown", detail={"reason": reason[:200], **(detail or {})})
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {"attempt_id": attempt_id, "state": "unknown", "reason": reason}

    def _mark_attempt_terminal(
        self, db: sqlite3.Connection, now: float, attempt: Any, task: Any, status: str, reason: str,
        *, actor: str, event_detail: Any = None, result_json: Any = None,
    ) -> None:
        db.execute(
            """UPDATE attempts SET status=?, reason=?, finished_at=?, updated_at=?,
                   result_json=COALESCE(?, result_json) WHERE attempt_id=?""",
            (status, reason, now, now,
             _dumps(result_json) if result_json is not None else None, attempt["attempt_id"]),
        )
        self._audit(db, now, subject_id=attempt["subject_id"], project_id=task["project_id"],
                    task_id=task["task_id"], attempt_id=attempt["attempt_id"], actor=actor,
                    event=f"attempt_{status}", detail={"reason": reason, **(event_detail or {})})

    # --------------------------------------------------------- result handling
    def _sanitize_report(self, raw: dict[str, Any]) -> dict[str, Any]:
        report: dict[str, Any] = {}
        status = raw.get("status")
        if status not in ("succeeded", "failed"):
            raise ResultRejected("result.status must be 'succeeded' or 'failed'", reason="invalid_status")
        report["status"] = status
        summary = raw.get("summary", "")
        if not isinstance(summary, str) or len(summary) > 4000:
            raise ResultRejected("result.summary must be a string (max 4000)", reason="invalid_summary")
        report["summary"] = summary
        commit_sha = raw.get("commit_sha")
        if commit_sha is not None:
            if not isinstance(commit_sha, str) or not COMMIT_RE.fullmatch(commit_sha):
                raise ResultRejected("result.commit_sha is invalid", reason="invalid_commit_sha")
        report["commit_sha"] = commit_sha
        pr_url = raw.get("pr_url")
        if pr_url is not None:
            if not isinstance(pr_url, str) or len(pr_url) > 300 or not PR_URL_RE.fullmatch(pr_url):
                raise ResultRejected("result.pr_url is invalid", reason="invalid_pr_url")
        report["pr_url"] = pr_url
        files = require_string_list(raw.get("files", []), "result.files", max_items=64)
        for path in files:
            if path.startswith("/") or "\\" in path or ".." in path.split("/"):
                raise ResultRejected("result.files must be relative paths", reason="invalid_file_reference")
        report["files"] = files
        tests_raw = raw.get("tests", [])
        if not isinstance(tests_raw, list) or len(tests_raw) > 64:
            raise ResultRejected("result.tests must be a list (max 64)", reason="invalid_tests")
        tests = []
        for index, item in enumerate(tests_raw):
            if not isinstance(item, dict):
                raise ResultRejected("result.tests entries must be objects", reason="invalid_tests")
            name = require_text(item.get("name"), f"result.tests[{index}].name", max_len=200)
            exit_code = require_int(item.get("exit_code"), f"result.tests[{index}].exit_code", minimum=-255, maximum=255)
            tests.append({"name": name, "exit_code": exit_code})
        report["tests"] = tests
        failure_reason = raw.get("failure_reason")
        if failure_reason is not None:
            if not isinstance(failure_reason, str) or len(failure_reason) > 1000:
                raise ResultRejected("result.failure_reason is invalid", reason="invalid_failure_reason")
        report["failure_reason"] = failure_reason
        artifacts_raw = raw.get("artifacts", [])
        if not isinstance(artifacts_raw, list) or len(artifacts_raw) > 64:
            raise ResultRejected("result.artifacts must be a list (max 64)", reason="invalid_artifacts")
        artifacts = []
        for index, item in enumerate(artifacts_raw):
            if not isinstance(item, dict):
                raise ResultRejected("result.artifacts entries must be objects", reason="invalid_artifacts")
            name = require_text(item.get("name"), f"result.artifacts[{index}].name", max_len=200)
            sha = item.get("sha256")
            if sha is not None and (not isinstance(sha, str) or len(sha) != 64):
                raise ResultRejected("result.artifacts sha256 is invalid", reason="invalid_artifacts")
            artifacts.append({"name": name, "sha256": sha})
        report["artifacts"] = artifacts
        duration = raw.get("duration_ms")
        if duration is not None:
            duration = require_number(duration, "result.duration_ms", minimum=0.0, maximum=10**10)
        report["duration_ms"] = duration
        return report

    def _evaluate_rules(self, task: Any, report: dict[str, Any], *, review_passed: bool = False) -> dict[str, Any]:
        rules = _loads(task["acceptance_rules"], [])
        auto = _task_effective_rules(rules)
        checks: dict[str, dict[str, Any]] = {}
        for rule in auto:
            passed = False
            basis = "executor_reported"
            if rule == "summary_present":
                passed = bool(report.get("summary", "").strip())
            elif rule == "tests_passed":
                tests = report.get("tests", [])
                passed = bool(tests) and all(t["exit_code"] == 0 for t in tests)
            elif rule == "commit_sha_present":
                passed = bool(report.get("commit_sha"))
            elif rule == "pr_url_present":
                passed = bool(report.get("pr_url"))
            elif rule == "files_present":
                passed = bool(report.get("files"))
            elif rule == "failure_reason_absent":
                passed = not report.get("failure_reason")
            checks[rule] = {"passed": passed, "basis": basis}
        missing = [rule for rule, check in checks.items() if not check["passed"]]
        manual_required = _has_manual_review(rules)
        verified_artifacts = [
            {"name": a["name"], "sha256": a["sha256"], "verification": "declared_digest"}
            for a in report.get("artifacts", []) if a.get("sha256")
        ]
        if review_passed:
            evidence_level = "review_passed"
        elif verified_artifacts and not missing:
            evidence_level = "verifiable_artifacts"
        else:
            evidence_level = "executor_self_report"
        evidence = {
            "evidence_level": evidence_level,
            "executor_report": {
                "status": report.get("status"), "summary": report.get("summary", ""),
                "commit_sha": report.get("commit_sha"), "pr_url": report.get("pr_url"),
                "files": report.get("files", []), "tests": report.get("tests", []),
                "failure_reason": report.get("failure_reason"),
            },
            "verified_artifacts": verified_artifacts,
            "rule_checks": checks,
            "missing_evidence": missing,
            "manual_review_required": manual_required,
            "review_passed": bool(review_passed),
        }
        return evidence

    def record_result(self, subject_id: str, result: dict[str, Any], *, actor: str = "executor") -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        return self._record_result(subject_id, result, actor=actor)

    def _record_result(self, subject_id: str, result: dict[str, Any], *, actor: str) -> dict[str, Any]:
        if not isinstance(result, dict):
            raise ResultRejected("result must be an object", reason="invalid_result")
        attempt_id = result.get("attempt_id")
        if not isinstance(attempt_id, str) or not attempt_id.strip():
            raise ResultRejected("missing attempt identity", reason="missing_attempt_id")
        attempt_id = attempt_id.strip()
        executor_id = result.get("executor_id")
        if not isinstance(executor_id, str) or not executor_id.strip():
            raise ResultRejected("missing executor identity", reason="missing_executor_id")
        if "requirement_version" not in result or isinstance(result.get("requirement_version"), bool) or not isinstance(result.get("requirement_version"), int):
            raise ResultRejected("missing requirement_version", reason="missing_requirement_version")
        report = self._sanitize_report(result)
        body_digest = digest_value(report)
        result_id = result.get("result_id")
        if result_id is not None:
            result_key = require_id(result_id, "result_id")
        else:
            result_key = f"{attempt_id}:{body_digest}"
        # Unknown/external instruction fields are intentionally ignored.
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                attempt = self._get_attempt(db, subject_id, attempt_id)
                task = db.execute("SELECT * FROM tasks WHERE task_id=?", (attempt["task_id"],)).fetchone()
                # Replay of an already-recorded receipt returns the exact original receipt.
                prior = db.execute("SELECT * FROM result_receipts WHERE result_key=?", (result_key,)).fetchone()
                if prior is not None:
                    if prior["body_digest"] == body_digest and prior["attempt_id"] == attempt_id:
                        db.rollback()
                        receipt = _loads(prior["receipt_json"], {})
                        receipt["replayed"] = True
                        return receipt
                    raise ConflictError("result key already bound to a different result payload")
                mismatch = self._binding_mismatch(attempt, result, executor_id)
                if mismatch:
                    self._audit(db, now, subject_id=subject_id, project_id=task["project_id"],
                                task_id=task["task_id"], attempt_id=attempt_id, actor=actor,
                                event="result_binding_rejected", detail={"reason": mismatch})
                    db.commit()
                    raise ResultRejected(f"result binding mismatch: {mismatch}", reason=mismatch)
                if attempt["status"] in TERMINAL_ATTEMPT_STATUSES:
                    receipt = self._store_receipt(
                        db, now, result_key=result_key, attempt_id=attempt_id, task_id=attempt["task_id"],
                        subject_id=subject_id, accepted=False, outcome="rejected_late",
                        reason="late_result_terminal", body_digest=body_digest,
                        receipt={"accepted": False, "reason": "late_result_terminal",
                                 "attempt_status": attempt["status"], "task_status": task["status"],
                                 "attempt_id": attempt_id, "attempt_no": attempt["attempt_no"]},
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=task["project_id"],
                                task_id=task["task_id"], attempt_id=attempt_id, actor=actor,
                                event="late_result_rejected",
                                detail={"attempt_status": attempt["status"], "result_key": result_key})
                    db.commit()
                    return receipt
                if task["status"] in ("cancelled", "cancelling"):
                    self._mark_attempt_terminal(
                        db, now, attempt, task, "cancelled", "cancelled_before_result_applied",
                        actor=actor, event_detail={"late_result": True},
                    )
                    self._cancel_subtree(db, subject_id, task["task_id"], now, actor, exclude_attempt=attempt_id)
                    receipt = self._store_receipt(
                        db, now, result_key=result_key, attempt_id=attempt_id, task_id=attempt["task_id"],
                        subject_id=subject_id, accepted=False, outcome="rejected_cancelled",
                        reason="task_cancelled", body_digest=body_digest,
                        receipt={"accepted": False, "reason": "task_cancelled",
                                 "attempt_status": "cancelled", "task_status": "cancelled",
                                 "attempt_id": attempt_id, "attempt_no": attempt["attempt_no"]},
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=task["project_id"],
                                task_id=task["task_id"], attempt_id=attempt_id, actor=actor,
                                event="late_result_after_cancel", detail={"result_key": result_key})
                    db.commit()
                    return receipt
                if attempt["requirement_version"] != task["requirement_version"]:
                    stale_evidence = {
                        "evidence_level": "stale_rejected",
                        "stale": True,
                        "stale_reason": "requirement_version_changed",
                        "attempt_requirement_version": attempt["requirement_version"],
                        "current_requirement_version": task["requirement_version"],
                        "executor_report": report,
                    }
                    db.execute(
                        """UPDATE attempts SET result_digest=?, result_json=?, execution_ms=?, updated_at=?
                           WHERE attempt_id=?""",
                        (body_digest, _dumps({"report": report, "evidence": stale_evidence}),
                         report.get("duration_ms"), now, attempt_id),
                    )
                    self._mark_attempt_terminal(
                        db, now, attempt, task, "stale", "requirement_version_changed",
                        actor=actor, event_detail={
                            "attempt_requirement_version": attempt["requirement_version"],
                            "current_requirement_version": task["requirement_version"],
                        },
                    )
                    status, block = self._post_attempt_status(task)
                    db.execute(
                        """UPDATE tasks SET status=?, block_reason=?, pinned_executor_id=COALESCE(pinned_executor_id, ?),
                               revision=revision+1, updated_at=?,
                               ready_since=CASE WHEN ? IN ('rework','queued') THEN ? ELSE ready_since END
                           WHERE task_id=?""",
                        (status, block, attempt["executor_id"], now, status, now, task["task_id"]),
                    )
                    receipt = self._store_receipt(
                        db, now, result_key=result_key, attempt_id=attempt_id, task_id=attempt["task_id"],
                        subject_id=subject_id, accepted=False, outcome="stale_result",
                        reason="stale_requirement_version", body_digest=body_digest,
                        receipt={"accepted": False, "reason": "stale_requirement_version",
                                 "attempt_status": "stale", "task_status": status,
                                 "attempt_id": attempt_id, "attempt_no": attempt["attempt_no"]},
                    )
                    db.commit()
                    return receipt
                # Normal acceptance path: the attempt is bound and current.
                evidence = self._evaluate_rules(task, report)
                outcome, task_status, block, attempt_status = self._decide_outcome(task, report, evidence)
                # Persist result + terminal/awaiting attempt state.
                db.execute(
                    """UPDATE attempts SET result_digest=?, result_json=?, execution_ms=?, updated_at=?
                       WHERE attempt_id=?""",
                    (body_digest, _dumps({"report": report, "evidence": evidence}),
                     report.get("duration_ms"), now, attempt_id),
                )
                if attempt_status == "awaiting_review":
                    db.execute(
                        "UPDATE attempts SET status='awaiting_review', updated_at=? WHERE attempt_id=?",
                        (now, attempt_id),
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=task["project_id"],
                                task_id=task["task_id"], attempt_id=attempt_id, actor=actor,
                                event="attempt_awaiting_review", detail={"evidence": evidence})
                else:
                    self._mark_attempt_terminal(
                        db, now, attempt, task, attempt_status, outcome, actor=actor,
                        event_detail={"missing_evidence": evidence["missing_evidence"]},
                    )
                pinned = task["pinned_executor_id"] or attempt["executor_id"] if task_status == "rework" else task["pinned_executor_id"]
                db.execute(
                    """UPDATE tasks SET status=?, block_reason=?, pinned_executor_id=?, revision=revision+1,
                           updated_at=?, completed_at=CASE WHEN ?='completed' THEN ? ELSE completed_at END,
                           ready_since=CASE WHEN ? IN ('rework','queued') THEN ? ELSE ready_since END
                       WHERE task_id=?""",
                    (task_status, block, pinned, now, task_status, now, task_status, now, task["task_id"]),
                )
                if task_status in ("completed", "failed"):
                    self._refresh_tasks(db, subject_id, now)
                receipt = self._store_receipt(
                    db, now, result_key=result_key, attempt_id=attempt_id, task_id=attempt["task_id"],
                    subject_id=subject_id, accepted=True, outcome=outcome, reason="",
                    body_digest=body_digest,
                    receipt={
                        "accepted": True, "outcome": outcome, "attempt_status": attempt_status,
                        "task_status": task_status, "block_reason": block,
                        "attempt_id": attempt_id, "attempt_no": attempt["attempt_no"],
                        "missing_evidence": evidence["missing_evidence"],
                        "evidence": evidence,
                    },
                )
                self._audit(db, now, subject_id=subject_id, project_id=task["project_id"],
                            task_id=task["task_id"], attempt_id=attempt_id, actor=actor,
                            event="result_accepted", detail={"outcome": outcome, "task_status": task_status})
                db.commit()
                return receipt
            except (ConflictError, ResultRejected):
                db.rollback()
                raise
            except Exception:
                db.rollback()
                raise

    def _binding_mismatch(self, attempt: Any, result: dict[str, Any], executor_id: str) -> str | None:
        if executor_id != attempt["executor_id"]:
            return "executor_mismatch"
        if attempt["job_id"] is not None:
            if result.get("job_id") != attempt["job_id"]:
                return "job_id_mismatch"
        elif result.get("job_id") not in (None, ""):
            return "job_id_mismatch"
        if result.get("task_id") not in (None, attempt["task_id"]):
            return "task_id_mismatch"
        if result.get("project_id") not in (None, attempt["project_id"]):
            return "project_id_mismatch"
        if result.get("attempt_no") is not None and result.get("attempt_no") != attempt["attempt_no"]:
            return "attempt_no_mismatch"
        if result.get("idempotency_key") not in (None, attempt["idempotency_key"]):
            return "idempotency_key_mismatch"
        if result.get("payload_digest") not in (None, attempt["payload_digest"]):
            return "payload_digest_mismatch"
        if result.get("requirement_version") != attempt["requirement_version"]:
            return "requirement_version_mismatch"
        return None

    def _post_attempt_status(self, task: Any) -> tuple[str, str | None]:
        if task["attempts_count"] >= self.max_attempts:
            return "needs_user", "rework_exhausted"
        if task["cancel_requested"]:
            return "cancelled", "cancelled"
        return "rework", None

    def _decide_outcome(self, task: Any, report: dict[str, Any], evidence: dict[str, Any]) -> tuple[str, str, str | None, str]:
        if report["status"] == "failed":
            attempt_status = "failed"
            if task["attempts_count"] >= self.max_attempts:
                return "executor_failed", "needs_user", "rework_exhausted", attempt_status
            return "executor_failed_rework", "rework", None, attempt_status
        if evidence["missing_evidence"]:
            if task["attempts_count"] >= self.max_attempts:
                return "missing_evidence_exhausted", "needs_user", "rework_exhausted", "rework_requested"
            return "missing_evidence", "rework", None, "rework_requested"
        if evidence["manual_review_required"]:
            return "auto_rules_passed_awaiting_review", "awaiting_review", None, "awaiting_review"
        return "passed", "completed", None, "passed"

    def _store_receipt(
        self, db: sqlite3.Connection, now: float, *, result_key: str, attempt_id: str, task_id: str,
        subject_id: str, accepted: bool, outcome: str, reason: str, body_digest: str, receipt: dict[str, Any],
    ) -> dict[str, Any]:
        stored = dict(receipt)
        stored["replayed"] = False
        db.execute(
            """INSERT INTO result_receipts(result_key, attempt_id, task_id, subject_id, accepted, outcome,
                   reason, body_digest, receipt_json, received_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (result_key, attempt_id, task_id, subject_id, 1 if accepted else 0, outcome, reason,
             body_digest, _dumps(stored), now),
        )
        return stored

    def review_result(
        self, subject_id: str, task_id: str, *, decision: str, reviewer: str, notes: str = ""
    ) -> dict[str, Any]:
        """Manual review entry for an attempt awaiting final acceptance."""
        subject_id = require_id(subject_id, "subject_id")
        reviewer = require_text(reviewer, "reviewer", max_len=120)
        notes = require_text(notes, "notes", allow_empty=True, max_len=2000)
        if decision not in ("pass", "rework"):
            raise ValidationError("decision must be 'pass' or 'rework'")
        with self._connect() as db:
            now = self.now()
            self._begin_change(db)
            try:
                task = self._get_task(db, subject_id, task_id)
                if task["status"] != "awaiting_review":
                    raise TaskStateError("task is not awaiting review")
                attempt = db.execute(
                    "SELECT * FROM attempts WHERE task_id=? AND status='awaiting_review' ORDER BY attempt_no DESC LIMIT 1",
                    (task_id,),
                ).fetchone()
                if attempt is None:
                    raise TaskStateError("no attempt is awaiting review")
                stored = _loads(attempt["result_json"], {})
                evidence = dict(stored.get("evidence", {}))
                if decision == "pass":
                    evidence["review_passed"] = True
                    evidence["evidence_level"] = "review_passed"
                    evidence["review"] = {"reviewer": reviewer, "decision": "pass", "notes": notes}
                    db.execute(
                        "UPDATE attempts SET status='passed', result_json=?, result_digest=?, reason='review_passed', finished_at=?, updated_at=? WHERE attempt_id=?",
                        (_dumps({"report": stored.get("report", {}), "evidence": evidence}),
                         attempt["result_digest"], now, now, attempt["attempt_id"]),
                    )
                    db.execute(
                        """UPDATE tasks SET status='completed', block_reason=NULL, revision=revision+1,
                               updated_at=?, completed_at=? WHERE task_id=?""", (now, now, task_id),
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=task["project_id"], task_id=task_id,
                                attempt_id=attempt["attempt_id"], actor=reviewer, event="review_passed",
                                detail={"notes": notes})
                    self._refresh_tasks(db, subject_id, now)
                else:
                    evidence["review_passed"] = False
                    evidence["review"] = {"reviewer": reviewer, "decision": "rework", "notes": notes}
                    status, block = self._post_attempt_status(task)
                    db.execute(
                        "UPDATE attempts SET status='rework_requested', result_json=?, reason='review_rework', finished_at=?, updated_at=? WHERE attempt_id=?",
                        (_dumps({"report": stored.get("report", {}), "evidence": evidence}), now, now, attempt["attempt_id"]),
                    )
                    pinned = task["pinned_executor_id"] or attempt["executor_id"]
                    db.execute(
                        """UPDATE tasks SET status=?, block_reason=?, pinned_executor_id=?, revision=revision+1,
                               updated_at=?,
                               ready_since=CASE WHEN ? IN ('rework','queued') THEN ? ELSE ready_since END
                           WHERE task_id=?""", (status, block, pinned, now, status, now, task_id),
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=task["project_id"], task_id=task_id,
                                attempt_id=attempt["attempt_id"], actor=reviewer, event="review_rework",
                                detail={"notes": notes, "task_status": status, "block_reason": block})
                self._commit_change(db)
            except Exception:
                db.rollback()
                raise
            result = self._task_public(db, self._get_task(db, subject_id, task_id))
            result["attempts"] = [
                self._attempt_public(a)
                for a in db.execute("SELECT * FROM attempts WHERE task_id=? ORDER BY attempt_no", (task_id,))
            ]
            return result

    # ------------------------------------------------------------ UNKNOWN ops
    def verify_unknown(self, subject_id: str, task_id: str, *, actor: str = "operator") -> dict[str, Any]:
        """Check an UNKNOWN attempt without re-dispatching.

        Poll known jobs. Without a job ID only query the original receipt.
        A replayed submit could start work after the executor loses its cache.
        """
        subject_id = require_id(subject_id, "subject_id")
        actor = require_text(actor, "actor", max_len=120)
        with self._connect() as db:
            task = self._get_task(db, subject_id, task_id)
            attempt = db.execute(
                "SELECT * FROM attempts WHERE task_id=? AND status='unknown' ORDER BY attempt_no DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            if attempt is None:
                raise TaskStateError("task has no UNKNOWN attempt to verify")
        adapter = self._adapters.get(attempt["executor_id"])
        if adapter is None:
            return {"verified": False, "reason": "adapter_unavailable", "task": self.get_task(subject_id, task_id)}
        if not attempt["job_id"]:
            try:
                ack = self._lookup_receipt(adapter, attempt)
            except AdapterError as exc:
                return {"verified": False, "reason": str(exc), "task": self.get_task(subject_id, task_id)}
            with self._connect() as db:
                now = self.now()
                db.execute("BEGIN IMMEDIATE")
                try:
                    current = self._get_attempt(db, subject_id, attempt["attempt_id"])
                    if current["status"] != "unknown":
                        db.rollback()
                        return {"verified": False, "reason": "state_changed",
                                "task": self.get_task(subject_id, task_id)}
                    awaiting = ack.get("state") == "awaiting_acceptance"
                    new_attempt_status = "awaiting_acceptance" if awaiting else "running"
                    if current["cancel_requested"]:
                        new_attempt_status = "cancelling"
                    db.execute(
                        """UPDATE attempts SET job_id=?, status=?, reason='receipt_recovered_by_lookup',
                               lease_until=?, updated_at=? WHERE attempt_id=?""",
                        (ack["job_id"], new_attempt_status, now + self.lease_seconds, now, attempt["attempt_id"]),
                    )
                    db.execute(
                        "UPDATE tasks SET status=?, block_reason=NULL, revision=revision+1, updated_at=? WHERE task_id=?",
                        (new_attempt_status, now, task_id),
                    )
                    self._audit(db, now, subject_id=subject_id, project_id=task["project_id"], task_id=task_id,
                                attempt_id=attempt["attempt_id"], actor=actor, event="unknown_verified",
                                detail={"job_id": ack["job_id"], "via": "receipt_lookup", "executions_added": 0})
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
            if new_attempt_status == "cancelling":
                self._request_external_cancel(subject_id, {
                    "executor_id": attempt["executor_id"], "attempt_id": attempt["attempt_id"],
                    "job_id": ack["job_id"],
                }, actor)
                return {"verified": True, "task": self.get_task(subject_id, task_id)}
        # Poll once now that a job id is known.
        poll = self._poll_attempt(subject_id, attempt["attempt_id"], actor)
        return {"verified": True, "poll": poll, "task": self.get_task(subject_id, task_id)}

    def retry_unknown(
        self, subject_id: str, task_id: str, *, confirmed: bool = False, reason: str = "",
        risk_acknowledged: bool = False, actor: str = "user", expected_attempt_no: int | None = None,
    ) -> dict[str, Any]:
        """Human-confirmed re-dispatch of an UNKNOWN attempt as a NEW attempt.

        The old attempt is closed as ``abandoned`` (terminal) and a new attempt
        number is allocated. Requires explicit confirmation, a saved basis and
        risk acknowledgement.
        """
        subject_id = require_id(subject_id, "subject_id")
        actor = require_text(actor, "actor", max_len=120)
        reason = require_text(reason, "reason", max_len=2000)
        if confirmed is not True or risk_acknowledged is not True:
            raise ValidationError("confirmed=True and risk_acknowledged=True are required for re-dispatch")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                task = self._get_task(db, subject_id, task_id)
                if task["status"] not in ("needs_user", "cancelling"):
                    raise TaskStateError("task is not blocked on an UNKNOWN result")
                attempt = db.execute(
                    "SELECT * FROM attempts WHERE task_id=? AND status IN ('unknown','cancelling') ORDER BY attempt_no DESC LIMIT 1",
                    (task_id,),
                ).fetchone()
                if attempt is None:
                    raise TaskStateError("no UNKNOWN attempt to replace")
                if expected_attempt_no is not None and attempt["attempt_no"] != expected_attempt_no:
                    raise ConflictError("attempt number changed")
                if task["attempts_count"] >= self.max_attempts:
                    raise TaskStateError("attempt limit reached; no further attempt can be allocated")
                previous = attempt["status"]
                db.execute(
                    """UPDATE attempts SET status='abandoned', reason='human_confirmed_retry', finished_at=?,
                           updated_at=? WHERE attempt_id=? AND status IN ('unknown','cancelling')""",
                    (now, now, attempt["attempt_id"]),
                )
                db.execute(
                    """UPDATE tasks SET status='queued', block_reason=NULL, cancel_requested=0,
                           ready_since=?, revision=revision+1, updated_at=? WHERE task_id=?""",
                    (now, now, task_id),
                )
                self._audit(db, now, subject_id=subject_id, project_id=task["project_id"], task_id=task_id,
                            attempt_id=attempt["attempt_id"], actor=actor, event="human_confirmed_retry",
                            detail={"previous_attempt_status": previous, "reason": reason,
                                    "risk": "external execution may still be running or may have been billed; "
                                            "a new attempt can duplicate work",
                                    "next_attempt_no": attempt["attempt_no"] + 1})
                db.commit()
            except Exception:
                db.rollback()
                raise
            return {
                "risk": "External execution may still be running or billed; a new attempt may duplicate work.",
                "next_attempt_no": attempt["attempt_no"] + 1,
                "task": self._task_public(db, self._get_task(db, subject_id, task_id)),
            }

    # ---------------------------------------------------------------- queries
    def get_executor(self, subject_id: str, executor_id: str) -> dict[str, Any]:
        subject_id = require_id(subject_id, "subject_id")
        require_id(executor_id, "executor_id")
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM executors WHERE subject_id=? AND executor_id=?", (subject_id, executor_id)
            ).fetchone()
            if row is None:
                raise NotFoundError("executor not found")
            public = registry.executor_public(
                db, row, now=self.now(), stale_after=self.stale_after, default_reserve=self.reserve_percent
            )
            public["adapter_connected"] = executor_id in self._adapters
            return public

    def list_executors(self, subject_id: str) -> list[dict[str, Any]]:
        subject_id = require_id(subject_id, "subject_id")
        now = self.now()
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM executors WHERE subject_id=? ORDER BY executor_id", (subject_id,)
            ).fetchall()
            result = []
            for row in rows:
                public = registry.executor_public(
                    db, row, now=now, stale_after=self.stale_after, default_reserve=self.reserve_percent
                )
                public["adapter_connected"] = row["executor_id"] in self._adapters
                result.append(public)
            return result

    def selection_preview(self, subject_id: str, task_id: str) -> dict[str, Any]:
        """Read-only view of which executor would be selected right now."""
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                self._refresh_tasks(db, subject_id, now)
                db.commit()
            except Exception:
                db.rollback()
                raise
            task = self._get_task(db, subject_id, task_id)
            selection = registry.select_executor(
                db, subject_id, task, adapters_available=self._available_adapters(db, task), now=now,
                stale_after=self.stale_after, default_reserve=self.reserve_percent,
            )
            selection["task_id"] = task_id
            selection["task_status"] = task["status"]
            return selection

    def submachine_counts(self, subject_id: str) -> dict[str, int]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT status, count(*) AS n FROM tasks WHERE subject_id=? GROUP BY status", (subject_id,)
            ).fetchall()
            attempts = db.execute(
                "SELECT status, count(*) AS n FROM attempts WHERE subject_id=? GROUP BY status", (subject_id,)
            ).fetchall()
        return {"tasks": {r["status"]: r["n"] for r in rows}, "attempts": {r["status"]: r["n"] for r in attempts}}

    # -------------------------------------------------------- summary contract
    def summary(self, subject_id: str, *, project_id: str | None = None) -> dict[str, Any]:
        """One-call Matrix-ready overview plus todo list.

        Read-mostly: refreshes derived blocked/deadline states first.
        """
        subject_id = require_id(subject_id, "subject_id")
        with self._connect() as db:
            now = self.now()
            db.execute("BEGIN IMMEDIATE")
            try:
                self._refresh_tasks(db, subject_id, now)
                db.commit()
            except Exception:
                db.rollback()
                raise
            if project_id is not None:
                tasks_rows = db.execute(
                    "SELECT * FROM tasks WHERE subject_id=? AND project_id=? ORDER BY created_at, rowid",
                    (subject_id, project_id),
                ).fetchall()
            else:
                tasks_rows = db.execute(
                    "SELECT * FROM tasks WHERE subject_id=? ORDER BY created_at, rowid", (subject_id,)
                ).fetchall()
            tasks = [self._task_public(db, row) for row in tasks_rows]
            completed = [t for t in tasks if t["status"] == "completed"]
            blocked: list[dict[str, Any]] = []
            queue: list[dict[str, Any]] = []
            pending_approvals: list[dict[str, Any]] = []
            rework: list[dict[str, Any]] = []
            failures: list[dict[str, Any]] = []
            current: list[dict[str, Any]] = []
            for task in tasks:
                status = task["status"]
                item = {
                    "task_id": task["task_id"], "title": task["title"], "project_id": task["project_id"],
                    "plan_id": task["plan_id"], "status": status, "block_reason": task["block_reason"],
                    "priority": task["priority"], "attempts_count": task["attempts_count"],
                }
                if status in ("running", "awaiting_acceptance", "cancelling"):
                    attempt = task["current_attempt"] or {}
                    current.append({
                        **item, "attempt_id": attempt.get("attempt_id"),
                        "attempt_no": attempt.get("attempt_no"),
                        "executor_id": attempt.get("executor_id"), "job_id": attempt.get("job_id"),
                        "attempt_status": attempt.get("status"),
                    })
                elif status in ("queued", "blocked", "paused"):
                    queue.append(item)
                elif status == "rework":
                    rework.append(item)
                elif status == "awaiting_review" or (status == "needs_user" and task["block_reason"] in (
                    "final_acceptance", "unknown_result", "result_unknown", "dispatch_result_unknown",
                    "rework_exhausted", "dependency_failed",
                )) or (status == "cancelling"):
                    needs_decision = status == "awaiting_review" or task["block_reason"] in (
                        "unknown_result", "result_unknown", "dispatch_result_unknown", "rework_exhausted",
                        "dependency_failed",
                    )
                    entry = {**item, "needs_user_decision": needs_decision,
                             "next_step": self._next_step(task)}
                    pending_approvals.append(entry)
                elif status == "failed":
                    failures.append({**item, "next_step": "adjust plan or start a new plan"})
                if status in ("needs_user", "cancelling") or task["block_reason"]:
                    if not any(b["task_id"] == task["task_id"] for b in blocked):
                        blocked.append({
                            **item, "needs_user_decision": bool(
                                status == "needs_user" or status == "cancelling"
                            ),
                            "next_step": self._next_step(task),
                            "last_attempt": task["current_attempt"],
                        })
                if status == "needs_user" and task["block_reason"] in ("dispatch_result_unknown", "result_unknown"):
                    # Also expose in failures summary? Keep the explicit block list.
                    pass
            executors = []
            for row in db.execute(
                "SELECT * FROM executors WHERE subject_id=? ORDER BY executor_id", (subject_id,)
            ).fetchall():
                public = registry.executor_public(
                    db, row, now=now, stale_after=self.stale_after, default_reserve=self.reserve_percent
                )
                public["adapter_connected"] = row["executor_id"] in self._adapters
                executors.append(public)
            pools = [
                {
                    "pool_id": r["pool_id"], "remaining_percent": r["remaining_percent"],
                    "reset_at": format_time(r["reset_at"]), "reserve_percent": r["reserve_percent"],
                    "slot_percent": r["slot_percent"], "source": r["source"],
                    "updated_at": format_time(r["updated_at"]),
                }
                for r in db.execute(
                    "SELECT * FROM quota_pools WHERE subject_id=? ORDER BY pool_id", (subject_id,)
                ).fetchall()
            ]
            queue_ordered = []
            for task in sorted(
                [t for t in tasks if t["status"] in ("queued", "rework")],
                key=lambda t: (-self._effective_priority(next(r for r in tasks_rows if r["task_id"] == t["task_id"]), now),
                               t["deadline"] or "9999", t["created_at"]),
            ):
                queue_ordered.append({
                    "task_id": task["task_id"], "title": task["title"], "status": task["status"],
                    "priority": task["priority"], "pinned_executor_id": task["pinned_executor_id"],
                    "deadline": task["deadline"], "attempts_count": task["attempts_count"],
                })
            todo = []
            for entry in pending_approvals:
                if entry["needs_user_decision"]:
                    todo.append({
                        "kind": "decision", "task_id": entry["task_id"], "status": entry["status"],
                        "block_reason": entry["block_reason"], "title": entry["title"],
                        "next_step": entry["next_step"],
                    })
            for entry in failures:
                todo.append({
                    "kind": "failed", "task_id": entry["task_id"], "block_reason": entry["block_reason"],
                    "title": entry["title"], "next_step": entry["next_step"],
                })
            result = {
                "contract_version": CONTRACT_VERSION,
                "generated_at": format_time(now),
                "subject_id": subject_id,
                "project_id": project_id,
                "counts": {
                    "total": len(tasks), "completed": len(completed), "queued": len(queue_ordered),
                    "running": sum(1 for t in tasks if t["status"] == "running"),
                    "awaiting_acceptance": sum(1 for t in tasks if t["status"] == "awaiting_acceptance"),
                    "cancelling": sum(1 for t in tasks if t["status"] == "cancelling"),
                    "awaiting_review": sum(1 for t in tasks if t["status"] == "awaiting_review"),
                    "rework": len(rework), "blocked": len(blocked), "failed": len(failures),
                    "needs_user_decision": sum(1 for t in todo if t["kind"] == "decision"),
                },
                "completed": [
                    {"task_id": t["task_id"], "title": t["title"], "completed_at": t["completed_at"],
                     "attempts_count": t["attempts_count"],
                     "evidence": (t["current_attempt"] or {}).get("result", {}).get("evidence", {})
                     if (t["current_attempt"] or {}).get("result") else None}
                    for t in completed
                ],
                "current": current,
                "queue": queue_ordered,
                "pending_approvals": pending_approvals,
                "rework": rework,
                "blocked": blocked,
                "failures": failures,
                "todo": todo,
                "executors": executors,
                "quota_pools": pools,
                "plans": [
                    {"plan_id": r["plan_id"], "goal": r["goal"], "project_id": r["project_id"],
                     "source": r["source"], "created_at": format_time(r["created_at"])}
                    for r in db.execute(
                        "SELECT * FROM plans WHERE subject_id=? ORDER BY created_at, rowid", (subject_id,)
                    ).fetchall()
                ],
                "adapter_stats": self.adapter_stats(),
            }
            return result

    def _next_step(self, task: dict[str, Any]) -> str:
        status = task["status"]
        block = task["block_reason"]
        if status == "awaiting_review":
            return "review the evidence (review_result pass/rework)"
        if block in ("dispatch_result_unknown", "result_unknown"):
            return "verify_unknown; if unrecoverable, retry_unknown with explicit risk acknowledgement"
        if block == "rework_exhausted":
            return "manual review: add a requirement or submit a new plan"
        if block == "dependency_failed":
            return "resolve the failed/cancelled dependency or start a new plan"
        if status == "cancelling":
            return "confirm_cancel with the executor; late results do not change the cancelled state"
        return "inspect task details"

    def export_matrix_contract_example(self, subject_id: str) -> dict[str, Any]:
        """Stable query contract for Matrix consumers (shape only, no data leak).

        ``subject_id`` is accepted for API symmetry; the returned template uses
        ``None`` placeholders and never reads project rows, paths or secrets.
        """
        counts = {
            "total": 0, "completed": 0, "queued": 0, "running": 0,
            "awaiting_acceptance": 0, "cancelling": 0, "awaiting_review": 0,
            "rework": 0, "blocked": 0, "failed": 0, "needs_user_decision": 0,
        }
        return {
            "contract_version": CONTRACT_VERSION,
            "required_fields": [
                "contract_version", "generated_at", "subject_id", "project_id",
                "counts", "completed", "current", "queue", "pending_approvals", "rework",
                "blocked", "failures", "todo", "executors", "quota_pools", "plans",
                "adapter_stats",
            ],
            "counts_fields": list(counts),
            "template": {
                "contract_version": CONTRACT_VERSION,
                "generated_at": None,
                "subject_id": None,
                "project_id": None,
                "counts": counts,
                "completed": [],
                "current": [],
                "queue": [],
                "pending_approvals": [],
                "rework": [],
                "blocked": [],
                "failures": [],
                "todo": [],
                "executors": [],
                "quota_pools": [],
                "plans": [],
                "adapter_stats": {},
            },
            "redaction": "synthetic identifiers only; no credentials, tokens, host paths or raw chat text",
        }
