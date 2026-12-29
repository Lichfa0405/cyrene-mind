"""Single-project, human-reviewed work orders. No model or process launch here."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .errors import AuthorizationError, ConflictError, TaskStateError, ValidationError
from .models import digest_value, require_id, require_text
from .service import AgentDispatchService
from .store import SCHEMA_VERSION

PROFILES = {
    "text_review": ["summary_present", "manual_review"],
    "python_syntax": ["summary_present", "tests_passed", "manual_review"],
}
_EDITABLE = ("queued", "paused", "rework")
_ACTOR = "matrix-operator"
_MARKER = "matrix-b03-"
_OWNED = """FROM tasks t JOIN plans p ON p.plan_id=t.plan_id
 WHERE t.subject_id COLLATE BINARY=? AND t.project_id COLLATE BINARY=?
 AND p.subject_id COLLATE BINARY=t.subject_id AND p.project_id COLLATE BINARY=t.project_id
 AND p.idempotency_key GLOB 'matrix-b03-*' AND p.source='user'
 AND EXISTS(SELECT 1 FROM audit_events e WHERE e.task_id=t.task_id
   AND e.subject_id=t.subject_id AND e.project_id=t.project_id AND e.event='matrix_order_created')
 AND t.local_key='order' AND t.parent_task_id IS NULL
 AND NOT EXISTS(SELECT 1 FROM tasks c WHERE c.parent_task_id=t.task_id
                OR (c.plan_id=t.plan_id AND c.task_id!=t.task_id))
 AND NOT EXISTS(SELECT 1 FROM task_dependencies d WHERE d.task_id=t.task_id OR d.depends_on_task_id=t.task_id)"""


def _items(value):
    values = json.loads(value)
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValidationError("malformed list")
    return values


def _actions(row, attempt, profile):
    state = row["status"]
    if row["cancel_requested"]:
        return []
    if state in _EDITABLE:
        ops = ["resume" if state == "paused" else "pause", "assign", "cancel"]
        if profile == "text_review":
            ops.append("append")
        return ops
    if state == "running" and attempt and attempt["status"] == "running":
        return ["cancel"]
    if (
        state == "awaiting_review"
        and attempt
        and attempt["status"] == "awaiting_review"
        and attempt["requirement_version"] == row["requirement_version"]
        and attempt["result_json"]
    ):
        return ["approve", "rework"]
    return []


class ProjectDesk:
    """Trusted host API. The host maps internal IDs to session handles and guards commits."""

    def __init__(self, path, subject, project):
        self.path = Path(path).absolute()
        self.scope = (require_id(subject, "subject"), require_id(project, "project"))
        if not self.path.is_file() or self.path.is_symlink():
            raise AuthorizationError("existing regular dispatch store required")
        self.identity = self._identity()
        with closing(self.connect()) as db:
            if (
                db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
                != SCHEMA_VERSION
            ):
                raise ValidationError("wrong schema")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if (
                not {
                    "plans",
                    "tasks",
                    "executors",
                    "attempts",
                    "audit_events",
                    "task_dependencies",
                    "result_receipts",
                }
                <= tables
            ):
                raise ValidationError("incomplete schema")
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type IN ('view','trigger')"
            ).fetchone():
                raise ValidationError("unexpected schema")

    def _identity(self):
        st = self.path.stat()
        return st.st_dev, st.st_ino

    def current(self):
        return not self.path.is_symlink() and self._identity() == self.identity

    def connect(self, write=False):
        if not self.current():
            raise AuthorizationError("store changed")
        db = sqlite3.connect(
            self.path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
            uri=True,
            timeout=3,
            isolation_level=None,
        )
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        if not write:
            db.execute("PRAGMA query_only=ON")
        return db

    def _agents(self, db):
        subject, project = self.scope
        agents = {}
        for eid, projects, caps in db.execute(
            """SELECT executor_id,authorized_projects,capabilities
                FROM executors WHERE subject_id COLLATE BINARY=? AND adapter_kind='pull'
                ORDER BY executor_id""",
            (subject,),
        ):
            if project in _items(projects):
                supported = sorted(PROFILES.keys() & set(_items(caps)))
                if supported:
                    agents[require_id(eid, "executor")] = supported
        return agents

    def _inspect(self, db, task):
        row = db.execute(
            "SELECT t.* " + _OWNED + " AND t.task_id COLLATE BINARY=?", (*self.scope, task)
        ).fetchone()
        if row is None:
            raise AuthorizationError("order unavailable")
        caps = _items(row["required_capabilities"])
        if (
            len(caps) != 1
            or caps[0] not in PROFILES
            or _items(row["required_tools"])
            or _items(row["acceptance_rules"]) != PROFILES[caps[0]]
        ):
            raise AuthorizationError("unsupported order")
        attempt = db.execute(
            """SELECT attempt_id,status,result_json,requirement_version,executor_id
            FROM attempts WHERE subject_id COLLATE BINARY=? AND project_id COLLATE BINARY=?
            AND task_id=? AND attempt_no=?""",
            (*self.scope, task, row["attempts_count"]),
        ).fetchone()
        if row["status"] == "awaiting_review" and (
            not attempt
            or attempt["status"] != "awaiting_review"
            or not attempt["result_json"]
            or [attempt["executor_id"]] != _items(row["allowed_executors"])
            or attempt["requirement_version"] != row["requirement_version"]
        ):
            raise ConflictError("invalid review binding")
        report = (
            json.loads(attempt["result_json"])["report"]
            if attempt and attempt["result_json"]
            else {}
        )
        allowed = _items(row["allowed_executors"])
        if len(allowed) != 1 or row["pinned_executor_id"] not in (None, allowed[0]):
            raise ConflictError("assignment changed outside desk")
        return {
            "task": task,
            "title": row["title"],
            "description": row["description"],
            "profile": caps[0],
            "requirements": _items(row["additional_requirements"]),
            "state": row["status"],
            "attempt": row["attempts_count"],
            "executor": allowed[0],
            "version": digest_value([dict(row), dict(attempt) if attempt else None]),
            "actions": _actions(row, attempt, caps[0]),
            "summary": report.get("summary", ""),
            "tests": report.get("tests", []),
        }

    def inspect(self, task):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            return self._inspect(db, task)

    def listing(self, offset=0):
        if type(offset) is not int or not 0 <= offset <= 1000000:
            raise ValidationError("invalid offset")
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            rows = db.execute(
                "SELECT t.task_id,t.title,t.status "
                + _OWNED
                + " ORDER BY (t.status='awaiting_review') DESC,t.updated_at DESC,t.task_id LIMIT 101 OFFSET ?",
                (*self.scope, offset),
            ).fetchall()
            return {
                "agents": self._agents(db),
                "orders": [dict(r) for r in rows[:100]],
                "more": len(rows) > 100,
            }

    def apply(
        self,
        op,
        *,
        authorized,
        task=None,
        version=None,
        executor=None,
        profile=None,
        title=None,
        description=None,
        text=None,
        key=None,
    ):
        if not authorized():
            raise AuthorizationError("revoked")
        svc = _Scoped(self, op, authorized, task, version, executor, profile, text)
        subject, project = self.scope
        if op == "create":
            if (
                not isinstance(key, str)
                or not re.fullmatch("[a-f0-9]{32}", key)
                or not isinstance(profile, str)
                or profile not in PROFILES
            ):
                raise ValidationError("invalid creation request")
            title = require_text(title, "title", max_len=120)
            plan = {
                "project_id": project,
                "goal": title,
                "tasks": [
                    {
                        "key": "order",
                        "title": title,
                        "description": require_text(description, "description"),
                        "required_capabilities": [profile],
                        "required_tools": [],
                        "acceptance_rules": PROFILES[profile],
                        "allowed_executors": [require_id(executor, "executor")],
                    }
                ],
            }
            svc.order_key = _MARKER + key
            receipt = svc.submit_plan(subject, plan, idempotency_key=_MARKER + key, actor=_ACTOR)
            return {"task": receipt["tasks"][0]["task_id"], "replayed": receipt["replayed"]}
        require_id(task, "task")
        if op in ("pause", "resume", "cancel"):
            {"pause": svc.pause_task, "resume": svc.resume_task, "cancel": svc.cancel_task}[op](
                subject, task, actor=_ACTOR
            )
        elif op == "append":
            svc.add_requirement(subject, task, text, actor=_ACTOR)
        elif op == "assign":
            svc.assign_executor(subject, task, require_id(executor, "executor"), actor=_ACTOR)
        elif op in ("approve", "rework"):
            notes = require_text(text, "notes", max_len=2000) if op == "rework" else ""
            svc.review_result(
                subject,
                task,
                decision="pass" if op == "approve" else "rework",
                reviewer=_ACTOR,
                notes=notes,
            )
        else:
            raise ValidationError("unknown operation")
        return {"task": task, "replayed": False}


class _Scoped(AgentDispatchService):
    """Per-command instance. Reuse B00 transitions and B01 cooperative cancellation."""

    def __init__(self, desk, op, authorized, task, version, executor, profile, text):
        self.desk, self.op, self.authorized = desk, op, authorized
        self.task, self.version, self.executor, self.profile, self.text = (
            task,
            version,
            executor,
            profile,
            text,
        )
        super().__init__(str(desk.path))

    def _initialize_store(self):
        # ProjectDesk has already checked the schema. Never create or migrate.
        pass

    def _connect(self):
        return self.desk.connect(write=True)

    def _known_executors(self, db):
        subject, project = self.desk.scope
        return {
            e: {"subject_id": subject, "authorized_projects": [project]}
            for e in self.desk._agents(db)
        }

    def _refresh_tasks(self, db, subject_id, now):
        # Independent orders have no dependencies. Other projects belong to the scheduler.
        pass

    def _begin_change(self, db):
        super()._begin_change(db)
        if not self.authorized():
            raise AuthorizationError("revoked")
        if self.op != "create":
            current = self.desk._inspect(db, self.task)
            if current["version"] != self.version:
                raise ConflictError("stale order")
            if self.op not in current["actions"]:
                raise TaskStateError("invalid transition")
            self.profile = current["profile"]
        if self.op in ("create", "assign"):
            if self.profile not in self.desk._agents(db).get(self.executor, []):
                raise AuthorizationError("executor unavailable")
        if self.op == "assign":
            db.execute(
                "UPDATE tasks SET allowed_executors=? WHERE task_id=?",
                (json.dumps([self.executor]), self.task),
            )
        if (
            self.op == "rework"
            and self.profile == "text_review"
            and current["attempt"] < self.max_attempts
        ):
            reqs = current["requirements"]
            if len(reqs) >= 64:
                raise ValidationError("too many requirements")
            db.execute(
                """UPDATE tasks SET additional_requirements=?,requirement_version=requirement_version+1
                       WHERE task_id=?""",
                (json.dumps([*reqs, self.text]), self.task),
            )

    def _commit_change(self, db):
        if self.op == "create":
            subject, project = self.desk.scope
            task = db.execute(
                """SELECT t.task_id FROM tasks t JOIN plans p ON p.plan_id=t.plan_id
                 WHERE p.subject_id=? AND p.project_id=? AND p.idempotency_key=?""",
                (subject, project, self.order_key),
            ).fetchone()[0]
            self._audit(
                db,
                self.now(),
                subject_id=subject,
                project_id=project,
                task_id=task,
                actor=_ACTOR,
                event="matrix_order_created",
            )
        if (
            self.op == "cancel"
            and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pull_jobs'"
            ).fetchone()
        ):
            # Only unclaimed work may stop here. A running worker must acknowledge.
            db.execute(
                """UPDATE pull_jobs SET state='cancelled',updated_at=? WHERE state='queued'
                       AND attempt_id IN (SELECT attempt_id FROM attempts WHERE task_id=?
                       AND status='cancelling' AND cancel_requested=1)""",
                (self.now(), self.task),
            )
        if not self.authorized() or not self.desk.current():
            raise AuthorizationError("revoked")
        super()._commit_change(db)

    def _request_external_cancel(self, subject_id, info, actor):
        # The committed cancellation flag is the worker's stop signal.
        return {"confirmed": False}
