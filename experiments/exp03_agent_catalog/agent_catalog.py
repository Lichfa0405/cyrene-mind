"""EXP-03 多 Agent 能力与额度目录的核心原型。

读取合成执行器注册清单与任务需求，区分聚合平台 / 具体模型 / 工具能力，
先做硬过滤（项目许可、授权、数据等级、能力、健康、并发、截止时间、额度可用性），
再按额度到期、成本、历史成功率排序，输出推荐排序、淘汰原因、选择表和调度器可读 JSON。

仅使用标准库；不联网、不派单、不写入任何外部状态。相同输入必须得到相同输出。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

REGISTRY_SCHEMA = "exp03.agent_catalog.registry.v1"
TASK_SCHEMA = "exp03.agent_catalog.task.v1"
SELECTION_SCHEMA = "exp03.agent_catalog.selection.v1"

DATA_LEVELS = ("public", "internal", "confidential", "restricted")
DATA_LEVEL_RANK = {name: index for index, name in enumerate(DATA_LEVELS)}
PLATFORM_KINDS = ("aggregator", "direct")
HEALTH_STATUSES = ("healthy", "degraded", "down")
QUOTA_KINDS = ("credits", "balance", "free_tier")
AUTH_STATUSES = ("active", "revoked", "pending")
PRIORITIES = ("normal", "urgent")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_CAPABILITY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_DECIMAL_RE = re.compile(r"^(0|[1-9][0-9]*)(\.[0-9]+)?$")
_MAX_INT = 10**9
_MAX_DECIMAL_LENGTH = 32
UTC = timezone(timedelta(0))


@dataclass(frozen=True)
class Quota:
    kind: str
    balance: Decimal | None
    expires_at: datetime | None
    checked_at: datetime


@dataclass(frozen=True)
class Executor:
    executor_id: str
    platform_id: str
    platform_kind: str
    model_id: str
    model_capabilities: tuple[str, ...]
    tool_capabilities: tuple[str, ...]
    license_id: str
    license_allowed_projects: tuple[str, ...]
    max_data_level: str
    health_status: str
    health_checked_at: datetime
    concurrency_limit: int
    concurrency_in_use: int
    next_available_at: datetime | None
    quota: Quota
    cost_amount: Decimal
    cost_currency: str
    success_rate: Decimal
    history_sample_size: int
    auth_status: str
    auth_granted_projects: tuple[str, ...]
    auth_revoked_at: datetime | None


@dataclass(frozen=True)
class Registry:
    as_of: datetime
    health_max_age_seconds: int
    quota_max_age_seconds: int
    executors: tuple[Executor, ...]


@dataclass(frozen=True)
class Task:
    task_id: str
    project_id: str
    data_level: str
    required_model_capabilities: tuple[str, ...]
    required_tool_capabilities: tuple[str, ...]
    concurrency_needed: int
    deadline: datetime
    estimated_duration_seconds: int
    cost_currency: str
    priority: str
    requested_by: str | None


def _fail(context: str, message: str) -> None:
    raise ValueError(f"{context}: {message}")


def _require_mapping(value: Any, context: str, allowed: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(context, "must be a JSON object")
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        _fail(context, f"unknown field(s): {', '.join(unknown)}")
    return value


def _get_mapping(
    obj: dict[str, Any],
    key: str,
    context: str,
    allowed: tuple[str, ...],
    *,
    optional: bool = False,
) -> dict[str, Any] | None:
    if key not in obj:
        if optional:
            return None
        _fail(context, f"missing field '{key}'")
    return _require_mapping(obj[key], f"{context}.{key}", allowed)


def _get_str(obj: dict[str, Any], key: str, context: str) -> str:
    if key not in obj:
        _fail(context, f"missing field '{key}'")
    value = obj[key]
    if not isinstance(value, str) or not value:
        _fail(f"{context}.{key}", "must be a non-empty string")
    return value


def _get_id(obj: dict[str, Any], key: str, context: str) -> str:
    value = _get_str(obj, key, context)
    if not _ID_RE.match(value):
        _fail(f"{context}.{key}", "must match [A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
    return value


def _get_int(value: Any, context: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(context, "must be an integer")
    if value < minimum or value > _MAX_INT:
        _fail(context, f"must be an integer in [{minimum}, {_MAX_INT}]")
    return value


def _parse_decimal(value: Any, field: str, *, maximum: Decimal | None = None) -> Decimal:
    if isinstance(value, bool):
        _fail(field, "must be a non-negative decimal string or integer")
    if isinstance(value, int):
        raw = str(value)
    elif isinstance(value, str):
        raw = value
    else:
        _fail(field, "must be a non-negative decimal string or integer (floats are rejected)")
    if len(raw) > _MAX_DECIMAL_LENGTH or not _DECIMAL_RE.match(raw):
        _fail(field, "must be a plain non-negative decimal (no exponent, sign or leading zeros)")
    try:
        parsed = Decimal(raw)
    except InvalidOperation as exc:  # pragma: no cover - regex already constrains input
        raise ValueError(f"{field}: invalid decimal") from exc
    if maximum is not None and parsed > maximum:
        _fail(field, f"must not exceed {format_decimal(maximum)}")
    return parsed


def format_decimal(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def parse_utc(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        _fail(field, "must be a UTC ISO 8601 string")
    if value != value.strip():
        _fail(field, "must not contain surrounding whitespace")
    text = value[:-1] + "+00:00" if value[-1] in "Zz" else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field}: invalid ISO 8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _fail(field, "timezone is required")
    if parsed.microsecond:
        _fail(field, "fractional seconds are not supported")
    try:
        return parsed.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError(f"{field}: timestamp is outside the supported UTC range") from exc


def format_utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_capabilities(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        _fail(field, "must be a list of capability names")
    seen: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _CAPABILITY_RE.match(item):
            _fail(field, "capability names must match [a-z][a-z0-9_]{0,39}")
        if item in seen:
            _fail(field, f"duplicate capability '{item}'")
        seen.append(item)
    return tuple(sorted(seen))


def _parse_id_list(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        _fail(field, "must be a list of IDs")
    seen: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _ID_RE.match(item):
            _fail(field, "IDs must match [A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
        if item in seen:
            _fail(field, f"duplicate ID '{item}'")
        seen.append(item)
    return tuple(sorted(seen))


def _parse_executor(raw: Any, context: str, as_of: datetime) -> Executor:
    obj = _require_mapping(
        raw,
        context,
        (
            "executor_id",
            "platform",
            "model",
            "tools",
            "license",
            "max_data_level",
            "health",
            "concurrency",
            "availability",
            "quota",
            "cost",
            "history",
            "authorization",
        ),
    )
    executor_id = _get_id(obj, "executor_id", context)

    platform = _get_mapping(obj, "platform", context, ("id", "kind"))
    assert platform is not None
    platform_id = _get_id(platform, "id", f"{context}.platform")
    platform_kind = _get_str(platform, "kind", f"{context}.platform")
    if platform_kind not in PLATFORM_KINDS:
        _fail(f"{context}.platform.kind", f"must be one of {', '.join(PLATFORM_KINDS)}")

    model = _get_mapping(obj, "model", context, ("id", "capabilities"))
    assert model is not None
    model_id = _get_id(model, "id", f"{context}.model")
    if "capabilities" not in model:
        _fail(f"{context}.model", "missing field 'capabilities'")
    model_caps = _parse_capabilities(model["capabilities"], f"{context}.model.capabilities")

    tools = _get_mapping(obj, "tools", context, ("capabilities",))
    assert tools is not None
    if "capabilities" not in tools:
        _fail(f"{context}.tools", "missing field 'capabilities'")
    tool_caps = _parse_capabilities(tools["capabilities"], f"{context}.tools.capabilities")

    license_obj = _get_mapping(obj, "license", context, ("id", "allowed_projects"))
    assert license_obj is not None
    license_id = _get_id(license_obj, "id", f"{context}.license")
    if "allowed_projects" not in license_obj:
        _fail(f"{context}.license", "missing field 'allowed_projects'")
    license_projects = _parse_id_list(
        license_obj["allowed_projects"], f"{context}.license.allowed_projects"
    )

    max_data_level = _get_str(obj, "max_data_level", context)
    if max_data_level not in DATA_LEVELS:
        _fail(f"{context}.max_data_level", f"must be one of {', '.join(DATA_LEVELS)}")

    health = _get_mapping(obj, "health", context, ("status", "checked_at"))
    assert health is not None
    health_status = _get_str(health, "status", f"{context}.health")
    if health_status not in HEALTH_STATUSES:
        _fail(f"{context}.health.status", f"must be one of {', '.join(HEALTH_STATUSES)}")
    if "checked_at" not in health:
        _fail(f"{context}.health", "missing field 'checked_at'")
    health_checked_at = parse_utc(health["checked_at"], f"{context}.health.checked_at")
    if health_checked_at > as_of:
        _fail(f"{context}.health.checked_at", "must not be later than registry as_of")

    concurrency = _get_mapping(obj, "concurrency", context, ("limit", "in_use"))
    assert concurrency is not None
    concurrency_limit = _get_int(
        concurrency.get("limit"), f"{context}.concurrency.limit", minimum=1
    )
    concurrency_in_use = _get_int(
        concurrency.get("in_use"), f"{context}.concurrency.in_use", minimum=0
    )
    if concurrency_in_use > concurrency_limit:
        _fail(f"{context}.concurrency", "in_use must not exceed limit")

    availability = _get_mapping(obj, "availability", context, ("next_available_at",))
    assert availability is not None
    if "next_available_at" not in availability:
        _fail(f"{context}.availability", "missing field 'next_available_at'")
    next_available_raw = availability["next_available_at"]
    next_available_at = (
        None
        if next_available_raw is None
        else parse_utc(next_available_raw, f"{context}.availability.next_available_at")
    )

    quota_obj = _get_mapping(obj, "quota", context, ("kind", "balance", "expires_at", "checked_at"))
    assert quota_obj is not None
    quota_kind = _get_str(quota_obj, "kind", f"{context}.quota")
    if quota_kind not in QUOTA_KINDS:
        _fail(f"{context}.quota.kind", f"must be one of {', '.join(QUOTA_KINDS)}")
    if "balance" not in quota_obj:
        _fail(f"{context}.quota", "missing field 'balance'")
    balance_raw = quota_obj["balance"]
    if balance_raw == "unknown":
        balance: Decimal | None = None
    else:
        balance = _parse_decimal(balance_raw, f"{context}.quota.balance")
    if "expires_at" not in quota_obj:
        _fail(f"{context}.quota", "missing field 'expires_at'")
    expires_raw = quota_obj["expires_at"]
    expires_at = (
        None if expires_raw is None else parse_utc(expires_raw, f"{context}.quota.expires_at")
    )
    if "checked_at" not in quota_obj:
        _fail(f"{context}.quota", "missing field 'checked_at'")
    quota_checked_at = parse_utc(quota_obj["checked_at"], f"{context}.quota.checked_at")
    if quota_checked_at > as_of:
        _fail(f"{context}.quota.checked_at", "must not be later than registry as_of")

    cost = _get_mapping(obj, "cost", context, ("estimated", "currency"))
    assert cost is not None
    cost_amount = _parse_decimal(cost.get("estimated"), f"{context}.cost.estimated")
    cost_currency = _get_str(cost, "currency", f"{context}.cost")
    if not _CURRENCY_RE.match(cost_currency):
        _fail(f"{context}.cost.currency", "must be a 3-letter uppercase currency code")

    history = _get_mapping(obj, "history", context, ("success_rate", "sample_size"))
    assert history is not None
    success_rate = _parse_decimal(
        history.get("success_rate"),
        f"{context}.history.success_rate",
        maximum=Decimal("1"),
    )
    sample_size = _get_int(
        history.get("sample_size"), f"{context}.history.sample_size", minimum=1
    )

    auth = _get_mapping(
        obj, "authorization", context, ("status", "granted_projects", "revoked_at")
    )
    assert auth is not None
    auth_status = _get_str(auth, "status", f"{context}.authorization")
    if auth_status not in AUTH_STATUSES:
        _fail(
            f"{context}.authorization.status",
            f"must be one of {', '.join(AUTH_STATUSES)}",
        )
    if "granted_projects" not in auth:
        _fail(f"{context}.authorization", "missing field 'granted_projects'")
    auth_projects = _parse_id_list(
        auth["granted_projects"], f"{context}.authorization.granted_projects"
    )
    revoked_raw = auth.get("revoked_at")
    auth_revoked_at = (
        None if revoked_raw is None else parse_utc(revoked_raw, f"{context}.authorization.revoked_at")
    )
    if auth_status != "revoked" and auth_revoked_at is not None:
        _fail(
            f"{context}.authorization",
            "revoked_at is only allowed when status is 'revoked'",
        )

    return Executor(
        executor_id=executor_id,
        platform_id=platform_id,
        platform_kind=platform_kind,
        model_id=model_id,
        model_capabilities=model_caps,
        tool_capabilities=tool_caps,
        license_id=license_id,
        license_allowed_projects=license_projects,
        max_data_level=max_data_level,
        health_status=health_status,
        health_checked_at=health_checked_at,
        concurrency_limit=concurrency_limit,
        concurrency_in_use=concurrency_in_use,
        next_available_at=next_available_at,
        quota=Quota(
            kind=quota_kind,
            balance=balance,
            expires_at=expires_at,
            checked_at=quota_checked_at,
        ),
        cost_amount=cost_amount,
        cost_currency=cost_currency,
        success_rate=success_rate,
        history_sample_size=sample_size,
        auth_status=auth_status,
        auth_granted_projects=auth_projects,
        auth_revoked_at=auth_revoked_at,
    )


def parse_registry(raw: Any) -> Registry:
    obj = _require_mapping(
        raw, "registry", ("schema_version", "as_of", "freshness_policy", "executors")
    )
    schema = _get_str(obj, "schema_version", "registry")
    if schema != REGISTRY_SCHEMA:
        _fail("registry.schema_version", f"must be '{REGISTRY_SCHEMA}'")
    if "as_of" not in obj:
        _fail("registry", "missing field 'as_of'")
    as_of = parse_utc(obj["as_of"], "registry.as_of")

    freshness = _get_mapping(
        obj,
        "freshness_policy",
        "registry",
        ("health_max_age_seconds", "quota_max_age_seconds"),
    )
    assert freshness is not None
    health_max_age = _get_int(
        freshness.get("health_max_age_seconds"),
        "registry.freshness_policy.health_max_age_seconds",
        minimum=1,
    )
    quota_max_age = _get_int(
        freshness.get("quota_max_age_seconds"),
        "registry.freshness_policy.quota_max_age_seconds",
        minimum=1,
    )

    executors_raw = obj.get("executors")
    if not isinstance(executors_raw, list):
        _fail("registry.executors", "must be a list")
    executors: list[Executor] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(executors_raw):
        executor = _parse_executor(item, f"registry.executors[{index}]", as_of)
        if executor.executor_id in seen_ids:
            _fail(
                "registry.executors",
                f"duplicate executor_id '{executor.executor_id}'",
            )
        seen_ids.add(executor.executor_id)
        executors.append(executor)

    return Registry(
        as_of=as_of,
        health_max_age_seconds=health_max_age,
        quota_max_age_seconds=quota_max_age,
        executors=tuple(executors),
    )


def parse_task(raw: Any) -> Task:
    obj = _require_mapping(
        raw,
        "task",
        (
            "schema_version",
            "task_id",
            "project_id",
            "data_level",
            "required_model_capabilities",
            "required_tool_capabilities",
            "concurrency_needed",
            "deadline",
            "estimated_duration_seconds",
            "cost_currency",
            "priority",
            "requested_by",
        ),
    )
    schema = _get_str(obj, "schema_version", "task")
    if schema != TASK_SCHEMA:
        _fail("task.schema_version", f"must be '{TASK_SCHEMA}'")
    task_id = _get_id(obj, "task_id", "task")
    project_id = _get_id(obj, "project_id", "task")
    data_level = _get_str(obj, "data_level", "task")
    if data_level not in DATA_LEVELS:
        _fail("task.data_level", f"must be one of {', '.join(DATA_LEVELS)}")
    if "required_model_capabilities" not in obj:
        _fail("task", "missing field 'required_model_capabilities'")
    required_model = _parse_capabilities(
        obj["required_model_capabilities"], "task.required_model_capabilities"
    )
    if "required_tool_capabilities" not in obj:
        _fail("task", "missing field 'required_tool_capabilities'")
    required_tool = _parse_capabilities(
        obj["required_tool_capabilities"], "task.required_tool_capabilities"
    )
    concurrency_needed = _get_int(
        obj.get("concurrency_needed"), "task.concurrency_needed", minimum=1
    )
    if "deadline" not in obj:
        _fail("task", "missing field 'deadline'")
    deadline = parse_utc(obj["deadline"], "task.deadline")
    duration = _get_int(
        obj.get("estimated_duration_seconds"),
        "task.estimated_duration_seconds",
        minimum=1,
    )
    cost_currency = _get_str(obj, "cost_currency", "task")
    if not _CURRENCY_RE.match(cost_currency):
        _fail("task.cost_currency", "must be a 3-letter uppercase currency code")
    priority = _get_str(obj, "priority", "task")
    if priority not in PRIORITIES:
        _fail("task.priority", f"must be one of {', '.join(PRIORITIES)}")
    requested_raw = obj.get("requested_by")
    if priority == "urgent":
        if not isinstance(requested_raw, str) or not _ID_RE.match(requested_raw):
            _fail(
                "task.requested_by",
                "urgent tasks require a non-empty requester ID matching [A-Za-z0-9._:-]{1,128}",
            )
        requested_by: str | None = requested_raw
    else:
        if requested_raw is not None:
            _fail("task.requested_by", "must be null when priority is 'normal'")
        requested_by = None

    return Task(
        task_id=task_id,
        project_id=project_id,
        data_level=data_level,
        required_model_capabilities=required_model,
        required_tool_capabilities=required_tool,
        concurrency_needed=concurrency_needed,
        deadline=deadline,
        estimated_duration_seconds=duration,
        cost_currency=cost_currency,
        priority=priority,
        requested_by=requested_by,
    )


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"invalid JSON constant '{token}'")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key '{key}'")
        result[key] = value
    return result


def load_json(path: str | Path, context: str) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"{context}: cannot read '{path}': {exc}") from exc
    try:
        return json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except ValueError as exc:
        raise ValueError(f"{context}: invalid JSON in '{path}': {exc}") from exc


def load_registry(path: str | Path) -> Registry:
    return parse_registry(load_json(path, "registry"))


def load_task(path: str | Path) -> Task:
    return parse_task(load_json(path, "task"))


def _reason(code: str, detail: dict[str, Any]) -> dict[str, Any]:
    return {"code": code, "detail": detail}


def _evaluate_executor(
    executor: Executor, registry: Registry, task: Task
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Return (reasons, context) where context carries precomputed scheduling values."""
    as_of = registry.as_of
    reasons: list[dict[str, Any]] = []

    if task.project_id not in executor.license_allowed_projects:
        reasons.append(
            _reason(
                "license_not_allowed",
                {"license_id": executor.license_id, "project_id": task.project_id},
            )
        )

    if executor.auth_status == "revoked":
        detail: dict[str, Any] = {"status": "revoked"}
        if executor.auth_revoked_at is not None:
            detail["revoked_at"] = format_utc(executor.auth_revoked_at)
        reasons.append(_reason("authorization_revoked", detail))
    elif executor.auth_status != "active":
        reasons.append(
            _reason("authorization_not_active", {"status": executor.auth_status})
        )
    elif task.project_id not in executor.auth_granted_projects:
        reasons.append(
            _reason(
                "authorization_missing",
                {"project_id": task.project_id, "status": executor.auth_status},
            )
        )

    if DATA_LEVEL_RANK[task.data_level] > DATA_LEVEL_RANK[executor.max_data_level]:
        reasons.append(
            _reason(
                "data_level_insufficient",
                {
                    "required": task.data_level,
                    "max_supported": executor.max_data_level,
                },
            )
        )

    missing_model = sorted(
        set(task.required_model_capabilities) - set(executor.model_capabilities)
    )
    if missing_model:
        reasons.append(
            _reason("missing_model_capabilities", {"missing": missing_model})
        )
    missing_tool = sorted(
        set(task.required_tool_capabilities) - set(executor.tool_capabilities)
    )
    if missing_tool:
        reasons.append(_reason("missing_tool_capabilities", {"missing": missing_tool}))

    if executor.health_status != "healthy":
        reasons.append(
            _reason("health_unhealthy", {"status": executor.health_status})
        )
    else:
        health_age = int((as_of - executor.health_checked_at).total_seconds())
        if health_age > registry.health_max_age_seconds:
            reasons.append(
                _reason(
                    "health_status_stale",
                    {
                        "checked_at": format_utc(executor.health_checked_at),
                        "age_seconds": health_age,
                        "max_age_seconds": registry.health_max_age_seconds,
                    },
                )
            )

    remaining = executor.concurrency_limit - executor.concurrency_in_use
    if remaining < task.concurrency_needed:
        code = "concurrency_full" if remaining == 0 else "concurrency_insufficient"
        reasons.append(
            _reason(
                code,
                {
                    "remaining": remaining,
                    "needed": task.concurrency_needed,
                    "limit": executor.concurrency_limit,
                    "in_use": executor.concurrency_in_use,
                },
            )
        )

    earliest_start = (
        max(as_of, executor.next_available_at)
        if executor.next_available_at is not None
        else as_of
    )
    try:
        expected_finish: datetime | None = earliest_start + timedelta(
            seconds=task.estimated_duration_seconds
        )
    except OverflowError:
        expected_finish = None
    if expected_finish is None or expected_finish > task.deadline:
        deadline_detail: dict[str, Any] = {
            "earliest_start_at": format_utc(earliest_start),
            "expected_finish_at": (
                format_utc(expected_finish) if expected_finish is not None else None
            ),
            "deadline": format_utc(task.deadline),
        }
        if expected_finish is None:
            deadline_detail["expected_finish_overflow"] = True
        reasons.append(_reason("deadline_missed", deadline_detail))

    quota = executor.quota
    if quota.balance is None:
        reasons.append(_reason("quota_balance_unknown", {"kind": quota.kind}))
    elif quota.balance == 0:
        reasons.append(
            _reason("quota_exhausted", {"kind": quota.kind, "balance": "0"})
        )
    quota_age = int((as_of - quota.checked_at).total_seconds())
    if quota_age > registry.quota_max_age_seconds:
        reasons.append(
            _reason(
                "quota_status_stale",
                {
                    "checked_at": format_utc(quota.checked_at),
                    "age_seconds": quota_age,
                    "max_age_seconds": registry.quota_max_age_seconds,
                },
            )
        )
    if quota.expires_at is not None:
        if quota.expires_at <= as_of:
            reasons.append(
                _reason("quota_expired", {"expires_at": format_utc(quota.expires_at)})
            )
        elif expected_finish is None or quota.expires_at < expected_finish:
            expiry_detail: dict[str, Any] = {
                "expires_at": format_utc(quota.expires_at),
                "expected_finish_at": (
                    format_utc(expected_finish) if expected_finish is not None else None
                ),
            }
            if expected_finish is None:
                expiry_detail["expected_finish_overflow"] = True
            reasons.append(
                _reason("quota_expires_before_completion", expiry_detail)
            )

    if executor.cost_currency != task.cost_currency:
        reasons.append(
            _reason(
                "cost_currency_mismatch",
                {
                    "executor_currency": executor.cost_currency,
                    "task_currency": task.cost_currency,
                },
            )
        )

    context = {
        "remaining": remaining,
        "expected_finish": expected_finish,
        "quota_age": quota_age,
    }
    return reasons, context


def _build_candidate(
    rank: int, executor: Executor, registry: Registry, task: Task, context: dict[str, Any]
) -> dict[str, Any]:
    quota = executor.quota
    expires_at = quota.expires_at
    expires_in = (
        int((expires_at - registry.as_of).total_seconds()) if expires_at is not None else None
    )
    return {
        "rank": rank,
        "executor_id": executor.executor_id,
        "platform": {"id": executor.platform_id, "kind": executor.platform_kind},
        "model": {"id": executor.model_id},
        "capability_sources": {
            "model": list(executor.model_capabilities),
            "tool": list(executor.tool_capabilities),
        },
        "license": {"id": executor.license_id},
        "max_data_level": executor.max_data_level,
        "health": {
            "status": executor.health_status,
            "checked_at": format_utc(executor.health_checked_at),
        },
        "concurrency": {
            "limit": executor.concurrency_limit,
            "in_use": executor.concurrency_in_use,
            "remaining": context["remaining"],
        },
        "availability": {
            "next_available_at": (
                format_utc(executor.next_available_at)
                if executor.next_available_at is not None
                else None
            ),
            "expected_finish_at": format_utc(context["expected_finish"]),
        },
        "quota": {
            "kind": quota.kind,
            "balance": (
                format_decimal(quota.balance)
                if quota.balance is not None
                else "unknown"
            ),
            "expires_at": format_utc(expires_at) if expires_at is not None else None,
            "expires_in_seconds": expires_in,
            "checked_at": format_utc(quota.checked_at),
        },
        "estimated_cost": {
            "amount": format_decimal(executor.cost_amount),
            "currency": executor.cost_currency,
        },
        "history": {
            "success_rate": format_decimal(executor.success_rate),
            "sample_size": executor.history_sample_size,
        },
        "sort_key": {
            "quota_expires_at": format_utc(expires_at) if expires_at is not None else None,
            "estimated_cost": format_decimal(executor.cost_amount),
            "success_rate": format_decimal(executor.success_rate),
        },
    }


@dataclass(frozen=True)
class _DescendingDecimal:
    value: Decimal

    def __lt__(self, other: _DescendingDecimal) -> bool:
        return self.value > other.value


def select_candidates(registry: Registry, task: Task) -> dict[str, Any]:
    """Run hard filters, then rank eligible executors. Pure function, no side effects."""
    max_utc = datetime.max.replace(tzinfo=UTC)
    eligible: list[tuple[tuple[Any, ...], Executor, dict[str, Any]]] = []
    rejected: list[dict[str, Any]] = []

    for executor in registry.executors:
        reasons, context = _evaluate_executor(executor, registry, task)
        if reasons:
            rejected.append(
                {
                    "executor_id": executor.executor_id,
                    "platform": {"id": executor.platform_id, "kind": executor.platform_kind},
                    "model": {"id": executor.model_id},
                    "reasons": [item["code"] for item in reasons],
                    "details": {item["code"]: item["detail"] for item in reasons},
                }
            )
            continue
        expires_at = executor.quota.expires_at
        sort_key = (
            1 if expires_at is None else 0,
            expires_at if expires_at is not None else max_utc,
            executor.cost_amount,
            _DescendingDecimal(executor.success_rate),
            executor.executor_id,
        )
        eligible.append((sort_key, executor, context))

    eligible.sort(key=lambda item: item[0])
    ranked = [
        _build_candidate(rank, executor, registry, task, context)
        for rank, (_key, executor, context) in enumerate(eligible, start=1)
    ]
    rejected.sort(key=lambda item: item["executor_id"])

    urgency_requested = task.priority == "urgent"
    return {
        "schema_version": SELECTION_SCHEMA,
        "mode": "advisory_only",
        "dispatch_executed": False,
        "task_id": task.task_id,
        "project_id": task.project_id,
        "evaluated_at": format_utc(registry.as_of),
        "task": {
            "data_level": task.data_level,
            "required_model_capabilities": list(task.required_model_capabilities),
            "required_tool_capabilities": list(task.required_tool_capabilities),
            "concurrency_needed": task.concurrency_needed,
            "deadline": format_utc(task.deadline),
            "estimated_duration_seconds": task.estimated_duration_seconds,
            "cost_currency": task.cost_currency,
        },
        "manual_urgency": {
            "requested": urgency_requested,
            "requested_by": task.requested_by,
            "bypasses_authorization": False,
            "bypasses_filters": False,
            "note": (
                "manual urgency never relaxes license, authorization, data-level, capability, "
                "health, concurrency, deadline or quota checks"
            ),
        },
        "outcome": "selected" if ranked else "no_eligible_candidate",
        "selected": ranked[0] if ranked else None,
        "ranked_candidates": ranked,
        "rejected": rejected,
        "counts": {
            "total_executors": len(registry.executors),
            "eligible": len(ranked),
            "rejected": len(rejected),
        },
    }


def render_json(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2) + "\n"


def _fmt_detail_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value)
    if value is None:
        return "null"
    return str(value)


def _format_reason(code: str, detail: dict[str, Any]) -> str:
    if not detail:
        return code
    inner = ", ".join(f"{key}={_fmt_detail_value(value)}" for key, value in detail.items())
    return f"{code}（{inner}）"


def render_table(result: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# EXP-03 执行器选择表（仅建议，不派单）")
    lines.append("")
    lines.append(
        f"- 任务：`{result['task_id']}` · 项目：`{result['project_id']}` · "
        f"评估时间：`{result['evaluated_at']}`"
    )
    urgency = result["manual_urgency"]
    if urgency["requested"]:
        lines.append(
            f"- 人工加急：已请求（`{urgency['requested_by']}`）；越过授权/硬过滤：否"
        )
    else:
        lines.append("- 人工加急：未请求；越过授权/硬过滤：否")
    if result["outcome"] == "selected":
        selected_id = result["selected"]["executor_id"]
        lines.append(
            f"- 结论：建议候选 `{selected_id}`（仅建议，不派单；dispatch_executed=false）"
        )
    else:
        lines.append("- 结论：无可选候选（no_eligible_candidate）；不派单")
    lines.append("")
    lines.append("## 候选排序")
    lines.append("")
    if result["ranked_candidates"]:
        lines.append(
            "| 排名 | 执行器 | 平台（类型） | 模型 | 额度到期（UTC） | 预估成本 | 历史成功率 | 剩余并发/上限 |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for candidate in result["ranked_candidates"]:
            expires = candidate["quota"]["expires_at"] or "无到期"
            cost = candidate["estimated_cost"]
            concurrency = candidate["concurrency"]
            lines.append(
                f"| {candidate['rank']} | {candidate['executor_id']} | "
                f"{candidate['platform']['id']}（{candidate['platform']['kind']}） | "
                f"{candidate['model']['id']} | {expires} | "
                f"{cost['currency']} {cost['amount']} | "
                f"{candidate['history']['success_rate']} | "
                f"{concurrency['remaining']}/{concurrency['limit']} |"
            )
    else:
        lines.append("（无）")
    lines.append("")
    lines.append("## 淘汰清单")
    lines.append("")
    if result["rejected"]:
        lines.append("| 执行器 | 平台（类型） | 模型 | 淘汰原因 |")
        lines.append("| --- | --- | --- | --- |")
        for rejected in result["rejected"]:
            reason_text = "；".join(
                _format_reason(code, rejected["details"][code])
                for code in rejected["reasons"]
            )
            lines.append(
                f"| {rejected['executor_id']} | "
                f"{rejected['platform']['id']}（{rejected['platform']['kind']}） | "
                f"{rejected['model']['id']} | {reason_text} |"
            )
    else:
        lines.append("（无）")
    lines.append("")
    lines.append(
        f"统计：共 {result['counts']['total_executors']} 个执行器，"
        f"可选 {result['counts']['eligible']}，淘汰 {result['counts']['rejected']}。"
    )
    lines.append("")
    return "\n".join(lines)
