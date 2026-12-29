"""EXP-03 一条命令复验：运行全部正反例验收测试。"""

from __future__ import annotations

import platform
import sys
import unittest
from pathlib import Path


def main() -> int:
    repo_root = Path(__file__).resolve().parents[2]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    print("EXP-03 agent catalog acceptance (synthetic local data, offline, advisory only)")
    print(f"python={platform.python_version()} platform={platform.platform()}")
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromName("experiments.exp03_agent_catalog.test_agent_catalog")
    suite.addTests(loader.loadTestsFromName("experiments.exp03_agent_catalog.test_hints"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    summary = (
        f"summary: total={result.testsRun} failures={len(result.failures)} "
        f"errors={len(result.errors)} skipped={len(result.skipped)}"
    )
    print(summary)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
