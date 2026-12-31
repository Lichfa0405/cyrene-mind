"""EXP-12 验收测试：正反例均基于 samples/scenarios 下的自建合成数据。

运行（仓库根目录）：
    python -m unittest experiments.exp12_health.test_health -v

Fix01：保留原有 17 项覆盖，其中 3 项因「按对象/通道/原因独立恢复」而修正判据（见各测试注释）；
另新增 15 项针对独立恢复、事件顺序、输入合法性、通知一致性的反例测试。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from .health import UNKNOWN, build_report, percentile
from .records import HealthConfig, parse_ts

SCENARIOS = Path(__file__).resolve().parent / "samples" / "scenarios"


def run_scenario(name: str) -> dict:
    folder = SCENARIOS / name
    case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    lines = (folder / "input.jsonl").read_text(encoding="utf-8").splitlines()
    config = HealthConfig(**case.get("options", {}))
    return build_report(lines, parse_ts(case["now"]), config)


def rows(report: dict) -> list[dict]:
    return report["incidents"]["timeline"]


def _walk(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)
    else:
        yield value


class PercentileTests(unittest.TestCase):
    def test_empty_is_unknown_not_sentinel(self) -> None:
        self.assertIsNone(percentile([], 50))
        self.assertIsNone(percentile([], 95))

    def test_nearest_rank(self) -> None:
        values = [10, 20, 30, 40, 50]
        self.assertEqual(percentile(values, 50), 30)
        self.assertEqual(percentile(values, 95), 50)

    def test_single_value(self) -> None:
        self.assertEqual(percentile([7], 50), 7)
        self.assertEqual(percentile([7], 95), 7)


class EmptyAndUnknownTests(unittest.TestCase):
    def test_http_empty_state_stays_unknown(self) -> None:
        report = run_scenario("http_empty_state")
        bridge = report["channels"]["bridge"]
        self.assertEqual(bridge["empty_response_samples"], 5)
        self.assertEqual(bridge["conclusive_samples"], 0)
        self.assertIsNone(bridge["failure_rate"])
        self.assertEqual(bridge["p50_ms"], UNKNOWN)
        self.assertEqual(bridge["p95_ms"], UNKNOWN)
        self.assertEqual(report["overall"], UNKNOWN)
        self.assertEqual(report["incidents"]["total"], 0)

    def test_no_samples_at_all(self) -> None:
        report = build_report([], parse_ts("2026-12-30T00:00:00Z"))
        self.assertEqual(report["overall"], UNKNOWN)
        self.assertEqual(report["channels"]["chat"]["p50_ms"], UNKNOWN)
        self.assertEqual(report["heartbeat"]["state"], UNKNOWN)
        self.assertIsNone(report["recovery_preview"])


class FailureTaxonomyTests(unittest.TestCase):
    def test_session_error_incident_closes_after_recovery(self) -> None:
        report = run_scenario("error_session")
        chat = report["channels"]["chat"]
        self.assertEqual(chat["failure_count"], 3)
        self.assertEqual(chat["failure_rate"], round(3 / 9, 4))
        self.assertEqual(chat["reasons"], {"session_error": 3})
        incidents = report["incidents"]
        self.assertEqual(incidents["total"], 1)
        self.assertEqual(incidents["closed"], 1)
        # Fix01：事件按单一 (对象, 通道, 原因) 记录，字段由 reasons 列表改为 reason 标量
        row = incidents["timeline"][0]
        self.assertEqual(row["reason"], "session_error")
        self.assertEqual(row["target"], "service:chat")
        self.assertEqual(row["closed_at"], "2026-12-30T00:01:00Z")
        self.assertEqual(report["overall"], "recovered")
        preview = report["recovery_preview"]
        self.assertIsNotNone(preview)
        self.assertTrue(preview["dry_run"])
        self.assertFalse(preview["delivered"])
        self.assertFalse(preview["delivery"]["performed"])

    def test_all_failed_has_no_latency_and_full_failure_rate(self) -> None:
        report = run_scenario("all_failed")
        chat = report["channels"]["chat"]
        self.assertEqual(chat["failure_rate"], 1.0)
        self.assertEqual(chat["latency_sample_count"], 0)
        self.assertEqual(chat["p50_ms"], UNKNOWN)
        self.assertEqual(chat["p95_ms"], UNKNOWN)
        self.assertEqual(report["overall"], "critical")
        self.assertEqual(report["incidents"]["open"], 1)
        self.assertIsNone(report["recovery_preview"])

    def test_taxonomy_covers_db_backlog_and_dispatch_pause(self) -> None:
        # Fix01：故障按「对象+通道+原因」独立跟踪，原「合并成 1 个多原因事件」的判据已不成立，
        # 改为断言 3 个独立事件各自成立并各自恢复。
        report = run_scenario("taxonomy_queue")
        # Fix02：同一条队列快照可同时命中「停派」与「堆积」，两者各计一次
        self.assertEqual(
            report["reasons"], {"db_busy": 2, "dispatch_paused": 1, "queue_backlog": 2}
        )
        self.assertEqual(report["queue"]["max_depth"], 80)
        # Fix02：当前停派状态取最新观测（末尾 depth=4、未停派），历史停派不影响现状
        self.assertFalse(report["queue"]["dispatch_paused"])
        self.assertEqual(report["queue"]["state"], "healthy")
        self.assertEqual(report["queue"]["alerts"]["dispatch_paused"]["state"], "cleared")
        self.assertEqual(report["queue"]["alerts"]["queue_backlog"]["state"], "cleared")
        self.assertEqual(report["channels"]["ops"]["failure_count"], 2)
        self.assertEqual(report["incidents"]["total"], 3)
        self.assertEqual(report["incidents"]["closed"], 3)
        by_reason = {row["reason"]: row for row in rows(report)}
        self.assertEqual(set(by_reason), {"db_busy", "queue_backlog", "dispatch_paused"})
        self.assertEqual(by_reason["db_busy"]["closed_at"], "2026-12-30T00:01:00Z")
        self.assertEqual(by_reason["queue_backlog"]["target"], "dispatcher:queue")
        self.assertEqual(report["channels"]["bridge"]["p50_ms"], 40.0)

    def test_probe_self_error_never_counts_as_service_failure(self) -> None:
        report = run_scenario("probe_self_error")
        bridge = report["channels"]["bridge"]
        self.assertEqual(bridge["conclusive_samples"], 0)
        self.assertEqual(bridge["inconclusive_samples"], 5)
        self.assertIsNone(bridge["failure_rate"])
        self.assertEqual(report["reasons"], {"probe_self_error": 5})
        self.assertEqual(report["overall"], "healthy")


class StalenessTests(unittest.TestCase):
    def test_stale_heartbeat_raises_state_stale(self) -> None:
        report = run_scenario("stale_heartbeat")
        self.assertEqual(report["heartbeat"]["state"], "stale")
        self.assertEqual(report["reasons"].get("state_stale"), 1)
        self.assertEqual(report["overall"], "critical")
        self.assertEqual(report["incidents"]["open"], 1)
        self.assertIsNone(report["recovery_preview"])

    def test_fresh_heartbeat_is_not_stale(self) -> None:
        report = run_scenario("transient_jitter")
        self.assertEqual(report["heartbeat"]["state"], "fresh")
        self.assertNotIn("state_stale", report["reasons"])


class LateSampleTests(unittest.TestCase):
    def test_out_of_order_sample_is_quarantined(self) -> None:
        report = run_scenario("late_samples")
        self.assertEqual(report["quarantined"]["by_reason"], {"late": 1})
        chat = report["channels"]["chat"]
        self.assertEqual(chat["sample_count"], 4)
        self.assertEqual(chat["failure_count"], 0)
        self.assertEqual(report["overall"], "healthy")

    def test_malformed_lines_are_quarantined_not_fatal(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "heartbeat", "ok": true, "latency_ms": 100}',
            "{not json",
            '{"ts": "bad", "kind": "heartbeat"}',
            '{"ts": "2026-12-30T00:00:10Z", "kind": "unknown-kind"}',
            '{"ts": "2026-12-30T00:00:20Z", "kind": "heartbeat", "ok": true, "latency_ms": 120}',
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:40Z"))
        self.assertEqual(report["quarantined"]["by_reason"], {"malformed": 3})
        self.assertEqual(report["channels"]["chat"]["sample_count"], 2)
        self.assertEqual(report["overall"], "healthy")


class JitterAndSustainTests(unittest.TestCase):
    def test_transient_jitter_merges_and_closes(self) -> None:
        # Fix01 修正判据：两次异常之间已出现 2 个健康样本（=确认恢复），
        # 因此后一次异常属于「恢复后再次发生」，必须建立新事件，不再合并成 1 个。
        report = run_scenario("transient_jitter")
        self.assertEqual(report["channels"]["chat"]["failure_rate"], 0.2)
        incidents = report["incidents"]
        self.assertEqual(incidents["total"], 2)
        self.assertEqual(incidents["closed"], 2)
        self.assertEqual(incidents["open"], 0)
        first, second = rows(report)
        self.assertEqual(first["first_seen"], "2026-12-30T00:00:20Z")
        self.assertEqual(first["closed_at"], "2026-12-30T00:00:40Z")
        self.assertEqual(second["first_seen"], "2026-12-30T00:00:50Z")
        self.assertEqual(second["closed_at"], "2026-12-30T00:01:10Z")
        self.assertEqual(report["overall"], "recovered")
        self.assertEqual(len(report["recovery_previews"]), 2)

    def test_sustained_failure_stays_open(self) -> None:
        report = run_scenario("sustained_failure")
        incidents = report["incidents"]
        self.assertGreaterEqual(incidents["open"], 1)
        service_open = [r for r in rows(report) if r["reason"] == "service_unreachable"]
        self.assertEqual(len(service_open), 1)
        self.assertIsNone(service_open[0]["closed_at"])
        self.assertIsNone(report["recovery_preview"])
        self.assertEqual(report["overall"], "critical")
        self.assertGreater(report["channels"]["chat"]["failure_rate"], 0.8)


class LatencySanitisingTests(unittest.TestCase):
    def test_negative_sentinel_excluded_from_stats(self) -> None:
        report = run_scenario("invalid_latency")
        chat = report["channels"]["chat"]
        self.assertEqual(chat["invalid_latency_samples"], 2)
        self.assertEqual(chat["latency_sample_count"], 3)
        self.assertEqual(chat["p50_ms"], 200.0)
        self.assertEqual(chat["p95_ms"], 300.0)
        blob = json.dumps(report, ensure_ascii=False)
        self.assertNotIn('"p50_ms": -1', blob)
        self.assertNotIn('"p95_ms": -1', blob)

    def test_failed_samples_latency_never_used(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "heartbeat", "ok": false, "latency_ms": 9999, "error": "connection_refused"}',
            '{"ts": "2026-12-30T00:00:10Z", "kind": "heartbeat", "ok": true, "latency_ms": 50}',
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
        chat = report["channels"]["chat"]
        self.assertEqual(chat["latency_sample_count"], 1)
        self.assertEqual(chat["p50_ms"], 50.0)
        self.assertEqual(chat["p95_ms"], 50.0)


class Fix01IndependentRecoveryTests(unittest.TestCase):
    def test_chat_healthy_does_not_clear_bridge_failure(self) -> None:
        report = run_scenario("independence_cross_object")
        row = rows(report)[0]
        self.assertEqual(row["target"], "service:bridge")
        self.assertEqual(row["reason"], "service_unreachable")
        self.assertEqual(row["state"], "open")
        self.assertEqual(report["channels"]["chat"]["failure_count"], 0)
        self.assertEqual(report["overall"], "critical")

    def test_heartbeat_does_not_clear_dispatch_pause_or_backlog(self) -> None:
        report = run_scenario("queue_needs_queue_sample")
        by_reason = {row["reason"]: row for row in rows(report)}
        self.assertEqual(set(by_reason), {"queue_backlog", "dispatch_paused"})
        for row in by_reason.values():
            self.assertEqual(row["state"], "open")
            self.assertEqual(row["target"], "dispatcher:queue")
        self.assertEqual(report["channels"]["chat"]["failure_count"], 0)

    def test_stale_heartbeat_only_cleared_by_new_heartbeat(self) -> None:
        report = run_scenario("stale_needs_heartbeat")
        row = rows(report)[0]
        self.assertEqual(row["reason"], "state_stale")
        self.assertEqual(row["first_seen"], "2026-12-30T00:01:50Z")
        # 桥接探针在 00:02:00–00:02:20 连续健康，但不得解除心跳过期
        self.assertEqual(row["closed_at"], "2026-12-30T00:05:10Z")
        self.assertEqual(report["overall"], "recovered")


class Fix01OrderingTests(unittest.TestCase):
    def test_recurrence_after_confirmed_recovery_opens_new_incident(self) -> None:
        report = run_scenario("reopen_after_recovery")
        self.assertEqual(report["incidents"]["total"], 2)
        first, second = rows(report)
        self.assertEqual(first["closed_at"], "2026-12-30T00:00:20Z")
        self.assertEqual(second["first_seen"], "2026-12-30T00:00:30Z")
        self.assertEqual(second["closed_at"], "2026-12-30T00:00:50Z")

    def test_same_timestamp_healthy_before_failure_not_used_for_recovery(self) -> None:
        report = run_scenario("same_ts_order")
        row = rows(report)[0]
        self.assertEqual(row["first_seen"], "2026-12-30T00:00:10Z")
        self.assertEqual(row["state"], "open")
        self.assertEqual(report["incidents"]["recovery_progress"], {"INC-1": {
            "target": "service:chat",
            "channel": "chat",
            "reason": "service_unreachable",
            "recovery_streak": 1,
        }})

    def test_grace_window_boundary_allows_recovery(self) -> None:
        report = run_scenario("grace_boundary")
        row = rows(report)[0]
        self.assertEqual(row["closed_at"], "2026-12-30T00:02:20Z")
        self.assertEqual(report["incidents"]["closed"], 1)

    def test_grace_window_expiry_resets_streak(self) -> None:
        report = run_scenario("grace_expired")
        timeout_rows = [r for r in rows(report) if r["reason"] == "model_timeout"]
        self.assertEqual(len(timeout_rows), 1)
        self.assertEqual(timeout_rows[0]["state"], "open")
        self.assertIsNone(timeout_rows[0]["closed_at"])

    def test_silent_marked_when_no_observation_within_grace(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "heartbeat", "ok": true, "latency_ms": 100}',
            '{"ts": "2026-12-30T00:00:10Z", "kind": "probe", "ok": false, "latency_ms": null, "error": "connection_refused"}',
        ]
        config = HealthConfig(alert_grace_s=10.0, stale_after_s=100000.0)
        report = build_report(lines, parse_ts("2026-12-30T00:05:00Z"), config)
        row = rows(report)[0]
        self.assertEqual(row["reason"], "service_unreachable")
        self.assertTrue(row["silent"])
        self.assertEqual(row["state"], "open")


class Fix01InputValidityTests(unittest.TestCase):
    def test_http_error_without_ok_is_not_healthy(self) -> None:
        report = run_scenario("input_validity")
        bridge = report["channels"]["bridge"]
        self.assertEqual(bridge["healthy_samples"], 0)
        self.assertEqual(bridge["failure_count"], 2)  # 500 → 不可达；探针 503 明细见下
        reasons = report["reasons"]
        self.assertEqual(reasons["service_unreachable"], 2)
        self.assertEqual(reasons["probe_self_error"], 1)  # HTTP 404 无 ok → 探针自身错误
        self.assertEqual(report["quarantined"]["by_reason"]["missing_state"], 1)

    def test_nan_and_infinity_are_rejected(self) -> None:
        report = run_scenario("input_validity")
        self.assertEqual(report["quarantined"]["by_reason"]["malformed"], 1)  # NaN 不是合法 JSON
        self.assertEqual(report["quarantined"]["by_reason"]["bad_number"], 1)  # 1e999 → Infinity
        for stats in report["channels"].values():
            for field in ("p50_ms", "p95_ms"):
                self.assertIn(type(stats[field]), (float, str))

    def test_report_is_strict_json(self) -> None:
        report = run_scenario("input_validity")
        payload = json.dumps(report, ensure_ascii=False, allow_nan=False)
        decoded = json.loads(payload)
        self.assertEqual(decoded["overall"], report["overall"])
        for value in _walk(decoded):
            if isinstance(value, float):
                self.assertTrue(value == value and value not in (float("inf"), float("-inf")))

    def test_missing_state_fields_quarantined(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "heartbeat"}',
            '{"ts": "2026-12-30T00:00:10Z", "kind": "queue"}',
            '{"ts": "2026-12-30T00:00:20Z", "kind": "probe"}',
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
        self.assertEqual(report["quarantined"]["by_reason"], {"missing_state": 3})
        self.assertEqual(report["overall"], UNKNOWN)


class Fix01NotificationTests(unittest.TestCase):
    def test_preview_points_to_exact_incident(self) -> None:
        report = run_scenario("notify_two_objects")
        previews = report["recovery_previews"]
        self.assertEqual(len(previews), 2)
        ids = {p["incident_id"] for p in previews}
        closed_ids = {r["id"] for r in rows(report) if r["state"] == "closed"}
        self.assertEqual(ids, closed_ids)
        for preview in previews:
            self.assertTrue(preview["dry_run"])
            self.assertFalse(preview["delivered"])
            self.assertTrue(preview["reason"])
            self.assertTrue(preview["target"])
            self.assertEqual(len(preview["reasons"]), 1)

    def test_still_failing_target_gets_no_recovery_notice(self) -> None:
        report = run_scenario("notify_suppressed")
        self.assertEqual(report["recovery_previews"], [])
        self.assertIsNone(report["recovery_preview"])
        suppressed = report["suppressed_previews"]
        self.assertEqual(len(suppressed), 1)
        self.assertEqual(suppressed[0]["suppress_reason"], "target_still_failing")

    def test_open_incident_never_has_preview(self) -> None:
        report = run_scenario("sustained_failure")
        open_ids = {r["id"] for r in rows(report) if r["state"] == "open"}
        preview_ids = {p["incident_id"] for p in report["recovery_previews"]}
        self.assertEqual(open_ids & preview_ids, set())




class Fix02QueueConsistencyTests(unittest.TestCase):
    def test_queue_state_comes_from_latest_observation(self) -> None:
        report = run_scenario("queue_latest_observation")
        queue = report["queue"]
        self.assertEqual(queue["state"], "healthy")
        self.assertFalse(queue["dispatch_paused"])
        self.assertFalse(queue["backlog"])
        self.assertEqual(queue["latest_depth"], 3)
        self.assertEqual(queue["max_depth"], 10)
        self.assertEqual(queue["alerts"]["dispatch_paused"]["state"], "cleared")
        self.assertEqual(rows(report)[0]["closed_at"], "2026-12-30T00:00:40Z")

    def test_backlog_is_never_reported_healthy(self) -> None:
        report = run_scenario("queue_backlog_visible")
        queue = report["queue"]
        self.assertEqual(queue["state"], "backlog")
        self.assertTrue(queue["backlog"])
        self.assertNotEqual(queue["state"], "healthy")
        self.assertEqual(queue["alerts"]["queue_backlog"]["state"], "active")
        self.assertEqual(report["overall"], "critical")

    def test_pause_lifted_while_backlog_continues(self) -> None:
        report = run_scenario("queue_pause_lifted_backlog_remains")
        self.assertEqual(report["incidents"]["total"], 2)
        by_reason = {row["reason"]: row for row in rows(report)}
        self.assertEqual(by_reason["dispatch_paused"]["state"], "closed")
        self.assertEqual(by_reason["dispatch_paused"]["closed_at"], "2026-12-30T00:00:40Z")
        self.assertEqual(by_reason["queue_backlog"]["state"], "open")
        queue = report["queue"]
        self.assertEqual(queue["state"], "backlog")
        self.assertEqual(queue["alerts"]["dispatch_paused"]["state"], "cleared")
        self.assertEqual(queue["alerts"]["queue_backlog"]["state"], "active")

    def test_backlog_cleared_while_pause_continues(self) -> None:
        report = run_scenario("queue_backlog_cleared_pause_remains")
        self.assertEqual(report["incidents"]["total"], 2)
        by_reason = {row["reason"]: row for row in rows(report)}
        self.assertEqual(by_reason["queue_backlog"]["state"], "closed")
        self.assertEqual(by_reason["dispatch_paused"]["state"], "open")
        queue = report["queue"]
        self.assertEqual(queue["state"], "paused")
        self.assertFalse(queue["backlog"])
        self.assertEqual(queue["alerts"]["queue_backlog"]["state"], "cleared")
        self.assertEqual(queue["alerts"]["dispatch_paused"]["state"], "active")

    def test_single_sample_can_open_two_queue_conditions(self) -> None:
        report = run_scenario("queue_backlog_cleared_pause_remains")
        opened = {row["reason"] for row in rows(report)}
        self.assertEqual(opened, {"dispatch_paused", "queue_backlog"})
        self.assertEqual(report["incidents"]["timeline"][0]["first_seen"], "2026-12-30T00:00:00Z")
        self.assertEqual(report["incidents"]["timeline"][1]["first_seen"], "2026-12-30T00:00:00Z")

    def test_queue_without_samples_is_unknown(self) -> None:
        report = build_report(
            ['{"ts": "2026-12-30T00:00:00Z", "kind": "heartbeat", "ok": true, "latency_ms": 10}'],
            parse_ts("2026-12-30T00:00:30Z"),
        )
        self.assertEqual(report["queue"]["state"], "unknown")
        self.assertEqual(report["queue"]["alerts"]["dispatch_paused"]["state"], "none")


class Fix02InputValidationTests(unittest.TestCase):
    def test_negative_wrong_type_and_huge_values_are_quarantined(self) -> None:
        report = run_scenario("invalid_fields")
        by_reason = report["quarantined"]["by_reason"]
        self.assertEqual(by_reason["out_of_range"], 4)  # 负数深度、超大深度、HTTP 999、负 body_size
        self.assertEqual(by_reason["bad_type"], 3)  # 字符串深度、整型停派标记、字符串 ok
        self.assertEqual(by_reason["bad_number"], 1)  # 1e400 → 溢出
        self.assertEqual(report["channels"]["chat"]["sample_count"], 2)
        self.assertEqual(report["queue"]["state"], "unknown")

    def test_out_of_range_http_status_is_not_a_failure_signal(self) -> None:
        lines = ['{"ts": "2026-12-30T00:00:00Z", "kind": "probe", "http_status": 999}']
        report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
        self.assertEqual(report["quarantined"]["by_reason"], {"out_of_range": 1})
        self.assertEqual(report["channels"]["bridge"]["failure_count"], 0)
        self.assertEqual(report["incidents"]["total"], 0)

    def test_latency_sentinel_rule_still_holds(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "heartbeat", "ok": true, "latency_ms": -1}',
            '{"ts": "2026-12-30T00:00:10Z", "kind": "heartbeat", "ok": true, "latency_ms": 40}',
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
        chat = report["channels"]["chat"]
        self.assertEqual(chat["invalid_latency_samples"], 1)
        self.assertEqual(chat["latency_sample_count"], 1)
        self.assertEqual(chat["p50_ms"], 40.0)

    def test_numeric_fields_do_not_crash_the_parser(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "queue", "queue_depth": 1000000000000000000000000000000000000}',
            '{"ts": "2026-12-30T00:00:10Z", "kind": "heartbeat", "ok": true, "latency_ms": 1000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000}',
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
        self.assertIn("out_of_range", report["quarantined"]["by_reason"])
        self.assertIn("bad_number", report["quarantined"]["by_reason"])
        self.assertEqual(report["overall"], UNKNOWN)


class Fix02WatermarkTests(unittest.TestCase):
    def test_quarantined_sample_does_not_advance_watermark(self) -> None:
        report = run_scenario("watermark_after_validation")
        self.assertNotIn("late", report["quarantined"]["by_reason"])
        self.assertEqual(report["channels"]["chat"]["sample_count"], 2)
        reasons = {row["reason"] for row in rows(report)}
        self.assertIn("service_unreachable", reasons)

    def test_watermark_is_independent_per_target(self) -> None:
        report = run_scenario("watermark_cross_target")
        self.assertEqual(report["quarantined"]["by_reason"], {})
        self.assertEqual(report["channels"]["chat"]["sample_count"], 3)
        targets = {row["target"] for row in rows(report)}
        self.assertEqual(targets, {"service:chat"})


class Fix02HeartbeatTimelineTests(unittest.TestCase):
    def test_stale_event_uses_actual_target_and_channel(self) -> None:
        report = run_scenario("stale_custom_channel")
        row = rows(report)[0]
        self.assertEqual(row["reason"], "state_stale")
        self.assertEqual(row["target"], "service:chat")
        self.assertEqual(row["channel"], "chat-ops")
        self.assertEqual(report["heartbeat"]["stale"], ["service:chat/chat-ops"])

    def test_multi_object_heartbeats_kept_separate(self) -> None:
        report = run_scenario("stale_multi_object")
        heartbeat = report["heartbeat"]
        self.assertEqual(heartbeat["state"], "stale")
        self.assertEqual(heartbeat["stale"], ["service:chat-b/chat"])
        self.assertEqual(heartbeat["by_target"]["service:chat"]["chat"]["state"], "fresh")
        self.assertEqual(heartbeat["by_target"]["service:chat-b"]["chat"]["state"], "stale")
        self.assertEqual(report["overall"], "critical")

    def test_timeline_is_sorted_by_event_time(self) -> None:
        report = run_scenario("timeline_sorted")
        order = [(row["reason"], row["first_seen"]) for row in rows(report)]
        self.assertEqual(
            order,
            [
                ("state_stale", "2026-12-30T00:01:30Z"),
                ("model_timeout", "2026-12-30T00:03:20Z"),
            ],
        )

    def test_invalid_sample_is_not_recovery_evidence(self) -> None:
        report = run_scenario("invalid_as_recovery")
        row = rows(report)[0]
        self.assertEqual(row["reason"], "service_unreachable")
        self.assertEqual(row["state"], "open")
        self.assertEqual(report["incidents"]["recovery_progress"][row["id"]]["recovery_streak"], 0)
        self.assertEqual(report["recovery_previews"], [])
        self.assertGreater(report["quarantined"]["total"], 0)




class Fix03ConflictingInputTests(unittest.TestCase):
    def test_ok_true_with_error_is_quarantined(self) -> None:
        report = run_scenario("conflicting_ok_error")
        self.assertEqual(report["quarantined"]["by_reason"], {"conflicting_state": 2})
        self.assertEqual(report["channels"]["chat"]["sample_count"], 2)

    def test_conflict_never_acts_as_recovery_evidence(self) -> None:
        report = run_scenario("conflicting_ok_error")
        row = rows(report)[0]
        self.assertEqual(row["reason"], "service_unreachable")
        self.assertEqual(row["state"], "open")
        self.assertEqual(report["incidents"]["recovery_progress"][row["id"]]["recovery_streak"], 0)
        self.assertEqual(report["recovery_previews"], [])

    def test_conflict_never_refreshes_valid_heartbeat(self) -> None:
        report = run_scenario("conflicting_ok_error")
        self.assertEqual(report["heartbeat"]["last_heartbeat"], "2026-12-30T00:00:00Z")

    def test_conflict_beats_ok_even_on_probe_channel(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "probe", "ok": true, "body_size": 64, '
            '"http_status": 200, "error": "connection_refused"}'
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
        self.assertEqual(report["quarantined"]["by_reason"], {"conflicting_state": 1})
        self.assertEqual(report["channels"]["bridge"]["sample_count"], 0)


class Fix03HttpStatusTests(unittest.TestCase):
    def test_non_2xx_beats_ok_and_empty_body(self) -> None:
        report = run_scenario("http_status_matrix")
        bridge = report["channels"]["bridge"]
        self.assertEqual(bridge["healthy_samples"], 1)
        self.assertEqual(bridge["failure_count"], 2)  # 500 与 503（即使 ok=true、body_size=0）
        self.assertEqual(bridge["inconclusive_samples"], 3)  # 401 / 403 / 429
        self.assertEqual(bridge["empty_response_samples"], 1)  # 200 空正文
        self.assertEqual(report["reasons"], {"probe_self_error": 3, "service_unreachable": 2})

    def test_503_with_ok_true_is_still_a_failure(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "probe", "ok": true, "http_status": 503, '
            '"body_size": 0}'
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
        self.assertEqual(report["channels"]["bridge"]["failure_count"], 1)
        self.assertEqual(report["reasons"], {"service_unreachable": 1})
        self.assertEqual(report["overall"], "critical")

    def test_200_empty_body_keeps_inconclusive_semantics(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "probe", "ok": true, "http_status": 200, '
            '"body_size": 0, "latency_ms": 30}'
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
        bridge = report["channels"]["bridge"]
        self.assertEqual(bridge["empty_response_samples"], 1)
        self.assertEqual(bridge["conclusive_samples"], 0)
        self.assertEqual(bridge["failure_count"], 0)
        self.assertEqual(bridge["p50_ms"], UNKNOWN)
        self.assertEqual(report["overall"], UNKNOWN)

    def test_4xx_is_probe_self_error_not_service_failure(self) -> None:
        for status in (401, 403, 429):
            lines = [
                f'{{"ts": "2026-12-30T00:00:00Z", "kind": "probe", "ok": true, "http_status": {status}}}'
            ]
            report = build_report(lines, parse_ts("2026-12-30T00:00:30Z"))
            self.assertEqual(report["reasons"], {"probe_self_error": 1}, msg=f"status={status}")
            self.assertEqual(report["channels"]["bridge"]["failure_count"], 0)


class Fix03RecoveryTests(unittest.TestCase):
    def test_fault_interrupts_consecutive_healthy_confirmation(self) -> None:
        report = run_scenario("fault_alternation")
        by_reason = {row["reason"]: row for row in rows(report)}
        # 没有中断时 model_timeout 应在 00:00:30 关闭；被 db_busy 中断后推迟到 00:00:40
        self.assertEqual(by_reason["model_timeout"]["closed_at"], "2026-12-30T00:00:40Z")
        self.assertEqual(by_reason["db_busy"]["closed_at"], "2026-12-30T00:00:40Z")

    def test_consecutive_healthy_samples_close_incident(self) -> None:
        report = run_scenario("consecutive_health")
        row = rows(report)[0]
        self.assertEqual(row["closed_at"], "2026-12-30T00:00:20Z")
        self.assertEqual(report["overall"], "recovered")

    def test_interruption_is_scoped_to_same_object_channel_kind(self) -> None:
        lines = [
            '{"ts": "2026-12-30T00:00:00Z", "kind": "probe", "ok": false, "error": "connection_refused"}',
            '{"ts": "2026-12-30T00:00:10Z", "kind": "probe", "ok": true, "latency_ms": 40, "body_size": 10}',
            '{"ts": "2026-12-30T00:00:20Z", "kind": "heartbeat", "ok": false, "error": "db_busy"}',
            '{"ts": "2026-12-30T00:00:30Z", "kind": "probe", "ok": true, "latency_ms": 40, "body_size": 10}',
        ]
        report = build_report(lines, parse_ts("2026-12-30T00:00:50Z"))
        bridge = [r for r in rows(report) if r["channel"] == "bridge"][0]
        self.assertEqual(bridge["closed_at"], "2026-12-30T00:00:30Z")

    def test_queue_conditions_keep_their_own_evidence(self) -> None:
        report = run_scenario("queue_pause_lifted_backlog_remains")
        by_reason = {row["reason"]: row for row in rows(report)}
        self.assertEqual(by_reason["dispatch_paused"]["state"], "closed")
        self.assertEqual(by_reason["queue_backlog"]["state"], "open")


class Fix03RobustnessTests(unittest.TestCase):
    def test_time_overflow_is_quarantined_without_crashing(self) -> None:
        report = run_scenario("ts_overflow")
        self.assertEqual(report["quarantined"]["by_reason"], {"malformed": 1, "out_of_range": 2})

    def test_samples_after_abnormal_input_still_count(self) -> None:
        report = run_scenario("ts_overflow")
        chat = report["channels"]["chat"]
        self.assertEqual(chat["sample_count"], 2)
        self.assertEqual(chat["healthy_samples"], 2)
        self.assertEqual(chat["p50_ms"], 100.0)
        self.assertEqual(report["overall"], "healthy")

    def test_revision_and_strict_json(self) -> None:
        report = run_scenario("conflicting_ok_error")
        self.assertEqual(report["revision"], "Fix03")
        payload = json.dumps(report, ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(payload)["revision"], "Fix03")


if __name__ == "__main__":
    unittest.main()
