"""EXP-03 增量层测试：可行动提示、注册清单汇总与 CLI 扩展开关。

只读派生，不改变 ``select_candidates`` 的原有判定与排序；不改已有 90 项测试。
仅标准库、离线、合成数据。
"""

from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from experiments.exp03_agent_catalog import agent_catalog as ac
from experiments.exp03_agent_catalog import cli as cli_mod
from experiments.exp03_agent_catalog import hints

PKG = Path(__file__).resolve().parent
SAMPLES = PKG / "samples"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _main_raw() -> tuple[dict, dict]:
    return (
        copy.deepcopy(_read(SAMPLES / "registry.json")),
        copy.deepcopy(_read(SAMPLES / "task.json")),
    )


class HintDictionaryTests(unittest.TestCase):
    def test_all_known_codes_have_hints(self) -> None:
        codes = [
            "license_not_allowed",
            "authorization_revoked",
            "authorization_not_active",
            "authorization_missing",
            "data_level_insufficient",
            "missing_model_capabilities",
            "missing_tool_capabilities",
            "health_unhealthy",
            "health_status_stale",
            "concurrency_insufficient",
            "concurrency_full",
            "deadline_missed",
            "quota_balance_unknown",
            "quota_exhausted",
            "quota_status_stale",
            "quota_expired",
            "quota_expires_before_completion",
            "cost_currency_mismatch",
        ]
        for code in codes:
            title, fix = hints.REASON_HINTS[code]
            self.assertTrue(title)
            self.assertTrue(fix)

    def test_explain_unknown_code_falls_back(self) -> None:
        explained = hints.explain_rejection({"reasons": ["some_future_code"], "details": {}})
        self.assertEqual(explained[0]["code"], "some_future_code")
        self.assertEqual(explained[0]["title"], "some_future_code")

    def test_explain_keeps_detail(self) -> None:
        explained = hints.explain_rejection(
            {
                "reasons": ["quota_balance_unknown"],
                "details": {"quota_balance_unknown": {"kind": "credits"}},
            }
        )
        self.assertEqual(explained[0]["detail"], {"kind": "credits"})


class EnrichSelectionTests(unittest.TestCase):
    def test_enrich_does_not_change_ranking_or_counts(self) -> None:
        registry_raw, task_raw = _main_raw()
        selection = ac.select_candidates(
            ac.parse_registry(registry_raw), ac.parse_task(task_raw)
        )
        enriched = hints.enrich_selection(selection)
        self.assertEqual(enriched["ranked_candidates"], selection["ranked_candidates"])
        self.assertEqual(enriched["selected"], selection["selected"])
        self.assertEqual(enriched["counts"], selection["counts"])
        self.assertEqual(enriched["outcome"], selection["outcome"])
        self.assertEqual(
            enriched["hints_schema_version"], "exp03.agent_catalog.hints.v1"
        )

    def test_enrich_adds_hints_to_every_rejected(self) -> None:
        registry_raw, task_raw = _main_raw()
        selection = ac.select_candidates(
            ac.parse_registry(registry_raw), ac.parse_task(task_raw)
        )
        enriched = hints.enrich_selection(selection)
        for item in enriched["rejected"]:
            self.assertEqual(len(item["hints"]), len(item["reasons"]))
            self.assertEqual([h["code"] for h in item["hints"]], item["reasons"])

    def test_enriched_json_deterministic(self) -> None:
        registry_raw, task_raw = _main_raw()
        a = hints.enrich_selection(
            ac.select_candidates(ac.parse_registry(registry_raw), ac.parse_task(task_raw))
        )
        b = hints.enrich_selection(
            ac.select_candidates(ac.parse_registry(registry_raw), ac.parse_task(task_raw))
        )
        self.assertEqual(ac.render_json(a), ac.render_json(b))


class PortfolioSummaryTests(unittest.TestCase):
    def test_counts_cover_all_executors(self) -> None:
        registry_raw, _ = _main_raw()
        summary = hints.portfolio_summary(registry_raw)
        self.assertEqual(summary["executor_count"], len(registry_raw["executors"]))
        self.assertEqual(
            sum(summary["platform_kind_counts"].values()),
            summary["executor_count"],
        )

    def test_expiring_sorted(self) -> None:
        registry_raw, _ = _main_raw()
        summary = hints.portfolio_summary(registry_raw)
        expiring = summary["quota_expiring"]
        keys = [(item["expires_at"], item["executor_id"]) for item in expiring]
        self.assertEqual(keys, sorted(keys))

    def test_expiring_sorted_by_parsed_utc_with_mixed_offsets(self) -> None:
        """混合时区下按解析后的 UTC 排序；同一时刻用 executor_id 次级排序。"""
        registry_raw, _ = _main_raw()
        base = registry_raw["executors"][0]
        # 原串字典序与 UTC 顺序正好相反：
        #   "+01:00" 串最小但 UTC 最晚(09:00Z)，"-05:00" 串最大但 UTC 最早(08:00Z)。
        # 同一时刻 09:00Z 再放两个执行器验证次级排序（executor_id 升序）。
        mixed = [
            ("ex-mixed-plus", "2026-04-10T10:00:00+01:00", "2026-04-10T09:00:00Z"),
            ("ex-mixed-minus", "2026-04-10T03:00:00-05:00", "2026-04-10T08:00:00Z"),
            ("ex-mixed-b", "2026-04-10T09:00:00Z", "2026-04-10T09:00:00Z"),
            ("ex-mixed-a", "2026-04-10T11:00:00+02:00", "2026-04-10T09:00:00Z"),
        ]
        executors = []
        for executor_id, raw_ts, _utc in mixed:
            item = copy.deepcopy(base)
            item["executor_id"] = executor_id
            item["quota"]["expires_at"] = raw_ts
            executors.append(item)
        registry_raw["executors"] = executors
        summary = hints.portfolio_summary(registry_raw)
        order = [item["executor_id"] for item in summary["quota_expiring"]]
        # 08:00Z 最先；09:00Z 三个按 executor_id 升序。
        self.assertEqual(
            order,
            ["ex-mixed-minus", "ex-mixed-a", "ex-mixed-b", "ex-mixed-plus"],
        )
        # 原样保留输入字符串（不重写成 UTC）。
        raw_by_id = {executor_id: ts for executor_id, ts, _ in mixed}
        for item in summary["quota_expiring"]:
            self.assertEqual(item["expires_at"], raw_by_id[item["executor_id"]])

    def test_expiring_same_instant_stable_secondary_sort(self) -> None:
        registry_raw, _ = _main_raw()
        base = registry_raw["executors"][0]
        # 同一时刻用不同写法/时区，次级键只能是 executor_id。
        variants = [
            ("ex-tie-b", "2026-04-10T09:00:00Z"),
            ("ex-tie-c", "2026-04-10T04:00:00-05:00"),
            ("ex-tie-a", "2026-04-10T11:00:00+02:00"),
        ]
        executors = []
        for executor_id, raw_ts in variants:
            item = copy.deepcopy(base)
            item["executor_id"] = executor_id
            item["quota"]["expires_at"] = raw_ts
            executors.append(item)
        registry_raw["executors"] = executors
        # 反转输入顺序，输出顺序仍一致。
        registry_raw["executors"] = list(reversed(registry_raw["executors"]))
        summary = hints.portfolio_summary(registry_raw)
        self.assertEqual(
            [item["executor_id"] for item in summary["quota_expiring"]],
            ["ex-tie-a", "ex-tie-b", "ex-tie-c"],
        )

    def test_health_summary_flags(self) -> None:
        registry_raw, _ = _main_raw()
        summary = hints.executor_health_summary(registry_raw)
        self.assertEqual(summary["executor_count"], len(registry_raw["executors"]))
        self.assertTrue(any(item["flags"] for item in summary["executors"]))


class CliExtensionTests(unittest.TestCase):
    def test_additive_flags_do_not_break_default(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            rc = cli_mod.main([])
        self.assertEqual(rc, 0)
        self.assertIn("# EXP-03 执行器选择表", buffer.getvalue())

    def test_enrich_flag_roundtrip(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            rc = cli_mod.main(["--enrich-hints", "--format", "json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["hints_schema_version"], "exp03.agent_catalog.hints.v1")

    def test_portfolio_flag(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            rc = cli_mod.main(["--portfolio"])
        self.assertEqual(rc, 0)
        payload = json.loads(buffer.getvalue())
        self.assertIn("executor_count", payload)
        self.assertNotIn("ranked_candidates", payload)

    def test_portfolio_does_not_need_task_file(self) -> None:
        """portfolio 只读 registry：不存在的 task 路径也不应报错。"""
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            rc = cli_mod.main(
                ["--portfolio", "--task", str(SAMPLES / "does-not-exist.json")]
            )
        self.assertEqual(rc, 0)
        self.assertIn("executor_count", json.loads(buffer.getvalue()))

    def test_portfolio_reads_registry_once(self) -> None:
        """portfolio 走单一已验证 load_json，不重复读文件。"""
        registry_raw, _ = _main_raw()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            path.write_text(json.dumps(registry_raw), encoding="utf-8")
            calls: list[str] = []
            original = ac.load_json

            def counting_load_json(p: str | Path, context: str) -> object:
                calls.append(str(p))
                return original(p, context)

            cli_mod.load_json = counting_load_json  # type: ignore[assignment]
            try:
                with redirect_stdout(io.StringIO()):
                    rc = cli_mod.main(["--portfolio", "--registry", str(path)])
            finally:
                cli_mod.load_json = original  # type: ignore[assignment]
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], str(path))

    def _portfolio_exit(self, raw: dict) -> tuple[int, str, str]:
        """把 raw 写到临时文件跑 --portfolio，返回 (rc, stdout, stderr)。"""
        import contextlib

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = cli_mod.main(["--portfolio", "--registry", str(path)])
        return rc, out.getvalue(), err.getvalue()

    def test_portfolio_rejects_empty_object(self) -> None:
        rc, out, err = self._portfolio_exit({})
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("error:", err)
        self.assertNotIn("executor_count", out)
        self.assertNotIn("Traceback", err)

    def test_portfolio_rejects_missing_fields(self) -> None:
        registry_raw, _ = _main_raw()
        del registry_raw["freshness_policy"]
        rc, out, err = self._portfolio_exit(registry_raw)
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("freshness_policy", err)
        self.assertNotIn("Traceback", err)

    def test_portfolio_rejects_bad_platform_type(self) -> None:
        registry_raw, _ = _main_raw()
        registry_raw["executors"][0]["platform"] = "not-a-platform"
        rc, out, err = self._portfolio_exit(registry_raw)
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertNotIn("executor_count", out)
        self.assertNotIn("Traceback", err)

    def test_portfolio_rejects_bad_executors(self) -> None:
        for bad in ({"a": 1}, "not-a-list", 42):
            registry_raw, _ = _main_raw()
            registry_raw["executors"] = bad
            rc, out, err = self._portfolio_exit(registry_raw)
            self.assertEqual(rc, 2, f"executors={bad!r} must be rejected")
            self.assertEqual(out, "")
            self.assertNotIn("Traceback", err)

    def test_portfolio_rejects_duplicate_executor_id(self) -> None:
        registry_raw, _ = _main_raw()
        registry_raw["executors"][1]["executor_id"] = registry_raw["executors"][0]["executor_id"]
        rc, out, err = self._portfolio_exit(registry_raw)
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("duplicate executor_id", err)
        self.assertNotIn("Traceback", err)

    def test_enrich_exit_code_on_bad_input(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            handle.write("{not json")
        try:
            rc = cli_mod.main(["--registry", handle.name, "--enrich-hints"])
        finally:
            Path(handle.name).unlink(missing_ok=True)
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
