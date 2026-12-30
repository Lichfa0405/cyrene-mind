"""B00/B01 metadata only. Never construct a dispatch service from Matrix."""

from __future__ import annotations

import hashlib
import json
import re
import time
from contextlib import closing
from datetime import UTC, datetime

STATES = {
    "queue": ("queued", "blocked", "paused", "waiting", "planned"),
    "active": ("running", "awaiting_acceptance", "cancelling", "dispatching"),
    "review": ("awaiting_review",),
    "attention": ("unknown", "needs_user", "failed", "rework"),
    "closed": ("completed", "cancelled"),
}
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
KINDS = ("pull", "synthetic", "manual_handoff", "fixed_script", "loopback_http")
LIMIT = 40


def _tag(key, kind, value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("invalid identifier")
    return hashlib.blake2s((kind + value).encode(), key=key, digest_size=5).hexdigest()


def _when(t):
    if type(t) in (int, float) and 0 <= t <= 253402300799:
        return datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")
    return None


def _scope(a):
    settings = json.loads(a.prod_config.read_text(encoding="utf-8"))
    if (
        settings.get("owner_user_id") != a.owner
        or settings.get("matrix_dispatch") != a.dispatch_scope
    ):
        raise ValueError("configuration changed")
    if "matrix_dispatch" not in settings:
        if a.dispatch_configured:
            raise ValueError("configuration removed")
        return None
    spec = settings["matrix_dispatch"]
    if not isinstance(spec, dict) or set(spec) != {"owner_user_id", "subject_id", "project_id"}:
        raise ValueError("invalid mapping")
    if spec["owner_user_id"] != a.owner:
        raise ValueError("mapping mismatch")
    pair = spec["subject_id"], spec["project_id"]
    if not all(isinstance(v, str) and ID.fullmatch(v) for v in pair):
        raise ValueError("invalid scope")
    return pair


def _agents(db, subject, project, key, now):
    agents = {}
    rows = db.execute(
        """SELECT executor_id,authorized_projects,adapter_kind,online_state,
                  heartbeat_at,max_concurrency FROM executors
           WHERE typeof(subject_id)='text' AND subject_id COLLATE BINARY=?
           ORDER BY executor_id COLLATE BINARY LIMIT 1025""",
        (subject,),
    ).fetchall()
    if len(rows) > 1024:
        raise ValueError("executor scope too large")
    for eid, projects, kind, state, heartbeat, slots in rows:
        allowed = json.loads(projects)
        if not isinstance(allowed, list) or not all(isinstance(p, str) for p in allowed):
            raise ValueError("invalid projects")
        if project not in allowed:
            continue
        if len(agents) >= 128 or eid in agents:
            raise ValueError("invalid executor set")
        if state == "online":
            if not _when(heartbeat) or not -5 <= now - heartbeat <= 120:
                state = "stale"
        elif state != "offline":
            state = "other"
        agents[eid] = {
            "tag": _tag(key, "executor", eid),
            "kind": kind if kind in KINDS else "other",
            "state": state,
            "heartbeat": _when(heartbeat),
            "slots": slots if type(slots) is int and 1 <= slots <= 64 else None,
        }
    return agents


def _tasks(db, scope, key, agents):
    # Exact text comparisons even for legacy case-insensitive fixtures.
    where = """typeof(t.subject_id)='text' AND t.subject_id COLLATE BINARY=?
        AND typeof(t.project_id)='text' AND t.project_id COLLATE BINARY=?"""
    counts = {k: 0 for k in STATES}
    groups = {k: [] for k in STATES}
    for state, n in db.execute(
        f"SELECT t.status,COUNT(*) FROM tasks t WHERE {where} GROUP BY t.status COLLATE BINARY",
        scope,
    ):
        group = next((k for k, v in STATES.items() if state in v), "attention")
        counts[group] += n
    pull = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pull_jobs'"
    ).fetchone()
    pull_field = "p.state" if pull else "NULL"
    link = (
        """LEFT JOIN pull_jobs p ON p.attempt_id COLLATE BINARY=a.attempt_id
              AND p.job_id COLLATE BINARY=a.job_id"""
        if pull
        else ""
    )
    for group, states in STATES.items():
        if not counts[group]:
            continue
        if group == "attention":
            states = tuple(s for k, items in STATES.items() if k != group for s in items)
        op = "NOT IN" if group == "attention" else "IN"
        marks = ",".join("?" for _ in states)
        rows = db.execute(
            f"""SELECT t.task_id,t.status,t.updated_at,t.attempts_count,
                a.executor_id,a.status,{pull_field},
                EXISTS(SELECT 1 FROM result_receipts r
                  WHERE r.attempt_id COLLATE BINARY=a.attempt_id
                    AND r.subject_id COLLATE BINARY=t.subject_id
                    AND r.task_id COLLATE BINARY=t.task_id AND r.accepted=1)
            FROM tasks t LEFT JOIN attempts a ON a.task_id COLLATE BINARY=t.task_id
                AND a.subject_id COLLATE BINARY=t.subject_id
                AND a.project_id COLLATE BINARY=t.project_id AND a.attempt_no=t.attempts_count
            {link} WHERE {where} AND coalesce(t.status,'') COLLATE BINARY {op} ({marks})
            ORDER BY t.updated_at DESC,t.task_id COLLATE BINARY LIMIT ?""",
            (*scope, *states, LIMIT),
        )
        for task, state, ts, n, eid, phase, transport, received in rows:
            if state not in STATES[group]:
                state = "other"
            elif state == "needs_user" and phase == "unknown":
                state = "unknown"
            groups[group].append(
                {
                    "tag": _tag(key, "task", task),
                    "state": state,
                    "updated": _when(ts),
                    "attempt": n if type(n) is int and 0 <= n <= 3 else None,
                    "agent": agents.get(eid, {}).get("tag"),
                    "received": bool(received),
                    "delivery": transport
                    if transport in ("queued", "running", "cancelled", "succeeded", "failed")
                    else None,
                }
            )
    return counts, groups


def activity(a):
    scope = _scope(a)
    result = {"ok": True, "read_only": True, "demo": a.dispatch_demo, "status": "not_configured"}
    if not scope:
        return result
    now = time.time()
    desk = getattr(a, "order_desk", None)
    if desk and not desk.current():
        raise ValueError("desk changed")
    result["management"] = bool(desk)
    with closing(a._connect(desk.api.path if desk else "agent_dispatch.db", "dispatch")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        tables = dict(
            db.execute("SELECT name,type FROM sqlite_master WHERE type IN ('table','view')")
        )
        if (
            not {"meta", "tasks", "attempts", "executors", "result_receipts"} <= tables.keys()
            or "view" in tables.values()
        ):
            raise ValueError("unsupported schema")
        if db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchall() != [("1",)]:
            raise ValueError("unsupported dispatch schema")
        agents = _agents(db, *scope, a.dispatch_key, now)
        counts, groups = _tasks(db, scope, a.dispatch_key, agents)
    if _scope(a) != scope or (desk and not desk.current()):
        raise ValueError("scope changed")
    return {
        **result,
        "status": "available",
        "generated_at": _when(now),
        "agents": list(agents.values()),
        "counts": counts,
        "groups": groups,
    }
