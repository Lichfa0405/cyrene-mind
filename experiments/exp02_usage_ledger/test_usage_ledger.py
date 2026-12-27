"""EXP-02 用量与费用核算验收测试（标准库 unittest，离线合成）。"""

from __future__ import annotations

import contextlib
import decimal
import io
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from experiments.exp02_usage_ledger import cli
from experiments.exp02_usage_ledger.usage_ledger import (
    Budget,
    RateTable,
    ValidationError,
    build_ledger,
    build_ledger_from_paths,
    decimal_str,
    load_budgets_from_document,
)

PACKAGE_DIR = Path(__file__).resolve().parent
SAMPLES = PACKAGE_DIR / "samples"
REPO_ROOT = PACKAGE_DIR.parents[1]
_OMIT = object()


def make_rate(
    model: str = "m-a",
    currency: str = "CNY",
    start: str = "2026-03-01T00:00:00Z",
    hit: str = "1",
    miss: str = "1",
    output: str = "1",
    end: Optional[str] = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "model": model,
        "currency": currency,
        "effective_from": start,
        "cache_hit_input_per_million": hit,
        "cache_miss_input_per_million": miss,
        "output_per_million": output,
    }
    if end is not None:
        item["effective_to"] = end
    return item


def make_rates(*items: dict[str, Any]) -> RateTable:
    return RateTable.from_document({"rates": list(items)})


def make_receipt(
    call_id: str,
    *,
    task: str = "task-a",
    model: str = "m-a",
    ts: str = "2026-03-01T12:00:00Z",
    status: str = "success",
    usage: Any = _OMIT,
    **extra: Any,
) -> str:
    document: dict[str, Any] = {
        "call_id": call_id,
        "task_id": task,
        "model": model,
        "timestamp": ts,
        "status": status,
    }
    if usage is not _OMIT:
        document["usage"] = usage
    document.update(extra)
    return json.dumps(document, ensure_ascii=False)


def full_usage(hit: int = 100, miss: int = 200, output: int = 300) -> dict[str, int]:
    return {
        "cache_hit_input_tokens": hit,
        "cache_miss_input_tokens": miss,
        "output_tokens": output,
    }


def ledger(
    lines: list[str],
    rates: RateTable,
    budgets: Optional[list[Budget]] = None,
) -> dict[str, Any]:
    return build_ledger(lines, rates, budgets or [])


class SampleBillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = build_ledger_from_paths(
            SAMPLES / "receipts.jsonl", SAMPLES / "rates.json", SAMPLES / "budgets.json"
        )
        cls.expected = json.loads((SAMPLES / "expected_bill.json").read_text(encoding="utf-8"))
        cls.buckets = {
            (bucket["date"], bucket["task_id"], bucket["model"]): bucket
            for bucket in cls.report["buckets"]
        }

    def test_sample_report_matches_expected_snapshot(self) -> None:
        self.assertEqual(self.report, self.expected)

    def test_hand_calculated_report_alpha_day_one(self) -> None:
        bucket = self.buckets[("2026-03-01", "task-report", "synth-alpha")]
        self.assertEqual(bucket["calls_total"], 3)
        self.assertEqual(bucket["known_cost_calls"], 2)
        self.assertEqual(bucket["unknown_cost_calls"], 0)
        self.assertEqual(bucket["failed_no_usage_calls"], 1)
        self.assertEqual(bucket["usage_calls"], 2)
        self.assertEqual(bucket["duplicate_replays"], 1)
        self.assertEqual(
            bucket["usage"],
            {
                "cache_hit_input_tokens": 1000,
                "cache_miss_input_tokens": 6000,
                "output_tokens": 1500,
                "total_input_tokens": 7000,
            },
        )
        self.assertEqual(bucket["known_cost"], {"CNY": "0.0091"})
        self.assertEqual(bucket["unknown_reasons"], {})

    def test_hand_calculated_report_alpha_day_two_rate_change(self) -> None:
        bucket = self.buckets[("2026-03-02", "task-report", "synth-alpha")]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["known_cost_calls"], 1)
        self.assertEqual(bucket["known_cost"], {"CNY": "0.0102"})
        self.assertEqual(
            bucket["usage"],
            {
                "cache_hit_input_tokens": 1000,
                "cache_miss_input_tokens": 4000,
                "output_tokens": 500,
                "total_input_tokens": 5000,
            },
        )

    def test_hand_calculated_report_other_currencies(self) -> None:
        beta = self.buckets[("2026-03-01", "task-report", "synth-beta")]
        self.assertEqual(beta["known_cost"], {"USD": "0.00255"})
        self.assertEqual(beta["usage"]["total_input_tokens"], 3000)
        zero = self.buckets[("2026-03-01", "task-report", "synth-zero")]
        self.assertEqual(zero["known_cost"], {"JPY": "0"})
        self.assertEqual(zero["known_cost_calls"], 1)
        self.assertEqual(zero["unknown_cost_calls"], 0)
        self.assertEqual(zero["usage"]["total_input_tokens"], 1000)

    def test_hand_calculated_report_unknown_cases(self) -> None:
        ingest_alpha = self.buckets[("2026-03-01", "task-ingest", "synth-alpha")]
        self.assertEqual(ingest_alpha["calls_total"], 4)
        self.assertEqual(ingest_alpha["known_cost_calls"], 1)
        self.assertEqual(ingest_alpha["unknown_cost_calls"], 3)
        self.assertEqual(ingest_alpha["usage_calls"], 1)
        self.assertEqual(ingest_alpha["known_cost"], {"CNY": "0.001"})
        self.assertEqual(
            ingest_alpha["unknown_reasons"],
            {
                "cache_fields_missing": 1,
                "conflicting_replay": 1,
                "usage_missing": 1,
            },
        )
        self.assertEqual(
            ingest_alpha["usage"],
            {
                "cache_hit_input_tokens": 0,
                "cache_miss_input_tokens": 1000,
                "output_tokens": 0,
                "total_input_tokens": 1000,
            },
        )
        later = self.buckets[("2026-03-01", "task-ingest", "synth-later")]
        self.assertEqual(later["known_cost_calls"], 0)
        self.assertEqual(later["unknown_cost_calls"], 1)
        self.assertEqual(later["known_cost"], {})
        self.assertEqual(later["unknown_reasons"], {"rate_missing": 1})
        self.assertEqual(later["usage"]["total_input_tokens"], 1000)
        self.assertEqual(later["usage"]["output_tokens"], 50)

    def test_hand_calculated_totals(self) -> None:
        totals = self.report["totals"]
        self.assertEqual(totals["calls_total"], 11)
        self.assertEqual(totals["known_cost_calls"], 6)
        self.assertEqual(totals["unknown_cost_calls"], 4)
        self.assertEqual(totals["failed_no_usage_calls"], 1)
        self.assertEqual(totals["usage_calls"], 7)
        self.assertEqual(totals["duplicate_replays"], 1)
        self.assertEqual(totals["invalid_lines"], 0)
        self.assertEqual(
            totals["usage"],
            {
                "cache_hit_input_tokens": 3600,
                "cache_miss_input_tokens": 14400,
                "output_tokens": 3250,
                "total_input_tokens": 18000,
            },
        )
        self.assertEqual(totals["known_cost"], {"CNY": "0.0203", "JPY": "0", "USD": "0.00255"})
        self.assertEqual(
            totals["unknown_reasons"],
            {
                "cache_fields_missing": 1,
                "conflicting_replay": 1,
                "rate_missing": 1,
                "usage_missing": 1,
            },
        )

    def test_budget_alerts_are_advisory_only(self) -> None:
        alerts = self.report["budget_alerts"]
        self.assertEqual(len(alerts), 2)
        ingest, report = alerts
        self.assertEqual(ingest["task_id"], "task-ingest")
        self.assertEqual(ingest["known_cost"], "0.001")
        self.assertEqual(ingest["limit"], "1")
        self.assertEqual(ingest["status"], "ok")
        self.assertEqual(ingest["unknown_cost_calls"], 4)
        self.assertTrue(ingest["advisory_only"])
        self.assertFalse(ingest["service_stopped"])
        self.assertEqual(report["task_id"], "task-report")
        self.assertEqual(report["currency"], "CNY")
        self.assertEqual(report["known_cost"], "0.0193")
        self.assertEqual(report["limit"], "0.01")
        self.assertEqual(report["unknown_cost_calls"], 0)
        self.assertEqual(report["status"], "exceeded")
        self.assertTrue(report["advisory_only"])
        self.assertFalse(report["service_stopped"])

    def test_issues_include_conflict_and_unknown_reasons(self) -> None:
        issues = self.report["issues"]
        self.assertEqual(len(issues), 4)
        conflict = [issue for issue in issues if issue["kind"] == "conflict"]
        self.assertEqual(len(conflict), 1)
        self.assertEqual(conflict[0]["call_id"], "c-conflict")
        self.assertEqual(conflict[0]["lines"], [10, 11])
        self.assertEqual(conflict[0]["fields"], ["usage.output_tokens"])
        unknown = [issue for issue in issues if issue["kind"] == "unknown_cost"]
        self.assertEqual(
            [issue["reason"] for issue in unknown],
            ["cache_fields_missing", "usage_missing", "rate_missing"],
        )

    def test_amounts_are_exact_decimal_strings(self) -> None:
        for bucket in self.report["buckets"]:
            for amount in bucket["known_cost"].values():
                self.assertIsInstance(amount, str)
        for amount in self.report["totals"]["known_cost"].values():
            self.assertIsInstance(amount, str)
        json.dumps(self.report)

    def test_cli_json_matches_expected_snapshot(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "experiments.exp02_usage_ledger.cli"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), self.expected)

    def test_cli_text_shows_bill_and_limits(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "experiments.exp02_usage_ledger.cli",
                "--format",
                "text",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("TOTALS calls=11 known=6 unknown=4", completed.stdout)
        self.assertIn("known_cost CNY=0.0203 JPY=0 USD=0.00255", completed.stdout)
        self.assertIn("task-report CNY: known=0.0193 limit=0.01 status=exceeded", completed.stdout)
        self.assertIn("service_stopped=false", completed.stdout)
        self.assertIn("ISSUES 4", completed.stdout)

    def test_cli_output_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "bill.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    "-m",
                    "experiments.exp02_usage_ledger.cli",
                    "--output",
                    str(output),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), self.expected)

    def test_cli_errors_return_exit_code_two(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = cli.main(["--receipts", str(SAMPLES / "does-not-exist.jsonl")])
        self.assertEqual(code, 2)
        self.assertIn("error:", stderr.getvalue())
        with tempfile.TemporaryDirectory() as tmp:
            bad_rates = Path(tmp) / "rates.json"
            bad_rates.write_text("{bad", encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = cli.main(["--rates", str(bad_rates)])
            self.assertEqual(code, 2)
            self.assertIn("error:", stderr.getvalue())

    def test_render_text_contains_bucket_values(self) -> None:
        from experiments.exp02_usage_ledger.usage_ledger import render_text

        rendered = render_text(self.report)
        self.assertIn("[2026-03-02] task-report / synth-alpha", rendered)
        self.assertIn("known_cost CNY=0.0102", rendered)
        self.assertIn("unknown_reasons rate_missing=1", rendered)


class PricingTests(unittest.TestCase):
    def test_cross_day_rate_change_and_exact_boundary(self) -> None:
        rates = make_rates(
            make_rate(
                start="2026-03-01T00:00:00Z",
                end="2026-03-02T00:00:00Z",
                hit="0.10",
                miss="1.00",
                output="2.00",
            ),
            make_rate(
                start="2026-03-02T00:00:00Z",
                hit="0.20",
                miss="2.00",
                output="4.00",
            ),
        )
        lines = [
            make_receipt("c1", ts="2026-03-01T23:59:59Z", usage=full_usage(1000, 0, 0)),
            make_receipt("c2", ts="2026-03-02T00:00:00Z", usage=full_usage(1000, 0, 0)),
        ]
        report = ledger(lines, rates)
        self.assertEqual([bucket["date"] for bucket in report["buckets"]], [
            "2026-03-01",
            "2026-03-02",
        ])
        self.assertEqual(report["buckets"][0]["known_cost"], {"CNY": "0.0001"})
        self.assertEqual(report["buckets"][1]["known_cost"], {"CNY": "0.0002"})
        self.assertEqual(report["totals"]["known_cost"], {"CNY": "0.0003"})

    def test_timezone_offset_uses_utc_date_and_rate(self) -> None:
        rates = make_rates(
            make_rate(
                start="2026-03-01T00:00:00Z",
                end="2026-03-02T00:00:00Z",
                hit="0.10",
                miss="1.00",
                output="2.00",
            ),
            make_rate(start="2026-03-02T00:00:00Z", hit="0.20", miss="2.00", output="4.00"),
        )
        lines = [
            make_receipt("c1", ts="2026-03-02T00:30:00+08:00", usage=full_usage(1000, 0, 0))
        ]
        report = ledger(lines, rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["date"], "2026-03-01")
        self.assertEqual(bucket["known_cost"], {"CNY": "0.0001"})

    def test_offset_representation_replay_is_duplicate(self) -> None:
        rates = make_rates(make_rate())
        usage = full_usage()
        lines = [
            make_receipt("c1", ts="2026-03-01T12:00:00Z", usage=usage),
            make_receipt("c1", ts="2026-03-01T20:00:00+08:00", usage=usage),
        ]
        report = ledger(lines, rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["duplicate_replays"], 1)
        self.assertEqual(bucket["unknown_cost_calls"], 0)

    def test_zero_rate_is_known_zero_not_unknown(self) -> None:
        rates = make_rates(make_rate(currency="JPY", hit="0", miss="0", output="0"))
        report = ledger([make_receipt("c1", usage=full_usage())], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["known_cost_calls"], 1)
        self.assertEqual(bucket["unknown_cost_calls"], 0)
        self.assertEqual(bucket["known_cost"], {"JPY": "0"})
        self.assertEqual(bucket["unknown_reasons"], {})
        self.assertEqual(report["issues"], [])

    def test_exact_decimal_no_float_drift(self) -> None:
        rates = make_rates(make_rate(hit="0.1", miss="0", output="0"))
        report = ledger([make_receipt("c1", usage=full_usage(3, 0, 0))], rates)
        self.assertEqual(report["buckets"][0]["known_cost"], {"CNY": "0.0000003"})
        tiny = make_rates(make_rate(hit="0.000001", miss="0", output="0"))
        report = ledger([make_receipt("c1", usage=full_usage(1, 0, 0))], tiny)
        self.assertEqual(report["buckets"][0]["known_cost"], {"CNY": "0.000000000001"})
        self.assertEqual(decimal_str(Decimal("0.000")), "0")
        self.assertEqual(decimal_str(Decimal("12.3400")), "12.34")
        self.assertEqual(decimal_str(Decimal("1E-12")), "0.000000000001")

    def test_missing_rate_gap_keeps_usage_but_marks_unknown(self) -> None:
        rates = make_rates(
            make_rate(
                start="2026-03-01T00:00:00Z",
                end="2026-03-02T00:00:00Z",
            )
        )
        receipt = make_receipt(
            "c1", ts="2026-03-02T00:00:01Z", usage=full_usage(100, 200, 300)
        )
        report = ledger([receipt], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["date"], "2026-03-02")
        self.assertEqual(bucket["known_cost_calls"], 0)
        self.assertEqual(bucket["unknown_cost_calls"], 1)
        self.assertEqual(bucket["known_cost"], {})
        self.assertEqual(bucket["unknown_reasons"], {"rate_missing": 1})
        self.assertEqual(bucket["usage_calls"], 1)
        self.assertEqual(bucket["usage"]["total_input_tokens"], 300)
        self.assertEqual(bucket["usage"]["output_tokens"], 300)
        self.assertEqual(
            report["issues"][0],
            {
                "kind": "unknown_cost",
                "call_id": "c1",
                "reason": "rate_missing",
                "date": "2026-03-02",
                "task_id": "task-a",
                "model": "m-a",
            },
        )

    def test_unknown_model_is_rate_missing(self) -> None:
        rates = make_rates(make_rate())
        report = ledger(
            [make_receipt("c1", model="m-unknown", usage=full_usage(1, 2, 3))], rates
        )
        bucket = report["buckets"][0]
        self.assertEqual(bucket["unknown_reasons"], {"rate_missing": 1})
        self.assertEqual(bucket["usage"]["total_input_tokens"], 3)

    def test_currencies_are_summed_separately(self) -> None:
        rates = make_rates(
            make_rate(model="m-cny", currency="CNY", hit="1", miss="0", output="0"),
            make_rate(model="m-usd", currency="USD", hit="10", miss="0", output="0"),
        )
        lines = [
            make_receipt("c1", model="m-cny", usage=full_usage(100, 0, 0)),
            make_receipt("c2", model="m-usd", usage=full_usage(100, 0, 0)),
        ]
        budgets = [Budget(task_id="task-a", currency="CNY", limit=Decimal("0.00005"))]
        report = ledger(lines, rates, budgets)
        self.assertEqual(len(report["buckets"]), 2)
        self.assertEqual(report["totals"]["known_cost"], {"CNY": "0.0001", "USD": "0.001"})
        alert = report["budget_alerts"][0]
        self.assertEqual(alert["currency"], "CNY")
        self.assertEqual(alert["known_cost"], "0.0001")
        self.assertEqual(alert["status"], "exceeded")

    def test_date_only_effective_from_means_midnight_utc(self) -> None:
        rates = make_rates(make_rate(start="2026-03-01"))
        before = make_receipt("c1", ts="2026-02-28T23:59:59Z", usage=full_usage(1, 1, 1))
        at_start = make_receipt("c2", ts="2026-03-01T00:00:00Z", usage=full_usage(1, 1, 1))
        report = ledger([before, at_start], rates)
        buckets = {bucket["date"]: bucket for bucket in report["buckets"]}
        self.assertEqual(buckets["2026-02-28"]["unknown_reasons"], {"rate_missing": 1})
        self.assertEqual(buckets["2026-03-01"]["known_cost_calls"], 1)

    def test_rate_table_rejects_overlap(self) -> None:
        with self.assertRaises(ValidationError):
            make_rates(
                make_rate(start="2026-03-01T00:00:00Z", end="2026-03-03T00:00:00Z"),
                make_rate(start="2026-03-02T00:00:00Z"),
            )
        with self.assertRaises(ValidationError):
            make_rates(
                make_rate(start="2026-03-01T00:00:00Z"),
                make_rate(start="2026-03-02T00:00:00Z"),
            )
        contiguous = make_rates(
            make_rate(start="2026-03-01T00:00:00Z", end="2026-03-02T00:00:00Z"),
            make_rate(start="2026-03-02T00:00:00Z"),
        )
        self.assertIsNotNone(contiguous.lookup("m-a", parse_utc("2026-03-02T00:00:00Z")))

    def test_rate_table_rejects_invalid_entries(self) -> None:
        cases = {
            "root_not_dict": [],
            "rates_missing": {},
            "entry_not_dict": {"rates": ["x"]},
            "missing_field": {"rates": [{"model": "m-a", "currency": "CNY"}]},
            "unknown_field": {"rates": [dict(make_rate(), extra="x")]},
            "float_rate": {"rates": [make_rate(hit=0.1)]},
            "negative_rate": {"rates": [make_rate(hit="-0.1")]},
            "too_many_decimals": {"rates": [make_rate(hit="0.1234567")]},
            "bad_currency": {"rates": [make_rate(currency="cny")]},
            "bad_model": {"rates": [make_rate(model="bad model!")]},
            "end_before_start": {
                "rates": [
                    make_rate(
                        start="2026-03-02T00:00:00Z",
                        end="2026-03-01T00:00:00Z",
                    )
                ]
            },
            "end_equals_start": {
                "rates": [
                    make_rate(
                        start="2026-03-01T00:00:00Z",
                        end="2026-03-01T00:00:00Z",
                    )
                ]
            },
            "naive_effective_from": {
                "rates": [make_rate(start="2026-03-01T00:00:00")]
            },
            "bad_date": {"rates": [make_rate(start="2026-13-01")]},
            "huge_rate": {"rates": [make_rate(hit="1000000001")]},
        }
        for name, document in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ValidationError):
                    RateTable.from_document(document)

    def test_parse_timestamp_rejects_naive(self) -> None:
        from experiments.exp02_usage_ledger.usage_ledger import parse_timestamp

        for value in ("2026-03-01T12:00:00", "2026-03-01", "", "not-a-time", 123):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    parse_timestamp(value)


class DedupeTests(unittest.TestCase):
    def test_exact_replay_is_counted_once(self) -> None:
        rates = make_rates(make_rate())
        line = make_receipt("c1", usage=full_usage(100, 200, 300))
        report = ledger([line, line, line], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["duplicate_replays"], 2)
        self.assertEqual(bucket["known_cost_calls"], 1)
        self.assertEqual(bucket["usage_calls"], 1)
        self.assertEqual(bucket["usage"]["total_input_tokens"], 300)
        self.assertEqual(bucket["known_cost"], {"CNY": "0.0006"})
        self.assertEqual(report["totals"]["calls_total"], 1)
        self.assertEqual(report["totals"]["duplicate_replays"], 2)

    def test_reordered_keys_replay_is_same_receipt(self) -> None:
        rates = make_rates(make_rate())
        first = {
            "call_id": "c1",
            "task_id": "task-a",
            "model": "m-a",
            "timestamp": "2026-03-01T12:00:00Z",
            "status": "success",
            "usage": {
                "cache_hit_input_tokens": 100,
                "cache_miss_input_tokens": 200,
                "output_tokens": 300,
            },
        }
        second = {
            "usage": {
                "output_tokens": 300,
                "cache_miss_input_tokens": 200,
                "cache_hit_input_tokens": 100,
            },
            "status": "success",
            "timestamp": "2026-03-01T12:00:00Z",
            "model": "m-a",
            "task_id": "task-a",
            "call_id": "c1",
        }
        report = ledger([json.dumps(first), json.dumps(second)], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["duplicate_replays"], 1)
        self.assertEqual(report["issues"], [])

    def test_same_task_multiple_attempts_are_distinct_calls(self) -> None:
        rates = make_rates(make_rate())
        lines = [
            make_receipt("c1", usage=full_usage()),
            make_receipt("c2", usage=full_usage()),
        ]
        report = ledger(lines, rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 2)
        self.assertEqual(bucket["duplicate_replays"], 0)
        self.assertEqual(bucket["known_cost_calls"], 2)
        self.assertEqual(bucket["known_cost"], {"CNY": "0.0012"})
        self.assertEqual(bucket["usage"]["cache_hit_input_tokens"], 200)

    def test_same_call_id_numeric_conflict_is_unknown_once(self) -> None:
        rates = make_rates(make_rate())
        lines = [
            make_receipt("c1", usage=full_usage(100, 200, 300)),
            make_receipt("c1", usage=full_usage(100, 200, 400)),
        ]
        report = ledger(lines, rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["known_cost_calls"], 0)
        self.assertEqual(bucket["unknown_cost_calls"], 1)
        self.assertEqual(bucket["usage_calls"], 0)
        self.assertEqual(bucket["usage"]["total_input_tokens"], 0)
        self.assertEqual(bucket["known_cost"], {})
        self.assertEqual(bucket["unknown_reasons"], {"conflicting_replay": 1})
        self.assertEqual(len(report["issues"]), 1)
        issue = report["issues"][0]
        self.assertEqual(issue["kind"], "conflict")
        self.assertEqual(issue["fields"], ["usage.output_tokens"])
        self.assertEqual(issue["lines"], [1, 2])
        self.assertEqual(report["totals"]["unknown_cost_calls"], 1)
        self.assertEqual(report["totals"]["known_cost"], {})

    def test_conflict_with_repeated_payload_is_not_replay(self) -> None:
        rates = make_rates(make_rate())
        first = make_receipt("c1", usage=full_usage(100, 200, 300))
        second = make_receipt("c1", usage=full_usage(100, 200, 400))
        report = ledger([first, second, first], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["duplicate_replays"], 0)
        self.assertEqual(bucket["unknown_cost_calls"], 1)
        self.assertEqual(report["issues"][0]["lines"], [1, 2, 3])

    def test_conflict_attribution_uses_first_seen_bucket(self) -> None:
        rates = make_rates(make_rate())
        lines = [
            make_receipt("c1", task="task-a", usage=full_usage(100, 200, 300)),
            make_receipt("c1", task="task-b", usage=full_usage(100, 200, 300)),
        ]
        report = ledger(lines, rates)
        self.assertEqual(len(report["buckets"]), 1)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["task_id"], "task-a")
        self.assertEqual(bucket["unknown_cost_calls"], 1)
        self.assertEqual(report["totals"]["calls_total"], 1)
        issue = report["issues"][0]
        self.assertEqual(issue["task_id"], "task-a")
        self.assertIn("task_id", issue["fields"])

    def test_conflict_on_non_numeric_fields(self) -> None:
        rates = make_rates(make_rate())
        lines = [
            make_receipt("c1", status="success", usage=full_usage()),
            make_receipt("c1", status="failed", usage=full_usage()),
        ]
        report = ledger(lines, rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["unknown_reasons"], {"conflicting_replay": 1})
        self.assertEqual(report["issues"][0]["fields"], ["status"])


class UsageSemanticsTests(unittest.TestCase):
    def test_success_missing_usage_is_unknown_not_zero(self) -> None:
        rates = make_rates(make_rate())
        for name, usage in (("omitted", _OMIT), ("null", None), ("empty", {})):
            with self.subTest(name=name):
                report = ledger([make_receipt("c1", usage=usage)], rates)
                bucket = report["buckets"][0]
                self.assertEqual(bucket["calls_total"], 1)
                self.assertEqual(bucket["known_cost_calls"], 0)
                self.assertEqual(bucket["unknown_cost_calls"], 1)
                self.assertEqual(bucket["failed_no_usage_calls"], 0)
                self.assertEqual(bucket["usage_calls"], 0)
                self.assertEqual(bucket["usage"]["total_input_tokens"], 0)
                self.assertEqual(bucket["known_cost"], {})
                self.assertEqual(bucket["unknown_reasons"], {"usage_missing": 1})

    def test_cache_fields_missing_is_unknown_and_never_derived(self) -> None:
        rates = make_rates(make_rate())
        cases = (
            {"cache_hit_input_tokens": 100, "output_tokens": 50},
            {"cache_miss_input_tokens": 100, "output_tokens": 50},
            {"cache_hit_input_tokens": 100, "input_tokens": 300, "output_tokens": 50},
        )
        for index, usage in enumerate(cases):
            with self.subTest(index=index):
                report = ledger(
                    [make_receipt("c1", usage=usage)],
                    rates,
                )
                bucket = report["buckets"][0]
                self.assertEqual(bucket["known_cost_calls"], 0)
                self.assertEqual(bucket["unknown_cost_calls"], 1)
                self.assertEqual(bucket["usage_calls"], 0)
                self.assertEqual(bucket["usage"]["total_input_tokens"], 0)
                self.assertEqual(bucket["known_cost"], {})
                self.assertEqual(bucket["unknown_reasons"], {"cache_fields_missing": 1})

    def test_cache_field_null_value_is_invalid_receipt(self) -> None:
        rates = make_rates(make_rate())
        usage = {
            "cache_hit_input_tokens": 100,
            "cache_miss_input_tokens": None,
            "output_tokens": 50,
        }
        report = ledger([make_receipt("c1", usage=usage)], rates)
        self.assertEqual(report["buckets"], [])
        self.assertEqual(report["totals"]["invalid_lines"], 1)
        self.assertEqual(report["issues"][0]["kind"], "invalid_receipt")

    def test_output_missing_is_unknown(self) -> None:
        rates = make_rates(make_rate())
        usage = {"cache_hit_input_tokens": 100, "cache_miss_input_tokens": 200}
        report = ledger([make_receipt("c1", usage=usage)], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["unknown_reasons"], {"output_missing": 1})
        self.assertEqual(bucket["usage_calls"], 0)
        self.assertEqual(bucket["known_cost"], {})

    def test_failed_without_usage_is_non_billable_not_unknown(self) -> None:
        rates = make_rates(make_rate())
        for name, usage in (("omitted", _OMIT), ("null", None), ("empty", {})):
            with self.subTest(name=name):
                report = ledger([make_receipt("c1", status="failed", usage=usage)], rates)
                bucket = report["buckets"][0]
                self.assertEqual(bucket["calls_total"], 1)
                self.assertEqual(bucket["failed_no_usage_calls"], 1)
                self.assertEqual(bucket["unknown_cost_calls"], 0)
                self.assertEqual(bucket["known_cost_calls"], 0)
                self.assertEqual(bucket["usage_calls"], 0)
                self.assertEqual(bucket["usage"]["total_input_tokens"], 0)
                self.assertEqual(bucket["known_cost"], {})
                self.assertEqual(bucket["unknown_reasons"], {})
                self.assertEqual(report["issues"], [])

    def test_failed_with_complete_usage_is_billed(self) -> None:
        rates = make_rates(make_rate())
        receipt = make_receipt("c1", status="failed", usage=full_usage(100, 200, 300))
        report = ledger([receipt], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["failed_no_usage_calls"], 0)
        self.assertEqual(bucket["known_cost_calls"], 1)
        self.assertEqual(bucket["unknown_cost_calls"], 0)
        self.assertEqual(bucket["usage_calls"], 1)
        self.assertEqual(bucket["known_cost"], {"CNY": "0.0006"})
        self.assertEqual(bucket["usage"]["total_input_tokens"], 300)

    def test_failed_with_partial_usage_is_unknown(self) -> None:
        rates = make_rates(make_rate())
        receipt = make_receipt(
            "c1", status="failed", usage={"cache_hit_input_tokens": 100, "output_tokens": 10}
        )
        report = ledger([receipt], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["failed_no_usage_calls"], 0)
        self.assertEqual(bucket["known_cost_calls"], 0)
        self.assertEqual(bucket["unknown_cost_calls"], 1)
        self.assertEqual(bucket["unknown_reasons"], {"cache_fields_missing": 1})
        self.assertEqual(bucket["usage_calls"], 0)
        self.assertEqual(bucket["known_cost"], {})

    def test_total_input_is_cache_inclusive(self) -> None:
        rates = make_rates(make_rate())
        usage = full_usage(100, 200, 300)
        usage["input_tokens"] = 300
        report = ledger([make_receipt("c1", usage=usage)], rates)
        bucket = report["buckets"][0]
        self.assertEqual(
            bucket["usage"],
            {
                "cache_hit_input_tokens": 100,
                "cache_miss_input_tokens": 200,
                "output_tokens": 300,
                "total_input_tokens": 300,
            },
        )
        self.assertIn("cache_inclusive", report["total_input_semantics"])

    def test_input_tokens_mismatch_is_invalid_receipt(self) -> None:
        rates = make_rates(make_rate())
        usage = full_usage(100, 200, 300)
        usage["input_tokens"] = 999
        report = ledger([make_receipt("c1", usage=usage)], rates)
        self.assertEqual(report["buckets"], [])
        self.assertEqual(report["totals"]["calls_total"], 0)
        self.assertEqual(report["totals"]["invalid_lines"], 1)
        issue = report["issues"][0]
        self.assertEqual(issue["kind"], "invalid_receipt")
        self.assertIn("input_tokens", issue["reason"])

    def test_invalid_token_values_are_rejected(self) -> None:
        rates = make_rates(make_rate())
        bad_values = (True, "10", 1.5, -1, 2**60)
        for value in bad_values:
            with self.subTest(value=value):
                usage = full_usage()
                usage["output_tokens"] = value
                report = ledger([make_receipt("c1", usage=usage)], rates)
                self.assertEqual(report["buckets"], [])
                self.assertEqual(report["totals"]["invalid_lines"], 1)
                self.assertEqual(report["issues"][0]["kind"], "invalid_receipt")

    def test_extra_fields_are_ignored_and_not_persisted(self) -> None:
        rates = make_rates(make_rate())
        usage = full_usage(100, 200, 300)
        usage["reasoning_tokens"] = 999
        receipt = make_receipt(
            "c1",
            usage=usage,
            prompt="SECRET-PROMPT-SENTINEL",
            raw_response="SECRET-RAW-SENTINEL",
            latency_ms=123,
        )
        report = ledger([receipt], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["known_cost"], {"CNY": "0.0006"})
        self.assertEqual(bucket["usage"]["output_tokens"], 300)
        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("SECRET-PROMPT-SENTINEL", serialized)
        self.assertNotIn("SECRET-RAW-SENTINEL", serialized)
        self.assertNotIn("reasoning_tokens", serialized)
        self.assertNotIn("latency_ms", serialized)


class BudgetTests(unittest.TestCase):
    def test_exceeded_budget_is_advisory_and_never_stops(self) -> None:
        rates = make_rates(make_rate(hit="1000000", miss="0", output="0"))
        lines = [
            make_receipt("c1", usage=full_usage(1, 0, 0)),
            make_receipt("c2", usage=full_usage(1, 0, 0)),
            make_receipt("c3", usage=None),
        ]
        budgets = [Budget(task_id="task-a", currency="CNY", limit=Decimal("1.50"))]
        report = ledger(lines, rates, budgets)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 3)
        self.assertEqual(bucket["known_cost_calls"], 2)
        self.assertEqual(bucket["unknown_cost_calls"], 1)
        self.assertEqual(bucket["known_cost"], {"CNY": "2"})
        alert = report["budget_alerts"][0]
        self.assertEqual(alert["known_cost"], "2")
        self.assertEqual(alert["limit"], "1.5")
        self.assertEqual(alert["status"], "exceeded")
        self.assertEqual(alert["unknown_cost_calls"], 1)
        self.assertTrue(alert["advisory_only"])
        self.assertFalse(alert["service_stopped"])

    def test_zero_limit_and_zero_cost(self) -> None:
        zero_rates = make_rates(make_rate(hit="0", miss="0", output="0"))
        budget = [Budget(task_id="task-a", currency="CNY", limit=Decimal("0"))]
        report = ledger([make_receipt("c1", usage=full_usage(1, 1, 1))], zero_rates, budget)
        self.assertEqual(report["budget_alerts"][0]["status"], "ok")
        paid_rates = make_rates(make_rate(hit="1000000", miss="0", output="0"))
        report = ledger([make_receipt("c1", usage=full_usage(1, 0, 0))], paid_rates, budget)
        self.assertEqual(report["budget_alerts"][0]["status"], "exceeded")

    def test_budget_only_counts_known_cost_in_its_currency(self) -> None:
        rates = make_rates(
            make_rate(model="m-cny", currency="CNY", hit="1", miss="0", output="0"),
            make_rate(model="m-usd", currency="USD", hit="100", miss="0", output="0"),
        )
        lines = [
            make_receipt("c1", model="m-cny", usage=full_usage(100, 0, 0)),
            make_receipt("c2", model="m-usd", usage=full_usage(100, 0, 0)),
        ]
        budgets = [
            Budget(task_id="task-a", currency="CNY", limit=Decimal("0.0001")),
            Budget(task_id="task-a", currency="USD", limit=Decimal("0.009")),
        ]
        report = ledger(lines, rates, budgets)
        cny_alert, usd_alert = report["budget_alerts"]
        self.assertEqual(cny_alert["known_cost"], "0.0001")
        self.assertEqual(cny_alert["status"], "ok")
        self.assertEqual(usd_alert["known_cost"], "0.01")
        self.assertEqual(usd_alert["status"], "exceeded")

    def test_no_budgets_means_no_alerts(self) -> None:
        rates = make_rates(make_rate())
        report = ledger([make_receipt("c1", usage=full_usage())], rates)
        self.assertEqual(report["budget_alerts"], [])

    def test_invalid_budget_documents_rejected(self) -> None:
        valid = {"task_id": "task-a", "currency": "CNY", "limit": "1.00"}
        cases = {
            "root_not_dict": [],
            "budgets_missing": {},
            "entry_not_dict": {"budgets": ["x"]},
            "missing_field": {"budgets": [{"task_id": "task-a", "currency": "CNY"}]},
            "unknown_field": {"budgets": [dict(valid, extra=1)]},
            "float_limit": {"budgets": [dict(valid, limit=1.5)]},
            "negative_limit": {"budgets": [dict(valid, limit="-1")]},
            "too_many_decimals": {"budgets": [dict(valid, limit="0.1234567")]},
            "bad_currency": {"budgets": [dict(valid, currency="cny")]},
            "bad_task_id": {"budgets": [dict(valid, task_id="bad task!")]},
            "duplicate_pair": {"budgets": [valid, dict(valid)]},
        }
        for name, document in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ValidationError):
                    load_budgets_from_document(document)

    def test_budget_loads_from_sample_file(self) -> None:
        from experiments.exp02_usage_ledger.usage_ledger import load_budgets

        budgets = load_budgets(SAMPLES / "budgets.json")
        self.assertEqual(len(budgets), 2)
        self.assertEqual(budgets[0].task_id, "task-report")
        self.assertEqual(budgets[0].currency, "CNY")
        self.assertEqual(budgets[0].limit, Decimal("0.01"))


class RobustnessTests(unittest.TestCase):
    def test_blank_lines_are_skipped(self) -> None:
        rates = make_rates(make_rate())
        lines = ["", make_receipt("c1", usage=full_usage()), "   ", "\t"]
        report = ledger(lines, rates)
        self.assertEqual(report["totals"]["calls_total"], 1)
        self.assertEqual(report["totals"]["invalid_lines"], 0)
        self.assertEqual(report["issues"], [])

    def test_malformed_json_line_is_reported_not_swallowed(self) -> None:
        rates = make_rates(make_rate())
        lines = ["{not json", make_receipt("c1", usage=full_usage())]
        report = ledger(lines, rates)
        self.assertEqual(report["totals"]["invalid_lines"], 1)
        self.assertEqual(report["totals"]["calls_total"], 1)
        issue = report["issues"][0]
        self.assertEqual(issue["kind"], "invalid_receipt")
        self.assertEqual(issue["line"], 1)
        self.assertTrue(issue["reason"].startswith("invalid_json"))

    def test_invalid_receipt_shapes_are_reported(self) -> None:
        rates = make_rates(make_rate())
        valid = {
            "call_id": "c1",
            "task_id": "task-a",
            "model": "m-a",
            "timestamp": "2026-03-01T12:00:00Z",
            "status": "success",
            "usage": full_usage(),
        }
        bad_documents = [
            [],
            1,
            "text",
            {key: value for key, value in valid.items() if key != "call_id"},
            dict(valid, call_id="bad id!"),
            dict(valid, task_id=""),
            dict(valid, model="bad model!"),
            {key: value for key, value in valid.items() if key != "timestamp"},
            dict(valid, timestamp="2026-03-01T12:00:00"),
            dict(valid, timestamp="2026-03-01T12:00:00"),
            dict(valid, status="ok"),
            dict(valid, usage="text"),
            dict(valid, usage=[]),
        ]
        for index, document in enumerate(bad_documents):
            with self.subTest(index=index):
                report = ledger([json.dumps(document)], rates)
                self.assertEqual(report["buckets"], [])
                self.assertEqual(report["totals"]["invalid_lines"], 1)
                self.assertEqual(report["issues"][0]["kind"], "invalid_receipt")

    def test_bucket_and_currency_ordering_is_deterministic(self) -> None:
        rates = make_rates(
            make_rate(model="m-b", currency="USD"),
            make_rate(model="m-a", currency="CNY"),
        )
        lines = [
            make_receipt("c1", task="task-b", model="m-b", ts="2026-03-02T00:00:00Z",
                         usage=full_usage()),
            make_receipt("c2", task="task-a", model="m-a", ts="2026-03-01T00:00:00Z",
                         usage=full_usage()),
        ]
        report = ledger(lines, rates)
        keys = [(bucket["date"], bucket["task_id"], bucket["model"]) for bucket in report["buckets"]]
        self.assertEqual(
            keys,
            [
                ("2026-03-01", "task-a", "m-a"),
                ("2026-03-02", "task-b", "m-b"),
            ],
        )
        self.assertEqual(list(report["totals"]["known_cost"]), ["CNY", "USD"])

    def test_report_is_json_serializable_with_integer_tokens(self) -> None:
        rates = make_rates(make_rate())
        report = ledger([make_receipt("c1", usage=full_usage())], rates)
        dumped = json.dumps(report, ensure_ascii=False, sort_keys=True)
        parsed = json.loads(dumped)
        usage = parsed["totals"]["usage"]
        for value in usage.values():
            self.assertIs(type(value), int)
        self.assertEqual(parsed["totals"]["calls_total"], 1)

    def test_sample_paths_and_build_ledger_from_paths_match_core(self) -> None:
        rates = RateTable.load(SAMPLES / "rates.json")
        text = (SAMPLES / "receipts.jsonl").read_text(encoding="utf-8")
        budgets = [Budget(task_id="task-report", currency="CNY", limit=Decimal("0.01"))]
        direct = build_ledger(text.splitlines(), rates, budgets)
        loaded = build_ledger_from_paths(
            SAMPLES / "receipts.jsonl", SAMPLES / "rates.json", None
        )
        self.assertEqual(direct["totals"], loaded["totals"])
        self.assertEqual(len(direct["budget_alerts"]), 1)


class Fix01ConflictTests(unittest.TestCase):
    def test_partial_usage_conflicting_input_tokens_is_conflict_not_replay(self) -> None:
        rates = make_rates(make_rate())
        lines = [
            make_receipt("c1", usage={"input_tokens": 100, "output_tokens": 1}),
            make_receipt("c1", usage={"input_tokens": 900, "output_tokens": 1}),
        ]
        report = ledger(lines, rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["duplicate_replays"], 0)
        self.assertEqual(bucket["unknown_cost_calls"], 1)
        self.assertEqual(bucket["known_cost_calls"], 0)
        self.assertEqual(bucket["usage_calls"], 0)
        self.assertEqual(bucket["usage"]["total_input_tokens"], 0)
        self.assertEqual(bucket["known_cost"], {})
        self.assertEqual(bucket["unknown_reasons"], {"conflicting_replay": 1})
        self.assertEqual(len(report["issues"]), 1)
        issue = report["issues"][0]
        self.assertEqual(issue["kind"], "conflict")
        self.assertEqual(issue["fields"], ["usage.input_tokens"])
        self.assertEqual(issue["lines"], [1, 2])

    def test_input_total_contradiction_without_output_is_invalid_receipt(self) -> None:
        rates = make_rates(make_rate())
        usage = {
            "cache_hit_input_tokens": 10,
            "cache_miss_input_tokens": 20,
            "input_tokens": 7,
        }
        report = ledger([make_receipt("c1", usage=usage)], rates)
        self.assertEqual(report["buckets"], [])
        self.assertEqual(report["totals"]["calls_total"], 0)
        self.assertEqual(report["totals"]["invalid_lines"], 1)
        issue = report["issues"][0]
        self.assertEqual(issue["kind"], "invalid_receipt")
        self.assertEqual(issue["line"], 1)
        self.assertIn("input_tokens", issue["reason"])
        self.assertNotIn("output_missing", json.dumps(report, ensure_ascii=False))

    def test_complete_usage_with_and_without_equivalent_total_is_replay(self) -> None:
        rates = make_rates(make_rate())
        without_total = full_usage(100, 200, 300)
        with_total = dict(without_total, input_tokens=300)
        lines = [
            make_receipt("c1", usage=without_total),
            make_receipt("c1", usage=with_total),
        ]
        report = ledger(lines, rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["duplicate_replays"], 1)
        self.assertEqual(bucket["unknown_cost_calls"], 0)
        self.assertEqual(bucket["known_cost_calls"], 1)
        self.assertEqual(bucket["known_cost"], {"CNY": "0.0006"})
        self.assertEqual(report["issues"], [])

    def test_partial_usage_exact_replay_with_same_input_total_is_duplicate(self) -> None:
        rates = make_rates(make_rate())
        line = make_receipt("c1", usage={"input_tokens": 100, "output_tokens": 1})
        report = ledger([line, line], rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["duplicate_replays"], 1)
        self.assertEqual(bucket["unknown_cost_calls"], 1)
        self.assertEqual(bucket["unknown_reasons"], {"cache_fields_missing": 1})
        self.assertEqual(report["issues"][0]["kind"], "unknown_cost")

    def test_partial_usage_input_total_presence_conflict(self) -> None:
        rates = make_rates(make_rate())
        lines = [
            make_receipt("c1", usage={"input_tokens": 100, "output_tokens": 1}),
            make_receipt("c1", usage={"output_tokens": 1}),
        ]
        report = ledger(lines, rates)
        bucket = report["buckets"][0]
        self.assertEqual(bucket["calls_total"], 1)
        self.assertEqual(bucket["duplicate_replays"], 0)
        self.assertEqual(bucket["unknown_reasons"], {"conflicting_replay": 1})
        self.assertEqual(report["issues"][0]["fields"], ["usage.input_tokens"])


class Fix01PrecisionTests(unittest.TestCase):
    def test_large_exact_amount_not_truncated_under_precision_three(self) -> None:
        expected = "1152921504606845822078.495393153025"
        with decimal.localcontext() as context:
            context.prec = 3
            rates = make_rates(make_rate(hit="0", miss="0", output="999999999.999999"))
            receipt = make_receipt("c1", usage=full_usage(0, 0, 2**60 - 1))
            report = ledger([receipt], rates)
        self.assertEqual(report["buckets"][0]["known_cost"], {"CNY": expected})
        self.assertEqual(report["totals"]["known_cost"], {"CNY": expected})

    def test_sample_rate_1234567_output_exact_under_precision_three(self) -> None:
        with decimal.localcontext() as context:
            context.prec = 3
            rates = make_rates(make_rate(hit="0", miss="0", output="2.00"))
            receipt = make_receipt("c1", usage=full_usage(0, 0, 1234567))
            exact = [Budget(task_id="task-a", currency="CNY", limit=Decimal("2.469134"))]
            below = [Budget(task_id="task-a", currency="CNY", limit=Decimal("2.469133"))]
            report = ledger([receipt], rates, exact)
            exceeded = ledger([receipt], rates, below)
        self.assertEqual(report["buckets"][0]["known_cost"], {"CNY": "2.469134"})
        self.assertEqual(report["totals"]["known_cost"], {"CNY": "2.469134"})
        self.assertEqual(report["budget_alerts"][0]["known_cost"], "2.469134")
        self.assertEqual(report["budget_alerts"][0]["status"], "ok")
        self.assertEqual(exceeded["budget_alerts"][0]["status"], "exceeded")

    def test_bucket_total_and_budget_compare_exact_under_precision_three(self) -> None:
        with decimal.localcontext() as context:
            context.prec = 3
            rates = make_rates(make_rate(hit="0", miss="0", output="999999999.999999"))
            lines = [
                make_receipt("c1", usage=full_usage(0, 0, 2)),
                make_receipt("c2", usage=full_usage(0, 0, 1)),
            ]
            equal_limit = [
                Budget(task_id="task-a", currency="CNY", limit=Decimal("2999.999999999997"))
            ]
            higher_limit = [
                Budget(task_id="task-a", currency="CNY", limit=Decimal("2999.999999999996"))
            ]
            exact = ledger(lines, rates, equal_limit)
            exceeded = ledger(lines, rates, higher_limit)
        expected = "2999.999999999997"
        self.assertEqual(exact["buckets"][0]["known_cost"], {"CNY": expected})
        self.assertEqual(exact["totals"]["known_cost"], {"CNY": expected})
        self.assertEqual(exact["budget_alerts"][0]["status"], "ok")
        self.assertEqual(exceeded["budget_alerts"][0]["status"], "exceeded")

    def test_global_decimal_context_is_not_modified(self) -> None:
        before = decimal.getcontext().prec
        with decimal.localcontext() as context:
            context.prec = 3
            rates = make_rates(make_rate(hit="0", miss="0", output="2.00"))
            report = ledger(
                [make_receipt("c1", usage=full_usage(0, 0, 1234567))], rates
            )
        self.assertEqual(report["totals"]["known_cost"], {"CNY": "2.469134"})
        self.assertEqual(decimal.getcontext().prec, before)


class Fix01RobustnessTests(unittest.TestCase):
    def test_utc_overflow_timestamps_are_reported_and_batch_continues(self) -> None:
        rates = make_rates(make_rate())
        lines = [
            make_receipt(
                "bad-early",
                ts="0001-01-01T00:00:00+08:00",
                usage=full_usage(),
                prompt="SECRET-PROMPT-SENTINEL",
            ),
            make_receipt("good-1", usage=full_usage()),
            make_receipt("bad-late", ts="9999-12-31T23:00:00-08:00", usage=full_usage()),
            make_receipt("good-2", usage=full_usage()),
        ]
        report = ledger(lines, rates)
        self.assertEqual(report["totals"]["invalid_lines"], 2)
        self.assertEqual(report["totals"]["calls_total"], 2)
        self.assertEqual(report["totals"]["known_cost_calls"], 2)
        self.assertEqual(report["totals"]["known_cost"], {"CNY": "0.0012"})
        self.assertEqual(
            [issue["line"] for issue in report["issues"]],
            [1, 3],
        )
        for issue in report["issues"]:
            self.assertEqual(issue["kind"], "invalid_receipt")
            self.assertEqual(issue["reason"], "时间戳转换 UTC 溢出")
        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("0001-01-01", serialized)
        self.assertNotIn("9999-12-31", serialized)
        self.assertNotIn("SECRET-PROMPT-SENTINEL", serialized)

    def test_huge_integer_json_line_is_reported_and_batch_continues(self) -> None:
        rates = make_rates(make_rate())
        giant = "9" * 4500
        raw_line = (
            '{"call_id":"c-big","task_id":"task-a","model":"m-a",'
            '"timestamp":"2026-03-01T12:00:00Z","status":"success","usage":{'
            '"cache_hit_input_tokens":'
            + giant
            + ',"cache_miss_input_tokens":0,"output_tokens":0}}'
        )
        lines = [raw_line, make_receipt("good-1", usage=full_usage())]
        report = ledger(lines, rates)
        self.assertEqual(report["totals"]["invalid_lines"], 1)
        self.assertEqual(report["totals"]["calls_total"], 1)
        self.assertEqual(report["totals"]["known_cost_calls"], 1)
        self.assertEqual(report["totals"]["known_cost"], {"CNY": "0.0006"})
        issue = report["issues"][0]
        self.assertEqual(issue, {
            "kind": "invalid_receipt",
            "line": 1,
            "reason": "invalid_json: number out of range",
        })
        self.assertNotIn(giant, json.dumps(report, ensure_ascii=False))

    def test_huge_integer_rate_and_budget_tables_are_rejected(self) -> None:
        from experiments.exp02_usage_ledger.usage_ledger import load_budgets

        giant = "9" * 4500
        with tempfile.TemporaryDirectory() as tmp:
            bad_rates = Path(tmp) / "rates.json"
            bad_rates.write_text(
                '{"rates":[{"model":"m-a","currency":"CNY",'
                '"effective_from":"2026-03-01T00:00:00Z",'
                '"cache_hit_input_per_million":"1","cache_miss_input_per_million":"1",'
                '"output_per_million":' + giant + "}]}",
                encoding="utf-8",
            )
            with self.assertRaises(ValidationError):
                RateTable.load(bad_rates)
            bad_budgets = Path(tmp) / "budgets.json"
            bad_budgets.write_text(
                '{"budgets":[{"task_id":"task-a","currency":"CNY","limit":' + giant + "}]}",
                encoding="utf-8",
            )
            with self.assertRaises(ValidationError):
                load_budgets(bad_budgets)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = cli.main(["--rates", str(bad_rates)])
            self.assertEqual(code, 2)
            self.assertIn("error:", stderr.getvalue())

    def test_rate_table_rejects_utc_overflow_effective_times(self) -> None:
        with self.assertRaises(ValidationError):
            make_rates(make_rate(start="0001-01-01T00:00:00+08:00"))
        with self.assertRaises(ValidationError):
            make_rates(
                make_rate(
                    start="2026-03-01T00:00:00Z",
                    end="9999-12-31T23:00:00-08:00",
                )
            )

    def test_overflow_and_huge_int_lines_do_not_block_later_valid_receipt(self) -> None:
        rates = make_rates(make_rate())
        lines = [
            make_receipt("bad-ts", ts="0001-01-01T00:00:00+08:00", usage=full_usage()),
            '{"call_id":"bad-json","timestamp":',
            make_receipt("good-1", usage=full_usage()),
        ]
        report = ledger(lines, rates)
        self.assertEqual(report["totals"]["invalid_lines"], 2)
        self.assertEqual(report["totals"]["calls_total"], 1)
        self.assertEqual(report["totals"]["known_cost"], {"CNY": "0.0006"})
        self.assertEqual([issue["line"] for issue in report["issues"]], [1, 2])
        self.assertEqual(report["buckets"][0]["date"], "2026-03-01")


def parse_utc(value: str) -> Any:
    from experiments.exp02_usage_ledger.usage_ledger import parse_timestamp

    return parse_timestamp(value)


if __name__ == "__main__":
    unittest.main()
