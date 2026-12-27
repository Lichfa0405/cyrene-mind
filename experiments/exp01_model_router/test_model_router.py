"""Acceptance tests for EXP-01 model selection and fault degradation.

Everything here runs offline against synthetic data and a local stub transport.
Each test maps to an acceptance item from the task brief.
"""

from __future__ import annotations

import json
import threading
import unittest
from typing import Any

from .model_router import (
    CODE_CAPABILITY_MISMATCH,
    CODE_DATA_POLICY_DENIED,
    CODE_DEADLINE_EXHAUSTED,
    CODE_MODEL_CLEARANCE_EXCEEDED,
    CODE_MODEL_DISABLED,
    CODE_PERMISSION_MISSING,
    CODE_PROVIDER_NOT_ALLOWED,
    CODE_PROVIDER_UNKNOWN,
    ModelEntry,
    Provider,
    Router,
    RouterConfig,
    RouteRequest,
    ValidationError,
)
from .sample_data import build_request, load_catalog, load_scenarios
from .stub_transport import FakeClock, StubTransport

ALL_PROVIDERS = ("prov-local", "prov-trusted", "prov-ordinary")
TIER_TO_PROVIDER = {
    "local": "prov-local",
    "trusted_cloud": "prov-trusted",
    "ordinary_cloud": "prov-ordinary",
}


def make_router() -> Router:
    providers, models = load_catalog()
    return Router(providers, models)


def make_request(
    request_id: str = "req-1",
    *,
    capabilities: tuple[str, ...] = ("chat", "summarize"),
    data_level: str = "public",
    allowed_providers: tuple[str, ...] | None = ALL_PROVIDERS,
    budget_ms: int = 2000,
    sensitive_egress_grants: tuple[str, ...] = (),
    attempt_timeout_ms: int | None = 800,
) -> RouteRequest:
    return RouteRequest(
        request_id=request_id,
        required_capabilities=capabilities,
        data_level=data_level,
        allowed_providers=allowed_providers,
        budget_ms=budget_ms,
        sensitive_egress_grants=sensitive_egress_grants,
        attempt_timeout_ms=attempt_timeout_ms,
    )


def run_request(
    router: Router,
    request: RouteRequest,
    script: dict[str, Any] | None = None,
    *,
    payload: str | None = None,
) -> tuple[Any, StubTransport, FakeClock]:
    transport = StubTransport({request.request_id: script or {}})
    clock = FakeClock(0)
    result = router.execute(request, clock=clock, transport=transport, payload=payload)
    return result, transport, clock


def attempt_tuple(record: Any) -> tuple[int, str, int, str, str]:
    return (
        record.attempt,
        record.alias,
        record.elapsed_ms,
        record.result,
        record.switch_reason,
    )


def alias_to_provider() -> dict[str, str]:
    providers, models = load_catalog()
    tier_by_provider = {provider.provider_id: provider.tier for provider in providers}
    return {
        model.alias: TIER_TO_PROVIDER[tier_by_provider[model.provider_id]]
        for model in models
    }


class PlanTests(unittest.TestCase):
    def test_public_plan_filters_then_ranks_with_reasons(self) -> None:
        router = make_router()
        request = make_request("plan-public")
        plan = router.plan(request, now_ms=0)

        expected_order = [
            "alias-ordinary-max",
            "alias-local-strong",
            "alias-ordinary-chat",
            "alias-trusted-pro",
            "alias-local-fast",
            "alias-trusted-lite",
            "alias-local-lite",
        ]
        self.assertEqual([candidate.alias for candidate in plan.candidates], expected_order)
        self.assertEqual([candidate.rank for candidate in plan.candidates], list(range(1, 8)))
        self.assertEqual(
            [candidate.score for candidate in plan.candidates],
            [94.0, 86.0, 84.0, 80.0, 78.0, 76.0, 72.0],
        )
        for candidate in plan.candidates:
            self.assertIn("得分", candidate.reason)
            self.assertIn("质量", candidate.reason)
            self.assertIn("在允许列表内", candidate.reason)
        excluded_aliases = {exclusion.alias for exclusion in plan.excluded}
        self.assertEqual(excluded_aliases, {"alias-local-retired"})
        self.assertEqual(plan.excluded[0].code, CODE_MODEL_DISABLED)
        self.assertEqual(
            len(plan.candidates) + len(plan.excluded),
            len(router.models),
        )
        self.assertEqual(plan.deadline_ms, 2000)
        self.assertEqual(plan.allowed_providers, ALL_PROVIDERS)

    def test_filter_before_ranking_sensitive_excludes_high_quality_cloud(self) -> None:
        router = make_router()
        request = make_request("plan-sensitive", data_level="sensitive")
        plan = router.plan(request, now_ms=0)

        self.assertEqual(
            [candidate.alias for candidate in plan.candidates],
            ["alias-local-strong", "alias-local-fast"],
        )
        codes = {exclusion.alias: exclusion.code for exclusion in plan.excluded}
        self.assertEqual(codes["alias-ordinary-max"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-ordinary-chat"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-trusted-pro"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-trusted-lite"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-local-lite"], CODE_MODEL_CLEARANCE_EXCEEDED)
        self.assertEqual(codes["alias-local-retired"], CODE_MODEL_DISABLED)
        # alias-ordinary-max has the highest quality (97.0) yet is never ranked.
        self.assertNotIn("alias-ordinary-max", [c.alias for c in plan.candidates])

    def test_capability_mismatch_reason(self) -> None:
        router = make_router()
        request = make_request("plan-vision", capabilities=("vision",))
        plan = router.plan(request, now_ms=0)
        self.assertEqual(
            [candidate.alias for candidate in plan.candidates],
            ["alias-ordinary-max", "alias-trusted-pro"],
        )
        codes = {exclusion.alias: exclusion.code for exclusion in plan.excluded}
        self.assertEqual(codes["alias-local-strong"], CODE_CAPABILITY_MISMATCH)
        self.assertEqual(codes["alias-local-fast"], CODE_CAPABILITY_MISMATCH)
        self.assertEqual(codes["alias-local-retired"], CODE_MODEL_DISABLED)

    def test_sensitive_grant_is_explicit_and_scoped(self) -> None:
        router = make_router()
        without_grant = make_request(
            "plan-grant-none",
            data_level="sensitive",
            allowed_providers=("prov-local", "prov-trusted"),
        )
        plan = router.plan(without_grant, now_ms=0)
        self.assertEqual(
            [c.alias for c in plan.candidates],
            ["alias-local-strong", "alias-local-fast"],
        )
        codes = {exclusion.alias: exclusion.code for exclusion in plan.excluded}
        self.assertEqual(codes["alias-trusted-pro"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-trusted-lite"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-local-lite"], CODE_MODEL_CLEARANCE_EXCEEDED)

        with_grant = make_request(
            "plan-grant-trusted",
            data_level="sensitive",
            allowed_providers=("prov-local", "prov-trusted"),
            sensitive_egress_grants=("prov-trusted",),
        )
        plan = router.plan(with_grant, now_ms=0)
        self.assertEqual(
            [c.alias for c in plan.candidates],
            ["alias-local-strong", "alias-trusted-pro", "alias-local-fast"],
        )
        codes = {exclusion.alias: exclusion.code for exclusion in plan.excluded}
        self.assertEqual(codes["alias-trusted-lite"], CODE_MODEL_CLEARANCE_EXCEEDED)
        self.assertEqual(codes["alias-ordinary-max"], CODE_PROVIDER_NOT_ALLOWED)

    def test_tie_break_is_deterministic(self) -> None:
        providers = [
            Provider("prov-local", "local"),
            Provider("prov-trusted", "trusted_cloud"),
        ]
        models = [
            ModelEntry("alias-b", "prov-local", frozenset({"chat"}), "sensitive", 80.0, 0.0),
            ModelEntry("alias-a", "prov-local", frozenset({"chat"}), "sensitive", 80.0, 0.0),
            ModelEntry("alias-c", "prov-trusted", frozenset({"chat"}), "sensitive", 80.0, 0.0),
        ]
        router = Router(providers, models)
        request = RouteRequest(
            request_id="plan-tie",
            required_capabilities=("chat",),
            data_level="public",
            allowed_providers=("prov-local", "prov-trusted"),
            budget_ms=1000,
        )
        plan = router.plan(request, now_ms=0)
        self.assertEqual(
            [c.alias for c in plan.candidates],
            ["alias-a", "alias-b", "alias-c"],
        )

    def test_unknown_provider_or_tier_fails_closed(self) -> None:
        router = Router(
            [Provider("prov-mystery", "mystery_tier")],
            [ModelEntry("alias-mystery", "prov-mystery", frozenset({"chat"}), "sensitive", 99.0, 0.0)],
        )
        request = make_request(
            "plan-mystery",
            capabilities=("chat",),
            allowed_providers=("prov-mystery",),
        )
        plan = router.plan(request, now_ms=0)
        self.assertEqual(plan.candidates, ())
        self.assertEqual(plan.excluded[0].code, CODE_DATA_POLICY_DENIED)
        self.assertIn("未知供应方层级", plan.excluded[0].detail)

        router = Router(
            [Provider("prov-local", "local")],
            [ModelEntry("alias-orphan", "prov-missing", frozenset({"chat"}), "sensitive", 90.0, 0.0)],
        )
        request = make_request(
            "plan-orphan",
            capabilities=("chat",),
            allowed_providers=("prov-missing",),
        )
        plan = router.plan(request, now_ms=0)
        self.assertEqual(plan.candidates, ())
        self.assertEqual(plan.excluded[0].code, CODE_PROVIDER_UNKNOWN)


class ExecutionTests(unittest.TestCase):
    def test_primary_success_calls_once(self) -> None:
        router = make_router()
        request = make_request("exec-primary")
        result, transport, clock = run_request(
            router,
            request,
            {"alias-ordinary-max": {"kind": "success", "elapsed_ms": 120, "output": "primary-out"}},
            payload="SYNTHETIC-PROMPT-PRIMARY",
        )
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.stop_reason, "primary_success")
        self.assertEqual(result.output, "primary-out")
        self.assertFalse(result.degraded)
        self.assertFalse(result.review_required)
        self.assertFalse(result.independent_consent)
        self.assertEqual(result.permission_basis, "original_task")
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(len(result.attempts), 1)
        self.assertEqual(
            attempt_tuple(result.attempts[0]),
            (1, "alias-ordinary-max", 120, "success", "primary"),
        )
        self.assertEqual(transport.calls(), [("exec-primary", "alias-ordinary-max")])
        self.assertEqual(clock.now_ms(), 120)

    def test_rate_limited_then_fallback_success(self) -> None:
        router = make_router()
        request = make_request("exec-rate-limit")
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "rate_limited", "elapsed_ms": 35},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 180, "output": "fallback-out"},
            },
        )
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.stop_reason, "fallback_success")
        self.assertEqual(result.output, "fallback-out")
        self.assertTrue(result.degraded)
        self.assertTrue(result.review_required)
        self.assertFalse(result.independent_consent)
        self.assertEqual(result.permission_basis, "original_task")
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [
                (1, "alias-ordinary-max", 35, "rate_limited", "primary"),
                (2, "alias-local-strong", 180, "success", "fallback_after_rate_limited"),
            ],
        )
        self.assertEqual(result.attempts[1].alias, result.plan.candidates[1].alias)
        self.assertEqual(
            transport.calls(),
            [("exec-rate-limit", "alias-ordinary-max"), ("exec-rate-limit", "alias-local-strong")],
        )
        self.assertEqual(clock.now_ms(), 215)

    def test_timeout_then_fallback_within_remaining_budget(self) -> None:
        router = make_router()
        request = make_request(
            "exec-timeout",
            budget_ms=1000,
            attempt_timeout_ms=400,
        )
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "timeout"},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 150, "output": "timeout-fallback"},
            },
        )
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.stop_reason, "fallback_success")
        self.assertEqual(result.output, "timeout-fallback")
        self.assertTrue(result.degraded)
        self.assertTrue(result.review_required)
        self.assertFalse(result.independent_consent)
        self.assertEqual(result.permission_basis, "original_task")
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [
                (1, "alias-ordinary-max", 400, "timeout", "primary"),
                (2, "alias-local-strong", 150, "success", "fallback_after_timeout"),
            ],
        )
        self.assertEqual(len(transport.calls()), 2)
        self.assertEqual(clock.now_ms(), 550)

    def test_timeout_exhausting_budget_stops_without_fallback(self) -> None:
        router = make_router()
        request = make_request(
            "exec-timeout-no-budget",
            budget_ms=500,
            attempt_timeout_ms=None,
        )
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "timeout"},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 10, "output": "should-not-run"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "deadline_budget_exhausted")
        self.assertIsNone(result.output)
        self.assertFalse(result.degraded)
        self.assertFalse(result.review_required)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-ordinary-max", 500, "timeout", "primary")],
        )
        self.assertEqual(transport.calls(), [("exec-timeout-no-budget", "alias-ordinary-max")])
        self.assertEqual(clock.now_ms(), 500)

    def test_auth_error_stops_without_retry_or_fallback(self) -> None:
        router = make_router()
        request = make_request("exec-auth")
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "auth_error", "elapsed_ms": 20},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 10, "output": "should-not-run"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "auth_error_stop")
        self.assertIsNone(result.output)
        self.assertFalse(result.degraded)
        self.assertFalse(result.review_required)
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-ordinary-max", 20, "auth_error", "primary")],
        )
        self.assertEqual(transport.calls(), [("exec-auth", "alias-ordinary-max")])
        self.assertEqual(clock.now_ms(), 20)

    def test_unknown_after_submit_stops_without_retry_or_fallback(self) -> None:
        router = make_router()
        request = make_request("exec-unknown")
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "unknown_after_submit", "elapsed_ms": 90},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 10, "output": "should-not-run"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "submitted_result_unknown")
        self.assertIsNone(result.output)
        self.assertTrue(result.outcome_unknown)
        self.assertFalse(result.degraded)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-ordinary-max", 90, "unknown_after_submit", "primary")],
        )
        self.assertEqual(transport.calls(), [("exec-unknown", "alias-ordinary-max")])

    def test_sensitive_without_qualified_fallback_has_zero_external_egress(self) -> None:
        router = make_router()
        request = make_request(
            "exec-sensitive-zero-egress",
            capabilities=("code",),
            data_level="sensitive",
            allowed_providers=ALL_PROVIDERS,
        )
        result, transport, _clock = run_request(
            router,
            request,
            {"alias-local-strong": {"kind": "rate_limited", "elapsed_ms": 20}},
        )
        self.assertEqual(
            [candidate.alias for candidate in result.plan.candidates],
            ["alias-local-strong"],
        )
        codes = {exclusion.alias: exclusion.code for exclusion in result.plan.excluded}
        self.assertEqual(codes["alias-trusted-pro"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-ordinary-max"], CODE_DATA_POLICY_DENIED)

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "no_qualified_fallback")
        self.assertIsNone(result.output)
        self.assertFalse(result.degraded)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-local-strong", 20, "rate_limited", "primary")],
        )
        calls = transport.calls()
        self.assertEqual(calls, [("exec-sensitive-zero-egress", "alias-local-strong")])
        tiers = alias_to_provider()
        external = [(rid, alias) for rid, alias in calls if tiers[alias] != "prov-local"]
        self.assertEqual(external, [])

    def test_sensitive_with_ordinary_only_is_rejected_with_zero_calls(self) -> None:
        router = make_router()
        request = make_request(
            "exec-ordinary-sensitive",
            data_level="sensitive",
            allowed_providers=("prov-ordinary",),
        )
        result, transport, _clock = run_request(
            router,
            request,
            payload="SYNTHETIC-PROMPT-SENSITIVE-ORDINARY",
        )
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.stop_reason, "no_qualified_model")
        self.assertEqual(result.attempts, ())
        self.assertIsNone(result.output)
        self.assertEqual(transport.calls(), [])
        codes = {exclusion.alias: exclusion.code for exclusion in result.plan.excluded}
        self.assertEqual(codes["alias-ordinary-max"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-ordinary-chat"], CODE_DATA_POLICY_DENIED)
        self.assertEqual(codes["alias-local-strong"], CODE_PROVIDER_NOT_ALLOWED)

    def test_missing_permission_defaults_to_deny(self) -> None:
        router = make_router()
        request = make_request("exec-no-permission", allowed_providers=None)
        result, transport, _clock = run_request(
            router,
            request,
            payload="SYNTHETIC-PROMPT-NO-PERMISSION",
        )
        self.assertEqual(result.plan.candidates, ())
        non_disabled = [
            exclusion for exclusion in result.plan.excluded if exclusion.code != CODE_MODEL_DISABLED
        ]
        self.assertTrue(non_disabled)
        for exclusion in non_disabled:
            self.assertEqual(exclusion.code, CODE_PERMISSION_MISSING)
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.stop_reason, "permission_missing")
        self.assertEqual(transport.calls(), [])

        empty_allowlist = make_request("exec-empty-allowlist", allowed_providers=())
        result, transport, _clock = run_request(router, empty_allowlist)
        self.assertEqual(result.plan.candidates, ())
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.stop_reason, "no_qualified_model")
        self.assertEqual(transport.calls(), [])
        non_disabled = [
            exclusion for exclusion in result.plan.excluded if exclusion.code != CODE_MODEL_DISABLED
        ]
        for exclusion in non_disabled:
            self.assertEqual(exclusion.code, CODE_PROVIDER_NOT_ALLOWED)

    def test_deadline_exhausted_before_dispatch_has_zero_calls(self) -> None:
        router = make_router()
        for index, budget_ms in enumerate((0, 49)):
            with self.subTest(budget_ms=budget_ms):
                request = make_request(f"exec-deadline-{index}", budget_ms=budget_ms)
                result, transport, _clock = run_request(router, request)
                self.assertEqual(result.plan.candidates, ())
                self.assertEqual(result.status, "rejected")
                self.assertEqual(result.stop_reason, "deadline_exhausted")
                self.assertEqual(transport.calls(), [])
                non_disabled = [
                    exclusion
                    for exclusion in result.plan.excluded
                    if exclusion.code != CODE_MODEL_DISABLED
                ]
                for exclusion in non_disabled:
                    self.assertEqual(exclusion.code, CODE_DEADLINE_EXHAUSTED)

    def test_late_result_after_deadline_is_invalidated(self) -> None:
        router = make_router()
        request = make_request("exec-late", budget_ms=600, attempt_timeout_ms=600)
        result, transport, clock = run_request(
            router,
            request,
            {"alias-ordinary-max": {"kind": "success", "elapsed_ms": 750, "output": "too-late"}},
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "late_result_invalidated")
        self.assertIsNone(result.output)
        self.assertFalse(result.degraded)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-ordinary-max", 750, "late_result_invalidated", "primary")],
        )
        self.assertEqual(transport.calls(), [("exec-late", "alias-ordinary-max")])
        self.assertEqual(clock.now_ms(), 750)

    def test_result_exactly_at_deadline_is_valid(self) -> None:
        router = make_router()
        request = make_request("exec-boundary", budget_ms=600, attempt_timeout_ms=600)
        result, _transport, _clock = run_request(
            router,
            request,
            {"alias-ordinary-max": {"kind": "success", "elapsed_ms": 600, "output": "on-time"}},
        )
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.stop_reason, "primary_success")
        self.assertEqual(result.output, "on-time")
        self.assertEqual(result.attempts[0].result, "success")
        self.assertEqual(result.attempts[0].elapsed_ms, 600)

    def test_late_fallback_result_is_invalidated(self) -> None:
        router = make_router()
        request = make_request("exec-late-fallback", budget_ms=500, attempt_timeout_ms=None)
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "rate_limited", "elapsed_ms": 50},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 460, "output": "too-late"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "late_result_invalidated")
        self.assertIsNone(result.output)
        self.assertTrue(result.degraded)
        self.assertTrue(result.review_required)
        self.assertFalse(result.independent_consent)
        self.assertEqual(result.permission_basis, "original_task")
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [
                (1, "alias-ordinary-max", 50, "rate_limited", "primary"),
                (2, "alias-local-strong", 460, "late_result_invalidated", "fallback_after_rate_limited"),
            ],
        )
        self.assertEqual(len(transport.calls()), 2)
        self.assertEqual(clock.now_ms(), 510)

    def test_only_one_fallback_attempt_even_with_more_candidates(self) -> None:
        router = make_router()
        request = make_request("exec-one-fallback")
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "rate_limited", "elapsed_ms": 10},
                "alias-local-strong": {"kind": "rate_limited", "elapsed_ms": 12},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "fallback_rate_limited")
        self.assertIsNone(result.output)
        self.assertTrue(result.degraded)
        self.assertTrue(result.review_required)
        self.assertEqual(len(result.attempts), 2)
        self.assertEqual(len(transport.calls()), 2)
        self.assertGreater(len(result.plan.candidates), 3)

    def test_fallback_auth_error_and_unknown_stop(self) -> None:
        router = make_router()
        request = make_request("exec-fallback-auth")
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "rate_limited", "elapsed_ms": 10},
                "alias-local-strong": {"kind": "auth_error", "elapsed_ms": 5},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "fallback_auth_error_stop")
        self.assertTrue(result.degraded)
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(len(transport.calls()), 2)

        request = make_request("exec-fallback-unknown")
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "timeout", "elapsed_ms": 100},
                "alias-local-strong": {"kind": "unknown_after_submit", "elapsed_ms": 30},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "fallback_submitted_result_unknown")
        self.assertTrue(result.degraded)
        self.assertTrue(result.outcome_unknown)
        self.assertEqual(len(transport.calls()), 2)

    def test_invalid_response_and_fallback_timeout_stop(self) -> None:
        router = make_router()
        request = make_request("exec-invalid-response")
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "invalid_response", "elapsed_ms": 30},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 10, "output": "should-not-run"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "invalid_response_stop")
        self.assertIsNone(result.output)
        self.assertFalse(result.degraded)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-ordinary-max", 30, "invalid_response", "primary")],
        )
        self.assertEqual(len(transport.calls()), 1)

        request = make_request("exec-fallback-timeout")
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "rate_limited", "elapsed_ms": 10},
                "alias-local-strong": {"kind": "timeout", "elapsed_ms": 100},
                "alias-ordinary-chat": {"kind": "success", "elapsed_ms": 5, "output": "should-not-run"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "fallback_timeout")
        self.assertIsNone(result.output)
        self.assertTrue(result.degraded)
        self.assertTrue(result.review_required)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [
                (1, "alias-ordinary-max", 10, "rate_limited", "primary"),
                (2, "alias-local-strong", 100, "timeout", "fallback_after_rate_limited"),
            ],
        )
        self.assertEqual(len(transport.calls()), 2)

    def test_filter_before_ranking_never_uses_excluded_fallback(self) -> None:
        router = make_router()
        request = make_request("exec-sensitive-fallback", data_level="sensitive")
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-local-strong": {"kind": "rate_limited", "elapsed_ms": 15},
                "alias-local-fast": {"kind": "success", "elapsed_ms": 70, "output": "local-fallback"},
            },
        )
        self.assertEqual([c.alias for c in result.plan.candidates], ["alias-local-strong", "alias-local-fast"])
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.stop_reason, "fallback_success")
        self.assertEqual(result.output, "local-fallback")
        self.assertEqual(
            transport.calls(),
            [("exec-sensitive-fallback", "alias-local-strong"), ("exec-sensitive-fallback", "alias-local-fast")],
        )
        tiers = alias_to_provider()
        called_aliases = [alias for _rid, alias in transport.calls()]
        self.assertTrue(all(tiers[alias] == "prov-local" for alias in called_aliases))
        self.assertNotIn("alias-ordinary-max", called_aliases)


class AuditAndIsolationTests(unittest.TestCase):
    def test_prompt_is_not_stored_in_result_or_audit(self) -> None:
        router = make_router()
        sentinel = "SYNTHETIC-PROMPT-SENTINEL-7f3a9c-DO-NOT-LOG"
        request = make_request("audit-prompt")
        result, _transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "rate_limited", "elapsed_ms": 10},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 20, "output": "synthetic-ok"},
            },
            payload=sentinel,
        )
        serialized = json.dumps(result.to_dict(), ensure_ascii=False)
        audit = json.dumps(result.audit_records(), ensure_ascii=False)
        plan_json = json.dumps(result.plan.to_dict(), ensure_ascii=False)
        for text in (serialized, audit, plan_json, repr(result)):
            self.assertNotIn(sentinel, text)
        expected_audit_keys = {"request_id", "attempt", "alias", "elapsed_ms", "result", "switch_reason"}
        for record in result.audit_records():
            self.assertEqual(set(record), expected_audit_keys)
            self.assertNotIn("prompt", record)
            self.assertNotIn("payload", record)
        self.assertEqual(
            set(result.to_dict()["attempts"][0]),
            {"attempt", "alias", "elapsed_ms", "result", "switch_reason"},
        )
        for forbidden in ("prompt", "payload", "messages"):
            self.assertNotIn(forbidden, result.to_dict())
            self.assertNotIn(forbidden, result.plan.to_dict())

    def test_concurrent_requests_do_not_cross_configurations(self) -> None:
        router = make_router()
        alias_provider = alias_to_provider()
        jobs: list[dict[str, Any]] = [
            {
                "request": make_request(
                    "conc-A",
                    capabilities=("chat", "summarize"),
                    data_level="sensitive",
                    allowed_providers=("prov-local",),
                    budget_ms=1000,
                ),
                "script": {
                    "alias-local-strong": {"kind": "rate_limited", "elapsed_ms": 20},
                    "alias-local-fast": {"kind": "success", "elapsed_ms": 60, "output": "A-fallback-output"},
                },
                "expect_status": "succeeded",
                "expect_stop": "fallback_success",
                "expect_output": "A-fallback-output",
                "expect_calls": ["alias-local-strong", "alias-local-fast"],
                "expect_degraded": True,
                "expect_elapsed": [20, 60],
            },
            {
                "request": make_request(
                    "conc-B",
                    capabilities=("chat", "summarize"),
                    data_level="public",
                    allowed_providers=("prov-ordinary",),
                    budget_ms=1000,
                ),
                "script": {
                    "alias-ordinary-max": {"kind": "success", "elapsed_ms": 40, "output": "B-output"},
                },
                "expect_status": "succeeded",
                "expect_stop": "primary_success",
                "expect_output": "B-output",
                "expect_calls": ["alias-ordinary-max"],
                "expect_degraded": False,
                "expect_elapsed": [40],
            },
            {
                "request": make_request(
                    "conc-C",
                    capabilities=("code",),
                    data_level="sensitive",
                    allowed_providers=ALL_PROVIDERS,
                    budget_ms=1000,
                ),
                "script": {
                    "alias-local-strong": {"kind": "rate_limited", "elapsed_ms": 15},
                    "alias-ordinary-max": {"kind": "success", "elapsed_ms": 10, "output": "leak"},
                },
                "expect_status": "failed",
                "expect_stop": "no_qualified_fallback",
                "expect_output": None,
                "expect_calls": ["alias-local-strong"],
                "expect_degraded": False,
                "expect_elapsed": [15],
            },
            {
                "request": make_request(
                    "conc-D",
                    capabilities=("chat", "summarize"),
                    data_level="internal",
                    allowed_providers=ALL_PROVIDERS,
                    budget_ms=1000,
                    attempt_timeout_ms=300,
                ),
                "script": {
                    "alias-local-strong": {"kind": "timeout"},
                    "alias-trusted-pro": {"kind": "success", "elapsed_ms": 90, "output": "D-output"},
                },
                "expect_status": "succeeded",
                "expect_stop": "fallback_success",
                "expect_output": "D-output",
                "expect_calls": ["alias-local-strong", "alias-trusted-pro"],
                "expect_degraded": True,
                "expect_elapsed": [300, 90],
            },
        ]

        barrier = threading.Barrier(len(jobs))
        seen: set[str] = set()
        seen_lock = threading.Lock()

        def on_invoke(request_id: str, _alias: str) -> None:
            with seen_lock:
                is_first = request_id not in seen
                if is_first:
                    seen.add(request_id)
            if is_first:
                barrier.wait(timeout=10)

        transport = StubTransport(
            {job["request"].request_id: job["script"] for job in jobs},
            on_invoke=on_invoke,
        )
        results: dict[str, Any] = {}
        errors: list[tuple[str, str]] = []
        results_lock = threading.Lock()

        def worker(job: dict[str, Any]) -> None:
            rid = job["request"].request_id
            try:
                clock = FakeClock(0)
                result = router.execute(
                    job["request"],
                    clock=clock,
                    transport=transport,
                    payload=f"payload-{rid}",
                )
                with results_lock:
                    results[rid] = result
            except BaseException as exc:  # pragma: no cover - surfaced by assertion below
                with results_lock:
                    errors.append((rid, repr(exc)))

        threads = [threading.Thread(target=worker, args=(job,)) for job in jobs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        self.assertFalse(errors, errors)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(set(results), {job["request"].request_id for job in jobs})

        calls = transport.calls()
        self.assertEqual(len(calls), sum(len(job["expect_calls"]) for job in jobs))
        for job in jobs:
            rid = job["request"].request_id
            result = results[rid]
            self.assertEqual(result.status, job["expect_status"], rid)
            self.assertEqual(result.stop_reason, job["expect_stop"], rid)
            self.assertEqual(result.output, job["expect_output"], rid)
            self.assertEqual(result.degraded, job["expect_degraded"], rid)
            self.assertEqual(result.review_required, job["expect_degraded"], rid)
            self.assertFalse(result.independent_consent, rid)
            self.assertEqual(result.permission_basis, "original_task", rid)
            self.assertEqual([a.alias for a in result.attempts], job["expect_calls"], rid)
            self.assertEqual([a.elapsed_ms for a in result.attempts], job["expect_elapsed"], rid)
            self.assertEqual(
                [alias for req_id, alias in calls if req_id == rid],
                job["expect_calls"],
                rid,
            )
            allowed = set(job["request"].allowed_providers or ())
            for attempt in result.attempts:
                provider_id = alias_provider[attempt.alias]
                self.assertIn(provider_id, allowed, f"{rid} called {attempt.alias}")
            self.assertNotIn(f"payload-{rid}", json.dumps(result.to_dict(), ensure_ascii=False))

        c_calls = [alias for req_id, alias in calls if req_id == "conc-C"]
        self.assertTrue(all(alias_provider[alias] == "prov-local" for alias in c_calls))
        self.assertEqual(results["conc-A"].attempts[1].switch_reason, "fallback_after_rate_limited")
        self.assertEqual(results["conc-D"].attempts[1].switch_reason, "fallback_after_timeout")


class SampleAndValidationTests(unittest.TestCase):
    def test_sample_scenarios_expected_outcomes(self) -> None:
        router = make_router()
        scenarios = {item["name"]: item for item in load_scenarios()}
        expected: dict[str, tuple[str, str, int, bool]] = {
            "primary_success": ("succeeded", "primary_success", 1, False),
            "rate_limited_then_fallback": ("succeeded", "fallback_success", 2, True),
            "timeout_then_fallback": ("succeeded", "fallback_success", 2, True),
            "sensitive_no_qualified_fallback": ("failed", "no_qualified_fallback", 1, False),
            "auth_error_stops": ("failed", "auth_error_stop", 1, False),
            "unknown_after_submit_stops": ("failed", "submitted_result_unknown", 1, False),
            "late_result_invalidated": ("failed", "late_result_invalidated", 1, False),
            "missing_permission_default_deny": ("rejected", "permission_missing", 0, False),
            "sensitive_with_explicit_grant": ("succeeded", "primary_success", 1, False),
        }
        self.assertEqual(set(scenarios), set(expected))
        for name, (status, stop_reason, call_count, degraded) in expected.items():
            with self.subTest(scenario=name):
                scenario = scenarios[name]
                request = build_request(scenario)
                transport = StubTransport({request.request_id: scenario.get("stub_script") or {}})
                result = router.execute(
                    request,
                    clock=FakeClock(0),
                    transport=transport,
                    payload=scenario.get("prompt"),
                )
                self.assertEqual(result.status, status)
                self.assertEqual(result.stop_reason, stop_reason)
                self.assertEqual(len(transport.calls()), call_count)
                self.assertEqual(result.degraded, degraded)
                self.assertEqual(result.review_required, degraded)
                self.assertFalse(result.independent_consent)
                self.assertEqual(result.permission_basis, "original_task")
                self.assertNotIn(
                    scenario["prompt"],
                    json.dumps(result.to_dict(), ensure_ascii=False),
                )
                if name == "late_result_invalidated":
                    self.assertIsNone(result.output)
                if name == "sensitive_with_explicit_grant":
                    self.assertIn("alias-trusted-pro", [c.alias for c in result.plan.candidates])

    def test_validation_fails_closed(self) -> None:
        bad_requests: list[dict[str, Any]] = [
            {"budget_ms": -1},
            {"budget_ms": True},
            {"data_level": "top-secret"},
            {"allowed_providers": "prov-local"},
            {"sensitive_egress_grants": "prov-trusted"},
            {"required_capabilities": "chat"},
            {"attempt_timeout_ms": 0},
            {"request_id": "   "},
        ]
        for overrides in bad_requests:
            with self.subTest(overrides=overrides):
                kwargs: dict[str, Any] = {
                    "request_id": "bad",
                    "required_capabilities": ("chat",),
                    "data_level": "public",
                    "allowed_providers": ALL_PROVIDERS,
                    "budget_ms": 1000,
                    "sensitive_egress_grants": (),
                    "attempt_timeout_ms": 100,
                }
                kwargs.update(overrides)
                with self.assertRaises(ValidationError):
                    RouteRequest(**kwargs)

        with self.assertRaises(ValidationError):
            ModelEntry("bad-level", "prov-local", frozenset({"chat"}), "secret", 50.0, 0.0)
        with self.assertRaises(ValidationError):
            Router(
                [Provider("prov-local", "local")],
                [
                    ModelEntry("dup", "prov-local", frozenset({"chat"}), "public", 50.0, 0.0),
                    ModelEntry("dup", "prov-local", frozenset({"chat"}), "public", 60.0, 0.0),
                ],
            )
        with self.assertRaises(ValidationError):
            Router(
                [Provider("prov-local", "local"), Provider("prov-local", "local")],
                [],
            )
        router = make_router()
        with self.assertRaises(ValidationError):
            router.plan(make_request("bad-now"), now_ms=-1)
        with self.assertRaises(ValidationError):
            RouterConfig(min_attempt_budget_ms=-1)


class Fix01RegressionTests(unittest.TestCase):
    def test_attempt_deadline_rejects_primary_late_success(self) -> None:
        router = make_router()
        request = make_request("fix01-primary-401", budget_ms=1000, attempt_timeout_ms=400)
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "success", "elapsed_ms": 401, "output": "too-late"},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 10, "output": "must-not-run"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "late_result_invalidated")
        self.assertIsNone(result.output)
        self.assertFalse(result.degraded)
        self.assertFalse(result.review_required)
        self.assertFalse(result.outcome_unknown)
        self.assertFalse(result.deadline_exceeded)
        self.assertTrue(result.attempt_deadline_exceeded)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-ordinary-max", 401, "late_result_invalidated", "primary")],
        )
        self.assertEqual(transport.calls(), [("fix01-primary-401", "alias-ordinary-max")])
        self.assertEqual(clock.now_ms(), 401)

    def test_attempt_deadline_accepts_primary_exact_limit(self) -> None:
        router = make_router()
        request = make_request("fix01-primary-400", budget_ms=1000, attempt_timeout_ms=400)
        result, transport, _clock = run_request(
            router,
            request,
            {"alias-ordinary-max": {"kind": "success", "elapsed_ms": 400, "output": "on-time"}},
        )
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.stop_reason, "primary_success")
        self.assertEqual(result.output, "on-time")
        self.assertEqual(result.attempts[0].result, "success")
        self.assertEqual(result.attempts[0].elapsed_ms, 400)
        self.assertFalse(result.deadline_exceeded)
        self.assertFalse(result.attempt_deadline_exceeded)
        self.assertEqual(len(transport.calls()), 1)

    def test_attempt_deadline_rejects_fallback_late_success(self) -> None:
        router = make_router()
        request = make_request("fix01-fallback-401", budget_ms=1000, attempt_timeout_ms=400)
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "timeout"},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 401, "output": "too-late"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "late_result_invalidated")
        self.assertIsNone(result.output)
        self.assertTrue(result.degraded)
        self.assertTrue(result.review_required)
        self.assertFalse(result.outcome_unknown)
        self.assertFalse(result.deadline_exceeded)
        self.assertTrue(result.attempt_deadline_exceeded)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [
                (1, "alias-ordinary-max", 400, "timeout", "primary"),
                (2, "alias-local-strong", 401, "late_result_invalidated", "fallback_after_timeout"),
            ],
        )
        self.assertEqual(
            transport.calls(),
            [("fix01-fallback-401", "alias-ordinary-max"), ("fix01-fallback-401", "alias-local-strong")],
        )
        self.assertEqual(clock.now_ms(), 801)

    def test_attempt_deadline_accepts_fallback_exact_limit(self) -> None:
        router = make_router()
        request = make_request("fix01-fallback-400", budget_ms=1000, attempt_timeout_ms=400)
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "timeout"},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 400, "output": "fallback-on-time"},
            },
        )
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.stop_reason, "fallback_success")
        self.assertEqual(result.output, "fallback-on-time")
        self.assertTrue(result.degraded)
        self.assertTrue(result.review_required)
        self.assertFalse(result.deadline_exceeded)
        self.assertFalse(result.attempt_deadline_exceeded)
        self.assertEqual(len(transport.calls()), 2)
        self.assertEqual(result.attempts[1].result, "success")
        self.assertEqual(result.attempts[1].elapsed_ms, 400)

    def test_late_unknown_after_submit_preserves_unknown_and_stops(self) -> None:
        router = make_router()
        request = make_request("fix01-late-unknown", budget_ms=1000, attempt_timeout_ms=None)
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "unknown_after_submit", "elapsed_ms": 1001},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 10, "output": "must-not-run"},
            },
        )
        self.assertEqual(result.plan.deadline_ms, 1000)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "late_result_invalidated")
        self.assertIsNone(result.output)
        self.assertTrue(result.outcome_unknown)
        self.assertTrue(result.deadline_exceeded)
        self.assertTrue(result.attempt_deadline_exceeded)
        self.assertFalse(result.degraded)
        self.assertFalse(result.review_required)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-ordinary-max", 1001, "late_result_invalidated", "primary")],
        )
        self.assertEqual(transport.calls(), [("fix01-late-unknown", "alias-ordinary-max")])
        self.assertEqual(clock.now_ms(), 1001)
        serialized = result.to_dict()
        self.assertTrue(serialized["outcome_unknown"])
        self.assertTrue(serialized["deadline_exceeded"])
        self.assertTrue(serialized["attempt_deadline_exceeded"])
        self.assertIsNone(serialized["output"])

    def test_unknown_after_submit_at_exact_deadline_remains_unknown(self) -> None:
        router = make_router()
        request = make_request("fix01-unknown-at-limit", budget_ms=1000, attempt_timeout_ms=None)
        result, transport, _clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "unknown_after_submit", "elapsed_ms": 1000},
                "alias-local-strong": {"kind": "success", "elapsed_ms": 10, "output": "must-not-run"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "submitted_result_unknown")
        self.assertIsNone(result.output)
        self.assertTrue(result.outcome_unknown)
        self.assertFalse(result.deadline_exceeded)
        self.assertFalse(result.attempt_deadline_exceeded)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [(1, "alias-ordinary-max", 1000, "unknown_after_submit", "primary")],
        )
        self.assertEqual(len(transport.calls()), 1)

    def test_late_unknown_after_submit_on_fallback_preserves_unknown_and_stops(self) -> None:
        router = make_router()
        request = make_request("fix01-fallback-late-unknown", budget_ms=1000, attempt_timeout_ms=None)
        result, transport, clock = run_request(
            router,
            request,
            {
                "alias-ordinary-max": {"kind": "rate_limited", "elapsed_ms": 10},
                "alias-local-strong": {"kind": "unknown_after_submit", "elapsed_ms": 991},
                "alias-ordinary-chat": {"kind": "success", "elapsed_ms": 5, "output": "must-not-run"},
            },
        )
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.stop_reason, "late_result_invalidated")
        self.assertIsNone(result.output)
        self.assertTrue(result.outcome_unknown)
        self.assertTrue(result.deadline_exceeded)
        self.assertTrue(result.attempt_deadline_exceeded)
        self.assertTrue(result.degraded)
        self.assertTrue(result.review_required)
        self.assertFalse(result.independent_consent)
        self.assertEqual(
            [attempt_tuple(a) for a in result.attempts],
            [
                (1, "alias-ordinary-max", 10, "rate_limited", "primary"),
                (2, "alias-local-strong", 991, "late_result_invalidated", "fallback_after_rate_limited"),
            ],
        )
        self.assertEqual(len(transport.calls()), 2)
        self.assertEqual(clock.now_ms(), 1001)

    def test_build_request_rejects_string_fields_without_any_call(self) -> None:
        router = make_router()
        base: dict[str, Any] = {
            "request_id": "fix01-raw-string",
            "required_capabilities": ["chat"],
            "data_level": "public",
            "allowed_providers": list(ALL_PROVIDERS),
            "sensitive_egress_grants": [],
            "budget_ms": 1000,
            "attempt_timeout_ms": 400,
        }
        bad_overrides: list[dict[str, Any]] = [
            {"required_capabilities": "chat"},
            {"required_capabilities": "abc"},
            {"sensitive_egress_grants": "prov-trusted"},
            {"sensitive_egress_grants": "abc"},
            {"allowed_providers": "prov-local"},
        ]
        for overrides in bad_overrides:
            with self.subTest(overrides=overrides):
                raw = dict(base)
                raw.update(overrides)
                transport = StubTransport(
                    {"fix01-raw-string": {"alias-ordinary-max": {"kind": "success", "elapsed_ms": 10, "output": "no"}}}
                )
                with self.assertRaises(ValidationError):
                    request = build_request({"request": raw})
                    router.execute(request, clock=FakeClock(0), transport=transport)
                self.assertEqual(transport.calls(), [])

        valid = build_request({"request": base})
        result, transport, _clock = run_request(
            router,
            valid,
            {"alias-ordinary-max": {"kind": "success", "elapsed_ms": 10, "output": "ok"}},
        )
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(len(transport.calls()), 1)

    def test_load_catalog_rejects_string_capabilities(self) -> None:
        import tempfile
        from pathlib import Path

        def catalog_payload(capabilities: Any) -> dict[str, Any]:
            return {
                "providers": [{"provider_id": "prov-local", "tier": "local"}],
                "models": [
                    {
                        "alias": "alias-fix01",
                        "provider_id": "prov-local",
                        "capabilities": capabilities,
                        "max_data_level": "public",
                        "quality": 50,
                        "cost_per_1k": 0,
                        "enabled": True,
                    }
                ],
            }

        with tempfile.TemporaryDirectory() as tmp:
            for bad_capabilities in ("chat", "abc"):
                with self.subTest(capabilities=bad_capabilities):
                    path = Path(tmp) / "bad_catalog.json"
                    path.write_text(json.dumps(catalog_payload(bad_capabilities)), encoding="utf-8")
                    with self.assertRaises(ValidationError):
                        load_catalog(path)
            good_path = Path(tmp) / "good_catalog.json"
            good_path.write_text(json.dumps(catalog_payload(["chat", "code"])), encoding="utf-8")
            _providers, models = load_catalog(good_path)
            self.assertEqual(models[0].capabilities, frozenset({"chat", "code"}))


if __name__ == "__main__":
    unittest.main()
