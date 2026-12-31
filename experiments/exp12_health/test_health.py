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
        self.assertEqual(report["reasons"], {"db_busy": 2, "dispatch_paused": 1, "queue_backlog": 1})
        self.assertEqual(report["queue"]["max_depth"], 80)
        self.assertTrue(report["queue"]["dispatch_paused"])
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


if __name__ == "__main__":
    unittest.main()
