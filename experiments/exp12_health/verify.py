"""EXP-12 一条命令复验：跑全部样例与验收测试，并打印可核对的结果表。

用法（仓库根目录）：
    python -m experiments.exp12_health.verify
"""

from __future__ import annotations

import json
import platform
import sys
import unittest
from pathlib import Path

if __package__ in (None, ""):  # 允许直接运行本文件
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "experiments.exp12_health"

from .health import UNKNOWN, build_report  # noqa: E402
from .records import HealthConfig, parse_ts  # noqa: E402

HERE = Path(__file__).resolve().parent
SCENARIOS = HERE / "samples" / "scenarios"


def load_scenario(name: str) -> dict:
    folder = SCENARIOS / name
    case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    lines = (folder / "input.jsonl").read_text(encoding="utf-8").splitlines()
    return build_report(lines, parse_ts(case["now"]), HealthConfig(**case.get("options", {})))


def print_table() -> None:
    header = (
        f"{'scenario':<28}{'overall':<11}{'chat n':>7}{'fail':>8}{'p50':>7}{'p95':>7}"
        f"{'inc':>5}{'open':>6}{'prev':>6}{'supp':>6}{'quaran':>8}"
    )
    print(header)
    print("-" * len(header))
    for folder in sorted(SCENARIOS.iterdir()):
        if not folder.is_dir():
            continue
        report = load_scenario(folder.name)
        chat = report["channels"]["chat"]
        p50 = chat["p50_ms"] if chat["p50_ms"] != UNKNOWN else "unk"
        p95 = chat["p95_ms"] if chat["p95_ms"] != UNKNOWN else "unk"
        print(
            f"{folder.name:<28}{report['overall']:<11}{chat['sample_count']:>7}"
            f"{str(chat['failure_rate']):>8}{p50:>7}{p95:>7}"
            f"{report['incidents']['total']:>5}{report['incidents']['open']:>6}"
            f"{len(report['recovery_previews']):>6}{len(report['suppressed_previews']):>6}"
            f"{report['quarantined']['total']:>8}"
        )


def main() -> int:
    print("EXP-12 health monitor acceptance (synthetic local data, offline, read-only, no delivery)")
    print(f"python={platform.python_version()} platform={platform.platform()}")
    print_table()

    loader = unittest.TestLoader()
    suite = loader.loadTestsFromName("experiments.exp12_health.test_health")
    result = unittest.TextTestRunner(verbosity=1).run(suite)

    print(
        f"summary: total={result.testsRun} failures={len(result.failures)} "
        f"errors={len(result.errors)} skipped={len(result.skipped)}"
    )
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
