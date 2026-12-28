"""EXP-03 验收测试：合成执行器注册清单与任务需求，离线、仅标准库、只建议不派单。"""

from __future__ import annotations

import copy
import decimal
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from experiments.exp03_agent_catalog import agent_catalog as ac

ROOT = Path(__file__).resolve().parents[2]
PKG = Path(__file__).resolve().parent
SAMPLES = PKG / "samples"


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _main_raw() -> tuple[dict, dict]:
    registry = copy.deepcopy(_read_json(SAMPLES / "registry.json"))
    task = copy.deepcopy(_read_json(SAMPLES / "task.json"))
    assert isinstance(registry, dict) and isinstance(task, dict)
    return registry, task


def _run(registry_raw: dict, task_raw: dict) -> dict:
    return ac.select_candidates(ac.parse_registry(registry_raw), ac.parse_task(task_raw))


def _find_executor(registry_raw: dict, executor_id: str) -> dict:
    for executor in registry_raw["executors"]:
        if executor["executor_id"] == executor_id:
            return executor
    raise KeyError(executor_id)


def _reason_map(result: dict) -> dict[str, list[str]]:
    return {item["executor_id"]: item["reasons"] for item in result["rejected"]}


def _registry_with(executors: list[dict], as_of: str = "2026-04-10T08:00:00Z") -> dict:
    return {
        "schema_version": ac.REGISTRY_SCHEMA,
        "as_of": as_of,
        "freshness_policy": {"health_max_age_seconds": 900, "quota_max_age_seconds": 3600},
        "executors": executors,
    }


def _base_task_raw() -> dict:
    return copy.deepcopy(_read_json(SAMPLES / "task.json"))


def _valid_executor_raw(executor_id: str = "ex-base") -> dict:
    registry_raw, _ = _main_raw()
    executor = copy.deepcopy(_find_executor(registry_raw, "ex-agg-orbit-vision"))
    executor["executor_id"] = executor_id
    return executor


class SampleScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry_raw, cls.task_raw = _main_raw()
        cls.result = _run(cls.registry_raw, cls.task_raw)
        cls.expected = _read_json(SAMPLES / "expected_selection.json")
        cls.expected_table = (SAMPLES / "expected_selection_table.md").read_text(
            encoding="utf-8"
        )

    def test_json_snapshot_matches(self) -> None:
        self.assertEqual(self.result, self.expected)

    def test_table_snapshot_matches(self) -> None:
        self.assertEqual(ac.render_table(self.result), self.expected_table)

    def test_selected_and_ranking(self) -> None:
        self.assertEqual(self.result["outcome"], "selected")
        self.assertEqual(self.result["selected"]["executor_id"], "ex-agg-orbit-vision")
        self.assertEqual(
            [c["executor_id"] for c in self.result["ranked_candidates"]],
            ["ex-agg-orbit-vision", "ex-direct-nova-vision"],
        )
        self.assertEqual(
            self.result["counts"],
            {"total_executors": 16, "eligible": 2, "rejected": 14},
        )
        self.assertEqual([c["rank"] for c in self.result["ranked_candidates"]], [1, 2])

    def test_advisory_only_metadata(self) -> None:
        self.assertEqual(self.result["schema_version"], ac.SELECTION_SCHEMA)
        self.assertEqual(self.result["mode"], "advisory_only")
        self.assertIs(self.result["dispatch_executed"], False)
        self.assertNotIn("dispatch", self.result)
        self.assertNotIn("actions", self.result["selected"])

    def test_same_model_across_platforms_kept_separate(self) -> None:
        ranked = self.result["ranked_candidates"]
        self.assertEqual([c["model"]["id"] for c in ranked], ["synth-vision-1", "synth-vision-1"])
        self.assertEqual(
            [(c["platform"]["id"], c["platform"]["kind"]) for c in ranked],
            [("agg-orbit", "aggregator"), ("direct-nova", "direct")],
        )
        self.assertNotEqual(ranked[0]["executor_id"], ranked[1]["executor_id"])
        same_model_rejected = [
            item["executor_id"]
            for item in self.result["rejected"]
            if item["model"]["id"] == "synth-vision-1"
        ]
        self.assertEqual(
            same_model_rejected, ["ex-auth-revoked", "ex-direct-basic-vision"]
        )

    def test_platform_kind_and_capability_sources_distinguished(self) -> None:
        selected = self.result["selected"]
        self.assertEqual(selected["platform"], {"id": "agg-orbit", "kind": "aggregator"})
        self.assertEqual(
            selected["capability_sources"],
            {
                "model": ["image_understanding", "text"],
                "tool": ["code_execution", "web_search"],
            },
        )

    def test_image_capability_insufficient(self) -> None:
        reasons = _reason_map(self.result)
        details = {r["executor_id"]: r["details"] for r in self.result["rejected"]}
        self.assertEqual(reasons["ex-agg-orbit-text"], ["missing_model_capabilities"])
        self.assertEqual(
            details["ex-agg-orbit-text"]["missing_model_capabilities"],
            {"missing": ["image_understanding"]},
        )
        self.assertEqual(reasons["ex-free-hobby-vision"], ["missing_model_capabilities"])

    def test_tool_capability_insufficient(self) -> None:
        reasons = _reason_map(self.result)
        details = {r["executor_id"]: r["details"] for r in self.result["rejected"]}
        self.assertEqual(reasons["ex-direct-basic-vision"], ["missing_tool_capabilities"])
        self.assertEqual(
            details["ex-direct-basic-vision"]["missing_tool_capabilities"],
            {"missing": ["code_execution"]},
        )

    def test_unknown_balance_is_rejected_not_treated_as_free(self) -> None:
        reasons = _reason_map(self.result)
        details = {r["executor_id"]: r["details"] for r in self.result["rejected"]}
        self.assertEqual(reasons["ex-quota-unknown"], ["quota_balance_unknown"])
        self.assertEqual(
            details["ex-quota-unknown"]["quota_balance_unknown"], {"kind": "credits"}
        )
        self.assertNotIn(
            "ex-quota-unknown", [c["executor_id"] for c in self.result["ranked_candidates"]]
        )

    def test_expiring_credits_rank_first_and_too_soon_rejected(self) -> None:
        first, second = self.result["ranked_candidates"]
        self.assertLess(first["quota"]["expires_at"], second["quota"]["expires_at"])
        self.assertGreater(
            ac.Decimal(first["estimated_cost"]["amount"]),
            ac.Decimal(second["estimated_cost"]["amount"]),
        )
        self.assertLess(
            ac.Decimal(first["history"]["success_rate"]),
            ac.Decimal(second["history"]["success_rate"]),
        )
        reasons = _reason_map(self.result)
        details = {r["executor_id"]: r["details"] for r in self.result["rejected"]}
        self.assertEqual(
            reasons["ex-quota-expiring-too-soon"], ["quota_expires_before_completion"]
        )
        self.assertEqual(
            details["ex-quota-expiring-too-soon"]["quota_expires_before_completion"],
            {
                "expires_at": "2026-04-10T08:05:00Z",
                "expected_finish_at": "2026-04-10T08:10:00Z",
            },
        )

    def test_free_low_capability_not_chosen(self) -> None:
        free = _find_executor(self.registry_raw, "ex-free-hobby-vision")
        self.assertEqual(free["cost"]["estimated"], "0.00")
        reasons = _reason_map(self.result)
        self.assertEqual(reasons["ex-free-hobby-vision"], ["missing_model_capabilities"])
        self.assertNotIn(
            "ex-free-hobby-vision",
            [c["executor_id"] for c in self.result["ranked_candidates"]],
        )

    def test_all_busy_single_executor_rejected(self) -> None:
        reasons = _reason_map(self.result)
        details = {r["executor_id"]: r["details"] for r in self.result["rejected"]}
        self.assertEqual(reasons["ex-all-busy"], ["concurrency_full"])
        self.assertEqual(
            details["ex-all-busy"]["concurrency_full"],
            {"remaining": 0, "needed": 1, "limit": 2, "in_use": 2},
        )

    def test_stale_health_and_quota_status_rejected(self) -> None:
        reasons = _reason_map(self.result)
        details = {r["executor_id"]: r["details"] for r in self.result["rejected"]}
        self.assertEqual(reasons["ex-health-stale"], ["health_status_stale"])
        self.assertEqual(
            details["ex-health-stale"]["health_status_stale"],
            {
                "checked_at": "2026-04-10T07:30:00Z",
                "age_seconds": 1800,
                "max_age_seconds": 900,
            },
        )
        self.assertEqual(reasons["ex-quota-stale"], ["quota_status_stale"])
        self.assertEqual(
            details["ex-quota-stale"]["quota_status_stale"],
            {
                "checked_at": "2026-04-10T06:00:00Z",
                "age_seconds": 7200,
                "max_age_seconds": 3600,
            },
        )

    def test_revoked_authorization_rejected_and_manual_urgency_does_not_bypass(self) -> None:
        reasons = _reason_map(self.result)
        details = {r["executor_id"]: r["details"] for r in self.result["rejected"]}
        self.assertEqual(reasons["ex-auth-revoked"], ["authorization_revoked"])
        self.assertEqual(
            details["ex-auth-revoked"]["authorization_revoked"],
            {"status": "revoked", "revoked_at": "2026-04-09T12:00:00Z"},
        )
        self.assertEqual(self.task_raw["priority"], "urgent")
        urgency = self.result["manual_urgency"]
        self.assertIs(urgency["requested"], True)
        self.assertEqual(urgency["requested_by"], "synth-operator")
        self.assertIs(urgency["bypasses_authorization"], False)
        self.assertIs(urgency["bypasses_filters"], False)
        self.assertNotEqual(self.result["selected"]["executor_id"], "ex-auth-revoked")

    def test_remaining_hard_filters_have_expected_reasons(self) -> None:
        expected = {
            "ex-license-not-allowed": ["license_not_allowed"],
            "ex-data-level-insufficient": ["data_level_insufficient"],
            "ex-deadline-missed": ["deadline_missed"],
            "ex-health-down": ["health_unhealthy"],
            "ex-cost-other-currency": ["cost_currency_mismatch"],
        }
        reasons = _reason_map(self.result)
        for executor_id, codes in expected.items():
            with self.subTest(executor_id=executor_id):
                self.assertEqual(reasons[executor_id], codes)

    def test_every_executor_accounted_once(self) -> None:
        ranked_ids = [c["executor_id"] for c in self.result["ranked_candidates"]]
        rejected_ids = [r["executor_id"] for r in self.result["rejected"]]
        registry_ids = [e["executor_id"] for e in self.registry_raw["executors"]]
        self.assertEqual(sorted(ranked_ids + rejected_ids), sorted(registry_ids))
        self.assertFalse(set(ranked_ids) & set(rejected_ids))
        self.assertEqual(rejected_ids, sorted(rejected_ids))
        for item in self.result["rejected"]:
            self.assertTrue(item["reasons"])
            self.assertEqual(list(item["details"].keys()), item["reasons"])


class ScenarioTests(unittest.TestCase):
    def _scenario(self, name: str) -> tuple[dict, dict]:
        base = SAMPLES / "scenarios" / name
        registry_raw = copy.deepcopy(_read_json(base / "registry.json"))
        task_raw = copy.deepcopy(_read_json(base / "task.json"))
        assert isinstance(registry_raw, dict) and isinstance(task_raw, dict)
        return registry_raw, task_raw

    def test_all_busy_scenario_has_no_eligible_candidate(self) -> None:
        registry_raw, task_raw = self._scenario("all_busy")
        result = _run(registry_raw, task_raw)
        expected = _read_json(SAMPLES / "scenarios" / "all_busy" / "expected_selection.json")
        self.assertEqual(result, expected)
        self.assertEqual(result["outcome"], "no_eligible_candidate")
        self.assertIsNone(result["selected"])
        self.assertEqual(result["ranked_candidates"], [])
        self.assertEqual(
            result["counts"], {"total_executors": 2, "eligible": 0, "rejected": 2}
        )
        self.assertEqual(
            _reason_map(result),
            {
                "ex-busy-nova-vision": ["concurrency_full"],
                "ex-busy-orbit-vision": ["concurrency_full"],
            },
        )

    def test_urgent_unauthorized_scenario_selects_nothing(self) -> None:
        registry_raw, task_raw = self._scenario("urgent_unauthorized")
        result = _run(registry_raw, task_raw)
        expected = _read_json(
            SAMPLES / "scenarios" / "urgent_unauthorized" / "expected_selection.json"
        )
        self.assertEqual(result, expected)
        self.assertEqual(result["outcome"], "no_eligible_candidate")
        self.assertIsNone(result["selected"])
        self.assertEqual(
            _reason_map(result),
            {
                "ex-urgent-license-mismatch": ["license_not_allowed"],
                "ex-urgent-not-granted": ["authorization_missing"],
                "ex-urgent-revoked": ["authorization_revoked"],
            },
        )
        self.assertEqual(result["manual_urgency"]["requested"], True)
        self.assertEqual(result["manual_urgency"]["requested_by"], "synth-operator")
        self.assertIs(result["manual_urgency"]["bypasses_authorization"], False)

    def test_urgent_flag_changes_nothing_but_urgency_echo(self) -> None:
        registry_raw, urgent_task = _main_raw()
        normal_task = copy.deepcopy(urgent_task)
        normal_task["priority"] = "normal"
        normal_task["requested_by"] = None
        normal_result = _run(copy.deepcopy(registry_raw), normal_task)
        urgent_result = _run(copy.deepcopy(registry_raw), urgent_task)
        self.assertIs(normal_result["manual_urgency"]["requested"], False)
        self.assertIs(urgent_result["manual_urgency"]["requested"], True)
        normal_result.pop("manual_urgency")
        urgent_result.pop("manual_urgency")
        self.assertEqual(normal_result, urgent_result)

    def test_urgent_cannot_bypass_capability_filter(self) -> None:
        registry_raw, task_raw = _main_raw()
        registry_raw["executors"] = [
            _find_executor(registry_raw, "ex-free-hobby-vision")
        ]
        result = _run(registry_raw, task_raw)
        self.assertEqual(task_raw["priority"], "urgent")
        self.assertEqual(result["outcome"], "no_eligible_candidate")
        self.assertEqual(
            _reason_map(result),
            {"ex-free-hobby-vision": ["missing_model_capabilities"]},
        )

    def test_urgent_cannot_bypass_busy_filter(self) -> None:
        registry_raw, task_raw = _main_raw()
        registry_raw["executors"] = [_find_executor(registry_raw, "ex-all-busy")]
        result = _run(registry_raw, task_raw)
        self.assertEqual(result["outcome"], "no_eligible_candidate")
        self.assertEqual(_reason_map(result), {"ex-all-busy": ["concurrency_full"]})


class DeterminismTests(unittest.TestCase):
    def test_repeated_calls_identical_json(self) -> None:
        registry_raw, task_raw = _main_raw()
        registry = ac.parse_registry(registry_raw)
        task = ac.parse_task(task_raw)
        first = ac.render_json(ac.select_candidates(registry, task))
        second = ac.render_json(ac.select_candidates(registry, task))
        self.assertEqual(first, second)

    def test_reversed_executor_order_identical_output(self) -> None:
        registry_raw, task_raw = _main_raw()
        reversed_raw = copy.deepcopy(registry_raw)
        reversed_raw["executors"] = list(reversed(reversed_raw["executors"]))
        original = ac.render_json(_run(registry_raw, task_raw))
        reordered = ac.render_json(_run(reversed_raw, task_raw))
        self.assertEqual(original, reordered)

    def test_inputs_not_mutated(self) -> None:
        registry_raw, task_raw = _main_raw()
        registry_copy = copy.deepcopy(registry_raw)
        task_copy = copy.deepcopy(task_raw)
        _run(registry_raw, task_raw)
        self.assertEqual(registry_raw, registry_copy)
        self.assertEqual(task_raw, task_copy)

    def test_result_json_roundtrip(self) -> None:
        registry_raw, task_raw = _main_raw()
        result = _run(registry_raw, task_raw)
        text = ac.render_json(result)
        self.assertEqual(json.loads(text), result)
        self.assertTrue(text.endswith("\n"))

    def test_table_render_repeatable(self) -> None:
        registry_raw, task_raw = _main_raw()
        result = _run(registry_raw, task_raw)
        self.assertEqual(ac.render_table(result), ac.render_table(result))


class ValidationTests(unittest.TestCase):
    def assert_bad_registry(self, mutate, fragment: str) -> None:
        raw, _ = _main_raw()
        mutate(raw)
        with self.assertRaises(ValueError) as ctx:
            ac.parse_registry(raw)
        self.assertIn(fragment, str(ctx.exception))

    def assert_bad_task(self, mutate, fragment: str) -> None:
        registry_raw, task_raw = _main_raw()
        mutate(task_raw)
        with self.assertRaises(ValueError) as ctx:
            ac.parse_task(task_raw)
        self.assertIn(fragment, str(ctx.exception))

    def test_registry_schema_mismatch(self) -> None:
        self.assert_bad_registry(lambda r: r.update(schema_version="x"), "schema_version")

    def test_registry_unknown_top_level_field(self) -> None:
        self.assert_bad_registry(lambda r: r.update(extra=1), "unknown field")

    def test_registry_missing_executors(self) -> None:
        self.assert_bad_registry(lambda r: r.pop("executors"), "registry.executors: must be a list")

    def test_registry_duplicate_executor_id(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"].append(copy.deepcopy(r["executors"][0])),
            "duplicate executor_id",
        )

    def test_registry_as_of_requires_timezone(self) -> None:
        self.assert_bad_registry(
            lambda r: r.update(as_of="2026-04-10T08:00:00"), "timezone is required"
        )

    def test_registry_rejects_fractional_seconds(self) -> None:
        self.assert_bad_registry(
            lambda r: r.update(as_of="2026-04-10T08:00:00.500Z"), "fractional seconds"
        )

    def test_registry_rejects_unknown_executor_field(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0].update(dispatch=True), "unknown field"
        )

    def test_registry_rejects_float_money(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["cost"].update(estimated=1.5),
            "floats are rejected",
        )

    def test_registry_rejects_exponent_or_negative_balance(self) -> None:
        for value in ("1e3", "-1", "01", "0.1.2"):
            with self.subTest(value=value):
                self.assert_bad_registry(
                    lambda r, v=value: r["executors"][0]["quota"].update(balance=v),
                    "plain non-negative decimal",
                )

    def test_registry_accepts_zero_balance_and_unknown_balance(self) -> None:
        raw, _ = _main_raw()
        raw["executors"][0]["quota"]["balance"] = "0"
        parsed = ac.parse_registry(raw)
        self.assertEqual(parsed.executors[0].quota.balance, ac.Decimal("0"))
        raw["executors"][0]["quota"]["balance"] = "unknown"
        parsed = ac.parse_registry(raw)
        self.assertIsNone(parsed.executors[0].quota.balance)

    def test_registry_rejects_success_rate_out_of_range(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["history"].update(success_rate="1.01"),
            "must not exceed 1",
        )

    def test_registry_accepts_success_rate_bounds(self) -> None:
        for value in ("0", "1", "0.00", "1.000"):
            with self.subTest(value=value):
                raw, _ = _main_raw()
                raw["executors"][0]["history"]["success_rate"] = value
                parsed = ac.parse_registry(raw)
                self.assertIsInstance(parsed.executors[0].success_rate, ac.Decimal)

    def test_registry_rejects_bad_capability_names(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["model"].update(capabilities=["Image"]),
            "capability names",
        )

    def test_registry_rejects_duplicate_capabilities(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["model"].update(capabilities=["text", "text"]),
            "duplicate capability",
        )

    def test_registry_rejects_bad_platform_kind(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["platform"].update(kind="cloud"), "platform.kind"
        )

    def test_registry_rejects_bad_health_and_auth_status(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["health"].update(status="ok"), "health.status"
        )
        self.assert_bad_registry(
            lambda r: r["executors"][0]["authorization"].update(status="paused"),
            "authorization.status",
        )

    def test_registry_rejects_contradictory_authorization_revoked_at(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["authorization"].update(
                status="active", revoked_at="2026-04-09T12:00:00Z"
            ),
            "revoked_at",
        )
        self.assert_bad_registry(
            lambda r: r["executors"][0]["authorization"].update(
                status="pending", revoked_at="2026-04-09T12:00:00Z"
            ),
            "revoked_at",
        )

    def test_registry_rejects_bad_concurrency(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["concurrency"].update(limit=2, in_use=3),
            "must not exceed limit",
        )
        self.assert_bad_registry(
            lambda r: r["executors"][0]["concurrency"].update(limit=0),
            "concurrency.limit",
        )

    def test_registry_rejects_bad_history_sample_size(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["history"].update(sample_size=0),
            "history.sample_size",
        )

    def test_registry_rejects_future_checked_at(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["health"].update(checked_at="2026-04-10T08:01:00Z"),
            "must not be later than registry as_of",
        )
        self.assert_bad_registry(
            lambda r: r["executors"][0]["quota"].update(checked_at="2026-04-10T08:01:00Z"),
            "quota.checked_at",
        )

    def test_registry_rejects_bad_currency_and_data_level(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["cost"].update(currency="cny"),
            "3-letter uppercase",
        )
        self.assert_bad_registry(
            lambda r: r["executors"][0].update(max_data_level="secret"),
            "max_data_level",
        )

    def test_registry_rejects_non_string_timestamp_and_missing_tools(self) -> None:
        self.assert_bad_registry(
            lambda r: r["executors"][0]["health"].update(checked_at=123),
            "must be a UTC ISO 8601 string",
        )
        self.assert_bad_registry(
            lambda r: r["executors"][0]["tools"].pop("capabilities"),
            "missing field 'capabilities'",
        )

    def test_task_schema_mismatch(self) -> None:
        self.assert_bad_task(lambda t: t.update(schema_version="x"), "schema_version")

    def test_task_unknown_field(self) -> None:
        self.assert_bad_task(lambda t: t.update(extra=1), "unknown field")

    def test_task_urgent_requires_requester(self) -> None:
        self.assert_bad_task(
            lambda t: t.update(requested_by=None), "urgent tasks require a non-empty requester"
        )
        self.assert_bad_task(
            lambda t: t.update(requested_by="bad requester!"), "urgent tasks require"
        )

    def test_task_normal_rejects_requester(self) -> None:
        self.assert_bad_task(
            lambda t: t.update(priority="normal"), "must be null when priority is 'normal'"
        )

    def test_task_requires_timezone_deadline(self) -> None:
        self.assert_bad_task(
            lambda t: t.update(deadline="2026-04-10T09:00:00"), "timezone is required"
        )

    def test_task_rejects_bad_numbers(self) -> None:
        self.assert_bad_task(lambda t: t.update(concurrency_needed=0), "concurrency_needed")
        self.assert_bad_task(
            lambda t: t.update(estimated_duration_seconds=0),
            "estimated_duration_seconds",
        )

    def test_task_rejects_duplicate_required_capabilities(self) -> None:
        self.assert_bad_task(
            lambda t: t.update(required_model_capabilities=["text", "text"]),
            "duplicate capability",
        )

    def test_load_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with self.assertRaises(ValueError) as ctx:
                ac.load_registry(tmp_path / "missing.json")
            self.assertIn("cannot read", str(ctx.exception))
            broken = tmp_path / "broken.json"
            broken.write_text("{", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                ac.load_task(broken)
            self.assertIn("invalid JSON", str(ctx.exception))
            nan = tmp_path / "nan.json"
            nan.write_text('{"a": NaN}', encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                ac.load_json(nan, "test")
            self.assertIn("invalid JSON", str(ctx.exception))

    def test_load_json_rejects_duplicate_keys_including_nested(self) -> None:
        payloads = {
            "top.json": '{"a": 1, "a": 2}',
            "nested.json": '{"outer": {"k": 1, "k": 2}}',
            "authorization.json": (
                '{"executors": [{"authorization": '
                '{"status": "revoked", "status": "active"}}]}'
            ),
            "nested_array.json": '{"items": [{"x": 1, "x": 2}]}',
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for name, content in payloads.items():
                with self.subTest(name=name):
                    path = tmp_path / name
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaises(ValueError) as ctx:
                        ac.load_json(path, "test")
                    message = str(ctx.exception)
                    self.assertIn("invalid JSON", message)
                    self.assertIn("duplicate JSON object key", message)
            registry_path = tmp_path / "duplicate_registry.json"
            registry_path.write_text(
                '{"schema_version": "exp03.agent_catalog.registry.v1", '
                '"schema_version": "exp03.agent_catalog.registry.v1"}',
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as ctx:
                ac.load_registry(registry_path)
            self.assertIn("duplicate JSON object key 'schema_version'", str(ctx.exception))

    def test_parse_utc_rejects_timezone_conversion_overflow(self) -> None:
        for raw in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError) as ctx:
                    ac.parse_utc(raw, "test.field")
                self.assertIn("supported UTC range", str(ctx.exception))
        self.assert_bad_registry(
            lambda r: r.update(as_of="9999-12-31T23:59:59-14:00"),
            "supported UTC range",
        )


class BoundaryAndRankingTests(unittest.TestCase):
    def _single(self, mutate=None) -> tuple[dict, dict, dict]:
        registry_raw, task_raw = _main_raw()
        executor = _find_executor(registry_raw, "ex-agg-orbit-vision")
        if mutate is not None:
            mutate(executor)
        registry_raw["executors"] = [executor]
        return registry_raw, task_raw, executor

    def test_expiry_exact_expected_finish_is_allowed(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["quota"]["expires_at"] = "2026-04-10T08:10:00Z"
        result = _run(registry_raw, task_raw)
        self.assertEqual(result["outcome"], "selected")
        self.assertEqual(result["ranked_candidates"][0]["quota"]["expires_in_seconds"], 600)

    def test_expiry_one_second_before_finish_is_rejected(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["quota"]["expires_at"] = "2026-04-10T08:09:59Z"
        result = _run(registry_raw, task_raw)
        self.assertEqual(
            _reason_map(result), {"ex-agg-orbit-vision": ["quota_expires_before_completion"]}
        )

    def test_expiry_at_as_of_is_expired(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["quota"]["expires_at"] = "2026-04-10T08:00:00Z"
        result = _run(registry_raw, task_raw)
        self.assertEqual(_reason_map(result), {"ex-agg-orbit-vision": ["quota_expired"]})

    def test_null_expiry_sorts_after_determinate_expiry(self) -> None:
        registry_raw, task_raw = _main_raw()
        _find_executor(registry_raw, "ex-agg-orbit-vision")["quota"]["expires_at"] = None
        result = _run(registry_raw, task_raw)
        self.assertEqual(
            [c["executor_id"] for c in result["ranked_candidates"]],
            ["ex-direct-nova-vision", "ex-agg-orbit-vision"],
        )
        null_expiry = result["ranked_candidates"][1]
        self.assertEqual(null_expiry["executor_id"], "ex-agg-orbit-vision")
        self.assertIsNone(null_expiry["quota"]["expires_at"])
        self.assertIsNone(null_expiry["quota"]["expires_in_seconds"])

    def test_deadline_equality_is_allowed(self) -> None:
        registry_raw, task_raw = _main_raw()
        task_raw["deadline"] = "2026-04-10T09:05:00Z"
        result = _run(registry_raw, task_raw)
        self.assertNotIn("deadline_missed", _reason_map(result).get("ex-deadline-missed", []))
        self.assertIn(
            "ex-deadline-missed", [c["executor_id"] for c in result["ranked_candidates"]]
        )

        registry_raw, task_raw = _main_raw()
        task_raw["deadline"] = "2026-04-10T09:04:59Z"
        result = _run(registry_raw, task_raw)
        self.assertEqual(_reason_map(result)["ex-deadline-missed"], ["deadline_missed"])

    def test_health_age_boundary(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["health"]["checked_at"] = "2026-04-10T07:45:00Z"
        self.assertEqual(_run(registry_raw, task_raw)["outcome"], "selected")
        executor["health"]["checked_at"] = "2026-04-10T07:44:59Z"
        self.assertEqual(
            _reason_map(_run(registry_raw, task_raw)),
            {"ex-agg-orbit-vision": ["health_status_stale"]},
        )

    def test_quota_age_boundary(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["quota"]["checked_at"] = "2026-04-10T07:00:00Z"
        self.assertEqual(_run(registry_raw, task_raw)["outcome"], "selected")
        executor["quota"]["checked_at"] = "2026-04-10T06:59:59Z"
        self.assertEqual(
            _reason_map(_run(registry_raw, task_raw)),
            {"ex-agg-orbit-vision": ["quota_status_stale"]},
        )

    def test_concurrency_boundary(self) -> None:
        registry_raw, task_raw, executor = self._single()
        task_raw["concurrency_needed"] = 2
        self.assertEqual(_run(registry_raw, task_raw)["outcome"], "selected")
        task_raw["concurrency_needed"] = 3
        result = _run(registry_raw, task_raw)
        self.assertEqual(
            _reason_map(result), {"ex-agg-orbit-vision": ["concurrency_insufficient"]}
        )
        details = result["rejected"][0]["details"]["concurrency_insufficient"]
        self.assertEqual(details["remaining"], 2)
        self.assertEqual(details["needed"], 3)

    def test_zero_balance_is_exhausted_not_unknown(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["quota"]["balance"] = "0"
        result = _run(registry_raw, task_raw)
        self.assertEqual(_reason_map(result), {"ex-agg-orbit-vision": ["quota_exhausted"]})

    def test_unknown_balance_reason_is_exclusive(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["quota"]["balance"] = "unknown"
        executor["quota"]["expires_at"] = "2026-04-10T08:20:00Z"
        result = _run(registry_raw, task_raw)
        self.assertEqual(
            _reason_map(result), {"ex-agg-orbit-vision": ["quota_balance_unknown"]}
        )

    def test_data_level_equal_is_allowed_and_below_is_not(self) -> None:
        registry_raw, task_raw = _main_raw()
        registry_raw["executors"] = [
            _find_executor(registry_raw, "ex-data-level-insufficient")
        ]
        self.assertEqual(
            _reason_map(_run(registry_raw, task_raw)),
            {"ex-data-level-insufficient": ["data_level_insufficient"]},
        )
        task_raw["data_level"] = "public"
        result = _run(registry_raw, task_raw)
        self.assertEqual(result["outcome"], "selected")
        self.assertEqual(result["selected"]["executor_id"], "ex-data-level-insufficient")

    def test_multiple_reasons_in_canonical_order(self) -> None:
        registry_raw, task_raw = _main_raw()
        registry_raw["executors"] = [_find_executor(registry_raw, "ex-auth-revoked")]
        task_raw["data_level"] = "restricted"
        task_raw["required_tool_capabilities"] = ["web_search"]
        _find_executor(registry_raw, "ex-auth-revoked")["model"]["capabilities"] = ["text"]
        result = _run(registry_raw, task_raw)
        self.assertEqual(
            _reason_map(result)["ex-auth-revoked"],
            [
                "authorization_revoked",
                "data_level_insufficient",
                "missing_model_capabilities",
                "missing_tool_capabilities",
            ],
        )

    def test_authorization_pending_and_missing(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["authorization"]["status"] = "pending"
        self.assertEqual(
            _reason_map(_run(registry_raw, task_raw)),
            {"ex-agg-orbit-vision": ["authorization_not_active"]},
        )
        executor["authorization"]["status"] = "active"
        executor["authorization"]["granted_projects"] = ["proj-synth-borealis"]
        self.assertEqual(
            _reason_map(_run(registry_raw, task_raw)),
            {"ex-agg-orbit-vision": ["authorization_missing"]},
        )

    def test_missing_lists_are_sorted(self) -> None:
        registry_raw, task_raw, executor = self._single()
        executor["tools"]["capabilities"] = []
        task_raw["required_tool_capabilities"] = ["web_search", "code_execution"]
        result = _run(registry_raw, task_raw)
        details = result["rejected"][0]["details"]["missing_tool_capabilities"]
        self.assertEqual(details["missing"], ["code_execution", "web_search"])

    def test_cheaper_wins_when_expiry_equal(self) -> None:
        first = _valid_executor_raw("ex-a")
        second = _valid_executor_raw("ex-b")
        second["cost"]["estimated"] = "1.00"
        result = _run(_registry_with([first, second]), _base_task_raw())
        self.assertEqual([c["executor_id"] for c in result["ranked_candidates"]], ["ex-b", "ex-a"])

    def test_higher_success_wins_when_expiry_and_cost_equal(self) -> None:
        first = _valid_executor_raw("ex-a")
        second = _valid_executor_raw("ex-b")
        second["cost"]["estimated"] = first["cost"]["estimated"]
        second["history"]["success_rate"] = "0.99"
        result = _run(_registry_with([first, second]), _base_task_raw())
        self.assertEqual([c["executor_id"] for c in result["ranked_candidates"]], ["ex-b", "ex-a"])

    def test_success_rate_sort_independent_of_decimal_precision(self) -> None:
        high = _valid_executor_raw("ex-z")
        low = _valid_executor_raw("ex-a")
        high["cost"]["estimated"] = "2.40"
        low["cost"]["estimated"] = "2.40"
        high["history"]["success_rate"] = "0.934"
        low["history"]["success_rate"] = "0.931"
        outputs = []
        for precision in (2, 28):
            with decimal.localcontext() as context:
                context.prec = precision
                result = _run(_registry_with([high, low]), _base_task_raw())
            ordered = [c["executor_id"] for c in result["ranked_candidates"]]
            outputs.append(ac.render_json(result))
            with self.subTest(precision=precision):
                self.assertEqual(ordered, ["ex-z", "ex-a"])
        self.assertEqual(outputs[0], outputs[1])

    def test_max_length_decimal_inputs_sort_exactly(self) -> None:
        higher_rate = "0." + "9" * 30
        lower_rate = "0." + "9" * 29 + "8"
        cheaper_cost = "0." + "0" * 29 + "1"
        dearer_cost = "0." + "0" * 29 + "2"
        self.assertEqual(len(higher_rate), ac._MAX_DECIMAL_LENGTH)
        self.assertEqual(len(lower_rate), ac._MAX_DECIMAL_LENGTH)
        self.assertEqual(len(cheaper_cost), ac._MAX_DECIMAL_LENGTH)
        self.assertEqual(len(dearer_cost), ac._MAX_DECIMAL_LENGTH)
        for precision in (2, 28):
            with self.subTest(precision=precision):
                with decimal.localcontext() as context:
                    context.prec = precision
                    high = _valid_executor_raw("ex-z")
                    low = _valid_executor_raw("ex-a")
                    high["cost"]["estimated"] = "2.40"
                    low["cost"]["estimated"] = "2.40"
                    high["history"]["success_rate"] = higher_rate
                    low["history"]["success_rate"] = lower_rate
                    by_rate = _run(_registry_with([high, low]), _base_task_raw())
                    cheaper = _valid_executor_raw("ex-y")
                    dearer = _valid_executor_raw("ex-b")
                    cheaper["cost"]["estimated"] = cheaper_cost
                    dearer["cost"]["estimated"] = dearer_cost
                    cheaper["history"]["success_rate"] = "0.5"
                    dearer["history"]["success_rate"] = "0.5"
                    by_cost = _run(_registry_with([dearer, cheaper]), _base_task_raw())
                rate_order = [c["executor_id"] for c in by_rate["ranked_candidates"]]
                self.assertEqual(rate_order, ["ex-z", "ex-a"])
                self.assertEqual(
                    [c["history"]["success_rate"] for c in by_rate["ranked_candidates"]],
                    [higher_rate, lower_rate],
                )
                cost_order = [c["executor_id"] for c in by_cost["ranked_candidates"]]
                self.assertEqual(cost_order, ["ex-y", "ex-b"])
                self.assertEqual(
                    [c["estimated_cost"]["amount"] for c in by_cost["ranked_candidates"]],
                    [cheaper_cost, dearer_cost],
                )

    def test_executor_id_breaks_full_tie(self) -> None:
        first = _valid_executor_raw("ex-z")
        second = _valid_executor_raw("ex-a")
        second["cost"]["estimated"] = first["cost"]["estimated"]
        result = _run(_registry_with([first, second]), _base_task_raw())
        self.assertEqual([c["executor_id"] for c in result["ranked_candidates"]], ["ex-a", "ex-z"])

    def test_decimal_normalization_in_output(self) -> None:
        registry_raw, task_raw = _main_raw()
        result = _run(registry_raw, task_raw)
        first, second = result["ranked_candidates"]
        self.assertEqual(first["estimated_cost"]["amount"], "2.4")
        self.assertEqual(first["quota"]["balance"], "150")
        self.assertEqual(second["estimated_cost"]["amount"], "1.6")
        self.assertEqual(second["quota"]["balance"], "80")
        self.assertEqual(first["quota"]["expires_in_seconds"], 2400)

    def test_empty_registry_yields_no_eligible_candidate(self) -> None:
        result = _run(_registry_with([]), _base_task_raw())
        self.assertEqual(result["outcome"], "no_eligible_candidate")
        self.assertIsNone(result["selected"])
        self.assertEqual(result["ranked_candidates"], [])
        self.assertEqual(result["rejected"], [])
        self.assertEqual(
            result["counts"], {"total_executors": 0, "eligible": 0, "rejected": 0}
        )
        table = ac.render_table(result)
        self.assertIn("无可选候选", table)
        self.assertIn("（无）", table)

    def test_deadline_addition_overflow_is_rejected_gracefully(self) -> None:
        registry_raw, task_raw = _main_raw()
        as_of = "9999-12-31T23:59:59Z"
        executor = copy.deepcopy(_find_executor(registry_raw, "ex-agg-orbit-vision"))
        executor["health"]["checked_at"] = as_of
        executor["quota"]["checked_at"] = as_of
        executor["quota"]["expires_at"] = None
        executor["availability"]["next_available_at"] = None
        task_raw["deadline"] = as_of
        task_raw["estimated_duration_seconds"] = 600
        result = _run(_registry_with([executor], as_of=as_of), task_raw)
        self.assertEqual(result["outcome"], "no_eligible_candidate")
        self.assertIsNone(result["selected"])
        self.assertEqual(
            _reason_map(result), {"ex-agg-orbit-vision": ["deadline_missed"]}
        )
        detail = result["rejected"][0]["details"]["deadline_missed"]
        self.assertEqual(detail["earliest_start_at"], as_of)
        self.assertIsNone(detail["expected_finish_at"])
        self.assertIs(detail["expected_finish_overflow"], True)
        self.assertEqual(detail["deadline"], as_of)
        self.assertIn("deadline_missed", ac.render_table(result))


class CliTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "experiments.exp03_agent_catalog.cli", *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )

    def test_cli_json_matches_snapshot(self) -> None:
        completed = self._run_cli("--format", "json")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        expected = _read_json(SAMPLES / "expected_selection.json")
        self.assertEqual(json.loads(completed.stdout), expected)

    def test_cli_table_matches_snapshot(self) -> None:
        completed = self._run_cli("--format", "table")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        expected = (SAMPLES / "expected_selection_table.md").read_text(encoding="utf-8")
        self.assertEqual(completed.stdout, expected)

    def test_cli_default_both_contains_table_and_json(self) -> None:
        completed = self._run_cli()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        expected_table = (SAMPLES / "expected_selection_table.md").read_text(
            encoding="utf-8"
        )
        expected_json = _read_json(SAMPLES / "expected_selection.json")
        self.assertTrue(completed.stdout.startswith(expected_table))
        marker = '{\n  "schema_version": "exp03.agent_catalog.selection.v1"'
        index = completed.stdout.index(marker)
        self.assertEqual(json.loads(completed.stdout[index:]), expected_json)

    def test_cli_repeated_runs_identical(self) -> None:
        first = self._run_cli("--format", "json")
        second = self._run_cli("--format", "json")
        self.assertEqual(first.returncode, 0)
        self.assertEqual(first.stdout, second.stdout)

    def test_cli_output_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            json_out = Path(tmp) / "selection.json"
            table_out = Path(tmp) / "selection.md"
            completed = self._run_cli(
                "--format", "json",
                "--output-json", str(json_out),
                "--output-table", str(table_out),
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(_read_json(json_out), _read_json(SAMPLES / "expected_selection.json"))
            self.assertEqual(
                table_out.read_text(encoding="utf-8"),
                (SAMPLES / "expected_selection_table.md").read_text(encoding="utf-8"),
            )

    def test_cli_scenario_exit_codes_and_payload(self) -> None:
        base = SAMPLES / "scenarios" / "all_busy"
        completed = self._run_cli(
            "--registry", str(base / "registry.json"),
            "--task", str(base / "task.json"),
            "--format", "json",
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["outcome"], "no_eligible_candidate")
        self.assertIsNone(payload["selected"])

        urgent = SAMPLES / "scenarios" / "urgent_unauthorized"
        completed = self._run_cli(
            "--registry", str(urgent / "registry.json"),
            "--task", str(urgent / "task.json"),
            "--format", "json",
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertIs(payload["manual_urgency"]["bypasses_authorization"], False)

    def test_cli_errors_return_exit_code_two(self) -> None:
        missing = self._run_cli("--registry", "does-not-exist.json", "--format", "json")
        self.assertEqual(missing.returncode, 2)
        self.assertIn("error:", missing.stderr)
        self.assertEqual(missing.stdout, "")
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            completed = self._run_cli("--registry", str(broken), "--format", "json")
            self.assertEqual(completed.returncode, 2)
            self.assertIn("error:", completed.stderr)
            self.assertEqual(completed.stdout, "")

    def test_cli_rejects_duplicate_json_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            duplicate_registry = tmp_path / "registry.json"
            source = (SAMPLES / "registry.json").read_text(encoding="utf-8")
            marker = '"authorization": {'
            index = source.index(marker) + len(marker)
            injected = source[:index] + '"status": "revoked", ' + source[index:]
            duplicate_registry.write_text(injected, encoding="utf-8")
            completed = self._run_cli(
                "--registry", str(duplicate_registry),
                "--task", str(SAMPLES / "task.json"),
                "--format", "json",
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("duplicate JSON object key 'status'", completed.stderr)
            self.assertNotIn("Traceback", completed.stderr)
            self.assertEqual(completed.stdout, "")

    def test_cli_timezone_conversion_overflow_returns_exit_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            task_path = Path(tmp) / "task.json"
            task_raw = _read_json(SAMPLES / "task.json")
            assert isinstance(task_raw, dict)
            task_raw["deadline"] = "9999-12-31T23:59:59-14:00"
            task_path.write_text(json.dumps(task_raw, ensure_ascii=False), encoding="utf-8")
            completed = self._run_cli("--task", str(task_path), "--format", "json")
            self.assertEqual(completed.returncode, 2)
            self.assertIn("error:", completed.stderr)
            self.assertIn("supported UTC range", completed.stderr)
            self.assertNotIn("Traceback", completed.stderr)
            self.assertEqual(completed.stdout, "")

    def test_cli_deadline_addition_overflow_is_graceful(self) -> None:
        registry_raw, task_raw = _main_raw()
        as_of = "9999-12-31T23:59:59Z"
        executor = copy.deepcopy(_find_executor(registry_raw, "ex-agg-orbit-vision"))
        executor["health"]["checked_at"] = as_of
        executor["quota"]["checked_at"] = as_of
        executor["quota"]["expires_at"] = None
        executor["availability"]["next_available_at"] = None
        registry_raw = _registry_with([executor], as_of=as_of)
        task_raw["deadline"] = as_of
        task_raw["estimated_duration_seconds"] = 600
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            registry_path = tmp_path / "registry.json"
            task_path = tmp_path / "task.json"
            registry_path.write_text(
                json.dumps(registry_raw, ensure_ascii=False), encoding="utf-8"
            )
            task_path.write_text(json.dumps(task_raw, ensure_ascii=False), encoding="utf-8")
            completed = self._run_cli(
                "--registry", str(registry_path),
                "--task", str(task_path),
                "--format", "json",
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertNotIn("Traceback", completed.stderr)
            payload = json.loads(completed.stdout)
            self.assertEqual(payload["outcome"], "no_eligible_candidate")
            self.assertEqual(
                payload["rejected"][0]["reasons"], ["deadline_missed"]
            )
            self.assertIs(
                payload["rejected"][0]["details"]["deadline_missed"][
                    "expected_finish_overflow"
                ],
                True,
            )


if __name__ == "__main__":
    unittest.main()
