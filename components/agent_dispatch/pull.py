"""Durable local pull transport. Only the trusted operator bridge opens the dispatch DB."""

from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import closing, contextmanager

from .errors import AdapterError
from .models import digest_value, require_id

_TABLE = """CREATE TABLE IF NOT EXISTS pull_jobs(
    attempt_id TEXT PRIMARY KEY REFERENCES attempts(attempt_id),
    job_id TEXT UNIQUE NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('queued','running','cancelled','succeeded','failed')),
    claim_digest TEXT,
    result TEXT,
    updated_at REAL NOT NULL
)"""
_READ = """SELECT j.*, a.subject_id, a.executor_id, a.project_id, a.idempotency_key,
    a.task_id, a.payload_digest, a.status AS phase, a.submitted_at, a.job_id AS acknowledged,
    a.cancel_requested AS cancelling, a.attempt_no, t.attempts_count, t.cancel_requested,
    t.deadline, t.timeout_seconds, t.status AS task_state
    FROM pull_jobs j JOIN attempts a USING(attempt_id) JOIN tasks t ON t.task_id=a.task_id
    WHERE a.subject_id=? AND a.executor_id=? AND a.project_id=?"""
_ACTIVE = ("running", "awaiting_acceptance")


class PullAdapter:
    transport_kind = "pull"

    def __init__(self, service, subject, executor, project):
        self.service = service
        self.scope = tuple(require_id(x, "scope") for x in (subject, executor, project))
        with self._tx() as db:
            db.execute(_TABLE)

    @contextmanager
    def _tx(self):
        try:
            with closing(self.service._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        except sqlite3.Error as exc:
            raise AdapterError("pull store unavailable") from exc

    def _executor(self, executor):
        if executor != self.scope[1]:
            raise AdapterError("wrong executor")

    def _profile(self, db):
        return db.execute(
            "SELECT * FROM executors WHERE subject_id=? AND executor_id=?", self.scope[:2]
        ).fetchone()

    def capabilities(self, executor_id):
        self._executor(executor_id)
        with self._tx() as db:
            profile = self._profile(db)
            if not profile:
                raise AdapterError("executor missing")
            return {k: json.loads(profile[k]) for k in ("capabilities", "tools")}

    def health(self, executor_id):
        self._executor(executor_id)
        with self._tx() as db:
            profile = self._profile(db)
            return {"online": bool(profile and profile["online_state"] == "online")}

    def available_for(self, db, task, executor):
        profile = self._profile(db)
        if executor != self.scope[1] or not profile or profile["adapter_kind"] != "pull":
            return False
        if "manual_review" not in json.loads(task["acceptance_rules"]):
            return False
        return (task["subject_id"], task["project_id"]) == (self.scope[0], self.scope[2])

    def _get(self, db, job_id):
        row = db.execute(_READ + " AND j.job_id=?", (*self.scope, job_id)).fetchone()
        if row is None:
            raise AdapterError("unknown job")
        return row

    @staticmethod
    def _ack(row):
        return {
            "accepted": True,
            "state": "running",
            **{k: row[k] for k in ("executor_id", "attempt_id", "idempotency_key", "job_id")},
        }

    def submit(self, request):
        self._executor(request["executor_id"])
        with self._tx() as db:
            row = db.execute(
                """SELECT * FROM attempts WHERE subject_id=? AND executor_id=?
                AND project_id=? AND attempt_id=? AND idempotency_key=? AND attempt_no=?""",
                (
                    *self.scope,
                    request["attempt_id"],
                    request["idempotency_key"],
                    request["attempt_no"],
                ),
            ).fetchone()
            if not row or row["payload_digest"] != digest_value(request["task"]):
                raise AdapterError("submission mismatch")
            existing = db.execute(
                _READ + " AND j.attempt_id=?", (*self.scope, row["attempt_id"])
            ).fetchone()
            if existing:
                return self._ack(existing)
            if row["status"] != "dispatching" or row["cancel_requested"]:
                raise AdapterError("inactive submission")
            job = secrets.token_hex(16)
            db.execute(
                "INSERT INTO pull_jobs VALUES(?,?,'queued',NULL,NULL,?)",
                (row["attempt_id"], job, self.service.now()),
            )
            return self._ack(self._get(db, job))

    def lookup_receipt(self, executor_id, key, attempt_id):
        self._executor(executor_id)
        with self._tx() as db:
            row = db.execute(
                _READ + " AND a.idempotency_key=? AND j.attempt_id=?",
                (*self.scope, key, attempt_id),
            ).fetchone()
            if not row:
                raise AdapterError("receipt not found")
            return self._ack(row)

    def _blocked(self, db, row):
        if (
            row["cancelling"]
            or row["cancel_requested"]
            or row["phase"] not in _ACTIVE
            or row["task_state"] not in _ACTIVE
            or row["attempts_count"] != row["attempt_no"]
            or row["acknowledged"] != row["job_id"]
            or row["submitted_at"] is None
        ):
            return "inactive"
        now = self.service.now()
        if (row["deadline"] is not None and now >= row["deadline"]) or now >= row[
            "submitted_at"
        ] + row["timeout_seconds"]:
            return "expired"
        profile = self._profile(db)
        if (
            not profile
            or profile["adapter_kind"] != "pull"
            or profile["online_state"] != "online"
            or self.scope[2] not in json.loads(profile["authorized_projects"])
        ):
            return "revoked"
        task = db.execute("SELECT * FROM tasks WHERE task_id=?", (row["task_id"],)).fetchone()
        if "manual_review" not in json.loads(task["acceptance_rules"]):
            return "changed"
        if row["state"] == "queued" and (
            profile["heartbeat_at"] is None
            or not -5 <= now - profile["heartbeat_at"] <= self.service.stale_after
        ):
            return "stale"
        if digest_value(self.service._minimal_payload(task)) != row["payload_digest"]:
            return "changed"
        return None

    def claim(self, *, accept=None, attempt=None):
        with self._tx() as db:
            rows = db.execute(_READ + " AND j.state='queued' ORDER BY j.rowid", self.scope)
            for row in rows:
                if attempt is not None and row["attempt_id"] != attempt:
                    continue
                if self._blocked(db, row):
                    continue
                task = db.execute(
                    "SELECT * FROM tasks WHERE task_id=?", (row["task_id"],)
                ).fetchone()
                payload = self.service._minimal_payload(task)
                if accept is not None and not accept(payload):
                    continue
                token = secrets.token_hex(32)
                db.execute(
                    "UPDATE pull_jobs SET state='running',claim_digest=?,updated_at=? WHERE job_id=?",
                    (digest_value(token), self.service.now(), row["job_id"]),
                )
                return {
                    "claimed": True,
                    "job_id": row["job_id"],
                    "token": token,
                    "task": payload,
                    "attempt_id": row["attempt_id"],
                    "project_id": self.scope[2],
                }
            return {"claimed": False}

    def worker(self, action, job_id, token, report=None):
        with self._tx() as db:
            row = self._get(db, require_id(job_id, "job_id"))
            if not isinstance(token, str) or not secrets.compare_digest(
                row["claim_digest"] or "", digest_value(token)
            ):
                raise AdapterError("invalid claim")
            blocked = self._blocked(db, row)
            if action == "check":
                return {"state": row["state"], "stop": bool(blocked or row["state"] != "running")}
            if action == "stopped":
                if not row["cancel_requested"] or row["state"] not in ("running", "cancelled"):
                    raise AdapterError("stop not requested")
                state, body = "cancelled", None
            elif action == "finish":
                if not isinstance(report, dict) or set(report) - {
                    "status",
                    "summary",
                    "files",
                    "tests",
                    "commit_sha",
                    "pr_url",
                    "failure_reason",
                    "duration_ms",
                    "artifacts",
                }:
                    raise AdapterError("invalid report fields")
                clean = self.service._sanitize_report(report)
                body = json.dumps(clean, sort_keys=True, allow_nan=False)
                state = clean["status"]
                if row["state"] == state and row["result"] == body:
                    return {"state": state, "duplicate": True}
                if blocked or row["state"] != "running":
                    raise AdapterError("job no longer active")
            else:
                raise AdapterError("invalid worker operation")
            db.execute(
                "UPDATE pull_jobs SET state=?,result=?,updated_at=? WHERE job_id=?",
                (state, body, self.service.now(), job_id),
            )
            return {"state": state}

    def abandon(self, job_id, token):
        """Invalidate a lost claim without claiming that execution stopped."""
        with self._tx() as db:
            row = self._get(db, require_id(job_id, "job_id"))
            if (
                row["state"] != "running"
                or not isinstance(token, str)
                or not secrets.compare_digest(row["claim_digest"] or "", digest_value(token))
            ):
                raise AdapterError("inactive claim")
            # No new schema or retry path. A running job with no live capability
            # is permanently uncertain. Keep its external slot unresolved.
            db.execute(
                "UPDATE pull_jobs SET claim_digest=NULL,updated_at=? WHERE job_id=?",
                (self.service.now(), job_id),
            )

    def status(self, executor_id, job_id):
        self._executor(executor_id)
        with self._tx() as db:
            row = self._get(db, job_id)
            state = row["state"]
            if state == "running" and row["claim_digest"] is None:
                state = "unknown"
            if (
                state in ("queued", "running")
                and self._blocked(db, row)
                and row["phase"] != "cancelling"
            ):
                state = "unknown"
            return {"job_id": job_id, "state": state}

    def result(self, executor_id, job_id):
        self._executor(executor_id)
        with self._tx() as db:
            row = self._get(db, job_id)
            if row["result"] is None:
                raise AdapterError("result unavailable")
            return json.loads(row["result"])

    def cancel(self, executor_id, job_id):
        self._executor(executor_id)
        with self._tx() as db:
            row = self._get(db, job_id)
            if row["phase"] != "cancelling" and not row["cancel_requested"]:
                raise AdapterError("cancel not requested")
            state = row["state"]
            if state == "queued":
                state = "cancelled"
                db.execute(
                    "UPDATE pull_jobs SET state=?,updated_at=? WHERE job_id=?",
                    (state, self.service.now(), job_id),
                )
            return {"job_id": job_id, "state": state, "confirmed": state == "cancelled"}
