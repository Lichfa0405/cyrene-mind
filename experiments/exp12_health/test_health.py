"""EXP-12 验收测试：正反例均基于 samples/scenarios 下的自建合成数据。

运行（仓库根目录）：
    python -m unittest experiments.exp12_health.test_health -v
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
        self.assertEqual(incidents["timeline"][0]["reasons"], ["session_error"])
        self.assertEqual(incidents["timeline"][0]["closed_at"], "2026-12-30T00:01:00Z")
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
        report = run_scenario("taxonomy_queue")
        self.assertEqual(report["reasons"]["db_busy"], 2)
        self.assertEqual(report["reasons"]["queue_backlog"], 1)
        self.assertEqual(report["reasons"]["dispatch_paused"], 1)
        self.assertEqual(report["queue"]["max_depth"], 80)
        self.assertTrue(report["queue"]["dispatch_paused"])
        self.assertEqual(report["channels"]["ops"]["failure_count"], 2)
        self.assertEqual(report["incidents"]["total"], 1)
        self.assertEqual(
            sorted(report["incidents"]["timeline"][0]["reasons"]),
            ["db_busy", "dispatch_paused", "queue_backlog"],
        )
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
        report = run_scenario("transient_jitter")
        self.assertEqual(report["channels"]["chat"]["failure_rate"], 0.2)
        incidents = report["incidents"]
        self.assertEqual(incidents["total"], 1)
        self.assertEqual(incidents["closed"], 1)
        row = incidents["timeline"][0]
        self.assertEqual(row["event_count"], 2)
        self.assertEqual(row["first_seen"], "2026-12-30T00:00:20Z")
        self.assertEqual(row["last_seen"], "2026-12-30T00:00:50Z")
        self.assertEqual(row["closed_at"], "2026-12-30T00:01:10Z")
        self.assertEqual(report["overall"], "recovered")
        self.assertIsNotNone(report["recovery_preview"])

    def test_sustained_failure_stays_open(self) -> None:
        report = run_scenario("sustained_failure")
        incidents = report["incidents"]
        self.assertEqual(incidents["total"], 1)
        self.assertEqual(incidents["open"], 1)
        self.assertEqual(incidents["closed"], 0)
        self.assertIsNone(incidents["timeline"][0]["closed_at"])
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


if __name__ == "__main__":
    unittest.main()
