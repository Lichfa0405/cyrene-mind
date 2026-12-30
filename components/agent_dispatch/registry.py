"""Executor registry, quota pools and deterministic selection.

Selection order is fixed: project authorization -> capabilities -> tools ->
online/heartbeat -> concurrency -> quota (including shared pools) -> adapter
availability -> deterministic ranking. Every elimination carries readable
reason codes and details.
"""
from __future__ import annotations

import json
import math
from typing import Any

from .errors import NotFoundError, ValidationError
from .models import (
    format_time,
    parse_time,
    require_id,
    require_int,
    require_number,
    require_string_list,
    require_text,
)
from .store import ACTIVE_ATTEMPT_STATUSES

ONLINE_STATES = ("online", "offline", "unknown")
# UNKNOWN jobs may still be running, even after a scheduler restart.
CAPACITY_STATUSES = (*ACTIVE_ATTEMPT_STATUSES, "unknown")
ACTIVE_PLACEHOLDERS = ",".join("?" for _ in CAPACITY_STATUSES)


def _loads(raw: str) -> Any:
    return json.loads(raw)


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValidationError(f"{field} must be a boolean")
    return value


def register_executor(db, subject_id: str, spec: dict[str, Any], now: float) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValidationError("executor spec must be an object")
    allowed = {
        "executor_id", "platform", "model", "capabilities", "tools", "authorized_projects",
        "max_concurrency", "online_state", "heartbeat_at", "quota_pool_id", "remaining_percent",
        "reset_at", "reserve_percent", "source", "adapter_kind",
    }
    unknown = sorted(set(spec) - allowed)
    if unknown:
        raise ValidationError(f"executor spec: unknown field(s): {', '.join(unknown)}")
    executor_id = require_id(spec.get("executor_id"), "executor_id")
    platform = require_text(spec.get("platform", "synthetic"), "platform", max_len=120)
    model = require_text(spec.get("model", "synthetic-model"), "model", max_len=120)
    capabilities = require_string_list(spec.get("capabilities", ["text"]), "capabilities")
    tools = require_string_list(spec.get("tools", []), "tools")
    projects = require_string_list(spec.get("authorized_projects", []), "authorized_projects")
    for project in projects:
        require_id(project, "authorized_projects[]")
    max_concurrency = require_int(spec.get("max_concurrency", 1), "max_concurrency", minimum=1, maximum=64)
    online_state = spec.get("online_state", "unknown")
    if online_state not in ONLINE_STATES:
        raise ValidationError(f"online_state must be one of {ONLINE_STATES}")
    heartbeat_at = parse_time(spec.get("heartbeat_at"), "heartbeat_at")
    if heartbeat_at is None and online_state == "online":
        heartbeat_at = now
    quota_pool_id = spec.get("quota_pool_id")
    if quota_pool_id is not None:
        quota_pool_id = require_id(quota_pool_id, "quota_pool_id")
        row = db.execute(
            "SELECT 1 FROM quota_pools WHERE subject_id=? AND pool_id=?", (subject_id, quota_pool_id)
        ).fetchone()
        if row is None:
            raise ValidationError(f"quota_pool_id '{quota_pool_id}' is not registered for this subject")
    remaining = spec.get("remaining_percent")
    if remaining is not None:
        remaining = require_number(remaining, "remaining_percent", minimum=0.0, maximum=100.0)
    reset_at = parse_time(spec.get("reset_at"), "reset_at")
    reserve = spec.get("reserve_percent")
    if reserve is not None:
        reserve = require_number(reserve, "reserve_percent", minimum=0.0, maximum=100.0)
    source = require_text(spec.get("source", "manual"), "source", max_len=40)
    adapter_kind = require_text(spec.get("adapter_kind", ""), "adapter_kind", allow_empty=True, max_len=40)
    db.execute(
        """INSERT INTO executors(subject_id, executor_id, platform, model, capabilities, tools,
               authorized_projects, max_concurrency, online_state, heartbeat_at, quota_pool_id,
               remaining_percent, reset_at, reserve_percent, source, updated_at, adapter_kind)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(subject_id, executor_id) DO UPDATE SET
               platform=excluded.platform, model=excluded.model, capabilities=excluded.capabilities,
               tools=excluded.tools, authorized_projects=excluded.authorized_projects,
               max_concurrency=excluded.max_concurrency, online_state=excluded.online_state,
               heartbeat_at=excluded.heartbeat_at, quota_pool_id=excluded.quota_pool_id,
               remaining_percent=excluded.remaining_percent, reset_at=excluded.reset_at,
               reserve_percent=excluded.reserve_percent, source=excluded.source,
               updated_at=excluded.updated_at, adapter_kind=excluded.adapter_kind""",
        (
            subject_id, executor_id, platform, model, _dumps(capabilities), _dumps(tools),
            _dumps(projects), max_concurrency, online_state, heartbeat_at, quota_pool_id,
            remaining, reset_at, reserve, source, now, adapter_kind,
        ),
    )
    return {
        "executor_id": executor_id, "subject_id": subject_id, "platform": platform,
        "model": model, "capabilities": capabilities, "tools": tools,
        "authorized_projects": projects, "max_concurrency": max_concurrency,
        "online_state": online_state, "heartbeat_at": format_time(heartbeat_at),
        "quota_pool_id": quota_pool_id, "remaining_percent": remaining,
        "reset_at": format_time(reset_at), "reserve_percent": reserve,
        "source": source, "adapter_kind": adapter_kind, "updated_at": format_time(now),
    }


def register_quota_pool(db, subject_id: str, spec: dict[str, Any], now: float) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValidationError("quota pool spec must be an object")
    allowed = {"pool_id", "remaining_percent", "reset_at", "reserve_percent", "slot_percent", "source"}
    unknown = sorted(set(spec) - allowed)
    if unknown:
        raise ValidationError(f"quota pool spec: unknown field(s): {', '.join(unknown)}")
    pool_id = require_id(spec.get("pool_id"), "pool_id")
    remaining = spec.get("remaining_percent")
    if remaining is not None:
        remaining = require_number(remaining, "remaining_percent", minimum=0.0, maximum=100.0)
    reset_at = parse_time(spec.get("reset_at"), "reset_at")
    reserve = require_number(spec.get("reserve_percent", 10.0), "reserve_percent", minimum=0.0, maximum=100.0)
    slot = require_number(spec.get("slot_percent", 1.0), "slot_percent", minimum=0.01, maximum=100.0)
    source = require_text(spec.get("source", "manual"), "source", max_len=40)
    db.execute(
        """INSERT INTO quota_pools(subject_id, pool_id, remaining_percent, reset_at, reserve_percent,
               slot_percent, source, updated_at) VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(subject_id, pool_id) DO UPDATE SET
               remaining_percent=excluded.remaining_percent, reset_at=excluded.reset_at,
               reserve_percent=excluded.reserve_percent, slot_percent=excluded.slot_percent,
               source=excluded.source, updated_at=excluded.updated_at""",
        (subject_id, pool_id, remaining, reset_at, reserve, slot, source, now),
    )
    return {
        "pool_id": pool_id, "subject_id": subject_id, "remaining_percent": remaining,
        "reset_at": format_time(reset_at), "reserve_percent": reserve,
        "slot_percent": slot, "source": source, "updated_at": format_time(now),
    }


def report_quota(
    db,
    subject_id: str,
    *,
    executor_id: str | None = None,
    pool_id: str | None = None,
    remaining_percent: Any,
    reset_at: Any,
    reserve_percent: Any = None,
    slot_percent: Any = None,
    source: str = "manual",
    now: float,
) -> dict[str, Any]:
    if (executor_id is None) == (pool_id is None):
        raise ValidationError("provide exactly one of executor_id or pool_id")
    if remaining_percent is not None:
        remaining_percent = require_number(remaining_percent, "remaining_percent", minimum=0.0, maximum=100.0)
    reset_at = parse_time(reset_at, "reset_at")
    source = require_text(source, "source", max_len=40)
    if pool_id is not None:
        pool_id = require_id(pool_id, "pool_id")
        row = db.execute(
            "SELECT * FROM quota_pools WHERE subject_id=? AND pool_id=?", (subject_id, pool_id)
        ).fetchone()
        if row is None:
            raise NotFoundError("quota pool not found")
        reserve = row["reserve_percent"] if reserve_percent is None else require_number(
            reserve_percent, "reserve_percent", minimum=0.0, maximum=100.0
        )
        slot = row["slot_percent"] if slot_percent is None else require_number(
            slot_percent, "slot_percent", minimum=0.01, maximum=100.0
        )
        db.execute(
            """UPDATE quota_pools SET remaining_percent=?, reset_at=?, reserve_percent=?, slot_percent=?,
                   source=?, updated_at=? WHERE subject_id=? AND pool_id=?""",
            (remaining_percent, reset_at, reserve, slot, source, now, subject_id, pool_id),
        )
        return {"pool_id": pool_id, "remaining_percent": remaining_percent,
                "reset_at": format_time(reset_at), "reserve_percent": reserve,
                "slot_percent": slot, "source": source, "updated_at": format_time(now)}
    executor_id = require_id(executor_id, "executor_id")
    row = db.execute(
        "SELECT * FROM executors WHERE subject_id=? AND executor_id=?", (subject_id, executor_id)
    ).fetchone()
    if row is None:
        raise NotFoundError("executor not found")
    if row["quota_pool_id"]:
        raise ValidationError("executor uses a shared quota pool; report quota on the pool instead")
    reserve = row["reserve_percent"] if reserve_percent is None else require_number(
        reserve_percent, "reserve_percent", minimum=0.0, maximum=100.0
    )
    db.execute(
        """UPDATE executors SET remaining_percent=?, reset_at=?, reserve_percent=?, source=?, updated_at=?
           WHERE subject_id=? AND executor_id=?""",
        (remaining_percent, reset_at, reserve, source, now, subject_id, executor_id),
    )
    return {"executor_id": executor_id, "remaining_percent": remaining_percent,
            "reset_at": format_time(reset_at), "reserve_percent": reserve,
            "source": source, "updated_at": format_time(now)}


def set_online(
    db, subject_id: str, executor_id: str, online_state: str, heartbeat_at: float | None, now: float
) -> dict[str, Any]:
    executor_id = require_id(executor_id, "executor_id")
    if online_state not in ONLINE_STATES:
        raise ValidationError(f"online_state must be one of {ONLINE_STATES}")
    row = db.execute(
        "SELECT 1 FROM executors WHERE subject_id=? AND executor_id=?", (subject_id, executor_id)
    ).fetchone()
    if row is None:
        raise NotFoundError("executor not found")
    if heartbeat_at is None and online_state == "online":
        heartbeat_at = now
    db.execute(
        "UPDATE executors SET online_state=?, heartbeat_at=?, updated_at=? WHERE subject_id=? AND executor_id=?",
        (online_state, heartbeat_at, now, subject_id, executor_id),
    )
    return {"executor_id": executor_id, "online_state": online_state, "heartbeat_at": format_time(heartbeat_at)}


def _active_counts(db, subject_id: str) -> dict[str, int]:
    rows = db.execute(
        f"""SELECT executor_id, count(*) AS n FROM attempts
            WHERE subject_id=? AND status IN ({ACTIVE_PLACEHOLDERS}) GROUP BY executor_id""",
        (subject_id, *CAPACITY_STATUSES),
    ).fetchall()
    return {row["executor_id"]: int(row["n"]) for row in rows}


def _pool_allocations(db, subject_id: str) -> dict[str, float]:
    rows = db.execute(
        f"""SELECT quota_pool_id, sum(quota_slot_percent) AS used FROM attempts
            WHERE subject_id=? AND quota_pool_id IS NOT NULL AND status IN ({ACTIVE_PLACEHOLDERS})
            GROUP BY quota_pool_id""",
        (subject_id, *CAPACITY_STATUSES),
    ).fetchall()
    return {row["quota_pool_id"]: float(row["used"] or 0.0) for row in rows}


def _quota_assessment(
    row: Any, pool_row: Any | None, pool_allocated: float, now: float, default_reserve: float
) -> tuple[list[tuple[str, dict[str, Any]]], float | None, float]:
    """Return (reasons, usable_headroom, reserve_used)."""
    reasons: list[tuple[str, dict[str, Any]]] = []
    if row["quota_pool_id"]:
        if pool_row is None:
            return [("quota_pool_unknown", {"pool_id": row["quota_pool_id"]})], None, 0.0
        remaining = pool_row["remaining_percent"]
        reset_at = pool_row["reset_at"]
        reserve = float(pool_row["reserve_percent"])
        slot = float(pool_row["slot_percent"])
        allocated = pool_allocated
    else:
        remaining = row["remaining_percent"]
        reset_at = row["reset_at"]
        reserve = default_reserve if row["reserve_percent"] is None else float(row["reserve_percent"])
        slot = 0.0
        allocated = 0.0
    if remaining is None:
        reasons.append(("quota_unknown", {"remaining_percent": None}))
        return reasons, None, reserve
    remaining = float(remaining)
    if reset_at is not None and reset_at <= now:
        reasons.append(("quota_reset_recheck_required", {"reset_at": format_time(reset_at)}))
        return reasons, None, reserve
    if remaining <= 0:
        reasons.append(("quota_exhausted", {"remaining_percent": remaining}))
        return reasons, 0.0, reserve
    if remaining - reserve <= 0:
        reasons.append(("quota_reserve_only", {"remaining_percent": remaining, "reserve_percent": reserve}))
        return reasons, 0.0, reserve
    usable = remaining - reserve - allocated
    if row["quota_pool_id"] and usable < slot:
        reasons.append((
            "quota_pool_exhausted",
            {"remaining_percent": remaining, "reserve_percent": reserve,
             "allocated_percent": allocated, "slot_percent": slot},
        ))
        return reasons, usable, reserve
    return reasons, usable, reserve


def select_executor(
    db,
    subject_id: str,
    task: Any,
    *,
    adapters_available: set[str],
    now: float,
    stale_after: float,
    default_reserve: float,
) -> dict[str, Any]:
    """Evaluate all candidates and return selection + elimination reasons."""
    all_rows = db.execute(
        "SELECT * FROM executors WHERE subject_id=? ORDER BY executor_id", (subject_id,)
    ).fetchall()
    by_id = {row["executor_id"]: row for row in all_rows}
    active = _active_counts(db, subject_id)
    pool_alloc = _pool_allocations(db, subject_id)
    pinned = task["pinned_executor_id"]
    allowed = _loads(task["allowed_executors"])
    if pinned:
        candidate_ids = [pinned]
    elif allowed:
        candidate_ids = list(allowed)
    else:
        candidate_ids = [row["executor_id"] for row in all_rows]
    rejected: list[dict[str, Any]] = []
    ranked: list[dict[str, Any]] = []
    for executor_id in candidate_ids:
        row = by_id.get(executor_id)
        if row is None:
            rejected.append({"executor_id": executor_id, "reasons": ["executor_unknown"], "details": {}})
            continue
        reasons: list[tuple[str, dict[str, Any]]] = []
        projects = _loads(row["authorized_projects"])
        if task["project_id"] not in projects:
            reasons.append(("project_not_authorized", {"project_id": task["project_id"]}))
        capabilities = set(_loads(row["capabilities"]))
        tools = set(_loads(row["tools"]))
        missing_caps = sorted(set(_loads(task["required_capabilities"])) - capabilities)
        missing_tools = sorted(set(_loads(task["required_tools"])) - tools)
        if missing_caps:
            reasons.append(("missing_capabilities", {"missing": missing_caps}))
        if missing_tools:
            reasons.append(("missing_tools", {"missing": missing_tools}))
        if row["online_state"] == "offline":
            reasons.append(("executor_offline", {}))
        elif row["online_state"] == "unknown":
            reasons.append(("online_unknown", {}))
        else:
            heartbeat = row["heartbeat_at"]
            if heartbeat is None:
                reasons.append(("heartbeat_missing", {}))
            elif heartbeat - now > 5.0:
                reasons.append(("heartbeat_invalid_future", {"heartbeat_at": format_time(heartbeat)}))
            elif now - heartbeat > stale_after:
                reasons.append((
                    "heartbeat_stale",
                    {"heartbeat_at": format_time(heartbeat), "age_seconds": round(now - heartbeat, 3)},
                ))
        active_count = active.get(executor_id, 0)
        if active_count >= row["max_concurrency"]:
            reasons.append((
                "concurrency_full",
                {"active": active_count, "max_concurrency": row["max_concurrency"]},
            ))
        pool_row = None
        if row["quota_pool_id"]:
            pool_row = db.execute(
                "SELECT * FROM quota_pools WHERE subject_id=? AND pool_id=?",
                (subject_id, row["quota_pool_id"]),
            ).fetchone()
        quota_reasons, usable, reserve = _quota_assessment(
            row, pool_row, pool_alloc.get(row["quota_pool_id"], 0.0), now, default_reserve
        )
        reasons.extend(quota_reasons)
        if executor_id not in adapters_available:
            reasons.append(("adapter_unavailable", {}))
        if reasons:
            rejected.append({
                "executor_id": executor_id,
                "reasons": [code for code, _ in reasons],
                "details": {code: detail for code, detail in reasons},
            })
            continue
        reset_at = (pool_row["reset_at"] if pool_row else row["reset_at"])
        ranked.append({
            "executor_id": executor_id,
            "reasons": [],
            "active": active_count,
            "max_concurrency": row["max_concurrency"],
            "load_ratio": active_count / row["max_concurrency"],
            "usable_quota_percent": usable,
            "reset_at": reset_at,
            "quota_pool_id": row["quota_pool_id"],
            "quota_slot_percent": float(pool_row["slot_percent"]) if pool_row else 0.0,
            "reserve_percent": reserve,
        })
    ranked.sort(key=lambda item: (
        item["load_ratio"],
        -(item["usable_quota_percent"] if item["usable_quota_percent"] is not None else -1.0),
        item["reset_at"] if item["reset_at"] is not None else math.inf,
        item["executor_id"],
    ))
    for index, item in enumerate(ranked, start=1):
        item["rank"] = index
    return {
        "selected": ranked[0]["executor_id"] if ranked else None,
        "ranked": ranked,
        "rejected": rejected,
    }


def executor_public(db, row: Any, *, now: float, stale_after: float, default_reserve: float) -> dict[str, Any]:
    active = _active_counts(db, row["subject_id"]).get(row["executor_id"], 0)
    pool_row = None
    pool_used = 0.0
    if row["quota_pool_id"]:
        pool_row = db.execute(
            "SELECT * FROM quota_pools WHERE subject_id=? AND pool_id=?",
            (row["subject_id"], row["quota_pool_id"]),
        ).fetchone()
        pool_used = _pool_allocations(db, row["subject_id"]).get(row["quota_pool_id"], 0.0)
    reasons, usable, reserve = _quota_assessment(row, pool_row, pool_used, now, default_reserve)
    heartbeat = row["heartbeat_at"]
    fresh = (
        row["online_state"] == "online" and heartbeat is not None
        and heartbeat - now <= 5.0 and now - heartbeat <= stale_after
    )
    return {
        "executor_id": row["executor_id"],
        "platform": row["platform"],
        "model": row["model"],
        "capabilities": _loads(row["capabilities"]),
        "tools": _loads(row["tools"]),
        "authorized_projects": _loads(row["authorized_projects"]),
        "max_concurrency": row["max_concurrency"],
        "active_attempts": active,
        "online_state": row["online_state"],
        "heartbeat_at": format_time(heartbeat),
        "heartbeat_fresh": fresh,
        "quota_pool_id": row["quota_pool_id"],
        "remaining_percent": (
            pool_row["remaining_percent"] if pool_row else row["remaining_percent"]
        ),
        "reset_at": format_time(pool_row["reset_at"] if pool_row else row["reset_at"]),
        "reserve_percent": reserve,
        "quota_usable_percent": usable,
        "quota_status": "ok" if not reasons else reasons[0][0],
        "quota_reasons": [code for code, _ in reasons],
        "source": row["source"],
        "updated_at": format_time(row["updated_at"]),
        "adapter_kind": row["adapter_kind"],
    }
