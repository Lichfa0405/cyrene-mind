"""EXP-03 增量层：执行器可行动提示（actionable hints）与目录汇总。

这一层**不改变** ``agent_catalog.select_candidates`` 的任何判定与排序结果，
只在既有淘汰原因 / 候选之上做三种派生视图：

1. ``explain_rejection``：把每个淘汰原因码翻译成人能读的「为什么 + 怎么办」；
2. ``executor_health_summary``：按执行器 / 平台汇总当前快照里可直接行动的问题
   （过期快照、余额未知、并发已满、额度临期等）；
3. ``portfolio_summary``：对整个注册清单做能力 / 平台 / 额度到期分布的只读汇总，
   供面板或调度器看板使用。

纯标准库、无副作用、不联网、不派单。所有输出均为**建议**。
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from .agent_catalog import parse_utc

# 每个淘汰原因码 → (title, how_to_fix)。how_to_fix 是可行动建议，不是自动化动作。
REASON_HINTS: dict[str, tuple[str, str]] = {
    "license_not_allowed": (
        "项目许可不允许",
        "在许可白名单中加入该项目，或换用许可覆盖该项目的执行器。",
    ),
    "authorization_revoked": (
        "授权已撤销",
        "重新向该执行器申请授权；撤销状态下任何任务（含加急）都不得派单。",
    ),
    "authorization_not_active": (
        "授权尚未生效",
        "等待或推进授权审批，状态变为 active 后再评估。",
    ),
    "authorization_missing": (
        "该项目未获授权",
        "为当前项目单独申请授权；授权按项目隔离，不能借用其他项目。",
    ),
    "data_level_insufficient": (
        "数据等级超出执行器上限",
        "换用 max_data_level 足够的执行器，或先降级数据（脱敏/去标识）。",
    ),
    "missing_model_capabilities": (
        "模型能力不足",
        "换用具备所需模型能力的执行器；工具能力不能顶替模型能力。",
    ),
    "missing_tool_capabilities": (
        "工具能力不足",
        "换用提供所需工具能力的平台；模型能力不能顶替工具能力。",
    ),
    "health_unhealthy": (
        "健康状态非 healthy",
        "等待健康检查恢复，或换用健康执行器；不要绕过健康门禁。",
    ),
    "health_status_stale": (
        "健康快照已过期",
        "刷新健康检查时间戳后再评估；过期快照不算健康证据。",
    ),
    "concurrency_insufficient": (
        "剩余并发不足",
        "等待并发释放，或把任务拆小/降低 concurrency_needed。",
    ),
    "concurrency_full": (
        "并发已占满",
        "排队等待并发释放，或换用有余量的执行器。",
    ),
    "deadline_missed": (
        "预计完成时间超过截止",
        "放宽截止时间、缩短预估时长，或换用更早可开始的执行器。",
    ),
    "quota_balance_unknown": (
        "余额未知",
        "先刷新该执行器的额度快照；未知余额不能当作 0 或无限额度。",
    ),
    "quota_exhausted": (
        "余额为 0",
        "充值/领取新额度，或换用有余额的执行器。",
    ),
    "quota_status_stale": (
        "额度快照已过期",
        "刷新额度读数后再评估；过期额度不算可用。",
    ),
    "quota_expired": (
        "额度已过期",
        "等待新周期额度，或换用未过期额度。",
    ),
    "quota_expires_before_completion": (
        "额度在预计完成前到期",
        "缩短任务时长、换用到期更晚的额度，或先消耗这份临期额度做小任务。",
    ),
    "cost_currency_mismatch": (
        "成本币种与任务不一致",
        "改用与任务 cost_currency 一致的执行器；不做汇率换算。",
    ),
}


def explain_rejection(rejected: dict[str, Any]) -> list[dict[str, Any]]:
    """给一条 rejected 记录补上人类可读的解释与建议（只读派生）。"""
    out: list[dict[str, Any]] = []
    for code in rejected.get("reasons", []):
        title, fix = REASON_HINTS.get(code, (code, "未知原因码，请检查实现。"))
        out.append(
            {
                "code": code,
                "title": title,
                "how_to_fix": fix,
                "detail": rejected.get("details", {}).get(code, {}),
            }
        )
    return out


def _executor_flags(executor_dict: dict[str, Any]) -> list[str]:
    """从注册清单的单个执行器条目中提取「可直接行动」的当前问题标记。"""
    flags: list[str] = []

    health = executor_dict.get("health", {})
    if health.get("status") != "healthy":
        flags.append("health_not_healthy")

    concurrency = executor_dict.get("concurrency", {})
    limit = concurrency.get("limit")
    in_use = concurrency.get("in_use")
    if isinstance(limit, int) and isinstance(in_use, int):
        if limit - in_use <= 0:
            flags.append("concurrency_full")

    quota = executor_dict.get("quota", {})
    if quota.get("balance") == "unknown":
        flags.append("quota_balance_unknown")

    auth = executor_dict.get("authorization", {})
    if auth.get("status") == "revoked":
        flags.append("authorization_revoked")
    elif auth.get("status") == "pending":
        flags.append("authorization_pending")

    return flags


def executor_health_summary(registry_raw: dict[str, Any]) -> dict[str, Any]:
    """对原始注册清单做只读汇总：按执行器列出当前可直接行动的问题标记。"""
    as_of = registry_raw.get("as_of")
    executors = registry_raw.get("executors", []) or []
    items: list[dict[str, Any]] = []
    flag_counter: Counter[str] = Counter()
    for executor in executors:
        if not isinstance(executor, dict):
            continue
        flags = _executor_flags(executor)
        flag_counter.update(flags)
        items.append(
            {
                "executor_id": executor.get("executor_id"),
                "platform": executor.get("platform"),
                "model": executor.get("model"),
                "flags": flags,
            }
        )
    items.sort(key=lambda item: (str(item.get("executor_id")),))
    return {
        "as_of": as_of,
        "executor_count": len(items),
        "flag_counts": dict(sorted(flag_counter.items())),
        "executors": items,
    }


def portfolio_summary(registry_raw: dict[str, Any]) -> dict[str, Any]:
    """对整份注册清单做能力 / 平台 / 额度到期分布的只读汇总。

    入参应是**已经通过 ``agent_catalog.load_json`` 校验**的原始注册清单
    （由调用方只读一次后传入）；本函数不重复读文件、不重新解析 JSON。

    ``quota_expiring`` 按**解析后的 UTC 时间**升序，同一时刻用
    ``executor_id`` 字典序作稳定次级排序；``expires_at`` 原样保留输入字符串。
    """
    executors = registry_raw.get("executors", []) or []
    platform_kind: Counter[str] = Counter()
    model_caps: Counter[str] = Counter()
    tool_caps: Counter[str] = Counter()
    quota_kind: Counter[str] = Counter()
    expiring: list[tuple[datetime, str, dict[str, Any]]] = []
    for executor in executors:
        if not isinstance(executor, dict):
            continue
        platform = executor.get("platform", {}) or {}
        platform_kind[str(platform.get("kind", "unknown"))] += 1
        for cap in (executor.get("model", {}) or {}).get("capabilities", []) or []:
            model_caps[str(cap)] += 1
        for cap in (executor.get("tools", {}) or {}).get("capabilities", []) or []:
            tool_caps[str(cap)] += 1
        quota = executor.get("quota", {}) or {}
        quota_kind[str(quota.get("kind", "unknown"))] += 1
        expires_at = quota.get("expires_at")
        if expires_at is not None:
            executor_id = str(executor.get("executor_id"))
            parsed = parse_utc(expires_at, f"executor[{executor_id}].quota.expires_at")
            expiring.append(
                (
                    parsed,
                    executor_id,
                    {"executor_id": executor_id, "expires_at": expires_at},
                )
            )
    expiring.sort(key=lambda item: (item[0], item[1]))
    return {
        "executor_count": len(executors),
        "platform_kind_counts": dict(sorted(platform_kind.items())),
        "model_capability_counts": dict(sorted(model_caps.items())),
        "tool_capability_counts": dict(sorted(tool_caps.items())),
        "quota_kind_counts": dict(sorted(quota_kind.items())),
        "quota_expiring": [item[2] for item in expiring],
    }


def enrich_selection(selection: dict[str, Any]) -> dict[str, Any]:
    """在既有 selection 输出上附加 hints 节；不修改原有字段。"""
    enriched = dict(selection)
    rejected = []
    for item in selection.get("rejected", []):
        new_item = dict(item)
        new_item["hints"] = explain_rejection(item)
        rejected.append(new_item)
    enriched["rejected"] = rejected
    enriched["hints_schema_version"] = "exp03.agent_catalog.hints.v1"
    return enriched
