"""EXP-01 model selection and fault degradation (synthetic prototype).

Filter first, then rank, then execute the ranked plan against a local stub.
Only timeout / rate_limited may switch once to the next qualified candidate
within the remaining budget. auth_error and unknown_after_submit stop at once.
Results that finish after the deadline are invalidated. Audit records keep the
anonymous model alias, elapsed time, result and switch reason only; prompts are
never stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence

__all__ = [
    "AUTH_ERROR",
    "Candidate",
    "Clock",
    "DATA_LEVELS",
    "Exclusion",
    "ExecutionResult",
    "FAILURE_SWITCH_REASON",
    "INVALID_RESPONSE",
    "LATE_RESULT_INVALIDATED",
    "ModelEntry",
    "Provider",
    "REPLY_KINDS",
    "RATE_LIMITED",
    "Reply",
    "RoutePlan",
    "RouteRequest",
    "Router",
    "RouterConfig",
    "SUCCESS",
    "SWITCHABLE_FAILURES",
    "TIER_LOCAL",
    "TIER_ORDER",
    "TIER_ORDINARY_CLOUD",
    "TIER_TRUSTED_CLOUD",
    "TIMEOUT",
    "Transport",
    "UNKNOWN_AFTER_SUBMIT",
    "AttemptRecord",
    "ValidationError",
]

DATA_LEVELS: Mapping[str, int] = {"public": 0, "internal": 1, "sensitive": 2}

TIER_LOCAL = "local"
TIER_TRUSTED_CLOUD = "trusted_cloud"
TIER_ORDINARY_CLOUD = "ordinary_cloud"
TIER_ORDER: Mapping[str, int] = {
    TIER_LOCAL: 0,
    TIER_TRUSTED_CLOUD: 1,
    TIER_ORDINARY_CLOUD: 2,
}

SUCCESS = "success"
RATE_LIMITED = "rate_limited"
TIMEOUT = "timeout"
AUTH_ERROR = "auth_error"
UNKNOWN_AFTER_SUBMIT = "unknown_after_submit"
INVALID_RESPONSE = "invalid_response"
LATE_RESULT_INVALIDATED = "late_result_invalidated"

REPLY_KINDS = frozenset(
    {
        SUCCESS,
        RATE_LIMITED,
        TIMEOUT,
        AUTH_ERROR,
        UNKNOWN_AFTER_SUBMIT,
        INVALID_RESPONSE,
    }
)

SWITCHABLE_FAILURES = frozenset({RATE_LIMITED, TIMEOUT})
FAILURE_SWITCH_REASON = {
    RATE_LIMITED: "fallback_after_rate_limited",
    TIMEOUT: "fallback_after_timeout",
}

# Stable exclusion codes surfaced in the plan.
CODE_MODEL_DISABLED = "model_disabled"
CODE_PROVIDER_UNKNOWN = "provider_unknown"
CODE_PERMISSION_MISSING = "permission_missing"
CODE_PROVIDER_NOT_ALLOWED = "provider_not_allowed"
CODE_CAPABILITY_MISMATCH = "capability_mismatch"
CODE_DATA_POLICY_DENIED = "data_policy_denied"
CODE_MODEL_CLEARANCE_EXCEEDED = "model_clearance_exceeded"
CODE_DEADLINE_EXHAUSTED = "deadline_exhausted"


class ValidationError(ValueError):
    """The request or catalog breaks the contract; the router fails closed."""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _normalize_str_tuple(value: Any, field_name: str, *, allow_none: bool = False) -> tuple[str, ...] | None:
    if value is None:
        if allow_none:
            return None
        return ()
    if isinstance(value, (str, bytes)):
        raise ValidationError(f"{field_name} 必须是字符串序列，不能是单个字符串")
    if not isinstance(value, Sequence):
        raise ValidationError(f"{field_name} 必须是字符串序列")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValidationError(f"{field_name} 只能包含非空字符串")
        items.append(item)
    return tuple(items)


@dataclass(frozen=True, slots=True)
class Provider:
    provider_id: str
    tier: str

    def __post_init__(self) -> None:
        if not isinstance(self.provider_id, str) or not self.provider_id.strip():
            raise ValidationError("provider_id 不能为空")
        if not isinstance(self.tier, str) or not self.tier.strip():
            raise ValidationError("tier 不能为空")


@dataclass(frozen=True, slots=True)
class ModelEntry:
    alias: str
    provider_id: str
    capabilities: frozenset[str]
    max_data_level: str
    quality: float
    cost_per_1k: float = 0.0
    enabled: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.alias, str) or not self.alias.strip():
            raise ValidationError("alias 不能为空")
        if not isinstance(self.provider_id, str) or not self.provider_id.strip():
            raise ValidationError("provider_id 不能为空")
        raw_caps = self.capabilities
        if isinstance(raw_caps, (str, bytes)) or not isinstance(raw_caps, (set, frozenset, list, tuple)):
            raise ValidationError("capabilities 必须是字符串集合")
        caps = frozenset(raw_caps)
        if any(not isinstance(cap, str) or not cap.strip() for cap in caps):
            raise ValidationError("capabilities 只能包含非空字符串")
        object.__setattr__(self, "capabilities", caps)
        if self.max_data_level not in DATA_LEVELS:
            raise ValidationError(f"未知数据等级上限: {self.max_data_level!r}")
        if not _is_number(self.quality) or not 0.0 <= float(self.quality) <= 100.0:
            raise ValidationError("quality 必须是 0..100 的数值")
        if not _is_number(self.cost_per_1k) or float(self.cost_per_1k) < 0.0:
            raise ValidationError("cost_per_1k 必须是非负数值")
        if not isinstance(self.enabled, bool):
            raise ValidationError("enabled 必须是 bool")


@dataclass(frozen=True, slots=True)
class RouterConfig:
    cost_weight: float = 10.0
    min_attempt_budget_ms: int = 50

    def __post_init__(self) -> None:
        if not _is_number(self.cost_weight) or float(self.cost_weight) < 0.0:
            raise ValidationError("cost_weight 必须是非负数值")
        if not _is_int(self.min_attempt_budget_ms) or self.min_attempt_budget_ms < 0:
            raise ValidationError("min_attempt_budget_ms 必须是非负整数")


@dataclass(frozen=True, slots=True)
class RouteRequest:
    request_id: str
    required_capabilities: tuple[str, ...]
    data_level: str
    allowed_providers: tuple[str, ...] | None
    budget_ms: int
    sensitive_egress_grants: tuple[str, ...] = ()
    attempt_timeout_ms: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not self.request_id.strip():
            raise ValidationError("request_id 不能为空")
        caps = _normalize_str_tuple(self.required_capabilities, "required_capabilities")
        assert caps is not None
        object.__setattr__(self, "required_capabilities", caps)
        if self.data_level not in DATA_LEVELS:
            raise ValidationError(f"未知 data_level: {self.data_level!r}，允许值为 {sorted(DATA_LEVELS)}")
        allowed = _normalize_str_tuple(self.allowed_providers, "allowed_providers", allow_none=True)
        object.__setattr__(self, "allowed_providers", allowed)
        grants = _normalize_str_tuple(self.sensitive_egress_grants, "sensitive_egress_grants")
        assert grants is not None
        object.__setattr__(self, "sensitive_egress_grants", grants)
        if not _is_int(self.budget_ms) or self.budget_ms < 0:
            raise ValidationError("budget_ms 必须是非负整数")
        if self.attempt_timeout_ms is not None:
            if not _is_int(self.attempt_timeout_ms) or self.attempt_timeout_ms <= 0:
                raise ValidationError("attempt_timeout_ms 必须是正整数或 None")


@dataclass(frozen=True, slots=True)
class Exclusion:
    alias: str
    provider_id: str
    code: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "provider_id": self.provider_id,
            "code": self.code,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class Candidate:
    rank: int
    alias: str
    provider_id: str
    tier: str
    score: float
    quality: float
    cost_per_1k: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "alias": self.alias,
            "provider_id": self.provider_id,
            "tier": self.tier,
            "score": self.score,
            "quality": self.quality,
            "cost_per_1k": self.cost_per_1k,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class RoutePlan:
    request_id: str
    data_level: str
    planned_at_ms: int
    deadline_ms: int
    allowed_providers: tuple[str, ...] | None
    candidates: tuple[Candidate, ...]
    excluded: tuple[Exclusion, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "data_level": self.data_level,
            "planned_at_ms": self.planned_at_ms,
            "deadline_ms": self.deadline_ms,
            "allowed_providers": None if self.allowed_providers is None else list(self.allowed_providers),
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "excluded": [exclusion.to_dict() for exclusion in self.excluded],
        }


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    attempt: int
    alias: str
    elapsed_ms: int
    result: str
    switch_reason: str

    def to_audit_dict(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt,
            "alias": self.alias,
            "elapsed_ms": self.elapsed_ms,
            "result": self.result,
            "switch_reason": self.switch_reason,
        }


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    request_id: str
    status: str
    stop_reason: str
    output: str | None
    attempts: tuple[AttemptRecord, ...]
    plan: RoutePlan
    degraded: bool = False
    review_required: bool = False
    permission_basis: str = "original_task"
    independent_consent: bool = False
    outcome_unknown: bool = False
    deadline_exceeded: bool = False
    attempt_deadline_exceeded: bool = False

    def audit_records(self) -> list[dict[str, Any]]:
        """Per-attempt audit lines: alias, elapsed, result, switch reason only."""
        return [
            {"request_id": self.request_id, **attempt.to_audit_dict()}
            for attempt in self.attempts
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "status": self.status,
            "stop_reason": self.stop_reason,
            "output": self.output,
            "degraded": self.degraded,
            "review_required": self.review_required,
            "permission_basis": self.permission_basis,
            "independent_consent": self.independent_consent,
            "outcome_unknown": self.outcome_unknown,
            "deadline_exceeded": self.deadline_exceeded,
            "attempt_deadline_exceeded": self.attempt_deadline_exceeded,
            "attempts": [attempt.to_audit_dict() for attempt in self.attempts],
            "plan": self.plan.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class Reply:
    kind: str
    elapsed_ms: int = 0
    output: str | None = None


class Clock(Protocol):
    def now_ms(self) -> int: ...

    def sleep_ms(self, ms: int) -> None: ...


class Transport(Protocol):
    def invoke(
        self,
        *,
        request_id: str,
        alias: str,
        payload: str | None,
        timeout_ms: int,
        clock: Clock,
    ) -> Reply: ...


@dataclass(frozen=True, slots=True)
class _Dispatch:
    outcome: str
    output: str | None = None
    outcome_unknown: bool = False
    deadline_exceeded: bool = False
    attempt_deadline_exceeded: bool = False


class Router:
    """Stateless router: catalog and config are immutable; per-request state is local."""

    def __init__(
        self,
        providers: Sequence[Provider],
        models: Sequence[ModelEntry],
        config: RouterConfig | None = None,
    ) -> None:
        provider_map: dict[str, Provider] = {}
        for provider in providers:
            if provider.provider_id in provider_map:
                raise ValidationError(f"重复的 provider_id: {provider.provider_id}")
            provider_map[provider.provider_id] = provider
        alias_set: set[str] = set()
        model_list: list[ModelEntry] = []
        for model in models:
            if model.alias in alias_set:
                raise ValidationError(f"重复的模型 alias: {model.alias}")
            alias_set.add(model.alias)
            model_list.append(model)
        self._providers = provider_map
        self._models = tuple(model_list)
        self._config = config if config is not None else RouterConfig()

    @property
    def config(self) -> RouterConfig:
        return self._config

    @property
    def models(self) -> tuple[ModelEntry, ...]:
        return self._models

    def provider_tier(self, provider_id: str) -> str | None:
        provider = self._providers.get(provider_id)
        return None if provider is None else provider.tier

    def _provider_ceiling(self, provider: Provider, grants: frozenset[str]) -> tuple[str | None, str]:
        if provider.tier == TIER_LOCAL:
            return "sensitive", "本地供应方不产生外部出域"
        if provider.tier == TIER_TRUSTED_CLOUD:
            if provider.provider_id in grants:
                return "sensitive", "原任务已显式授予该供应商敏感数据出域许可"
            return "internal", "可信云处理敏感数据需原任务显式授予 sensitive_egress_grants"
        if provider.tier == TIER_ORDINARY_CLOUD:
            return "public", "普通云仅允许 public 数据"
        return None, f"未知供应方层级 {provider.tier!r}，默认拒绝"

    def _exclude_reason(
        self,
        model: ModelEntry,
        request: RouteRequest,
        grants: frozenset[str],
        required: frozenset[str],
        data_rank: int,
        remaining_ms: int,
    ) -> tuple[str | None, str]:
        if not model.enabled:
            return CODE_MODEL_DISABLED, "模型已禁用"
        provider = self._providers.get(model.provider_id)
        if provider is None:
            return CODE_PROVIDER_UNKNOWN, f"供应商 {model.provider_id} 不在目录中，默认拒绝"
        if request.allowed_providers is None:
            return CODE_PERMISSION_MISSING, "请求未提供 allowed_providers（缺少许可默认拒绝）"
        if model.provider_id not in request.allowed_providers:
            allowed = ", ".join(request.allowed_providers) or "空"
            return CODE_PROVIDER_NOT_ALLOWED, f"供应商 {model.provider_id} 不在允许列表 [{allowed}] 中"
        missing = required - model.capabilities
        if missing:
            return CODE_CAPABILITY_MISMATCH, f"缺少能力: {', '.join(sorted(missing))}"
        ceiling, note = self._provider_ceiling(provider, grants)
        if ceiling is None:
            return CODE_DATA_POLICY_DENIED, note
        if data_rank > DATA_LEVELS[ceiling]:
            return (
                CODE_DATA_POLICY_DENIED,
                f"数据等级 {request.data_level} 超出 {provider.provider_id}({provider.tier}) "
                f"策略上限 {ceiling}：{note}",
            )
        if data_rank > DATA_LEVELS[model.max_data_level]:
            return (
                CODE_MODEL_CLEARANCE_EXCEEDED,
                f"数据等级 {request.data_level} 超出模型 {model.alias} 上限 {model.max_data_level}",
            )
        if remaining_ms < self._config.min_attempt_budget_ms:
            return (
                CODE_DEADLINE_EXHAUSTED,
                f"剩余预算 {remaining_ms}ms 低于最小尝试预算 {self._config.min_attempt_budget_ms}ms",
            )
        return None, ""

    def plan(self, request: RouteRequest, *, now_ms: int) -> RoutePlan:
        if not _is_int(now_ms) or now_ms < 0:
            raise ValidationError("now_ms 必须是非负整数")
        deadline_ms = now_ms + request.budget_ms
        remaining_ms = deadline_ms - now_ms
        grants = frozenset(request.sensitive_egress_grants)
        required = frozenset(request.required_capabilities)
        data_rank = DATA_LEVELS[request.data_level]

        qualified: list[ModelEntry] = []
        excluded: list[Exclusion] = []
        for model in self._models:
            code, detail = self._exclude_reason(
                model, request, grants, required, data_rank, remaining_ms
            )
            if code is None:
                qualified.append(model)
            else:
                excluded.append(
                    Exclusion(
                        alias=model.alias,
                        provider_id=model.provider_id,
                        code=code,
                        detail=detail,
                    )
                )

        scored: list[tuple[float, ModelEntry, str]] = []
        for model in qualified:
            score = round(float(model.quality) - float(self._config.cost_weight) * float(model.cost_per_1k), 4)
            tier = self._providers[model.provider_id].tier
            scored.append((score, model, tier))
        scored.sort(
            key=lambda item: (
                -item[0],
                -float(item[1].quality),
                TIER_ORDER.get(item[2], 99),
                item[1].alias,
            )
        )

        cap_text = ", ".join(sorted(request.required_capabilities)) or "（无必需能力）"
        candidates: list[Candidate] = []
        for rank, (score, model, tier) in enumerate(scored, start=1):
            reason = (
                f"排序第 {rank}：得分 {score:.2f}（质量 {model.quality:.1f} − "
                f"{self._config.cost_weight:g}×成本 {model.cost_per_1k:.2f}）；"
                f"能力满足 [{cap_text}]；数据等级 {request.data_level} 在 {tier} 上限与"
                f"模型上限 {model.max_data_level} 之内；供应商 {model.provider_id} 在允许列表内"
            )
            candidates.append(
                Candidate(
                    rank=rank,
                    alias=model.alias,
                    provider_id=model.provider_id,
                    tier=tier,
                    score=score,
                    quality=float(model.quality),
                    cost_per_1k=float(model.cost_per_1k),
                    reason=reason,
                )
            )
        return RoutePlan(
            request_id=request.request_id,
            data_level=request.data_level,
            planned_at_ms=now_ms,
            deadline_ms=deadline_ms,
            allowed_providers=request.allowed_providers,
            candidates=tuple(candidates),
            excluded=tuple(excluded),
        )

    def execute(
        self,
        request: RouteRequest,
        *,
        clock: Clock,
        transport: Transport,
        payload: str | None = None,
    ) -> ExecutionResult:
        now_ms = clock.now_ms()
        plan = self.plan(request, now_ms=now_ms)
        deadline_ms = plan.deadline_ms
        min_budget = self._config.min_attempt_budget_ms
        attempts: list[AttemptRecord] = []

        if not plan.candidates:
            if request.allowed_providers is None:
                stop_reason = "permission_missing"
            elif deadline_ms - now_ms < min_budget:
                stop_reason = "deadline_exhausted"
            else:
                stop_reason = "no_qualified_model"
            return ExecutionResult(
                request_id=request.request_id,
                status="rejected",
                stop_reason=stop_reason,
                output=None,
                attempts=(),
                plan=plan,
            )

        def dispatch(candidate: Candidate, attempt_no: int, switch_reason: str) -> _Dispatch:
            started = clock.now_ms()
            if started >= deadline_ms or deadline_ms - started < min_budget:
                return _Dispatch(outcome="budget_exhausted")
            timeout_ms = deadline_ms - started
            if request.attempt_timeout_ms is not None:
                timeout_ms = min(timeout_ms, request.attempt_timeout_ms)
            attempt_deadline_ms = started + timeout_ms
            reply = transport.invoke(
                request_id=request.request_id,
                alias=candidate.alias,
                payload=payload,
                timeout_ms=timeout_ms,
                clock=clock,
            )
            finished = clock.now_ms()
            elapsed = max(0, finished - started)
            if finished > attempt_deadline_ms:
                attempts.append(
                    AttemptRecord(
                        attempt=attempt_no,
                        alias=candidate.alias,
                        elapsed_ms=elapsed,
                        result=LATE_RESULT_INVALIDATED,
                        switch_reason=switch_reason,
                    )
                )
                return _Dispatch(
                    outcome=LATE_RESULT_INVALIDATED,
                    outcome_unknown=(reply.kind == UNKNOWN_AFTER_SUBMIT),
                    deadline_exceeded=finished > deadline_ms,
                    attempt_deadline_exceeded=True,
                )
            kind = reply.kind if reply.kind in REPLY_KINDS else INVALID_RESPONSE
            attempts.append(
                AttemptRecord(
                    attempt=attempt_no,
                    alias=candidate.alias,
                    elapsed_ms=elapsed,
                    result=kind,
                    switch_reason=switch_reason,
                )
            )
            if kind == SUCCESS:
                return _Dispatch(outcome=SUCCESS, output=reply.output or "")
            return _Dispatch(outcome=kind, outcome_unknown=(kind == UNKNOWN_AFTER_SUBMIT))

        primary = plan.candidates[0]
        first = dispatch(primary, 1, "primary")
        if first.outcome == SUCCESS:
            return ExecutionResult(
                request_id=request.request_id,
                status="succeeded",
                stop_reason="primary_success",
                output=first.output,
                attempts=tuple(attempts),
                plan=plan,
            )
        if first.outcome == "budget_exhausted":
            return ExecutionResult(
                request_id=request.request_id,
                status="failed",
                stop_reason="deadline_budget_exhausted",
                output=None,
                attempts=tuple(attempts),
                plan=plan,
            )
        if first.outcome not in SWITCHABLE_FAILURES:
            stop_map = {
                AUTH_ERROR: "auth_error_stop",
                UNKNOWN_AFTER_SUBMIT: "submitted_result_unknown",
                LATE_RESULT_INVALIDATED: "late_result_invalidated",
            }
            stop_reason = stop_map.get(first.outcome, f"{first.outcome}_stop")
            return ExecutionResult(
                request_id=request.request_id,
                status="failed",
                stop_reason=stop_reason,
                output=None,
                attempts=tuple(attempts),
                plan=plan,
                outcome_unknown=first.outcome_unknown,
                deadline_exceeded=first.deadline_exceeded,
                attempt_deadline_exceeded=first.attempt_deadline_exceeded,
            )

        fallback = plan.candidates[1] if len(plan.candidates) > 1 else None
        if fallback is None:
            return ExecutionResult(
                request_id=request.request_id,
                status="failed",
                stop_reason="no_qualified_fallback",
                output=None,
                attempts=tuple(attempts),
                plan=plan,
            )
        if deadline_ms - clock.now_ms() < min_budget:
            return ExecutionResult(
                request_id=request.request_id,
                status="failed",
                stop_reason="deadline_budget_exhausted",
                output=None,
                attempts=tuple(attempts),
                plan=plan,
            )

        switch_reason = FAILURE_SWITCH_REASON[first.outcome]
        second = dispatch(fallback, 2, switch_reason)
        if second.outcome == "budget_exhausted":
            return ExecutionResult(
                request_id=request.request_id,
                status="failed",
                stop_reason="deadline_budget_exhausted",
                output=None,
                attempts=tuple(attempts),
                plan=plan,
            )
        if second.outcome == SUCCESS:
            return ExecutionResult(
                request_id=request.request_id,
                status="succeeded",
                stop_reason="fallback_success",
                output=second.output,
                attempts=tuple(attempts),
                plan=plan,
                degraded=True,
                review_required=True,
            )
        if second.outcome == LATE_RESULT_INVALIDATED:
            fallback_stop = "late_result_invalidated"
        elif second.outcome == AUTH_ERROR:
            fallback_stop = "fallback_auth_error_stop"
        elif second.outcome == UNKNOWN_AFTER_SUBMIT:
            fallback_stop = "fallback_submitted_result_unknown"
        else:
            fallback_stop = f"fallback_{second.outcome}"
        return ExecutionResult(
            request_id=request.request_id,
            status="failed",
            stop_reason=fallback_stop,
            output=None,
            attempts=tuple(attempts),
            plan=plan,
            degraded=True,
            review_required=True,
            outcome_unknown=second.outcome_unknown,
            deadline_exceeded=first.deadline_exceeded or second.deadline_exceeded,
            attempt_deadline_exceeded=first.attempt_deadline_exceeded or second.attempt_deadline_exceeded,
        )
